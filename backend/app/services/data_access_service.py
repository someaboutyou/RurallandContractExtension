from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy import and_, exists, false, or_, select

from app.models.request_case import RequestCase
from app.models.request_case_participant import RequestCaseParticipant
from app.models.user import User
from app.core.license import license_validator


LEVEL_BY_LENGTH = {6: "county", 9: "town", 12: "village", 14: "group"}


@dataclass(frozen=True)
class RegionPermission:
    tenant_code: str
    region_code: str
    level: str


class DataAccessService:
    workflow_step_permissions = {
        "村级审核": "requests.review.village",
        "镇级审核": "requests.review.town",
        "县级审核": "requests.review.county",
    }

    def get_tenant_code(self, user: User) -> str | None:
        if getattr(user, "tenant_code", None):
            return user.tenant_code
        region_code = getattr(user.region, "code", None)
        return region_code[:6] if region_code else None

    def normalize_region_code(self, code: str | None) -> str | None:
        if not code:
            return None
        text = str(code).strip()
        if len(text) >= 14:
            return text[:14]
        if len(text) >= 12:
            return text[:12]
        if len(text) >= 9:
            return text[:9]
        return text[:6] if len(text) >= 6 else text

    def derive_tenant_code(self, code: str | None) -> str | None:
        normalized = self.normalize_region_code(code)
        return normalized[:6] if normalized and len(normalized) >= 6 else None

    def derive_level(self, code: str | None) -> str:
        normalized = self.normalize_region_code(code) or ""
        # 6 位码有省/市/县三级歧义，按国标后缀区分：
        # XX0000 省、XXXX00 市（末两位 00 但前四位非 00）、其余县。
        if len(normalized) == 6:
            if normalized.endswith("0000"):
                return "province"
            if normalized.endswith("00"):
                return "city"
            return "county"
        return LEVEL_BY_LENGTH.get(len(normalized), "custom")

    def get_system_region_code(self) -> str | None:
        """主授权区域码（多区域授权时为第一项；保留供旧调用方兼容）"""
        return self.normalize_region_code(license_validator.get_authorized_region_code())

    def get_system_region_codes(self) -> list[str]:
        """系统授权（license 文件）的授权区域码列表（2026-12-05 方案 B）。

        多区域授权 = 同县内多个镇/村码；旧格式单区域授权 = 单元素列表；
        授权无效 = 空列表。数据范围过滤与越权拦截一律以本列表为准。
        """
        codes: list[str] = []
        for raw in license_validator.get_authorized_region_codes():
            normalized = self.normalize_region_code(raw)
            if normalized and normalized not in codes:
                codes.append(normalized)
        return codes

    def get_region_permissions(self, user: User) -> list[RegionPermission]:
        if user.role.data_scope == "all":
            return []
        tenant_code = self.get_tenant_code(user)
        items = [
            RegionPermission(
                tenant_code=tenant_code or item.tenant_code,
                region_code=item.region_code,
                level=item.level,
            )
            for item in getattr(user, "region_permissions", [])
            if item.region_code and (tenant_code is None or item.tenant_code == tenant_code)
        ]
        if items:
            return items
        fallback_code = getattr(user.region, "code", None)
        if fallback_code and tenant_code:
            normalized = self.normalize_region_code(fallback_code)
            return [RegionPermission(tenant_code=tenant_code, region_code=normalized, level=self.derive_level(normalized))]
        return []

    def build_tenant_filter(self, model, user: User):
        if user.role.data_scope == "all":
            return None
        tenant_code = self.get_tenant_code(user)
        if not tenant_code:
            return false()
        return getattr(model, "tenant_code") == tenant_code

    def build_region_filter(self, model, user: User):
        if user.role.data_scope == "all":
            return None
        permissions = self.get_region_permissions(user)
        if not permissions:
            return false()
        region_column = getattr(model, "region_code")
        return or_(
            *[
                region_column.like(f"{permission.region_code}%")
                for permission in permissions
            ]
        )

    def build_scoped_filter(self, model, user: User):
        if user.role.data_scope == "all":
            return None
        tenant_filter = self.build_tenant_filter(model, user)
        if hasattr(model, "region_code"):
            region_filter = self.build_region_filter(model, user)
            return and_(tenant_filter, region_filter)
        return tenant_filter

    def get_data_permission_sql(
        self,
        user: User,
        *,
        table_alias: str,
        tenant_column: str = "tenant_code",
        region_column: str = "region_code",
    ) -> str:
        """⚠️ 拼接式 SQL 片段（SQL 注入审计标记，2026-10-09）。

        ``table_alias`` 会**原样拼进 SQL**，调用方必须传代码内常量，绝不能透传
        用户输入；``tenant_code`` / ``region_code`` 来自库内授权数据（管理员维护）。
        当前全仓库**没有调用方**（各处已改用 ORM ``build_scoped_filter`` / 绑定参数
        的原生 SQL），保留仅为兼容历史引用。新增调用前请优先改用绑定参数写法
        （参考 ``repositories/land_parcel_repository.py::_scope_conditions``）。
        """
        if user.role.data_scope == "all":
            return "1=1"
        tenant_code = self.get_tenant_code(user)
        if not tenant_code:
            return "1=0"
        permissions = self.get_region_permissions(user)
        if not permissions:
            return "1=0"
        clauses = [
            f"{table_alias}.{region_column} LIKE '{item.region_code}%'"
            for item in permissions
        ]
        return f"({table_alias}.{tenant_column} = '{tenant_code}' AND (" + " OR ".join(clauses) + "))"

    def ensure_code_in_scope(self, user: User, code: str | None, *, detail: str = "当前数据不在可操作范围内") -> None:
        if not code:
            return
        normalized = self.normalize_region_code(code)
        system_region_codes = self.get_system_region_codes()
        # 多区域授权：任一授权码命中前缀即放行（2026-12-05 方案 B）
        if system_region_codes and not any(
            normalized.startswith(system_code) for system_code in system_region_codes
        ):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
        if user.role.data_scope == "all":
            return
        tenant_code = self.derive_tenant_code(normalized)
        if tenant_code != self.get_tenant_code(user):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
        for permission in self.get_region_permissions(user):
            if normalized.startswith(permission.region_code):
                return
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)

    def ensure_region_in_scope(self, user: User, region_code: str | None, *, detail: str = "当前区域不在可操作范围内") -> None:
        self.ensure_code_in_scope(user, region_code, detail=detail)

    def ensure_import_batch_region_in_scope(
        self,
        user: User,
        region_code: str | None,
        *,
        detail: str = "导入区域不在当前授权范围内",
    ) -> None:
        """新建导入批次的区域校验（比写操作的 ensure_region_in_scope 宽一档）。

        授权到镇/村的用户（如实施人员只授权一个镇）新建批次时，区域下拉只有县级
        可选，批次区域（县）必然比授权（镇）粗；按 startswith 严格校验会直接 403。
        放宽为「批次区域与授权存在父子关系」即可建批次：
        - 批次区域在授权内（正常路径，``normalized.startswith(permission)``）；
        - 批次区域是授权的祖先（``permission.startswith(normalized)``）。

        放宽是安全的：导入行落库时 ``resolve_effective_import_region`` 仍会逐行
        执行 ``ensure_region_in_scope``，授权范围外的数据行会被拒绝导入，不会
        因为批次建在上级区域而越权写入。
        """
        if not region_code:
            return
        normalized = self.normalize_region_code(region_code)
        system_region_codes = self.get_system_region_codes()
        # 多区域授权：与任一授权码存在父子关系即放行（同 ensure_code_in_scope 口径）
        if system_region_codes and not any(
            normalized.startswith(system_code) or system_code.startswith(normalized)
            for system_code in system_region_codes
        ):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
        if user.role.data_scope == "all":
            return
        tenant_code = self.derive_tenant_code(normalized)
        if tenant_code != self.get_tenant_code(user):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
        for permission in self.get_region_permissions(user):
            if normalized.startswith(permission.region_code) or permission.region_code.startswith(normalized):
                return
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)

    def ensure_region_filter_in_scope(
        self,
        user: User,
        region_code: str | None,
        *,
        detail: str = "当前区域不在可操作范围内",
    ) -> None:
        """列表 / 导出等**只读查询的区域筛选值**校验（写操作请用 ensure_region_in_scope）。

        与 ensure_region_in_scope 的唯一区别：这里允许传「比授权范围更粗」的区域码——
        只要它与某条授权存在父子关系（``normalized`` 是授权的祖先或后代）即放行。

        为什么必须放宽：前端列表页会用「用户所属区域」当默认筛选值，而数据权限是按
        ``user_region_permissions`` 授权的。例如只授权到「城东居二组」
        (32132410000102) 的用户，其所属区域是上一级的「城东居」(321324100001)，
        这个村码既不以任何一条授权开头、也不被授权包含，原校验直接 403，
        页面就变成「批次明明创建成功、列表却一片空白」。

        放宽是安全的：真正兜底的是查询里叠加的 scope 过滤
        （``build_scoped_filter`` / ``build_code_scope_filters``），结果集仍只会落在
        他自己的授权范围内；筛选值放宽到村/镇只会让筛选条件变宽，不会越权读到别人的数据。
        """
        if not region_code:
            return
        normalized = self.normalize_region_code(region_code)
        system_region_codes = self.get_system_region_codes()
        # 多区域授权：与任一授权码存在父子关系即放行（筛选放宽口径，同上）
        if system_region_codes and not any(
            normalized.startswith(system_code) or system_code.startswith(normalized)
            for system_code in system_region_codes
        ):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
        if user.role.data_scope == "all":
            return
        tenant_code = self.derive_tenant_code(normalized)
        if tenant_code != self.get_tenant_code(user):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
        for permission in self.get_region_permissions(user):
            if normalized.startswith(permission.region_code) or permission.region_code.startswith(normalized):
                return
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)

    def ensure_region_contains(self, parent_code: str | None, child_code: str | None, *, detail: str) -> None:
        parent = self.normalize_region_code(parent_code)
        child = self.normalize_region_code(child_code)
        if parent and child and not child.startswith(parent):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)

    def derive_request_scope(
        self,
        *,
        issuer_code: str | None,
        contractor_code: str | None,
        contract_code: str | None,
        fallback_region_code: str | None,
    ) -> tuple[str | None, str | None]:
        scope_code = issuer_code or contractor_code or contract_code or fallback_region_code
        region_code = self.normalize_region_code(scope_code)
        tenant_code = self.derive_tenant_code(region_code)
        return tenant_code, region_code

    def build_code_scope_filters(self, column, user: User) -> list:
        if user.role.data_scope == "all":
            return []
        permissions = self.get_region_permissions(user)
        if not permissions:
            return [false()]
        return [or_(*[column.like(f"{item.region_code}%") for item in permissions])]

    def get_allowed_workflow_steps(self, user: User) -> list[str]:
        user_permissions = {item.code for item in user.role.permissions}
        return [
            step_name
            for step_name, permission_code in self.workflow_step_permissions.items()
            if permission_code in user_permissions
        ]

    def build_request_case_filters(self, user: User) -> list:
        if user.role.data_scope == "all":
            return []

        filters = []
        scope_filter = self.build_scoped_filter(RequestCase, user)
        if scope_filter is not None:
            filters.append(scope_filter)

        allowed_steps = self.get_allowed_workflow_steps(user)
        visibility_conditions = [
            RequestCase.created_by_id == user.id,
            exists(
                select(RequestCaseParticipant.id).where(
                    and_(
                        RequestCaseParticipant.case_id == RequestCase.id,
                        RequestCaseParticipant.user_id == user.id,
                    )
                )
            ),
        ]
        if allowed_steps:
            visibility_conditions.append(
                and_(
                    RequestCase.status == "审核中",
                    RequestCase.current_step.in_(allowed_steps),
                )
            )
        filters.append(or_(*visibility_conditions))
        return filters

    def can_access_request_case(self, user: User, record: RequestCase) -> bool:
        if user.role.data_scope == "all":
            return True
        tenant_code = self.derive_tenant_code(record.region_code or record.tenant_code)
        region_code = self.normalize_region_code(record.region_code)
        if not region_code:
            return False
        if not any(
            tenant_code == permission.tenant_code and region_code.startswith(permission.region_code)
            for permission in self.get_region_permissions(user)
        ):
            return False
        if record.created_by_id == user.id:
            return True
        if any(item.user_id == user.id for item in record.participants):
            return True
        return record.status == "审核中" and record.current_step in self.get_allowed_workflow_steps(user)


data_access_service = DataAccessService()
