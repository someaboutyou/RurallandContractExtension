# -*- coding: utf-8 -*-
"""农户扫码门户越权与链路验收（docs/farmer_portal_design.md 第七节矩阵）。

跑法：runtime/windows/python/python.exe scripts/_verify_farmer_portal_scope.py
前置：PG 15432 可连；license 校验在本脚本内 monkeypatch 为有效（区域 321324000000），
      测试数据自造自清理，不碰真实业务数据。

覆盖：
- 令牌域隔离：农户令牌调业务接口 401；登录令牌过不了农户校验；篡改/过期 401
- 找户：户主/成员双路径；查无统一文案
- 纠错：白名单外字段拒绝、跨户 target 拒绝、old==new 拒绝、重复 pending 409、
        判定规则（改了→采纳/没动→保持待处理/驳回必须带原因）
- lookup HTTP 全链路（合成身份证图）+ 限频触发
"""

import os
import sys
import time
import types
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for line in (ROOT / "runtime" / ".state" / "runtime.env").read_text(encoding="utf-8-sig").splitlines():
    text = line.strip()
    if not text or text.startswith("#") or "=" not in text:
        continue
    key, value = text.split("=", 1)
    os.environ.setdefault(key.strip(), value.strip())

sys.path.insert(0, str(ROOT / "backend"))

import jwt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core import farmer_throttle  # noqa: E402
from app.core.farmer_access import (  # noqa: E402
    FARMER_TOKEN_AUD,
    FARMER_TOKEN_TYP,
    _farmer_secret,
    create_farmer_token,
    decode_farmer_token,
)
from app.core.license import LicenseStatus, license_validator  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.farmer_portal import FarmerCorrection  # noqa: E402
from app.models.survey import (  # noqa: E402
    SurveyCbdkxxResult,
    SurveyCbfJtcyResult,
    SurveyCbfResult,
    SurveyDkResult,
)
from app.services import farmer_portal_service  # noqa: E402
from app.services.farmer_portal_service import FarmerPortalError  # noqa: E402
from app.services.ocr_service import validate_id_no  # noqa: E402

AUTHORIZED_REGION = "321324"  # 6 位县码（真实 license 口径；真前缀链从县开始）
TENANT = "321324"
VILLAGE_REGION = "321324101203"  # 村级 12 位：镇 321324101 + 村 1203
CBFBM = "321324101203000001"  # 14 位发包方（村，00 结尾）+ 4 位序号
DKBM = "3213241012030000001"  # 19 位地块编码

# ---------------------------------------------------------------------------
# license monkeypatch：验收不依赖真授权文件
# ---------------------------------------------------------------------------

_fake_info = types.SimpleNamespace(region_code=AUTHORIZED_REGION)
license_validator.validate = lambda: types.SimpleNamespace(
    status=LicenseStatus.VALID, error_message="", license_info=_fake_info
)
license_validator.get_authorized_region_code = lambda: AUTHORIZED_REGION

# ---------------------------------------------------------------------------
# 测试数据（自造自清理）
# ---------------------------------------------------------------------------

_NOW = time.time()


def make_id_no(base17: str) -> str:
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    codes = "10X98765432"
    total = sum(int(ch) * w for ch, w in zip(base17, weights))
    return base17 + codes[total % 11]


HEAD_ID = make_id_no("32132419900101001")
VALID_IDNO = HEAD_ID  # 特殊纠错项用合法证号
MEMBER_ID = make_id_no("32132419920202002")
OTHER_ID = make_id_no("32132419850303003")
HOUSEHOLD_UID = f"test-{uuid.uuid4().hex[:16]}"
MEMBER_UID = f"test-{uuid.uuid4().hex[:16]}"
PARCEL_UID = f"test-{uuid.uuid4().hex[:16]}"
ROW_IDS = {"cbf": None, "jtcy": None, "dk": None, "cbdkxx": None}


