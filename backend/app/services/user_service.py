from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password, validate_password_strength
from app.domain.region_code import normalize_region_codes
from app.models.region import Region
from app.models.user import User
from app.models.user_region_permission import UserRegionPermission
from app.repositories.region_repository import region_repository
from app.repositories.role_repository import role_repository
from app.repositories.user_repository import user_repository

VALID_USER_STATUS = {"active", "disabled"}


class UserService:
    def list_users(
        self,
        db: Session,
        *,
        page: int,
        page_size: int,
        keyword: str | None = None,
        role_id: int | None = None,
        tenant_code: str | None = None,
        status_filter: str | None = None,
        current_user: User | None = None,
    ) -> tuple[list[dict], int]:
        # ⛔ 租户边界（审计 M3）：User 模型不带 TenantScopedMixin，ORM 全局
        # 过滤器管不到它 ⇒ 非平台管理员（data_scope≠all）强制只看本租户用户，
        # 且不允许用查询参数越过这条线。
        if current_user is not None and current_user.role.data_scope != "all":
            tenant_code = current_user.tenant_code
        records, total = user_repository.list_users(
            db,
            page=page,
            page_size=page_size,
            keyword=keyword,
            role_id=role_id,
            tenant_code=tenant_code,
            status=status_filter,
        )
        return [self.serialize_user(item) for item in records], total

    def create_user(self, db: Session, payload: dict, operator: User | None = None) -> dict:
        self._validate_status(payload["status"])
        self._ensure_username_unique(db, payload["username"])
        self._validate_password(payload["password"])
        role = self._get_role_or_404(db, payload["roleId"])
        region_permissions = self._build_region_permissions(db, payload.get("regionCodes") or [])
        region = self._get_home_region_from_permissions(db, region_permissions)
        self._ensure_operator_tenant(operator, region.tenant_code, action="创建")

        user = User(
            username=payload["username"].strip(),
            real_name=payload["realName"].strip(),
            password_hash=hash_password(payload["password"]),
            mobile=self._normalize_optional(payload.get("mobile")),
            status=payload["status"],
            tenant_code=region.tenant_code,
            role_id=role.id,
            region_id=region.id,
        )
        user.region_permissions = region_permissions
        return self.serialize_user(user_repository.add_user(db, user))

    def update_user(self, db: Session, user_id: int, payload: dict, operator: User | None = None) -> dict:
        user = self._get_user_or_404(db, user_id)
        self._ensure_can_manage(operator, user)
        self._validate_status(payload["status"])
        self._ensure_username_unique(db, payload["username"], exclude_id=user_id)
        role = self._get_role_or_404(db, payload["roleId"])
        region_permissions = self._build_region_permissions(db, payload.get("regionCodes") or [], user=user)
        region = self._get_home_region_from_permissions(db, region_permissions)
        # 更新会连带改写 tenant_code：非平台管理员不得把用户挪到别的租户
        self._ensure_operator_tenant(operator, region.tenant_code, action="调整")

        user.username = payload["username"].strip()
        user.real_name = payload["realName"].strip()
        user.mobile = self._normalize_optional(payload.get("mobile"))
        user.status = payload["status"]
        user.tenant_code = region.tenant_code
        user.role_id = role.id
        user.region_id = region.id
        user.region_permissions = region_permissions
        return self.serialize_user(user_repository.update_user(db, user))

    def reset_password(self, db: Session, user_id: int, password: str, operator: User | None = None) -> None:
        user = self._get_user_or_404(db, user_id)
        self._ensure_can_manage(operator, user)
        self._validate_password(password)
        user.password_hash = hash_password(password)
        user_repository.update_user(db, user)

    # ── 密码强度闸门（2026-10-09 弱口令审计）──────────────────────────────
    @staticmethod
    def _validate_password(password: str) -> None:
        try:
            validate_password_strength(password)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    def delete_user(self, db: Session, user_id: int, *, operator_id: int, operator: User | None = None) -> None:
        user = self._get_user_or_404(db, user_id)
        if user.id == operator_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能删除当前登录账号")
        self._ensure_can_manage(operator, user)
        user_repository.delete_user(db, user)

    # ── 用户管理越权闸门（审计 M3）────────────────────────────────────────
    @staticmethod
    def _is_platform_operator(operator: User | None) -> bool:
        return operator is not None and operator.role.data_scope == "all"

    def _ensure_can_manage(self, operator: User | None, target: User) -> None:
        """修改/重置密码/删除用户前的归属校验：
        - 平台管理员（data_scope=all）不受限；
        - 其余用户只能操作**同租户**账号，且永远不能动平台管理员账号
          （否则 users.manage 即等价于接管全系统 —— 水平越权 + 垂直提权链）。
        """
        if self._is_platform_operator(operator):
            return
        if target.role.data_scope == "all":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="仅平台管理员可操作平台管理员账号",
            )
        if target.tenant_code != operator.tenant_code:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="无权管理其他租户的用户",
            )

    def _ensure_operator_tenant(self, operator: User | None, target_tenant_code: str, *, action: str) -> None:
        """创建用户 / 调整授权区域时，非平台管理员不得跨租户写入。"""
        if self._is_platform_operator(operator) or operator is None:
            return
        if target_tenant_code != operator.tenant_code:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"无权将用户{action}到其他租户",
            )

    def serialize_user(self, item: User) -> dict:
        return {
            "id": item.id,
            "username": item.username,
            "realName": item.real_name,
            "mobile": item.mobile,
            "tenantCode": item.tenant.code if item.tenant else item.tenant_code,
            "tenantName": item.tenant.name if item.tenant else None,
            "roleId": item.role.id,
            "role": item.role.name,
            "roleCode": item.role.code,
            "dataScope": item.role.data_scope,
            "regionId": item.region.id if item.region else None,
            "region": item.region.full_name if item.region else None,
            "regionPermissions": [
                {
                    "tenantCode": permission.tenant_code,
                    "regionCode": permission.region_code,
                    "level": permission.level,
                }
                for permission in sorted(item.region_permissions, key=lambda value: value.region_code)
            ],
            "status": item.status,
        }

    def _get_user_or_404(self, db: Session, user_id: int) -> User:
        user = user_repository.get_user(db, user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
        return user

    def _get_role_or_404(self, db: Session, role_id: int):
        role = role_repository.get_role(db, role_id)
        if role is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="角色不存在")
        return role

    def _get_region_or_404(self, db: Session, region_id: int):
        region = region_repository.get_region(db, region_id)
        if region is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="行政区域不存在")
        return region

    def _ensure_username_unique(self, db: Session, username: str, *, exclude_id: int | None = None) -> None:
        existed = user_repository.get_user_by_username(db, username.strip())
        if existed and existed.id != exclude_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="登录账号已存在")

    def _validate_status(self, value: str) -> None:
        if value not in VALID_USER_STATUS:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="用户状态不合法")

    def _normalize_optional(self, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        return text or None

    def _build_region_permissions(
        self,
        db: Session,
        region_codes: list[str],
        *,
        user: User | None = None,
    ) -> list[UserRegionPermission]:
        # 归一化（幂等）：先按长度截断，再做「去冗余 + 子孙全选塌缩」。
        # 前端勾父节点会把整棵子树显示成已授权，展开过的分支会在 v-model 里堆出成百上千个
        # 子码；这里把它们塌缩回父节点一行，既省表行也避免撞上「组级区域独占」的校验。
        normalized_codes = normalize_region_codes(
            [self._normalize_region_code(code) for code in region_codes],
            self._region_parent_map(db),
        )
        if not normalized_codes:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="至少需要配置一个数据权限区域")
        tenant_codes = {code[:6] for code in normalized_codes}
        if len(tenant_codes) > 1:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="数据权限区域必须属于同一个租户")

        permissions: list[UserRegionPermission] = []
        existing_by_code = {
            item.region_code: item
            for item in (user.region_permissions if user is not None else [])
        }
        for code in normalized_codes:
            self._ensure_region_code_exists(db, code)
            self._ensure_group_not_assigned(db, code, user=user)
            permission = existing_by_code.get(code)
            if permission is None:
                permission = UserRegionPermission(
                    tenant_code=code[:6],
                    region_code=code,
                    level=self._level_by_code(code),
                )
            else:
                permission.tenant_code = code[:6]
                permission.level = self._level_by_code(code)
            permissions.append(permission)
        return permissions

    def _ensure_group_not_assigned(self, db: Session, code: str, *, user: User | None = None) -> None:
        if len(code) != 14:
            return
        stmt = (
            select(UserRegionPermission)
            .where(UserRegionPermission.level == "group")
            .where(UserRegionPermission.region_code == code)
        )
        if user is not None:
            stmt = stmt.where(UserRegionPermission.user_id != user.id)
        existed = db.scalar(stmt)
        if existed is not None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"组级区域已分配给其他用户：{code}")

    # 「所属区域」允许的层级：tenants 只按县级建（ensure_tenants），省/市级区域的
    # tenant_code 恒为 NULL——home region 落在省/市节点会让用户带 NULL 租户落库，
    # 下次启动迁移回填 LEFT(code,6)=省/市码，撞 fk_users_tenant_code_tenants 外键、
    # 后端启动失败（2026-12-12 部署机实锤）。
    HOME_REGION_LEVELS = {"county", "town", "village", "group"}

    def _get_home_region_from_permissions(self, db: Session, permissions: list[UserRegionPermission]):
        """按授权集合推导 `users.region_id`（「所属区域」）。

        ⛔ 不能取 `permissions[0]`：这个列表的顺序**由前端提交顺序决定**，而用户在
        编辑框里「取消再勾回」某个节点时，`handleRegionPermissionCheck` 会把它追加到
        数组末尾（前端 `[...withoutCode, code]`）⇒ 同一个授权集合，两次保存会算出不同的
        「所属区域」。真实事故：`multi_scope_user`（青阳镇 + 双沟镇/草湾村）在一次保存后
        「家」从青阳镇漂到草湾村，而前端列表页**拿所属区域当默认区域筛选值**
        （见 `data_access_service.ensure_region_filter_in_scope` 的说明），于是调查批次
        按 `region_code LIKE '321324101203%'` 去筛，青阳镇下的 2 个批次全部消失，
        界面显示「暂无调查批次」——看起来像数据权限丢了，其实权限一行都没少。

        改为按 `(码长, 码)` 升序取：区域码越短层级越高，越能代表「家」；同层用码值兜底，
        结果**与提交顺序无关**、可重复。

        ⛔ 候选码按序消费，**省/市级节点跳过**（HOME_REGION_LEVELS）：授权树勾了省级
        全选时，旧行为会把 home region 定到省级行（tenant_code=NULL）；现在自动落到
        集合里层级最低的县级（或以下）节点，授权集合没有任何县级以下节点才报 400。
        """
        codes = sorted(
            (permission.region_code for permission in permissions if permission.region_code),
            key=lambda code: (len(code), code),
        )
        if not codes:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="至少需要配置一个数据权限区域")
        region = None
        for code in codes:
            lookup_code = code[:12] if len(code) >= 12 else code
            candidate = region_repository.get_region_by_code(db, lookup_code)
            if candidate is not None and candidate.level in self.HOME_REGION_LEVELS:
                region = candidate
                break
        if region is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"数据权限必须包含至少一个县级（或以下）区域：{codes[0]}",
            )
        return region

    @staticmethod
    def _home_region_code(permissions: list[UserRegionPermission]) -> str | None:
        """「所属区域」的取值口径：授权码里**层级最高**（码最短）的那条；同长取码值最小。"""
        codes = [permission.region_code for permission in permissions if permission.region_code]
        if not codes:
            return None
        return min(codes, key=lambda code: (len(code), code))

    def _ensure_region_code_exists(self, db: Session, code: str) -> None:
        lookup_code = code[:12] if len(code) >= 12 else code
        region = region_repository.get_region_by_code(db, lookup_code)
        if region is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"数据权限区域不存在：{code}")

    def _region_parent_map(self, db: Session) -> dict[str, str]:
        """regions 表的 code → 父 code 映射，供「子孙全选塌缩」判断用。

        regions 表整表约 4 千行（省/县/镇/村/组各一级），一次全量读进内存比按前缀反复查库
        简单得多，也避免「前缀相同但层级不同」的歧义（真正的父子关系以 parent_id 为准）。
        """
        rows = db.execute(select(Region.id, Region.code, Region.parent_id)).all()
        code_by_id = {region_id: code for region_id, code, _ in rows}
        return {code: code_by_id.get(parent_id) or "" for _, code, parent_id in rows}

    def _normalize_region_code(self, code: str | None) -> str | None:
        if code is None:
            return None
        text = code.strip()
        if len(text) >= 14:
            return text[:14]
        if len(text) >= 12:
            return text[:12]
        if len(text) >= 9:
            return text[:9]
        return text[:6] if len(text) >= 6 else text

    def _level_by_code(self, code: str) -> str:
        return {6: "county", 9: "town", 12: "village", 14: "group"}.get(len(code), "custom")


user_service = UserService()
