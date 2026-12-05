from datetime import date, datetime, timezone
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.sequences import next_no as generate_business_no
from app.models.cbht import Cbht
from app.models.region import Region
from app.models.survey import SurveyBatch, SurveyCbfBase, SurveyCbfJtcyBase, SurveyCbfJtcyResult, SurveyCbfResult
from app.models.user import User
from app.repositories.contractor_repository import contractor_repository
from app.services.data_access_service import data_access_service
from app.services.relation_codes import sync_household_head_flags


class ContractorService:
    def list_contractors(
        self,
        db: Session,
        page: int,
        page_size: int,
        current_user: User,
        keyword: str | None = None,
        type_code: str | None = None,
        name: str | None = None,
        member_name: str | None = None,
        id_no: str | None = None,
        address: str | None = None,
        region_code: str | None = None,
        batch_id: int | None = None,
    ) -> dict:
        if region_code:
            data_access_service.ensure_region_filter_in_scope(current_user, region_code, detail="区域不在当前数据权限范围内")
        extra_filters = data_access_service.build_code_scope_filters(SurveyCbfResult.cbfbm, current_user)
        if batch_id is not None:
            # 批次口径：只显示该批次快照（survey_cbf_base）里的承包户。
            # contractor_uid 是稳定身份（分/合户改码后不变），用 uid 匹配结果行。
            # ⛔ 先取成 Python 列表再 in_()，不要写 in_(select(...)) 子查询：
            # 全局 with_loader_criteria（区域/租户 scope）会二次注入到子查询里，
            # 命中集合被静默缩小。见 skill sqlalchemy-loader-criteria-subquery。
            uids = self.batch_contractor_uids(db, batch_id)
            if not uids:
                return {"items": [], "total": 0, "page": page, "pageSize": page_size}
            extra_filters.append(SurveyCbfResult.contractor_uid.in_(uids))
        contractors, total = contractor_repository.list_contractors(
            db,
            page=page,
            page_size=page_size,
            extra_filters=extra_filters,
            keyword=keyword.strip() if keyword else None,
            type_code=type_code or None,
            name=name.strip() if name else None,
            member_name=member_name.strip() if member_name else None,
            id_no=id_no.strip() if id_no else None,
            address=address.strip() if address else None,
            region_code=region_code.strip() if region_code else None,
        )
        items = [self._serialize_summary(item) for item in contractors]
        self._attach_batch_info(db, contractors, items)
        return {
            "items": items,
            "total": total,
            "page": page,
            "pageSize": page_size,
        }

    def _attach_batch_info(self, db: Session, contractors: list[SurveyCbfResult], items: list[dict]) -> None:
        """给列表行补「调查批次 + 任务分配调查员」。

        数据来源是 ``survey_cbf_base`` 快照（按 batch 存多份）：一个承包户可能
        出现在多个批次里，这里取 ``batch_id`` 最大的（最近一次）作为归属展示。
        ``assignedToName`` 读快照的 ``assigned_to_name``（批次任务分派的系统
        用户），与结果行的 ``cbfdcy``（调查表上写的静态调查员）**不同源**，
        前端两列分别展示，勿混用。

        ⛔ uids 先收进 Python 列表再 ``in_()``，不写 ``in_(select(...))`` 子查询：
        全局 with_loader_criteria（区域/租户 scope）会二次注入子查询把命中
        集合静默缩小。见 skill sqlalchemy-loader-criteria-subquery。
        """
        uids = [item.contractor_uid for item in contractors if item.contractor_uid]
        if not uids:
            return
        rows = db.execute(
            select(
                SurveyCbfBase.contractor_uid,
                SurveyCbfBase.batch_id,
                SurveyCbfBase.assigned_to_name,
                SurveyBatch.batch_name,
            )
            .join(SurveyBatch, SurveyBatch.id == SurveyCbfBase.batch_id)
            .where(SurveyCbfBase.contractor_uid.in_(uids))
            .order_by(SurveyCbfBase.batch_id.desc())
        ).all()
        info_by_uid: dict[str, tuple[int, str | None, str | None]] = {}
        for uid, batch_id, assigned_name, batch_name in rows:
            if uid in info_by_uid:
                continue  # 已按 batch_id 倒序，首条即最新批次
            info_by_uid[uid] = (batch_id, batch_name, assigned_name)
        for contractor, item in zip(contractors, items):
            info = info_by_uid.get(contractor.contractor_uid)
            item["surveyBatchId"] = info[0] if info else None
            item["surveyBatchName"] = info[1] if info else None
            item["assignedToName"] = info[2] if info else None

    def batch_contractor_uids(self, db: Session, batch_id: int) -> list[str]:
        """调查批次的承包方 uid 集合（survey_cbf_base 快照）。批次不存在抛 404。"""
        batch = db.get(SurveyBatch, batch_id)
        if batch is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="调查批次不存在")
        return list(
            db.scalars(
                select(SurveyCbfBase.contractor_uid).where(
                    SurveyCbfBase.tenant_code == batch.tenant_code,
                    SurveyCbfBase.batch_id == batch_id,
                )
                .execution_options(skip_tenant_scope=True)
            ).all()
        )

    def get_contractor(self, db: Session, code: str, current_user: User) -> dict:
        contractor = contractor_repository.get_contractor(db, code)
        if contractor is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="承包方调查成果不存在")
        data_access_service.ensure_code_in_scope(current_user, contractor.cbfbm, detail="承包方不在当前数据权限范围内")
        return self._serialize_detail(db, contractor)

    def create_contractor(self, db: Session, payload: dict, current_user: User) -> dict:
        data_access_service.ensure_code_in_scope(current_user, payload["code"], detail="承包方不在当前数据权限范围内")
        group_region_code, group_region_name = self._resolve_group_region(db, payload, current_user)
        batch = self._ensure_edit_batch(db, payload, current_user)
        if contractor_repository.get_contractor_in_batch(db, batch.id, payload["code"]) is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="当前调查批次内承包方代码已存在")

        now = datetime.now(timezone.utc)
        contractor_uid = str(uuid5(NAMESPACE_URL, f"survey:{batch.id}:cbf:{payload['code']}"))
        # 先建结果行：survey_cbf_base.result_id 是 NOT NULL，快照行必须挂在结果行之后。
        result = SurveyCbfResult(
            contractor_uid=contractor_uid,
            initialized_at=now,
            survey_status="surveyed",
            result_status="normal",
        )
        self._apply_contractor_payload(result, payload, current_user, group_region_code, group_region_name)
        db.add(result)
        db.flush()

        base = SurveyCbfBase(
            batch_id=batch.id,
            contractor_uid=contractor_uid,
            result_id=result.id,
            source_cbfbm=payload["code"],
            initialized_from_key=payload["code"],
            initialized_at=now,
            snapshot_at=now,
        )
        self._apply_contractor_payload(base, payload, current_user, group_region_code, group_region_name)
        db.add(base)
        db.flush()

        self._replace_family_members(db, result, payload.get("familyMembers", []), now, base=base)
        db.commit()
        db.refresh(result)
        return self._serialize_detail(db, result)

    def update_contractor(self, db: Session, code: str, payload: dict, current_user: User) -> dict:
        contractor = contractor_repository.get_contractor(db, code)
        if contractor is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="承包方调查成果不存在")
        data_access_service.ensure_code_in_scope(current_user, contractor.cbfbm, detail="承包方不在当前数据权限范围内")
        data_access_service.ensure_code_in_scope(current_user, payload["code"], detail="承包方不在当前数据权限范围内")
        group_region_code, group_region_name = self._resolve_group_region(db, payload, current_user)
        base = contractor_repository.get_base_for_result(db, contractor)
        existed = contractor_repository.get_contractor_in_batch(db, base.batch_id, payload["code"]) if base else None
        if payload["code"] != code and existed is not None and existed.id != contractor.id:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="当前调查批次内承包方代码已存在")

        self._apply_contractor_payload(contractor, payload, current_user, group_region_code, group_region_name)
        if base is not None:
            self._apply_contractor_payload(base, payload, current_user, group_region_code, group_region_name)
            base.source_cbfbm = payload["code"]
            base.snapshot_at = datetime.now(timezone.utc)
        self._replace_family_members(db, contractor, payload.get("familyMembers", []), datetime.now(timezone.utc), base=base)
        db.commit()
        db.refresh(contractor)
        return self._serialize_detail(db, contractor)

    def delete_contractor(self, db: Session, code: str, current_user: User) -> None:
        contractor = contractor_repository.get_contractor(db, code)
        if contractor is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="承包方调查成果不存在")
        data_access_service.ensure_code_in_scope(current_user, contractor.cbfbm, detail="承包方不在当前数据权限范围内")
        contractor_repository.delete_contractor(db, contractor)

    def _serialize_summary(self, contractor: SurveyCbfResult) -> dict:
        return {
            "code": contractor.cbfbm,
            "typeCode": contractor.cbflx,
            "name": contractor.cbfmc,
            "idType": contractor.cbfzjlx,
            "idNo": contractor.cbfzjhm,
            "address": contractor.cbfdz,
            "postcode": contractor.yzbm,
            "mobile": contractor.lxdh,
            "memberCount": contractor.cbfcysl,
            "surveyDate": contractor.cbfdcrq.date().isoformat() if contractor.cbfdcrq else None,
            "surveyorName": contractor.cbfdcy or "",
            "surveyNote": contractor.cbfdcjs,
            "publicNoticeNote": contractor.gsjs,
            "publicNoticeRecorder": contractor.gsjsr,
            "publicNoticeReviewDate": contractor.gsshrq.date().isoformat() if contractor.gsshrq else None,
            "publicNoticeReviewer": contractor.gsshr,
            "groupRegionCode": contractor.group_region_code,
            "groupRegionName": contractor.group_region_name,
            "batchId": contractor.source_import_batch_id,
            "contractorUid": contractor.contractor_uid,
            "familyMembers": [],
        }

    def _serialize_detail(self, db: Session, contractor: SurveyCbfResult) -> dict:
        family_members = contractor_repository.list_family_members(db, contractor)
        summary = self._serialize_summary(contractor)
        summary["familyMembers"] = [
            {
                "memberUid": item.member_uid,
                "name": item.cyxm,
                "gender": item.cyxb,
                "idType": item.cyzjlx,
                "idNo": item.cyzjhm,
                "relationToHead": item.yhzgx,
                "noteCode": item.cybz,
                "isCoOwner": item.sfgyr,
                "note": item.cybzsm,
            }
            for item in family_members
        ]
        summary["contracts"] = self._load_contract_infos(db, contractor)
        return summary

    @staticmethod
    def _load_contract_infos(db: Session, contractor: SurveyCbfResult) -> list[dict]:
        """加载该户名下的承包合同（编辑对话框「合同信息」Tab 数据源）。

        优先按 contractor_uid 关联（导入/生成合同都会回填 uid，全库覆盖），
        老数据兜底按 cbfbm。流转合同在当前数据模型中仅以地块上的 lzhtbm
        编码存在（无独立 lzht 表），故这里只返回承包合同。
        """
        rows = db.scalars(
            select(Cbht).where(
                (Cbht.contractor_uid == contractor.contractor_uid)
                | (Cbht.cbfbm == contractor.cbfbm)
            ).order_by(Cbht.cbhtbm.asc())
        ).all()

        def _d(value):
            return value.date().isoformat() if isinstance(value, datetime) else None

        def _n(value):
            return float(value) if value is not None else None

        return [
            {
                "type": "cbht",
                "typeLabel": "承包合同",
                "code": row.cbhtbm,
                "originalCode": row.ycbhtbm,
                "issuerCode": row.fbfbm,
                "contractorCode": row.cbfbm,
                "contractMode": row.cbfs,
                "startDate": _d(row.cbqxq),
                "endDate": _d(row.cbqxz),
                "totalArea": _n(row.htzmj),
                "totalAreaMu": _n(row.htzmjm),
                "originalTotalArea": _n(row.yhtzmj),
                "originalTotalAreaMu": _n(row.yhtzmjm),
                "parcelCount": row.cbdkzs,
                "signDate": _d(row.qdsj),
                "role": None,
            }
            for row in rows
        ]

    def _ensure_edit_batch(self, db: Session, payload: dict, current_user: User) -> SurveyBatch:
        batch = db.scalar(select(SurveyBatch).where(SurveyBatch.status == "active").order_by(SurveyBatch.id.desc()).limit(1))
        if batch is not None:
            return batch
        now = datetime.now(timezone.utc)
        batch = SurveyBatch(
            batch_no=self._next_no(db, "SUR", SurveyBatch.id),
            batch_name="承包方管理调查成果",
            region_code=payload.get("groupRegionCode") or payload["code"][:14],
            region_name=payload.get("groupRegionName"),
            survey_type="contractor_management",
            status="active",
            started_at=now,
            created_by=current_user.id,
            remark="由承包方管理新增承包方时自动创建",
        )
        db.add(batch)
        db.flush()
        return batch

    def _apply_contractor_payload(
        self,
        target,
        payload: dict,
        current_user: User,
        group_region_code: str | None,
        group_region_name: str | None,
    ) -> None:
        target.cbfbm = payload["code"]
        target.cbflx = payload["typeCode"]
        target.cbfmc = payload["name"]
        target.cbfzjlx = payload["idType"]
        target.cbfzjhm = payload["idNo"]
        target.cbfdz = payload["address"]
        target.yzbm = payload["postcode"]
        target.lxdh = payload.get("mobile")
        target.cbfcysl = len(payload.get("familyMembers", [])) if payload["typeCode"] == "1" else 0
        target.cbfdcrq = self._parse_datetime(payload.get("surveyDate")) or getattr(target, "cbfdcrq", None) or datetime.now()
        target.cbfdcy = payload.get("surveyorName") or current_user.real_name
        target.cbfdcjs = payload.get("surveyNote")
        target.gsjs = payload.get("publicNoticeNote")
        target.gsjsr = payload.get("publicNoticeRecorder")
        target.gsshrq = self._parse_datetime(payload.get("publicNoticeReviewDate"))
        target.gsshr = payload.get("publicNoticeReviewer")
        target.group_region_code = group_region_code
        target.group_region_name = group_region_name
        target.region_code = data_access_service.normalize_region_code(group_region_code or payload["code"])
        target.tenant_code = data_access_service.derive_tenant_code(target.region_code)

    def _replace_family_members(
        self,
        db: Session,
        contractor: SurveyCbfResult,
        family_members: list[dict],
        now: datetime,
        base: SurveyCbfBase | None = None,
    ) -> None:
        """整体替换某户的家庭成员（结果表全删重建，快照表随之同步）。

        ``base`` 为该户的批次快照行；为 ``None`` 表示这户只有结果行
        （数据导入直写的户），此时只维护结果表——``survey_cbf_jtcy_base.batch_id``
        是 NOT NULL，没有批次就无从写快照。

        ``member_uid`` 优先沿用该成员原有值（证件号为键），否则退回与数据导入
        一致的推导式 ``survey:member:{cbfbm}:{idNo}``，避免同一个人在库里
        因编辑一次就换一个身份标识。
        """
        existing_uids = {
            item.cyzjhm: item.member_uid
            for item in db.scalars(
                select(SurveyCbfJtcyResult).where(
                    SurveyCbfJtcyResult.contractor_uid == contractor.contractor_uid,
                )
            ).all()
            if item.cyzjhm and item.member_uid
        }
        db.execute(
            delete(SurveyCbfJtcyResult).where(
                SurveyCbfJtcyResult.contractor_uid == contractor.contractor_uid,
            )
        )
        if base is not None:
            db.execute(
                delete(SurveyCbfJtcyBase).where(
                    SurveyCbfJtcyBase.batch_id == base.batch_id,
                    SurveyCbfJtcyBase.contractor_uid == contractor.contractor_uid,
                )
            )
        seen_ids: set[str] = set()
        pending: list[tuple[SurveyCbfJtcyBase | None, SurveyCbfJtcyResult]] = []
        for item in family_members:
            member_id = item["idNo"]
            if member_id in seen_ids:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="家庭成员证件号不能重复")
            seen_ids.add(member_id)
            member_uid = existing_uids.get(member_id) or str(
                uuid5(NAMESPACE_URL, f"survey:member:{contractor.cbfbm}:{member_id}")
            )
            member_base = None
            if base is not None:
                member_base = SurveyCbfJtcyBase(
                    batch_id=base.batch_id,
                    contractor_uid=contractor.contractor_uid,
                    member_uid=member_uid,
                    base_contractor_code=contractor.cbfbm,
                    base_member_id_no=member_id,
                    initialized_from_table="survey_cbf_jtcy_result",
                    initialized_from_key=f"{contractor.cbfbm}:{member_id}",
                    initialized_at=now,
                    snapshot_at=now,
                )
                self._apply_member_payload(member_base, contractor, item)
                db.add(member_base)
            result = SurveyCbfJtcyResult(
                contractor_uid=contractor.contractor_uid,
                member_uid=member_uid,
                initialized_at=now,
                survey_status="surveyed",
                member_result_status="normal",
                is_household_head=False,  # 由下方 sync_household_head_flags 按统一口径收敛
            )
            self._apply_member_payload(result, contractor, item)
            db.add(result)
            pending.append((member_base, result))
        db.flush()
        for member_base, result in pending:
            if member_base is not None:
                member_base.result_id = result.id
        # 户主标记必须按统一口径收敛（优先 户主 02 → 本人 01 → 兜底第一条）。
        # ⛔ 旧实现是 `is_household_head = (relationToHead == "01")`，而字典与真实数据里
        # 户主是 "02" ⇒ 这个标记几乎恒为 False，「确认调查结果」的户主校验随之失败
        # （2026-09-25 修）。只标定 result 侧：base 是批次基线快照，不该被就地推进。
        sync_household_head_flags([row for _base_row, row in pending if row is not None])

    def _apply_member_payload(self, target, contractor: SurveyCbfResult, item: dict) -> None:
        target.cbfbm = contractor.cbfbm
        target.cyxm = item["name"]
        target.cyzjlx = item["idType"]
        target.cyzjhm = item["idNo"]
        target.cyxb = item["gender"]
        target.yhzgx = item["relationToHead"]
        target.cybz = item.get("noteCode")
        target.sfgyr = item.get("isCoOwner")
        target.cybzsm = item.get("note")

    def _parse_datetime(self, value: str | None) -> datetime | None:
        if not value:
            return None
        return datetime.combine(date.fromisoformat(value), datetime.min.time())

    def _resolve_group_region(self, db: Session, payload: dict, current_user: User) -> tuple[str | None, str | None]:
        code = (payload.get("groupRegionCode") or "").strip()
        if not code:
            return None, None
        data_access_service.ensure_region_in_scope(current_user, code, detail="group region out of scope")
        region = db.scalar(select(Region).where(Region.code == code).execution_options(skip_tenant_scope=True))
        name = region.full_name if region else (payload.get("groupRegionName") or "")
        return code, name.strip() or None

    def _next_no(self, db: Session, prefix: str, id_column=None) -> str:
        # 走 PostgreSQL 序列（app.db.sequences），不再用 max(id)+1：
        # 后者在"删掉最大 id 的行"之后会回退，导致编号被重复使用（撞唯一约束）。
        return generate_business_no(db, prefix, id_column)


contractor_service = ContractorService()