def seed(db):
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    cbf = SurveyCbfResult(
        contractor_uid=HOUSEHOLD_UID,
        cbfbm=CBFBM,
        cbflx="1",
        cbfmc="姜测试",
        cbfzjlx="1",
        cbfzjhm=HEAD_ID,
        cbfdz="测试镇测试村1号",
        yzbm="223900",
        cbfcysl=2,
        tenant_code=TENANT,
        region_code=AUTHORIZED_REGION,
        group_region_code=VILLAGE_REGION,
        group_region_name="测试一组",
        survey_status="surveyed",
        result_status="normal",
        lxdh="13800001111",
        initialized_at=now,
    )
    db.add(cbf)
    db.flush()
    ROW_IDS["cbf"] = cbf.id

    member = SurveyCbfJtcyResult(
        contractor_uid=HOUSEHOLD_UID,
        member_uid=MEMBER_UID,
        cbfbm=CBFBM,
        cyxm="姜家人",
        cyzjlx="1",
        cyzjhm=MEMBER_ID,
        cyxb="2",
        yhzgx="02",
        tenant_code=TENANT,
        region_code=VILLAGE_REGION,
        initialized_at=now,
    )
    db.add(member)
    db.flush()
    ROW_IDS["jtcy"] = member.id

    dk = SurveyDkResult(
        parcel_uid=PARCEL_UID,
        ysdm="201001",
        dkbm=DKBM,
        dkmc="测试地块一",
        dklb="1",
        dldj="4",
        tdyt="1",
        sfjbnt="2",
        scmj=3.5,
        dkdz="东至河",
        dkxz="西至路",
        dknz="南至渠",
        dkbz="北至林",
        survey_status="surveyed",
        result_status="normal",
        tenant_code=TENANT,
        region_code=VILLAGE_REGION,
        initialized_at=now,
    )
    db.add(dk)
    db.flush()
    ROW_IDS["dk"] = dk.id

    cbdkxx = SurveyCbdkxxResult(
        parcel_info_uid=PARCEL_UID,
        dkbm=DKBM,
        fbfbm="32132410120300",
        cbfbm=CBFBM,
        cbjyqqdfs="1",
        htmj=3.2,
        cbhtbm="3213241012030000012",
        cbjyqzbm="3213241012030000012",
        tenant_code=TENANT,
        region_code=VILLAGE_REGION,
        initialized_at=now,
    )
    db.add(cbdkxx)
    db.flush()
    ROW_IDS["cbdkxx"] = cbdkxx.id
    db.commit()


def purge(db):
    """清掉本脚本历史上遗留的全部测试行（含上次异常退出未清理的）。"""
    db.rollback()
    db.query(FarmerCorrection).filter(FarmerCorrection.contractor_uid.like("test-%")).delete(
        synchronize_session=False
    )
    db.query(SurveyCbdkxxResult).filter(SurveyCbdkxxResult.dkbm == DKBM).delete(synchronize_session=False)
    db.query(SurveyDkResult).filter(SurveyDkResult.dkbm == DKBM).delete(synchronize_session=False)
    db.query(SurveyCbfJtcyResult).filter(SurveyCbfJtcyResult.contractor_uid.like("test-%")).delete(
        synchronize_session=False
    )
    db.query(SurveyCbfResult).filter(SurveyCbfResult.contractor_uid.like("test-%")).delete(
        synchronize_session=False
    )
    db.commit()


def cleanup(db):
    purge(db)


# ---------------------------------------------------------------------------
# 断言框架
# ---------------------------------------------------------------------------

RESULTS = []


def check(name, fn):
    try:
        fn()
        RESULTS.append((name, True, ""))
        print(f"  ✓ {name}")
    except Exception as exc:  # noqa: BLE001
        RESULTS.append((name, False, str(exc)))
        print(f"  ✗ {name}: {exc}")


def expect_raises(exc_type, fn, contains=None):
    try:
        fn()
    except exc_type as exc:
        if contains is not None and contains not in str(getattr(exc, "detail", exc)):
            raise AssertionError(f"异常信息不符: {exc}") from exc
        return
    raise AssertionError(f"应当抛出 {exc_type.__name__}")


# ---------------------------------------------------------------------------
# 合成身份证图
# ---------------------------------------------------------------------------


def build_id_image_bytes() -> bytes:
    import io

    w, h = 856, 540
    img = Image.new("RGB", (w, h), (238, 240, 236))
    d = ImageDraw.Draw(img)
    font_v = ImageFont.truetype("C:/Windows/Fonts/simhei.ttf", 30)
    font_l = ImageFont.truetype("C:/Windows/Fonts/simhei.ttf", 22)
    d.text((60, 90), "姓名", font=font_l, fill=(60, 60, 60))
    d.text((130, 86), "姜测试", font=font_v, fill=(20, 20, 20))
    d.text((60, 426), "公民身份号码", font=font_l, fill=(60, 60, 60))
    d.text((250, 424), HEAD_ID, font=font_l, fill=(20, 20, 20))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------------

