from fastapi import HTTPException, status
from sqlalchemy import and_, any_, bindparam, create_engine, event, exists, false, func, or_, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy import String
from sqlalchemy.orm import Session, sessionmaker, with_loader_criteria

from app.core.config import settings
from app.db import base as _base  # noqa: F401  Ensures all ORM models are registered.
from app.models.base import TenantScopedMixin
from app.services.data_access_service import data_access_service

engine = create_engine(settings.sqlalchemy_database_uri, echo=False, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def set_current_user(session: Session, user) -> None:
    data_scope = user.role.data_scope
    tenant_code = data_access_service.get_tenant_code(user)
    region_permissions = tuple(
        (item.tenant_code, item.region_code, item.level)
        for item in data_access_service.get_region_permissions(user)
    )
    session.info["current_user"] = user
    session.info["current_user_data_scope"] = data_scope
    session.info["current_user_tenant_code"] = tenant_code
    session.info["current_user_region_permissions"] = region_permissions


def _system_scope_criteria(cls, tenant_param, region_patterns_param, region_codes_param, *, multi_tenant: bool = False):
    """系统授权（license）的可见范围：后代行 + 祖先行（2026-12-05 方案 B 支持多区域码）。

    - 后代（``region_code LIKE any_(授权码数组)``）：常规路径，任一授权范围内的数据行；
    - 祖先（``存在授权码以行区域码开头``）：容器行——导入批次/调查批次等用户手选
      区域的记录，授权到镇（321324100）时批次建到县（321324）。与写闸
      _region_in_write_scope 同口径。邻镇等无前缀关系的行依旧不可见。

    祖先判定复用 _user_scope_criteria 的 ``unnest(授权码数组) + EXISTS`` 写法，
    避免 OR 展开（见其 docstring 的 ⛔ column_valued() 坑）。多区域授权约束在
    同一县内，tenant 参数正常为单值；len(tenants) > 1 时兜底用 expanding IN。
    """
    tenant_condition = (
        cls.tenant_code.in_(tenant_param) if multi_tenant else cls.tenant_code == tenant_param
    )
    ancestor_code = func.unnest(region_codes_param).column_valued()
    return and_(
        tenant_condition,
        or_(
            cls.region_code.like(any_(region_patterns_param)),
            exists(
                select(1).where(ancestor_code.like(cls.region_code + "%"))
            ),
        ),
    )


def _user_scope_criteria(cls, tenant_param, region_patterns_param, region_codes_param):
    """用户数据权限的可见范围：与系统授权同口径放宽祖先行。

    祖先判定 = 存在某条授权码以行区域码开头（行是某条授权的祖先）。
    用 unnest(授权码数组) + EXISTS 表达，避免按授权条数展开 OR（塌缩后通常
    只有几条，但历史上存在上千组码的账号，展开会把每条 SELECT 撑爆）。
    ⛔ 必须 column_valued()：裸 .alias() 渲染成 ``unnest(?) AS anon_1`` 但引用
    ``anon_1.unnest_1``，PG 报 UndefinedColumn；.alias().render_derived() 又会把
    列名渲染成 bindparam repr（2026-11-10 真库实测连续抓到，编译测试查不出）。
    column_valued() 渲染成 ``unnest(?) AS anon_1`` 且引用裸 ``anon_1``——PG 对
    单列集合返回函数允许直接以表别名当列名引用，这是验证过可执行的形式。
    """
    ancestor_code = func.unnest(region_codes_param).column_valued()
    return and_(
        cls.tenant_code == tenant_param,
        or_(
            cls.region_code.like(any_(region_patterns_param)),
            exists(
                select(1).where(ancestor_code.like(cls.region_code + "%"))
            ),
        ),
    )


@event.listens_for(Session, "do_orm_execute")
def _add_tenant_scope(execute_state):
    if not execute_state.is_select or execute_state.execution_options.get("skip_tenant_scope"):
        return
    
    authorized_regions = data_access_service.get_system_region_codes()
    if authorized_regions:
        tenants = sorted({code[:6] for code in authorized_regions})
        # ⛔ with_loader_criteria 的 lambdaSQL 缓存：闭包变量必须是可缓存 SQL 元素
        # （bindparam 等）。multi_tenant 若作为闭包变量传入（用于 lambda 内 Python
        # 分支改变 SQL 结构），SQLAlchemy 报 InvalidRequestError（2026-12-05 启动
        # 崩溃实锤）；且同一 code object 的 lambda 跨分支会共享编译缓存串结构。
        # 因此两个分支各自用独立 lambda 字面量，multi_tenant 以字面量写死，
        # 闭包里只留 bindparam。
        if len(tenants) == 1:
            system_tenant_param = bindparam("sys_tenant_code", value=tenants[0])
            system_criteria = lambda cls: _system_scope_criteria(
                cls, system_tenant_param, system_patterns_param, system_codes_param,
                multi_tenant=False,
            )
        else:  # 兜底：理论上多区域授权约束同县，不具名走向不会发生
            system_tenant_param = bindparam("sys_tenant_codes", value=tenants, expanding=True)
            system_criteria = lambda cls: _system_scope_criteria(
                cls, system_tenant_param, system_patterns_param, system_codes_param,
                multi_tenant=True,
            )
        system_patterns_param = bindparam(
            "sys_region_patterns",
            value=[code + "%" for code in authorized_regions],
            type_=ARRAY(String),
        )
        system_codes_param = bindparam(
            "sys_region_codes",
            value=authorized_regions,
            type_=ARRAY(String),
        )
        execute_state.statement = execute_state.statement.options(
            with_loader_criteria(
                TenantScopedMixin,
                system_criteria,
                include_aliases=True,
            )
        )

    # 系统授权和用户数据权限取交集。data_scope=all 只跳过用户层，不跳过系统授权。
    data_scope = execute_state.session.info.get("current_user_data_scope")
    if data_scope is None or data_scope == "all":
        return
    tenant_code = execute_state.session.info.get("current_user_tenant_code")
    permissions = execute_state.session.info.get("current_user_region_permissions") or ()
    if not tenant_code or not permissions:
        user_criteria = lambda cls: false()
    else:
        tenant_param = bindparam("tenant_scope_code", value=tenant_code)
        region_patterns_param = bindparam(
            "region_scope_patterns",
            value=[permission[1] + "%" for permission in permissions],
            type_=ARRAY(String),
        )
        region_codes_param = bindparam(
            "region_scope_codes",
            value=[permission[1] for permission in permissions],
            type_=ARRAY(String),
        )
        user_criteria = lambda cls: _user_scope_criteria(
            cls, tenant_param, region_patterns_param, region_codes_param
        )
    execute_state.statement = execute_state.statement.options(
        with_loader_criteria(
            TenantScopedMixin,
            user_criteria,
            include_aliases=True,
        )
    )


@event.listens_for(Session, "before_flush")
def _fill_tenant_scope(session, _flush_context, _instances):
    # ===== 系统级授权检查（2026-12-05 方案 B：多区域授权任一命中即放行） =====
    authorized_regions = data_access_service.get_system_region_codes()
    
    data_scope = session.info.get("current_user_data_scope")
    tenant_scope = session.info.get("current_user_tenant_code")
    permissions = session.info.get("current_user_region_permissions") or ()
    current_user = session.info.get("current_user")
    
    for item in session.new.union(session.dirty):
        if not isinstance(item, TenantScopedMixin):
            continue
        
        # 业务编码（dkbm/fbfbm/cbfbm/...）是区域归属的权威来源。
        # 只要该表能从业务编码推出区域，就一律以它为准覆盖传入值——否则调用方
        # 若传了较粗的区域码（例如导入批次选定的县码），会把 region_code 写死成
        # 6 位，导致「授权到镇/村」时前缀匹配 region_code LIKE '<授权码>%' 全部落空。
        derived_region = _derive_region_code(item)
        if derived_region:
            region_code = derived_region
        else:
            region_code = getattr(item, "region_code", None)
            if not region_code and current_user is not None:
                region_code = getattr(getattr(current_user, "region", None), "code", None)

        region_code = data_access_service.normalize_region_code(region_code)
        if region_code:
            item.region_code = region_code
        
        tenant_code = getattr(item, "tenant_code", None) or data_access_service.derive_tenant_code(region_code)
        if tenant_code:
            item.tenant_code = tenant_code
        
        # 写入同时受系统授权和用户数据权限限制。
        # 系统授权放宽一档：写入区域是授权范围的**祖先**（如授权到镇 321324100、
        # 批次选县 321324）视为「容器」记录放行——数据行的区域码由业务编码
        # （dkbm/fbfbm/cbfbm…，粒度到村组）反推，粒度恒细于授权码，走不到这个
        # 分支；能以粗于授权的区域码落库的只有导入批次/调查批次这类用户手选
        # 区域的容器表。越权数据仍由导入行级校验（resolve_effective_import_region
        # → ensure_region_in_scope，严格 startswith）逐行拦截，此处放宽不构成
        # 数据写入的越权通道。
        if (
            authorized_regions
            and region_code
            and not _regions_in_write_scope(region_code, authorized_regions)
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="系统授权范围为 {}，无法操作区域 {} 的数据".format(",".join(authorized_regions), region_code)
            )
        if data_scope is not None:
            _validate_scope(data_scope, tenant_scope, permissions, item)


def _derive_region_code(item) -> str | None:
    for attr in (
        "fbfbm",
        "source_fbfbm",
        "dkbm",
        "source_dkbm",
        "cbfbm",
        "cbhtbm",
        "issuer_code",
        "contractor_code",
        "contract_code",
        "source_cbfbm",
        "target_cbfbm",
        "new_cbfbm",
        "from_cbfbm",
        "to_cbfbm",
    ):
        value = getattr(item, attr, None)
        if value:
            return str(value)
    request_case = getattr(item, "request_case", None)
    if request_case is not None:
        return getattr(request_case, "region_code", None)
    return None


def _region_in_write_scope(region_code: str, authorized_region: str) -> bool:
    """写入区域与授权范围存在父子关系即在系统授权的写范围内。

    - 常规路径：写入区域在授权范围内（``startswith(authorized)``）；
    - 容器路径：写入区域是授权范围的祖先（授权到镇、批次/容器记录建到县）。
      数据行（业务编码反推区域，粒度到村组）永远走常规路径；只有用户手选
      区域的容器表（导入批次、调查批次等）会落到祖先分支。
    """
    code = str(region_code)
    authorized = str(authorized_region)
    return code.startswith(authorized) or authorized.startswith(code)


def _regions_in_write_scope(region_code: str, authorized_regions: list[str]) -> bool:
    """多区域授权版写范围判定（2026-12-05 方案 B）：任一授权码命中即放行。"""
    return any(_region_in_write_scope(region_code, authorized) for authorized in authorized_regions)


def _validate_scope(data_scope: str, tenant_scope: str | None, permissions: tuple, item) -> None:
    if data_scope == "all":
        return
    if not tenant_scope or item.tenant_code != tenant_scope:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="当前数据不属于当前租户",
        )
    # 与系统授权同口径放宽：授权到镇/村的用户建县级批次时，批次行的区域码
    # （县）粗于授权码（镇），单向 startswith 会把容器记录也拦掉；放宽为
    # 父子关系即放行。数据行不受影响（业务码粒度恒细于授权，仍走单向命中）。
    if not any(_region_in_write_scope(item.region_code, permission[1]) for permission in permissions):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="当前区域不在可操作范围内",
        )