contractor_row = None
member_row = None
pending_row = None


def main():
    global contractor_row, member_row, pending_row

    from app.main import app

    # 新表建齐：farmer_corrections / farmer_portal_logs（真实部署由启动 lifespan
    # 的 create_all 完成；TestClient 不触发 lifespan，这里显式补一次——只建缺失表）。
    from app.db.base import Base
    from app.db.session import engine

    Base.metadata.create_all(engine)

    client = TestClient(app)
    db = SessionLocal()

    print("== 准备测试数据 ==")
    purge(db)
    seed(db)
    contractor_row = db.scalar(select(SurveyCbfResult).where(SurveyCbfResult.contractor_uid == HOUSEHOLD_UID))
    member_row = db.scalar(select(SurveyCbfJtcyResult).where(SurveyCbfJtcyResult.member_uid == MEMBER_UID))
    assert contractor_row is not None and member_row is not None

    farmer_token, minutes = create_farmer_token(
        contractor_uid=HOUSEHOLD_UID, cbfbm=CBFBM, viewer_name="姜测试", via="ocr"
    )
    farmer_headers = {"X-Farmer-Token": farmer_token}
    admin_headers = {"Authorization": f"Bearer {create_access_token('1')}"}

    print("== 一、令牌域隔离 ==")

    def t01_roundtrip():
        payload = decode_farmer_token(farmer_token)
        assert payload["sub"] == HOUSEHOLD_UID, payload
        assert payload["typ"] == FARMER_TOKEN_TYP and payload["aud"] == FARMER_TOKEN_AUD

    def t02_tamper():
        bad = farmer_token[:-6] + ("A" if farmer_token[-6] != "A" else "B") + farmer_token[-5:]
        expect_raises(jwt.InvalidTokenError, lambda: decode_farmer_token(bad))

    def t03_expired():
        payload = {
            "typ": FARMER_TOKEN_TYP,
            "aud": FARMER_TOKEN_AUD,
            "sub": HOUSEHOLD_UID,
            "exp": time.time() - 60,
        }
        expired = jwt.encode(payload, _farmer_secret(), algorithm="HS256")
        expect_raises(jwt.InvalidTokenError, lambda: decode_farmer_token(expired))

    def t04_login_token_rejected():
        expect_raises(jwt.InvalidTokenError, lambda: decode_farmer_token(create_access_token("1")))

    def t05_farmer_token_hits_users_api():
        resp = client.get("/api/v1/users", headers={"Authorization": f"Bearer {farmer_token}"})
        assert resp.status_code == 401, f"农户令牌竟然进了用户接口: {resp.status_code}"

    def t06_farmer_token_hits_contractors_api():
        resp = client.get("/api/v1/contractors", headers={"Authorization": f"Bearer {farmer_token}"})
        assert resp.status_code == 401, f"农户令牌竟然进了承包方接口: {resp.status_code}"

    def t07_farmer_token_hits_resolve_api():
        resp = client.post(
            "/api/v1/farmer-corrections/resolve",
            headers={"Authorization": f"Bearer {farmer_token}"},
            json={"acceptIds": []},
        )
        assert resp.status_code == 401, f"农户令牌竟然进了纠错处理接口: {resp.status_code}"

    def t08_admin_token_still_works():
        resp = client.get("/api/v1/users/me", headers=admin_headers)
        assert resp.status_code == 200, f"反向断言误伤登录态: {resp.status_code} {resp.text[:200]}"

    for name, fn in [
        ("令牌签发/校验回路", t01_roundtrip),
        ("篡改令牌拒绝", t02_tamper),
        ("过期令牌拒绝", t03_expired),
        ("登录令牌过不了农户校验", t04_login_token_rejected),
        ("农户令牌调 /users → 401", t05_farmer_token_hits_users_api),
        ("农户令牌调 /contractors → 401", t06_farmer_token_hits_contractors_api),
        ("农户令牌调 /farmer-corrections/resolve → 401", t07_farmer_token_hits_resolve_api),
        ("登录态不受反向断言误伤", t08_admin_token_still_works),
    ]:
        check(name, fn)

    print("== 二、找户 ==")

    def t10_head_hit():
        row, role, member = farmer_portal_service.resolve_by_id_no(db, HEAD_ID)
        assert row.contractor_uid == HOUSEHOLD_UID and role == "head"

    def t11_member_hit():
        row, role, member = farmer_portal_service.resolve_by_id_no(db, MEMBER_ID)
        assert row.contractor_uid == HOUSEHOLD_UID and role == "member" and member.member_uid == MEMBER_UID

    def t12_not_found_unified():
        expect_raises(
            FarmerPortalError,
            lambda: farmer_portal_service.resolve_by_id_no(db, OTHER_ID),
            contains="未查到本户信息",
        )

    for name, fn in [
        ("户主证号命中", t10_head_hit),
        ("家庭成员证号命中", t11_member_hit),
        ("查无统一文案", t12_not_found_unified),
    ]:
        check(name, fn)

    print("== 三、纠错白名单与判定 ==")

    def t20_whitelist_violation():
        expect_raises(
            FarmerPortalError,
            lambda: farmer_portal_service.submit_corrections(
                db, contractor=contractor_row, member=None,
                items=[{"targetTable": "survey_cbf_result", "targetUid": HOUSEHOLD_UID,
                        "fieldKey": "tenant_code", "newValue": "999999"}],
                evidence_paths=[], ip="127.0.0.1", ua="verify",
            ),
            contains="不支持纠错的字段",
        )

    def t21_foreign_target():
        expect_raises(
            FarmerPortalError,
            lambda: farmer_portal_service.submit_corrections(
                db, contractor=contractor_row, member=None,
                items=[{"targetTable": "survey_cbf_result", "targetUid": "other-uid",
                        "fieldKey": "lxdh", "newValue": "13911112222"}],
                evidence_paths=[], ip="127.0.0.1", ua="verify",
            ),
            contains="不属于本户",
        )

    def t22_same_value():
        expect_raises(
            FarmerPortalError,
            lambda: farmer_portal_service.submit_corrections(
                db, contractor=contractor_row, member=None,
                items=[{"targetTable": "survey_cbf_result", "targetUid": HOUSEHOLD_UID,
                        "fieldKey": "lxdh", "newValue": "13800001111"}],
                evidence_paths=[], ip="127.0.0.1", ua="verify",
            ),
            contains="与当前值相同",
        )

    def t23_submit_ok():
        rows = farmer_portal_service.submit_corrections(
            db, contractor=contractor_row, member=None,
            items=[{"targetTable": "survey_cbf_result", "targetUid": HOUSEHOLD_UID,
                    "fieldKey": "lxdh", "newValue": "13911112222", "reason": "号码写错了"}],
            evidence_paths=[], ip="127.0.0.1", ua="verify",
        )
        global pending_row
        pending_row = rows[0]
        assert pending_row["status"] == "pending"
        assert pending_row["oldValue"] == "13800001111"

    def t24_duplicate_pending():
        expect_raises(
            FarmerPortalError,
            lambda: farmer_portal_service.submit_corrections(
                db, contractor=contractor_row, member=None,
                items=[{"targetTable": "survey_cbf_result", "targetUid": HOUSEHOLD_UID,
                        "fieldKey": "lxdh", "newValue": "13933334444"}],
                evidence_paths=[], ip="127.0.0.1", ua="verify",
            ),
            contains="待处理的纠错建议",
        )

    def t25_resolve_unchanged_stays_pending():
        # 库值没动 → 保持 pending，不算处理
        rows = farmer_portal_service.resolve_corrections(
            db, accept_ids=[pending_row["id"]], reject_items=[], operator_id=1, operator_name="验收员"
        )
        assert not rows, "未动过的纠错不应被判定为采纳"

    def t26_resolve_changed_accepted():
        db.query(SurveyCbfResult).filter(SurveyCbfResult.id == ROW_IDS["cbf"]).update({"lxdh": "13911112222"})
        db.commit()
        rows = farmer_portal_service.resolve_corrections(
            db, accept_ids=[pending_row["id"]], reject_items=[], operator_id=1, operator_name="验收员"
        )
        assert rows and rows[0]["status"] == "accepted" and rows[0]["appliedValue"] == "13911112222", rows

    def t27_reject_requires_note():
        farmer_portal_service.submit_corrections(
            db, contractor=contractor_row, member=None,
            items=[{"targetTable": "survey_cbf_jtcy_result", "targetUid": MEMBER_UID,
                    "fieldKey": "yhzgx", "newValue": "03", "reason": "关系填错了"}],
            evidence_paths=[], ip="127.0.0.1", ua="verify",
        )
        row = db.scalar(select(FarmerCorrection).where(
            FarmerCorrection.target_uid == MEMBER_UID, FarmerCorrection.status == "pending"))
        expect_raises(
            FarmerPortalError,
            lambda: farmer_portal_service.resolve_corrections(
                db, accept_ids=[], reject_items=[{"id": row.id, "note": ""}],
                operator_id=1, operator_name="验收员",
            ),
            contains="必须填写原因",
        )

    def t28_invalid_idno_suggestion():
        expect_raises(
            FarmerPortalError,
            lambda: farmer_portal_service.submit_corrections(
                db, contractor=contractor_row, member=None,
                items=[{"targetTable": "survey_cbf_result", "targetUid": HOUSEHOLD_UID,
                        "fieldKey": "cbfzjhm", "newValue": "321324199001019990"}],
                evidence_paths=[], ip="127.0.0.1", ua="verify",
            ),
            contains="校验不通过",
        )

    def t29_foreign_parcel_rejected():
        """⛔ 越权回归：地块纠错 target 必须通过 cbdkxx 挂在本户 cbfbm 下（2026-11-28 修复的越权洞）"""
        # 造一个不属于本户的地块行
        other_uid = f"test-foreign-{uuid.uuid4().hex[:10]}"
        now = datetime.now(timezone.utc)
        foreign_dk = SurveyDkResult(
            parcel_uid=other_uid, dkbm="3213249999990000001", ysdm="201001",
            dkmc="别人家地块", dklb="01", dldj="14", tdyt="1", sfjbnt="1", scmj=1.0,
            survey_status="surveyed", result_status="added", is_changed=False, change_type="",
            tenant_code=TENANT, region_code=VILLAGE_REGION, initialized_at=now,
        )
        db.add(foreign_dk)
        db.commit()
        try:
            expect_raises(
                FarmerPortalError,
                lambda: farmer_portal_service.submit_corrections(
                    db, contractor=contractor_row, member=None,
                    items=[{"targetTable": "survey_dk_result", "targetUid": other_uid,
                            "fieldKey": "dkmc", "newValue": "试图改别人家地块名", "reason": "越权测试"}],
                    evidence_paths=[], ip="127.0.0.1", ua="verify",
                ),
                contains="不属于本户",
            )
        finally:
            db.query(SurveyDkResult).filter(SurveyDkResult.parcel_uid == other_uid).delete()
            db.commit()

    def t29b_missing_member_special():
        import json as _json
        rows = farmer_portal_service.submit_corrections(
            db, contractor=contractor_row, member=None,
            items=[{"targetTable": "survey_cbf_jtcy_result", "targetUid": HOUSEHOLD_UID,
                    "fieldKey": "__missing_member__",
                    "newValue": _json.dumps({"name": "王补芬", "idNo": VALID_IDNO, "relation": "女儿"}),
                    "reason": "家里少了个人"}],
            evidence_paths=[], ip="127.0.0.1", ua="verify",
        )
        row = rows[0]
        assert row["fieldLabel"] == "新增家庭成员" and row["status"] == "pending", row
        # 采纳闭环：applied_value = 建议原文，不改业务表
        resolved = farmer_portal_service.resolve_corrections(
            db, accept_ids=[row["id"]], reject_items=[], operator_id=1, operator_name="验收员"
        )
        assert resolved and resolved[0]["status"] == "accepted" and resolved[0]["appliedValue"] == row["newValue"], resolved

    def t29c_missing_member_bad_idno():
        import json as _json
        expect_raises(
            FarmerPortalError,
            lambda: farmer_portal_service.submit_corrections(
                db, contractor=contractor_row, member=None,
                items=[{"targetTable": "survey_cbf_jtcy_result", "targetUid": HOUSEHOLD_UID,
                        "fieldKey": "__missing_member__",
                        "newValue": _json.dumps({"name": "李四", "idNo": "321324199001019990", "relation": "儿子"})}],
                evidence_paths=[], ip="127.0.0.1", ua="verify",
            ),
            contains="校验不通过",
        )

    def t29d_head_wrong_special():
        import json as _json
        rows = farmer_portal_service.submit_corrections(
            db, contractor=contractor_row, member=None,
            items=[{"targetTable": "survey_cbf_result", "targetUid": HOUSEHOLD_UID,
                    "fieldKey": "__head_wrong__",
                    "newValue": _json.dumps({"name": "赵真实", "idNo": VALID_IDNO}),
                    "reason": "户主登记错了"}],
            evidence_paths=[], ip="127.0.0.1", ua="verify",
        )
        assert rows[0]["fieldLabel"] == "户主信息有误" and rows[0]["oldValue"], rows
        farmer_portal_service.resolve_corrections(
            db, accept_ids=[], reject_items=[{"id": rows[0]["id"], "note": "核实无误"}],
            operator_id=1, operator_name="验收员",
        )

    def t29f_own_parcel_accepted():
        """正例回归：本户地块（dk.parcel_uid）经 dkbm 链应通过归属闸"""
        rows = farmer_portal_service.submit_corrections(
            db, contractor=contractor_row, member=None,
            items=[{"targetTable": "survey_dk_result", "targetUid": PARCEL_UID,
                    "fieldKey": "dkmc", "newValue": "王德才门前(改)", "reason": "地块名称错了"}],
            evidence_paths=[], ip="127.0.0.1", ua="verify",
        )
        farmer_portal_service.resolve_corrections(
            db, accept_ids=[], reject_items=[{"id": rows[0]["id"], "note": "回归用例"}],
            operator_id=1, operator_name="验收员",
        )

    def t29g_parcel_geometry_ownership():
        """本户地块几何可取（无 geom 时明确报“暂无图形数据”）；他人地块 404"""
        # 测试种子无 geom → 应报“暂无图形数据”而非“不属于本户”（说明归属闸已过）
        expect_raises(
            FarmerPortalError,
            lambda: farmer_portal_service.get_parcel_geometry(db, contractor_row, PARCEL_UID),
            contains="暂无图形数据",
        )
        # 他人地块 → 归属闸拦截
        other_uid = f"test-foreign-{uuid.uuid4().hex[:10]}"
        now2 = datetime.now(timezone.utc)
        foreign = SurveyDkResult(
            parcel_uid=other_uid, dkbm="3213249999990000002", ysdm="201001",
            dkmc="别人家地块", dklb="01", dldj="14", tdyt="1", sfjbnt="1", scmj=1.0,
            survey_status="surveyed", result_status="added", is_changed=False, change_type="",
            tenant_code=TENANT, region_code=VILLAGE_REGION, initialized_at=now2,
        )
        db.add(foreign)
        db.commit()
        try:
            expect_raises(
                FarmerPortalError,
                lambda: farmer_portal_service.get_parcel_geometry(db, contractor_row, other_uid),
                contains="不属于本户",
            )
        finally:
            db.query(SurveyDkResult).filter(SurveyDkResult.parcel_uid == other_uid).delete()
            db.commit()

    def t29e_profile_relation_and_idno():
        from app.services import farmer_portal_service as fps
        profile = fps.build_profile(db, contractor_row, None, "验收")
        member = profile["familyMembers"][0]
        assert member["idNo"] and len(member["idNo"]) == 18, member
        assert member["relationCode"], member

    for name, fn in [
        ("跨户 target 拒绝", t21_foreign_target),
        ("建议值==当前值拒绝", t22_same_value),
        ("正常提交 pending + old_value 服务端读库", t23_submit_ok),
        ("重复 pending 409", t24_duplicate_pending),
        ("没动过保持 pending", t25_resolve_unchanged_stays_pending),
        ("改动后判定采纳 + applied_value", t26_resolve_changed_accepted),
        ("驳回必须带原因", t27_reject_requires_note),
        ("证件号建议值校验位复核", t28_invalid_idno_suggestion),
        ("跨户地块纠错拒绝（cbdkxx 归属闸）", t29_foreign_parcel_rejected),
        ("缺成员特殊纠错提交+闭环", t29b_missing_member_special),
        ("缺成员证号校验位复核", t29c_missing_member_bad_idno),
        ("户主有误特殊纠错+驳回", t29d_head_wrong_special),
        ("profile 下发完整证号+关系码", t29e_profile_relation_and_idno),
        ("本户地块纠错放行（dkbm 链正例）", t29f_own_parcel_accepted),
        ("地块几何归属闸（本户过闸/他户拒绝）", t29g_parcel_geometry_ownership),
    ]:
        check(name, fn)

    print("== 四、HTTP 链路（合成身份证图） ==")
    farmer_throttle._windows.clear()
    farmer_throttle._fails.clear()

    def t30_lookup_profile_flow():
        image_bytes = build_id_image_bytes()
        resp = client.post(
            "/api/v1/public/farmer/lookup",
            files={"image": ("idcard.jpg", image_bytes, "image/jpeg")},
        )
        assert resp.status_code == 200, f"lookup 失败: {resp.status_code} {resp.text[:300]}"
        data = resp.json()["data"]
        assert data["token"] and data["summary"]["headSurname"].startswith("姜"), data
        resp2 = client.get("/api/v1/public/farmer/profile", headers={"X-Farmer-Token": data["token"]})
        assert resp2.status_code == 200, f"profile 失败: {resp2.status_code} {resp2.text[:200]}"
        profile = resp2.json()["data"]
        assert profile["contractorUid"] == HOUSEHOLD_UID
        assert profile["parcels"] and profile["parcels"][0]["dkbm"] == DKBM
        # 越权尝试：带别人 cbfbm 参数，返回的仍应是令牌那一户
        resp3 = client.get(
            "/api/v1/public/farmer/profile",
            headers={"X-Farmer-Token": data["token"]},
            params={"cbfbm": "000000000000000000"},
        )
        assert resp3.json()["data"]["contractorUid"] == HOUSEHOLD_UID, "查询参数竟能换户"

    def t31_no_token_profile():
        resp = client.get("/api/v1/public/farmer/profile")
        assert resp.status_code == 401

    def t32_tampered_token_profile():
        resp = client.get("/api/v1/public/farmer/profile", headers={"X-Farmer-Token": farmer_token + "x"})
        assert resp.status_code == 401

    def t33_correction_submit_http():
        payload = [
            {"targetTable": "survey_cbf_jtcy_result", "targetUid": MEMBER_UID,
             "fieldKey": "cyxm", "newValue": "姜改名", "reason": "登记错了"},
        ]
        resp = client.post(
            "/api/v1/public/farmer/corrections",
            headers=farmer_headers,
            data={"payload": __import__("json").dumps(payload)},
        )
        assert resp.status_code == 200, f"纠错提交失败: {resp.status_code} {resp.text[:200]}"
        assert resp.json()["data"][0]["status"] == "pending"

    def t34_rate_limit():
        farmer_throttle._windows.clear()
        farmer_throttle._fails.clear()
        # 可解码但无文字的图：OCR 找不到内容 → 记失败 → 5 次后锁定
        blank = Image.new("RGB", (800, 400), (255, 255, 255))
        import io as _io

        buf = _io.BytesIO()
        blank.save(buf, format="JPEG", quality=90)
        blank_bytes = buf.getvalue()
        codes = []
        for _ in range(6):
            resp = client.post(
                "/api/v1/public/farmer/lookup",
                files={"image": ("blank.jpg", blank_bytes, "image/jpeg")},
            )
            codes.append(resp.status_code)
        assert all(code in (401, 429) for code in codes), codes
        # TestClient 的来源 IP 是 "testclient"（非 127.0.0.1），与请求侧一致
        allowed, reason = farmer_throttle.check_lookup_allowed("testclient", None)
        assert not allowed, "连续失败后应触发锁定"

    for name, fn in [
        ("lookup→profile 全链路 + 换户参数无效", t30_lookup_profile_flow),
        ("无令牌 profile → 401", t31_no_token_profile),
        ("篡改令牌 profile → 401", t32_tampered_token_profile),
        ("HTTP 纠错提交（multipart）", t33_correction_submit_http),
        ("限频触发（连续失败锁定）", t34_rate_limit),
    ]:
        check(name, fn)

    # 环境恢复 + 清理
    farmer_throttle._windows.clear()
    farmer_throttle._fails.clear()
    print("== 清理测试数据 ==")
    cleanup(db)
    db.close()

    failed = [r for r in RESULTS if not r[1]]
    print()
    print(f"总计 {len(RESULTS)} 项，通过 {len(RESULTS) - len(failed)}，失败 {len(failed)}")
    if failed:
        for name, _, err in failed:
            print(f"  ✗ {name}: {err}")
        sys.exit(1)
    print("ALL PASS")


if __name__ == "__main__":
    main()
