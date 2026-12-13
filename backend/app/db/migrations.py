import logging

from sqlalchemy import Integer as _Integer, inspect, text
from sqlalchemy.engine import Engine

from app.core.crs import get_target_srid, srid_display_name

logger = logging.getLogger(__name__)

#: 本进程的目标坐标系（安装期选定、首次启动固化进 system_config，见 _upgrade_system_config）。
#: 此后库内空间数据只用这一个坐标系；env 改成别的值会在启动时被校验拦下。
TARGET_SRID = get_target_srid()


def _columns_of(connection, table_name: str) -> set[str]:
    """information_schema 取列名集合（exec_driver_sql 版，避免 inspector 缓存干扰）。"""
    rows = connection.exec_driver_sql(
        "SELECT column_name FROM information_schema.columns "
        f"WHERE table_schema='public' AND table_name='{table_name}'"
    ).fetchall()
    return {row[0] for row in rows}


def pre_create_schema_fixups(engine: Engine) -> None:
    """create_all 之前的结构修正（必须早于 ORM 建表，由 bootstrap 调用）。

    yjjbntbhtb → jbntbhq（NY/T 2539-2016 表A.13 基本农田保护区）：新导入/
    导出链路按规范层名 jbntbhq 建模，若先 create_all 会以 jbntbhq 名字造出
    一张只含少量列的空表，后续改名必撞表。因此改名放最前面：

    - ``yjjbntbhtb`` 存在且 ``jbntbhq`` 不存在 → RENAME；
    - 改名后补规范字段 ``BHQBH``（保护区编号 Char13）/ ``JBNTMJM``（面积(亩)
      Float），其余三调字段保留不动；
    - 顺带把 ``xzq.XZQDM`` 放宽到 varchar(14)（规范 XJXZQ.XZQDM 是 Char14，
      旧表 varchar(9) 装不下县级 14 位码）。

    幂等：两表都不存在（全新库）时什么也不做，jbntbhq 由
    ``_upgrade_spatial_tables`` 建全。
    """
    with engine.begin() as connection:
        exists_old = connection.exec_driver_sql(
            "SELECT to_regclass('public.yjjbntbhtb') IS NOT NULL"
        ).scalar()
        exists_new = connection.exec_driver_sql(
            "SELECT to_regclass('public.jbntbhq') IS NOT NULL"
        ).scalar()
        renamed = False
        if exists_old and not exists_new:
            connection.exec_driver_sql("ALTER TABLE public.yjjbntbhtb RENAME TO jbntbhq")
            renamed = True
            logger.info("空间底图表改名完成：yjjbntbhtb → jbntbhq（NY/T 2539 表A.13）")
        if renamed or exists_new:
            columns = _columns_of(connection, "jbntbhq")
            if columns and "BHQBH" not in columns:
                connection.exec_driver_sql('ALTER TABLE public.jbntbhq ADD COLUMN "BHQBH" varchar(13)')
            if columns and "JBNTMJM" not in columns:
                connection.exec_driver_sql('ALTER TABLE public.jbntbhq ADD COLUMN "JBNTMJM" numeric')
        xzq_exists = connection.exec_driver_sql(
            "SELECT to_regclass('public.xzq') IS NOT NULL"
        ).scalar()
        if xzq_exists:
            columns = _columns_of(connection, "xzq")
            if columns and "XZQDM" in columns:
                connection.exec_driver_sql('ALTER TABLE public.xzq ALTER COLUMN "XZQDM" TYPE varchar(14)')
        # cbjyqzdjb.DKBYT 是建模笔误（规范 表B.8 字段名 = DKSYT 地块示意图，
        # Varbin(254)）：已按旧名建表的环境在此收敛为规范名。
        djb_exists = connection.exec_driver_sql(
            "SELECT to_regclass('public.cbjyqzdjb') IS NOT NULL"
        ).scalar()
        if djb_exists:
            raw_cols = _columns_of(connection, "cbjyqzdjb")
            columns = {c.upper() for c in raw_cols}
            if columns and "DKSYT" not in columns and "DKBYT" in columns:
                actual = next(c for c in raw_cols if c.upper() == "DKBYT")
                connection.exec_driver_sql(
                    f'ALTER TABLE public.cbjyqzdjb RENAME COLUMN "{actual}" TO dksyt'
                )
            elif "dksyt" not in raw_cols and "DKSYT" in raw_cols:
                # 历史运行曾用带引号大写建列，统一收敛为小写（与整表口径一致）。
                connection.exec_driver_sql(
                    'ALTER TABLE public.cbjyqzdjb RENAME COLUMN "DKSYT" TO dksyt'
                )


def _upgrade_gb_import_trace_columns(engine: Engine) -> None:
    """国标包导入的回滚追踪列：cbht / survey_jzd_result / survey_jzx_result。

    回滚框架 Part 1 按 ``source_import_batch_id`` 删除本批插入的行（见
    ``data_import/core.py::rollback_batch``），这三张表原先没有该列，
    国标包导入的合同/界址点/界址线将无法回滚。
    """
    inspector = inspect(engine)
    with engine.begin() as connection:
        for table_name in ("cbht", "survey_jzd_result", "survey_jzx_result"):
            if not inspector.has_table(table_name):
                continue
            columns = {column["name"] for column in inspector.get_columns(table_name)}
            for column_name in ("source_import_batch_id", "last_import_batch_id"):
                if column_name not in columns:
                    connection.exec_driver_sql(
                        f"ALTER TABLE {table_name} ADD COLUMN {column_name} INTEGER"
                    )
            connection.exec_driver_sql(
                f"CREATE INDEX IF NOT EXISTS ix_{table_name}_source_import_batch_id"
                f" ON {table_name}(source_import_batch_id)"
            )


def _upgrade_fbf_review_columns(engine: Engine) -> None:
    """发包方主表补审核相关列（与 CS 版 JCSJ_FBF 口径一致）。

    - ``tyshxydm`` 统一社会信用代码
    - ``shr`` 审核人 / ``shrq`` 审核日期 / ``shyj`` 审核意见
    - ``bzxx`` 备注（区别于调查记事 ``fbfdcjs``）
    """
    inspector = inspect(engine)
    if not inspector.has_table("fbf"):
        return
    columns = {column["name"] for column in inspector.get_columns("fbf")}
    with engine.begin() as connection:
        _add_column_if_missing(connection, columns, "fbf", "tyshxydm", "VARCHAR(18)")
        _add_column_if_missing(connection, columns, "fbf", "shr", "VARCHAR(50)")
        _add_column_if_missing(connection, columns, "fbf", "shrq", "TIMESTAMP WITHOUT TIME ZONE")
        _add_column_if_missing(connection, columns, "fbf", "shyj", "TEXT")
        _add_column_if_missing(connection, columns, "fbf", "bzxx", "TEXT")


def upgrade_schema(engine: Engine) -> None:
    _upgrade_system_config(engine)
    _upgrade_data_import_operations(engine)
    _upgrade_import_trace_columns(engine)
    _upgrade_import_performance_indexes(engine)
    _upgrade_survey_search_indexes(engine)
    _upgrade_contractor_group_region(engine)
    _upgrade_survey_phase2(engine)
    _upgrade_map_layers(engine)
    _upgrade_tenants(engine)
    _upgrade_regions(engine)
    _upgrade_users(engine)
    _upgrade_user_region_permissions(engine)
    _upgrade_request_cases(engine)
    _upgrade_request_attachment_templates(engine)
    _upgrade_request_case_attachments(engine)
    _upgrade_request_case_participants(engine)
    _upgrade_workflow_definition_versions(engine)
    _upgrade_request_workflow_mappings(engine)
    _upgrade_tenant_scope_columns(engine)
    _drop_survey_result_batch_ids(engine)
    _migrate_legacy_cbf_tables_to_survey(engine)
    _normalize_region_scope_data(engine)
    _cleanup_pseudo_group_regions(engine)
    _backfill_contractor_group_region_name(engine)
    _backfill_change_diff_scope(engine)
    _backfill_change_diff_field_label(engine)
    _upgrade_survey_dk_postgis_geometry(engine)
    _upgrade_spatial_tables(engine)
    _upgrade_survey_base_result_refactor(engine)
    _upgrade_survey_cbf_base_task_columns(engine)
    _upgrade_survey_contractor_lock(engine)
    _upgrade_survey_parcel_uniqueness(engine)
    _upgrade_survey_parcel_image_number(engine)
    _upgrade_survey_boundary_uniqueness(engine)
    _upgrade_cbht_contract_columns(engine)
    _upgrade_gb_import_trace_columns(engine)
    _upgrade_fbf_review_columns(engine)
    _upgrade_boundary_nyt2539_columns(engine)
    _upgrade_map_layer_jbntbhq_keys(engine)
    _upgrade_data_export_progress(engine)
    _upgrade_member_sheet_places(engine)
    _upgrade_member_sheet_flow_split(engine)
    _seed_survey_org_setting(engine)
    _seed_app_download_setting(engine)
    _normalize_sfgyr_yes_no_code(engine)
    _upgrade_farmer_portal(engine)
    _upgrade_model_missing_columns(engine)
    _backfill_legacy_variant_columns(engine)


def _upgrade_model_missing_columns(engine: Engine) -> None:
    """通用兜底：模型有、库里没有的列逐一对齐（幂等，放所有专项迁移之后）。

    背景（2026-12-01）：还原库 / 老部署库的表结构落后于模型演进（现场实录：
    cbjyqzdjb.ycbjyqzlsh 等 7 表 39 列缺失），导入一跑就是 UndefinedColumn。
    create_all 只建缺表不补缺列，专项迁移又不可能逐列枚举 —— 这条兜底按
    Base.metadata 把缺列补齐，今后模型加列即使忘了写专项迁移也能自愈。

    - 普通列：按模型类型 ADD COLUMN，一律建成可空（存量表直接加 NOT NULL 会炸）；
    - index=True 的列补 ix_{table}_{col} 索引（tenant_code / region_code /
      source_import_batch_id 等，与 create_all 命名一致）；
    - 自增整型主键列（如还原库 cbjyqz_qzbf 缺 id）：建序列 → 回填存量行 →
      挂 DEFAULT → SET NOT NULL → 表无主键时补主键约束；
    - 只补列不删列：库里有、模型没有的列（现场遗留字段）保留不动；
    - 带外键 / unique 约束的列不自动补，只打 warning 留给专项迁移处理。
    """
    # 延迟导入：app.db.base 聚合全部模型模块；模块级导入会与 migrations 的
    # 加载顺序耦合（bootstrap → migrations → …），函数内导入最稳。
    from app.db.base import Base

    inspector = inspect(engine)
    with engine.begin() as connection:
        for table_name, table in sorted(Base.metadata.tables.items()):
            if not inspector.has_table(table_name):
                continue  # 缺表由 create_all 兜
            existing = _columns_of(connection, table_name)
            has_pk = bool(inspector.get_pk_constraint(table_name)["constrained_columns"])
            for column in table.columns:
                if column.name in existing:
                    continue
                if column.foreign_keys:
                    logger.warning(
                        "model-missing-columns: %s.%s 带外键，跳过自动补列（需专项迁移）",
                        table_name,
                        column.name,
                    )
                    continue
                if column.unique:
                    logger.warning(
                        "model-missing-columns: %s.%s 带 unique 约束，跳过自动补列（需专项迁移）",
                        table_name,
                        column.name,
                    )
                    continue
                col_type = column.type.compile(dialect=engine.dialect)
                is_autoinc_pk = (
                    column.primary_key and column.autoincrement and isinstance(column.type, _Integer)
                )
                if is_autoinc_pk:
                    seq_name = f"{table_name}_{column.name}_seq"
                    connection.exec_driver_sql(f"CREATE SEQUENCE IF NOT EXISTS {seq_name}")
                    connection.exec_driver_sql(
                        f"ALTER TABLE {table_name} ADD COLUMN {column.name} {col_type}"
                    )
                    # 回填存量行（游标顶到 max 之后，只前进不回退）
                    floor = connection.exec_driver_sql(
                        f"SELECT coalesce(max({column.name}), 0) FROM {table_name}"
                    ).scalar() or 0
                    row = connection.exec_driver_sql(
                        f"SELECT last_value, is_called FROM {seq_name}"
                    ).first()
                    consumed = int(row[0]) if row and row[1] else (int(row[0]) - 1 if row else 0)
                    if floor > consumed:
                        connection.exec_driver_sql(f"SELECT setval('{seq_name}', {int(floor)}, true)")
                    connection.exec_driver_sql(
                        f"UPDATE {table_name} SET {column.name} = nextval('{seq_name}') "
                        f"WHERE {column.name} IS NULL"
                    )
                    connection.exec_driver_sql(
                        f"ALTER TABLE {table_name} ALTER COLUMN {column.name} "
                        f"SET DEFAULT nextval('{seq_name}')"
                    )
                    connection.exec_driver_sql(
                        f"ALTER TABLE {table_name} ALTER COLUMN {column.name} SET NOT NULL"
                    )
                    if not has_pk:
                        connection.exec_driver_sql(
                            f"ALTER TABLE {table_name} ADD PRIMARY KEY ({column.name})"
                        )
                else:
                    default_sql = ""
                    if column.server_default is not None:
                        default_sql = (
                            f" DEFAULT {column.server_default.arg.text}"
                            if hasattr(column.server_default.arg, "text")
                            else ""
                        )
                    connection.exec_driver_sql(
                        f"ALTER TABLE {table_name} ADD COLUMN {column.name} {col_type}{default_sql}"
                    )
                if column.index:
                    connection.exec_driver_sql(
                        f"CREATE INDEX IF NOT EXISTS ix_{table_name}_{column.name} "
                        f"ON {table_name}({column.name})"
                    )
                logger.info("model-missing-columns: %s.%s 已补齐", table_name, column.name)


#: 遗留变体列 → 规范列的数据回填（还原库的旧字段名 → 现模型的规范字段名）。
#: 只在有旧列、缺新列数据时拷贝，幂等可重复执行；旧列保留不删。
_LEGACY_VARIANT_COLUMNS = (
    ("cbjyqzdjb", "ycbjyqzbh", "ycbjyqzlsh"),  # 原承包经营权证编号（旧名 bh → 规范 lsh）
    ("cbjyqz", "qzsflq", "qzsfly"),  # 权证是否领取（旧拼写 q → 规范 y）
)


def _backfill_legacy_variant_columns(engine: Engine) -> None:
    """还原库遗留变体列的数据回填到规范列（见 _LEGACY_VARIANT_COLUMNS）。"""
    with engine.begin() as connection:
        for table_name, legacy_col, model_col in _LEGACY_VARIANT_COLUMNS:
            columns = _columns_of(connection, table_name)
            if not columns or legacy_col not in columns or model_col not in columns:
                continue
            connection.exec_driver_sql(
                f"UPDATE {table_name} SET {model_col} = {legacy_col} "
                f"WHERE {model_col} IS NULL AND {legacy_col} IS NOT NULL"
            )
            logger.info(
                "legacy-variant-backfill: %s.%s → %s 数据已回填", table_name, legacy_col, model_col
            )


def _upgrade_farmer_portal(engine: Engine) -> None:
    """农户扫码门户：变更记录关联纠错单（docs/farmer_portal_design.md 第四节）。

    新表 farmer_corrections / farmer_portal_logs 由 create_all 建齐，这里只补
    survey_change_records.farmer_correction_id —— 调查员依据农户纠错修改数据时，
    变更档案里要有「为什么改」的入口（可回链到农户理由与证据照片）。
    """
    inspector = inspect(engine)
    if not inspector.has_table("survey_change_records"):
        return
    columns = {c["name"] for c in inspector.get_columns("survey_change_records")}
    if "farmer_correction_id" in columns:
        return
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "ALTER TABLE survey_change_records ADD COLUMN farmer_correction_id INTEGER"
        )
        connection.exec_driver_sql(
            "CREATE INDEX ix_survey_change_records_farmer_correction_id"
            " ON survey_change_records (farmer_correction_id)"
        )
    print("  Added farmer_correction_id to survey_change_records")


def _normalize_sfgyr_yes_no_code(engine: Engine) -> None:
    """C.19 是否代码表字段对齐（幂等）：'0'（旧"否"）→ '2'（国标"否"）。

    NY/T 2539 C.19 值域为 1=是，2=否。旧版前端把"否"硬编码写 '0'，不在国标
    值域内，涉及四列：
      - survey_cbf_jtcy_base/result.sfgyr（是否共有人）
      - survey_dk_base/result.sfjbnt（是否基本农田）
      - survey_cbdkxx_base/result.sfqqqg（是否确权确股）
    导入链路（row_import）与 excel_transfer 已同步做归一兜底。
    """
    inspector = inspect(engine)
    targets = [
        ("survey_cbf_jtcy_base", "sfgyr"),
        ("survey_cbf_jtcy_result", "sfgyr"),
        ("survey_dk_base", "sfjbnt"),
        ("survey_dk_result", "sfjbnt"),
        ("survey_cbdkxx_base", "sfqqqg"),
        ("survey_cbdkxx_result", "sfqqqg"),
    ]
    for table_name, column in targets:
        if not inspector.has_table(table_name):
            continue
        columns = {c["name"] for c in inspect(engine).get_columns(table_name)}
        if column not in columns:
            continue
        with engine.begin() as connection:
            connection.exec_driver_sql(
                f"UPDATE {table_name} SET {column} = '2' WHERE {column} = '0'"
            )


def _upgrade_data_import_operations(engine: Engine) -> None:
    inspector = inspect(engine)
    if inspector.has_table("data_import_operations"):
        _ensure_scope_columns(engine, "data_import_operations")
        return
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE data_import_operations (
                id SERIAL PRIMARY KEY,
                import_batch_id INTEGER NOT NULL,
                import_file_id INTEGER,
                import_row_id INTEGER,
                chunk_no INTEGER NOT NULL DEFAULT 0,
                table_name VARCHAR(64) NOT NULL,
                primary_key JSON NOT NULL,
                operation_type VARCHAR(16) NOT NULL,
                before_snapshot JSON,
                after_snapshot JSON,
                tenant_code VARCHAR(12),
                region_code VARCHAR(32),
                created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
            )
            """
        )
        connection.exec_driver_sql("CREATE INDEX ix_data_import_operations_import_batch_id ON data_import_operations(import_batch_id)")
        connection.exec_driver_sql("CREATE INDEX ix_data_import_operations_import_file_id ON data_import_operations(import_file_id)")
        connection.exec_driver_sql("CREATE INDEX ix_data_import_operations_import_row_id ON data_import_operations(import_row_id)")
        connection.exec_driver_sql("CREATE INDEX ix_data_import_operations_table_name ON data_import_operations(table_name)")
        connection.exec_driver_sql("CREATE INDEX ix_data_import_operations_tenant_code ON data_import_operations(tenant_code)")
        connection.exec_driver_sql("CREATE INDEX ix_data_import_operations_region_code ON data_import_operations(region_code)")


def _add_column_if_missing(connection, columns: set[str], table_name: str, column_name: str, column_type: str) -> None:
    if column_name not in columns:
        connection.exec_driver_sql(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}")


def _upgrade_system_config(engine: Engine) -> None:
    """目标坐标系的「安装期选定 → 首次启动固化 → 每次启动校验」。

    - 库里还没有 ``system_config.target_srid``（全新初始化）：把进程读到的
      ``TARGET_SRID``（来自 backend/.env 的 TARGET_SRID，由 install.ps1 在初始化
      数据库前让部署人选择写入）固化进库，之后建的所有空间表、写函数都用它。
    - 已有固化值：与进程 env 比对，不一致直接抛错拒绝启动——库内数据已经按
      固化带号存了，env 悄悄改成别的带号会让新数据标签错乱，必须显式故障。
    """
    inspector = inspect(engine)
    with engine.begin() as connection:
        if not inspector.has_table("system_config"):
            connection.exec_driver_sql(
                """
                CREATE TABLE system_config (
                    key VARCHAR(64) PRIMARY KEY,
                    value VARCHAR(255) NOT NULL,
                    remark VARCHAR(255),
                    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
                )
                """
            )
        row = connection.exec_driver_sql(
            "SELECT value FROM system_config WHERE key = 'target_srid'"
        ).fetchone()
        if row is None:
            connection.exec_driver_sql(
                f"""
                INSERT INTO system_config (key, value, remark)
                VALUES (
                    'target_srid',
                    '{TARGET_SRID}',
                    '目标坐标系 EPSG 代码，初始化时固化；改带须走全库投影迁移工具，禁止直接改'
                )
                """
            )
        else:
            locked_srid = int(row[0])
            if locked_srid != TARGET_SRID:
                raise RuntimeError(
                    "目标坐标系校验失败，拒绝启动：库内固化的坐标系为 "
                    f"{srid_display_name(locked_srid)}，但当前进程配置（backend/.env 的 TARGET_SRID）为 "
                    f"{srid_display_name(TARGET_SRID)}。"
                    "库内空间数据只能按固化带号读写。若确实要换投影带，请在无数据时重建数据库，"
                    "或使用全库投影迁移工具（ST_Transform 全部空间表并重算界址点坐标）后再启动。"
                )


def _upgrade_boundary_nyt2539_columns(engine: Engine) -> None:
    """JZD/JZX 补 NY/T 2539 必填要素列（表A.11 / 表A.12）。

    - ``survey_jzd_result``：bsm / ysdm / jzdlx
    - ``survey_jzx_result``：bsm / ysdm / jzxz / jzxh

    BSM（标识码）挂库级序列 DEFAULT nextval 兜底：界址点/线的写入点分散
    （国标包推导、界址编辑等），应用层逐个补写容易漏；列上带 DEFAULT 后，
    任何不带 bsm 的 INSERT 都能自动拿到唯一标识码。存量行用同一序列回填。
    """
    inspector = inspect(engine)
    spec = {
        "survey_jzd_result": (("bsm", "INTEGER"), ("ysdm", "VARCHAR(6)"), ("jzdlx", "VARCHAR(1)")),
        "survey_jzx_result": (("bsm", "INTEGER"), ("ysdm", "VARCHAR(6)"), ("jzxz", "VARCHAR(6)"), ("jzxh", "VARCHAR(10)")),
    }
    with engine.begin() as connection:
        for table_name, columns in spec.items():
            if not inspector.has_table(table_name):
                continue
            existing = _columns_of(connection, table_name)
            for column_name, column_type in columns:
                if column_name not in existing:
                    connection.exec_driver_sql(
                        f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}"
                    )
            seq_name = f"{table_name}_bsm_seq"
            connection.exec_driver_sql(f"CREATE SEQUENCE IF NOT EXISTS {seq_name}")
            # 游标顶到 max(bsm) 之后（只前进、不回退；空表 max 为 NULL 按 0 处理）
            floor = connection.exec_driver_sql(
                f"SELECT coalesce(max(bsm), 0) FROM {table_name}"
            ).scalar() or 0
            row = connection.exec_driver_sql(
                f"SELECT last_value, is_called FROM {seq_name}"
            ).first()
            consumed = int(row[0]) if row and row[1] else (int(row[0]) - 1 if row else 0)
            if floor > consumed:
                connection.exec_driver_sql(f"SELECT setval('{seq_name}', {int(floor)}, true)")
            # 回填存量行
            connection.exec_driver_sql(
                f"UPDATE {table_name} SET bsm = nextval('{seq_name}') WHERE bsm IS NULL"
            )
            # 未来 INSERT 不带 bsm 时由 DEFAULT 兜底
            connection.exec_driver_sql(
                f"ALTER TABLE {table_name} ALTER COLUMN bsm SET DEFAULT nextval('{seq_name}')"
            )


def _upgrade_map_layer_jbntbhq_keys(engine: Engine) -> None:
    """map_layers 种子行随 jbntbhq 改名同步（幂等）。

    seed 是「缺则补」，已部署库里的旧行（key=yjjbntbhtb、URL/样式带旧名）
    不会被覆盖，这里显式改 key / service_url / service_config 内的层名与样式名。
    """
    inspector = inspect(engine)
    if not inspector.has_table("map_layers"):
        return
    with engine.begin() as connection:
        connection.exec_driver_sql("UPDATE map_layers SET key = 'jbntbhq' WHERE key = 'yjjbntbhtb'")
        connection.exec_driver_sql(
            "UPDATE map_layers SET service_url = replace(service_url, 'yjjbntbhtb', 'jbntbhq') "
            "WHERE strpos(service_url, 'yjjbntbhtb') > 0"
        )
        connection.exec_driver_sql(
            "UPDATE map_layers SET service_config = replace(service_config, 'yjjbntbhtb', 'jbntbhq') "
            "WHERE strpos(coalesce(service_config, ''), 'yjjbntbhtb') > 0"
        )


def _upgrade_data_export_progress(engine: Engine) -> None:
    """data_exports 补进度三列（progress / progress_message / worker_pid）与清除标记。"""
    inspector = inspect(engine)
    if not inspector.has_table("data_exports"):
        return
    columns = {c["name"] for c in inspector.get_columns("data_exports")}
    with engine.begin() as connection:
        _add_column_if_missing(connection, columns, "data_exports", "progress", "INTEGER NOT NULL DEFAULT 0")
        _add_column_if_missing(connection, columns, "data_exports", "progress_message", "VARCHAR(200)")
        _add_column_if_missing(connection, columns, "data_exports", "worker_pid", "INTEGER")
        _add_column_if_missing(connection, columns, "data_exports", "is_historical", "BOOLEAN NOT NULL DEFAULT FALSE")


def _upgrade_member_sheet_places(engine: Engine) -> None:
    """家庭成员变化摸底表补「现户口所在地 / 现居住地」两列（2026-10-14 按试点模板原件，列 31 / 32）。"""
    inspector = inspect(engine)
    if not inspector.has_table("survey_cbf_member_change_sheets"):
        return
    columns = {c["name"] for c in inspector.get_columns("survey_cbf_member_change_sheets")}
    with engine.begin() as connection:
        _add_column_if_missing(connection, columns, "survey_cbf_member_change_sheets", "hukou_place", "VARCHAR(200)")
        _add_column_if_missing(connection, columns, "survey_cbf_member_change_sheets", "residence_place", "VARCHAR(200)")


def _upgrade_member_sheet_flow_split(engine: Engine) -> None:
    """摸底表把「已补地 / 抽回或放弃承包地」从事件下拉拆成每期独立复选框（2026-10-15）。

    口径：新增人口不一定补了地、减少人口也不一定立即抽回 —— 事件（进出）与
    补地/抽回正交，可同时成立。落地：
      ① 加 4 个 BOOLEAN 复选列（sr_/ext_ × compensated/withdraw）；
      ② 存量行旧事件码拆列：``compensated``/``sub_compensated`` → 补地勾选且
         事件码清空，``withdraw`` → 抽回勾选且事件码清空（重复执行无副作用）。
    """
    inspector = inspect(engine)
    if not inspector.has_table("survey_cbf_member_change_sheets"):
        return
    table_name = "survey_cbf_member_change_sheets"
    columns = {c["name"] for c in inspector.get_columns(table_name)}
    with engine.begin() as connection:
        _add_column_if_missing(connection, columns, table_name, "sr_compensated", "BOOLEAN NOT NULL DEFAULT FALSE")
        _add_column_if_missing(connection, columns, table_name, "sr_withdraw", "BOOLEAN NOT NULL DEFAULT FALSE")
        _add_column_if_missing(connection, columns, table_name, "ext_compensated", "BOOLEAN NOT NULL DEFAULT FALSE")
        _add_column_if_missing(connection, columns, table_name, "ext_withdraw", "BOOLEAN NOT NULL DEFAULT FALSE")
        connection.exec_driver_sql(
            f"UPDATE {table_name} SET sr_compensated = TRUE, sr_event_type = NULL "
            "WHERE sr_event_type IN ('compensated', 'sub_compensated')"
        )
        connection.exec_driver_sql(
            f"UPDATE {table_name} SET sr_withdraw = TRUE, sr_event_type = NULL "
            "WHERE sr_event_type = 'withdraw'"
        )
        connection.exec_driver_sql(
            f"UPDATE {table_name} SET ext_compensated = TRUE, ext_event_type = NULL "
            "WHERE ext_event_type IN ('compensated', 'sub_compensated')"
        )
        connection.exec_driver_sql(
            f"UPDATE {table_name} SET ext_withdraw = TRUE, ext_event_type = NULL "
            "WHERE ext_event_type = 'withdraw'"
        )


def _normalize_region_scope_data(engine: Engine) -> None:
    """Backfill canonical scope fields used by hierarchical authorization."""
    inspector = inspect(engine)
    contractor_tables = ("survey_cbf_base", "survey_cbf_result")
    member_tables = ("survey_cbf_jtcy_base", "survey_cbf_jtcy_result")
    with engine.begin() as connection:
        for table_name in contractor_tables:
            if not inspector.has_table(table_name):
                continue
            columns = {column["name"] for column in inspector.get_columns(table_name)}
            if {"region_code", "group_region_code", "cbfbm"}.issubset(columns):
                connection.exec_driver_sql(
                    f"""
                    UPDATE {table_name}
                    SET region_code = COALESCE(NULLIF(group_region_code, ''), LEFT(cbfbm, 14))
                    WHERE COALESCE(NULLIF(group_region_code, ''), LEFT(cbfbm, 14)) IS NOT NULL
                      AND region_code IS DISTINCT FROM COALESCE(NULLIF(group_region_code, ''), LEFT(cbfbm, 14))
                    """
                )
        for table_name in member_tables:
            if not inspector.has_table(table_name):
                continue
            columns = {column["name"] for column in inspector.get_columns(table_name)}
            if {"region_code", "cbfbm"}.issubset(columns):
                connection.exec_driver_sql(
                    f"""
                    UPDATE {table_name}
                    SET region_code = LEFT(cbfbm, 14)
                    WHERE cbfbm IS NOT NULL
                      AND region_code IS DISTINCT FROM LEFT(cbfbm, 14)
                    """
                )
        # 地块 / 发包方 / 合同 / 实施单位：region_code 必须取业务编码的前 14 位（到村组）。
        # 这些表历史上被写成导入批次选定的县码（6 位），而授权区域过滤用的是
        # region_code LIKE '<授权码>%' —— 授权到镇/村级时 6 位县码全部匹配失败，
        # 会导致整表数据不可见。业务编码本身就是最细的行政码来源，以它为准。
        biz_based_tables = {
            "survey_dk_base": ("dkbm",),
            "survey_dk_result": ("dkbm",),
            "survey_cbdkxx_base": ("dkbm",),
            "survey_cbdkxx_result": ("dkbm",),
            "survey_fbf_base": ("fbfbm",),
            "survey_fbf_result": ("fbfbm",),
            "fbf": ("fbfbm",),
            "cbht": ("cbfbm", "fbfbm", "cbhtbm"),
            "issuers": ("code",),
        }
        for table_name, sources in biz_based_tables.items():
            if not inspector.has_table(table_name):
                continue
            columns = {column["name"] for column in inspector.get_columns(table_name)}
            if not {"tenant_code", "region_code"}.issubset(columns):
                continue
            available = [name for name in sources if name in columns]
            if not available:
                continue
            source_expr = f"COALESCE({', '.join(available)})" if len(available) > 1 else available[0]
            connection.exec_driver_sql(
                f"""
                UPDATE {table_name}
                SET tenant_code = LEFT({source_expr}, 6),
                    region_code = LEFT({source_expr}, 14)
                WHERE {source_expr} IS NOT NULL
                  AND (
                    tenant_code IS DISTINCT FROM LEFT({source_expr}, 6)
                    OR region_code IS DISTINCT FROM LEFT({source_expr}, 14)
                  )
                """
            )
        for table_name in ("data_import_files", "data_import_rows", "data_import_operations"):
            if not inspector.has_table(table_name) or not inspector.has_table("data_import_batches"):
                continue
            columns = {column["name"] for column in inspector.get_columns(table_name)}
            if {"import_batch_id", "tenant_code", "region_code"}.issubset(columns):
                connection.exec_driver_sql(
                    f"""
                    UPDATE {table_name} item
                    SET tenant_code = batch.tenant_code,
                        region_code = batch.region_code
                    FROM data_import_batches batch
                    WHERE item.import_batch_id = batch.id
                      AND (
                        item.tenant_code IS DISTINCT FROM batch.tenant_code
                        OR item.region_code IS DISTINCT FROM batch.region_code
                      )
                    """
                )


def _ensure_scope_columns(engine: Engine, table_name: str) -> None:
    inspector = inspect(engine)
    if not inspector.has_table(table_name):
        return
    columns = {column["name"] for column in inspector.get_columns(table_name)}
    with engine.begin() as connection:
        _add_column_if_missing(connection, columns, table_name, "tenant_code", "VARCHAR(12)")
        _add_column_if_missing(connection, columns, table_name, "region_code", "VARCHAR(32)")
        connection.exec_driver_sql(f"CREATE INDEX IF NOT EXISTS ix_{table_name}_tenant_code ON {table_name}(tenant_code)")
        connection.exec_driver_sql(f"CREATE INDEX IF NOT EXISTS ix_{table_name}_region_code ON {table_name}(region_code)")


def _mark_scope_not_null(engine: Engine, table_name: str) -> None:
    with engine.begin() as connection:
        connection.exec_driver_sql(f"ALTER TABLE {table_name} ALTER COLUMN tenant_code SET NOT NULL")
        connection.exec_driver_sql(f"ALTER TABLE {table_name} ALTER COLUMN region_code SET NOT NULL")


def _upgrade_tenant_scope_columns(engine: Engine) -> None:
    inspector = inspect(engine)
    for table_name in (
        "fbf",
        "cbf",
        "cbf_jtcy",
        "cbht",
        "issuers",
        "request_cases",
        "request_case_participants",
        "request_case_attachments",
        "data_import_batches",
        "data_import_files",
        "data_import_rows",
        "survey_batches",
        "survey_contractor_tasks",
        "survey_cbf_base",
        "survey_cbf_result",
        "survey_cbf_jtcy_base",
        "survey_cbf_jtcy_result",
        "survey_fbf_base",
        "survey_fbf_result",
        "survey_cbdkxx_base",
        "survey_cbdkxx_result",
        "survey_dk_base",
        "survey_dk_result",
        "survey_change_records",
        "survey_change_diffs",
        "survey_household_restructures",
        "survey_household_restructure_members",
        "survey_household_tags",
        "survey_authorizations",
        "survey_attachments",
    ):
        _ensure_scope_columns(engine, table_name)

    with engine.begin() as connection:
        connection.exec_driver_sql("UPDATE fbf SET tenant_code = LEFT(fbfbm, 6), region_code = LEFT(fbfbm, 14) WHERE tenant_code IS NULL OR region_code IS NULL")
        if inspector.has_table("cbf"):
            connection.exec_driver_sql("UPDATE cbf SET tenant_code = LEFT(cbfbm, 6), region_code = LEFT(cbfbm, 14) WHERE tenant_code IS NULL OR region_code IS NULL")
        if inspector.has_table("cbf_jtcy"):
            connection.exec_driver_sql("UPDATE cbf_jtcy SET tenant_code = LEFT(cbfbm, 6), region_code = LEFT(cbfbm, 14) WHERE tenant_code IS NULL OR region_code IS NULL")
        connection.exec_driver_sql(
            "UPDATE cbht SET tenant_code = LEFT(COALESCE(cbfbm, fbfbm, cbhtbm), 6), region_code = LEFT(COALESCE(cbfbm, fbfbm, cbhtbm), 14) WHERE tenant_code IS NULL OR region_code IS NULL"
        )
        connection.exec_driver_sql("UPDATE issuers SET tenant_code = LEFT(code, 6), region_code = LEFT(code, 14) WHERE tenant_code IS NULL OR region_code IS NULL")
        if inspector.has_table("request_cases"):
            connection.exec_driver_sql(
                """
                UPDATE request_cases
                SET tenant_code = LEFT(COALESCE(region_code, issuer_code, contractor_code, contract_code), 6),
                    region_code = LEFT(COALESCE(region_code, issuer_code, contractor_code, contract_code), 14)
                WHERE tenant_code IS NULL OR region_code IS NULL
                """
            )
        if inspector.has_table("request_case_participants") and inspector.has_table("request_cases"):
            connection.exec_driver_sql(
                """
                UPDATE request_case_participants AS p
                SET tenant_code = rc.tenant_code,
                    region_code = rc.region_code
                FROM request_cases AS rc
                WHERE p.case_id = rc.id
                  AND (p.tenant_code IS NULL OR p.region_code IS NULL)
                """
            )
        if inspector.has_table("request_case_attachments") and inspector.has_table("request_cases"):
            connection.exec_driver_sql(
                """
                UPDATE request_case_attachments AS a
                SET tenant_code = rc.tenant_code,
                    region_code = rc.region_code
                FROM request_cases AS rc
                WHERE a.case_id = rc.id
                  AND (a.tenant_code IS NULL OR a.region_code IS NULL)
                """
            )
        for table_name in (
            "data_import_batches",
            "data_import_files",
            "data_import_rows",
            "survey_batches",
            # "survey_contractor_tasks",  # table removed
            "survey_cbf_base",
            "survey_cbf_result",
            "survey_cbf_jtcy_base",
            "survey_cbf_jtcy_result",
            "survey_fbf_base",
            "survey_fbf_result",
            "survey_cbdkxx_base",
            "survey_cbdkxx_result",
            "survey_dk_base",
            "survey_dk_result",
            "survey_change_records",
            "survey_change_diffs",
            "survey_household_restructures",
            "survey_household_restructure_members",
            "survey_household_tags",
            "survey_authorizations",
            "survey_attachments",
        ):
            if not inspector.has_table(table_name):
                continue
            columns = {column["name"] for column in inspector.get_columns(table_name)}
            candidates = [
                column_name
                for column_name in (
                    "region_code",
                    "cbfbm",
                    "source_cbfbm",
                    "fbfbm",
                    "source_fbfbm",
                    "dkbm",
                    "source_dkbm",
                    "target_cbfbm",
                    "new_cbfbm",
                    "from_cbfbm",
                    "to_cbfbm",
                )
                if column_name in columns
            ]
            source_expr = "COALESCE(" + ", ".join(candidates + ["'321324'"]) + ")"
            connection.exec_driver_sql(
                f"""
                UPDATE {table_name}
                SET tenant_code = COALESCE(tenant_code, LEFT({source_expr}, 6)),
                    region_code = COALESCE(region_code, LEFT({source_expr}, 14))
                WHERE tenant_code IS NULL OR region_code IS NULL
                """
            )

    for table_name in (
        "fbf",
        "cbht",
        "issuers",
        "request_cases",
        "request_case_participants",
        "request_case_attachments",
    ):
        _mark_scope_not_null(engine, table_name)
    for table_name in ("cbf", "cbf_jtcy"):
        if inspector.has_table(table_name):
            _mark_scope_not_null(engine, table_name)


def _upgrade_user_region_permissions(engine: Engine) -> None:
    """确保 user_region_permissions 表与索引存在。

    ⚠️ 按用户所属区域反推补种初始授权（下面的 INSERT）**只在首次建表时执行**。
    旧实现每次启动都跑，等于\"运维把这个用户的区域授权全删了 → 重启自动重建回来\"，
    与\"初始化不得冲掉运维数据\"的原则冲突。
    """
    inspector = inspect(engine)
    table_created = False
    if not inspector.has_table("user_region_permissions"):
        with engine.begin() as connection:
            connection.exec_driver_sql(
                """
                CREATE TABLE user_region_permissions (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    tenant_code VARCHAR(12) NOT NULL,
                    region_code VARCHAR(32) NOT NULL,
                    level VARCHAR(16) NOT NULL,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
                )
                """
            )
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX uq_user_region_permissions_user_region ON user_region_permissions(user_id, region_code)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX ix_user_region_permissions_user_id ON user_region_permissions(user_id)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX ix_user_region_permissions_tenant_code ON user_region_permissions(tenant_code)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX ix_user_region_permissions_region_code ON user_region_permissions(region_code)"
            )
        table_created = True
    with engine.begin() as connection:
        if table_created:
            connection.exec_driver_sql(
                """
                INSERT INTO user_region_permissions (user_id, tenant_code, region_code, level)
                SELECT u.id,
                       LEFT(r.code, 6),
                       r.code,
                       CASE LENGTH(r.code)
                           WHEN 6 THEN 'county'
                           WHEN 9 THEN 'town'
                           WHEN 12 THEN 'village'
                           WHEN 14 THEN 'group'
                           ELSE 'custom'
                       END
                FROM users AS u
                JOIN regions AS r ON r.id = u.region_id
                WHERE NOT EXISTS (
                    SELECT 1
                    FROM user_region_permissions AS p
                    WHERE p.user_id = u.id
                )
                """
            )
            # 唯一索引 uq_user_region_permissions_group_region 建之前，先合并同区域重复行。
            connection.exec_driver_sql(
                """
                DELETE FROM user_region_permissions AS p
                USING user_region_permissions AS kept
                WHERE p.level = 'group'
                  AND kept.level = 'group'
                  AND p.region_code = kept.region_code
                  AND kept.id < p.id
                """
            )
        connection.exec_driver_sql(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS uq_user_region_permissions_group_region
            ON user_region_permissions(region_code)
            WHERE level = 'group'
            """
        )


def _upgrade_import_trace_columns(engine: Engine) -> None:
    inspector = inspect(engine)
    trace_columns = [
        ("source_import_batch_id", "INTEGER"),
        ("source_import_file_id", "INTEGER"),
        ("source_import_row_id", "INTEGER"),
        ("last_import_batch_id", "INTEGER"),
        ("last_import_file_id", "INTEGER"),
        ("last_import_row_id", "INTEGER"),
        ("data_origin", "VARCHAR(32)"),
        ("imported_at", "TIMESTAMP WITH TIME ZONE"),
    ]
    with engine.begin() as connection:
        if inspector.has_table("data_import_batches"):
            batch_columns = {column["name"] for column in inspector.get_columns("data_import_batches")}
            if "linked_survey_batch_id" not in batch_columns:
                connection.exec_driver_sql("ALTER TABLE data_import_batches ADD COLUMN linked_survey_batch_id INTEGER")
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_data_import_batches_linked_survey_batch_id ON data_import_batches(linked_survey_batch_id)"
            )
        for table_name in ("cbf", "cbf_jtcy"):
            if not inspector.has_table(table_name):
                continue
            columns = {column["name"] for column in inspector.get_columns(table_name)}
            for column_name, column_type in trace_columns:
                if column_name not in columns:
                    connection.exec_driver_sql(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}")
            connection.exec_driver_sql(
                f"CREATE INDEX IF NOT EXISTS ix_{table_name}_source_import_batch_id ON {table_name}(source_import_batch_id)"
            )
            connection.exec_driver_sql(
                f"CREATE INDEX IF NOT EXISTS ix_{table_name}_source_import_file_id ON {table_name}(source_import_file_id)"
            )
            connection.exec_driver_sql(
                f"CREATE INDEX IF NOT EXISTS ix_{table_name}_last_import_batch_id ON {table_name}(last_import_batch_id)"
            )
            connection.exec_driver_sql(
                f"CREATE INDEX IF NOT EXISTS ix_{table_name}_last_import_file_id ON {table_name}(last_import_file_id)"
            )


def _create_index_if_columns_exist(connection, inspector, table_name: str, index_name: str, columns: tuple[str, ...], expression: str) -> None:
    if not inspector.has_table(table_name):
        return
    existing_columns = {column["name"] for column in inspector.get_columns(table_name)}
    if all(column in existing_columns for column in columns):
        connection.exec_driver_sql(f"CREATE INDEX IF NOT EXISTS {index_name} ON {table_name}({expression})")


def _upgrade_import_performance_indexes(engine: Engine) -> None:
    inspector = inspect(engine)
    index_specs = [
        ("data_import_rows", "ix_data_import_rows_batch_id_desc", ("import_batch_id", "id"), "import_batch_id, id DESC"),
        ("data_import_rows", "ix_data_import_rows_batch_status_id_desc", ("import_batch_id", "status", "id"), "import_batch_id, status, id DESC"),
        ("data_import_operations", "ix_data_import_operations_batch_id_desc", ("import_batch_id", "id"), "import_batch_id, id DESC"),
        ("survey_cbf_base", "ix_survey_cbf_base_batch_source_cbfbm", ("batch_id", "source_cbfbm"), "batch_id, source_cbfbm"),
        ("survey_cbf_result", "ix_survey_cbf_result_cbfbm_id", ("cbfbm", "id"), "cbfbm, id DESC"),
        (
            "survey_cbf_jtcy_base",
            "ix_survey_cbf_jtcy_base_batch_contractor_member",
            ("batch_id", "base_contractor_code", "base_member_id_no"),
            "batch_id, base_contractor_code, base_member_id_no",
        ),
        ("survey_cbf_jtcy_result", "ix_survey_cbf_jtcy_result_cbfbm_cyzjhm_id", ("cbfbm", "cyzjhm", "id"), "cbfbm, cyzjhm, id DESC"),
        ("survey_fbf_base", "ix_survey_fbf_base_batch_source_fbfbm", ("batch_id", "source_fbfbm"), "batch_id, source_fbfbm"),
        ("survey_fbf_result", "ix_survey_fbf_result_fbfbm_id", ("fbfbm", "id"), "fbfbm, id DESC"),
        ("survey_cbdkxx_base", "ix_survey_cbdkxx_base_batch_source_dkbm_cbfbm", ("batch_id", "source_dkbm", "cbfbm"), "batch_id, source_dkbm, cbfbm"),
        ("survey_cbdkxx_result", "ix_survey_cbdkxx_result_dkbm_cbfbm_id", ("dkbm", "cbfbm", "id"), "dkbm, cbfbm, id DESC"),
        ("survey_cbdkxx_result", "ix_survey_cbdkxx_result_fbfbm_cbfbm", ("fbfbm", "cbfbm"), "fbfbm, cbfbm"),
        ("survey_dk_base", "ix_survey_dk_base_batch_source_dkbm", ("batch_id", "source_dkbm"), "batch_id, source_dkbm"),
        # Removed: ix_survey_dk_result_base_id (base_id column removed from result table),
        ("survey_dk_result", "ix_survey_dk_result_dkbm_id", ("dkbm", "id"), "dkbm, id DESC"),
        ("survey_contractor_tasks" if inspector.has_table("survey_contractor_tasks") else None, "ix_survey_contractor_tasks_batch_cbfbm", ("batch_id", "cbfbm"), "batch_id, cbfbm"),
        ("survey_contractor_tasks" if inspector.has_table("survey_contractor_tasks") else None, "ix_survey_contractor_tasks_batch_status_cbfbm", ("batch_id", "task_status", "cbfbm"), "batch_id, task_status, cbfbm"),
        ("survey_contractor_tasks" if inspector.has_table("survey_contractor_tasks") else None, "ix_survey_contractor_tasks_batch_region_cbfbm", ("batch_id", "region_code", "cbfbm"), "batch_id, region_code, cbfbm"),
    ]
    with engine.begin() as connection:
        for table_name, index_name, columns, expression in index_specs:
            _create_index_if_columns_exist(connection, inspector, table_name, index_name, columns, expression)


def _upgrade_survey_search_indexes(engine: Engine) -> None:
    if engine.dialect.name != "postgresql":
        return
    inspector = inspect(engine)
    index_specs = [
        ("survey_contractor_tasks" if inspector.has_table("survey_contractor_tasks") else None, "ix_survey_contractor_tasks_cbfbm_trgm", ("cbfbm",), "cbfbm"),
        ("survey_contractor_tasks" if inspector.has_table("survey_contractor_tasks") else None, "ix_survey_contractor_tasks_cbfmc_trgm", ("cbfmc",), "cbfmc"),
        ("survey_fbf_result", "ix_survey_fbf_result_fbfbm_trgm", ("fbfbm",), "fbfbm"),
        ("survey_fbf_result", "ix_survey_fbf_result_fbfmc_trgm", ("fbfmc",), "fbfmc"),
        ("survey_fbf_result", "ix_survey_fbf_result_fbffzrxm_trgm", ("fbffzrxm",), "fbffzrxm"),
    ]
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS pg_trgm")
        for table_name, index_name, columns, column_name in index_specs:
            if not inspector.has_table(table_name):
                continue
            existing_columns = {column["name"] for column in inspector.get_columns(table_name)}
            if all(column in existing_columns for column in columns):
                connection.exec_driver_sql(
                    f"CREATE INDEX IF NOT EXISTS {index_name} ON {table_name} USING GIN ({column_name} gin_trgm_ops)"
                )


def _upgrade_survey_dk_postgis_geometry(engine: Engine) -> None:
    inspector = inspect(engine)
    target_tables = ("survey_dk_base", "survey_dk_result")
    if not any(inspector.has_table(table_name) for table_name in target_tables):
        return

    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS postgis")
        connection.exec_driver_sql(
            f"""
            CREATE OR REPLACE FUNCTION public.survey_dk_json_to_geom(input_geometry json)
            RETURNS public.geometry AS $$
            BEGIN
                IF input_geometry IS NULL THEN
                    RETURN NULL;
                END IF;
                RETURN ST_Multi(ST_SetSRID(ST_GeomFromGeoJSON(input_geometry::text), {TARGET_SRID}));
            EXCEPTION WHEN OTHERS THEN
                RETURN NULL;
            END;
            $$ LANGUAGE plpgsql IMMUTABLE;
            """
        )

        for table_name in target_tables:
            if not inspector.has_table(table_name):
                continue
            columns = {column["name"] for column in inspector.get_columns(table_name)}
            _add_column_if_missing(
                connection, columns, table_name, "geom", f"public.geometry(MultiPolygon, {TARGET_SRID})"
            )
            if "geometry" in columns:
                if table_name == "survey_dk_result":
                    connection.exec_driver_sql("DROP VIEW IF EXISTS public.survey_dk_result_geoserver")
                connection.exec_driver_sql(
                    f"""
                    UPDATE {table_name}
                    SET geom = public.survey_dk_json_to_geom(geometry)
                    WHERE geom IS NULL
                      AND geometry IS NOT NULL
                    """
                )
                connection.exec_driver_sql(f"DROP TRIGGER IF EXISTS trg_sync_{table_name}_geom ON {table_name}")
                connection.exec_driver_sql(f"ALTER TABLE {table_name} DROP COLUMN geometry")
            connection.exec_driver_sql(
                f"""
                CREATE INDEX IF NOT EXISTS ix_{table_name}_geom_gist
                ON {table_name}
                USING GIST (geom)
                WHERE geom IS NOT NULL
                """
            )
            connection.exec_driver_sql(f"ANALYZE {table_name}")

        connection.exec_driver_sql("DROP FUNCTION IF EXISTS public.sync_survey_dk_geom()")
        connection.exec_driver_sql("DROP FUNCTION IF EXISTS public.survey_dk_json_to_geom(json)")


def _upgrade_contractor_group_region(engine: Engine) -> None:
    inspector = inspect(engine)
    target_tables = ("cbf", "survey_cbf_base", "survey_cbf_result")
    with engine.begin() as connection:
        for table_name in target_tables:
            if not inspector.has_table(table_name):
                continue
            columns = {column["name"] for column in inspector.get_columns(table_name)}
            _add_column_if_missing(connection, columns, table_name, "group_region_code", "VARCHAR(32)")
            _add_column_if_missing(connection, columns, table_name, "group_region_name", "VARCHAR(120)")
            connection.exec_driver_sql(
                f"CREATE INDEX IF NOT EXISTS ix_{table_name}_group_region_code ON {table_name}(group_region_code)"
            )
        if inspector.has_table("cbf"):
            connection.exec_driver_sql(
                "UPDATE cbf SET group_region_code = COALESCE(group_region_code, LEFT(cbfbm, 14)) WHERE group_region_code IS NULL"
            )
        if inspector.has_table("survey_cbf_base"):
            connection.exec_driver_sql(
                "UPDATE survey_cbf_base SET group_region_code = COALESCE(group_region_code, LEFT(cbfbm, 14)) WHERE group_region_code IS NULL"
            )
        if inspector.has_table("survey_cbf_result"):
            connection.exec_driver_sql(
                "UPDATE survey_cbf_result SET group_region_code = COALESCE(group_region_code, LEFT(cbfbm, 14)) WHERE group_region_code IS NULL"
            )


def _cleanup_pseudo_group_regions(engine: Engine) -> None:
    """删除「村级发包方被误建为组」的区域行（幂等）。

    发包方编码 fbfbm 前 14 位以 00 结尾是**村级**发包方（末两位组号 00 保留
    表示村级集体经济组织），旧版 ``sync_regions_from_business_codes`` 把它建成
    level=group 的区域行：与村节点（12 位码补零后）在导出权属单位代码表时
    撞成同一个 14 位码，表现为每个村民委员会出现两行且名称不同
    （2026-11-11 扎鲁特旗巨日合数据实锤）。写入侧已改为跳过（init_db），这里
    清理存量：只删无 users/issuers 引用的伪组行；有引用的保留（导出侧
    ``build_qs_rows_from_regions`` 会按 classify 排除，不再外溢）。
    """
    inspector = inspect(engine)
    if not inspector.has_table("regions"):
        return
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            DELETE FROM regions g
            WHERE g.level = 'group'
              AND g.code ~ '^\\d{12}00$'
              AND NOT EXISTS (SELECT 1 FROM users u WHERE u.region_id = g.id)
              AND NOT EXISTS (SELECT 1 FROM issuers i WHERE i.region_id = g.id)
            """
        )


def _backfill_contractor_group_region_name(engine: Engine) -> None:
    """按 regions.full_name 回填 group_region_name（幂等）。

    `_upgrade_contractor_group_region()` 只回填了 group_region_code，漏了名称，
    使 `group_region_name` 全表为空；前端会把这个"空名称 + 有编码"的组合
    自动填充后比对，误判为"已修改"并高亮，保存时还会把 14 位编码写进名称字段。
    这里按 code 精确回填，与导入路径 `resolve_group_region()` 取 full_name 保持一致。

    依赖：必须排在 `_upgrade_regions()` 之后（regions 表要先存在）。
    """
    inspector = inspect(engine)
    if not inspector.has_table("regions"):
        return
    with engine.begin() as connection:
        for table_name in ("survey_cbf_result", "survey_cbf_base", "cbf"):
            if not inspector.has_table(table_name):
                continue
            columns = {column["name"] for column in inspector.get_columns(table_name)}
            if not {"group_region_code", "group_region_name"}.issubset(columns):
                continue
            connection.exec_driver_sql(
                f"""
                UPDATE {table_name} t
                SET group_region_name = g.full_name
                FROM regions g
                WHERE g.code = t.group_region_code
                  AND COALESCE(t.group_region_name, '') = ''
                  AND COALESCE(g.full_name, '') <> ''
                """
            )


def _backfill_change_diff_scope(engine: Engine) -> None:
    """把 survey_change_diffs 的 tenant_code / region_code 对齐到所属承包方结果（幂等）。

    `survey_change_diffs` 没有业务编码列，before_flush 无法推导区域，只能退化成
    "当前用户的 region.code"。历史数据因此写进了 6 位县码，与统一口径（14 位村组码）
    不一致：授权到镇/村/组时这些差异行会被区域过滤掉，界面上看不到变更明细。
    这里按 contractor_uid 关联 survey_cbf_result 回填，与写入路径 `_rebuild_diffs`
    的口径（`group_region_code or region_code`）保持一致。

    依赖：必须在 `_upgrade_tenant_scope_columns()` 之后（两列要先存在）。
    """
    inspector = inspect(engine)
    if not inspector.has_table("survey_change_diffs"):
        return
    source_table = next(
        (
            name
            for name in ("survey_cbf_result", "cbf")
            if inspector.has_table(name)
            and {"contractor_uid", "region_code"}.issubset(
                {column["name"] for column in inspector.get_columns(name)}
            )
        ),
        None,
    )
    if source_table is None:
        return
    diff_columns = {column["name"] for column in inspector.get_columns("survey_change_diffs")}
    if not {"tenant_code", "region_code"}.issubset(diff_columns):
        return
    source_columns = {column["name"] for column in inspector.get_columns(source_table)}
    if "group_region_code" not in source_columns:
        return
    with engine.begin() as connection:
        connection.exec_driver_sql(
            f"""
            UPDATE survey_change_diffs d
            SET region_code = COALESCE(NULLIF(r.group_region_code, ''), r.region_code),
                tenant_code = COALESCE(r.tenant_code, d.tenant_code)
            FROM {source_table} r
            WHERE r.contractor_uid = d.contractor_uid
              AND COALESCE(NULLIF(r.group_region_code, ''), r.region_code) IS NOT NULL
              AND (
                    d.region_code IS DISTINCT FROM COALESCE(NULLIF(r.group_region_code, ''), r.region_code)
                 OR COALESCE(d.tenant_code, '') <> COALESCE(r.tenant_code, '')
              )
            """
        )


# survey_change_diffs.field_label 的历史乱码回填。
#
# 早期版本的源码中文字面量在保存时损坏成了 mojibake（UTF-8 字节被按 GBK 解码后
# 又存成 UTF-8），这些标签直接显示在变更明细界面上。源码字面量已修复，库里已有的
# 历史行需要一次性回填。这里刻意不在代码里写乱码字面量：
#   - field_name 能唯一决定标签的，直接按 field_name 对齐；
#   - 一个 field_name 对应多个标签的（parcel_relation），按"可逆解码结果"落回
#     白名单里的那一个值，绝不凭猜测改写。
_CHANGE_DIFF_FIELD_LABELS: dict[str, str] = {
    "cybzsm": "成员备注说明",
    "gsjs": "公示记事",
    "is_deceased": "是否死亡",
    "is_five_guarantees": "是否五保",
    "is_urban_settled": "是否进城落户",
}

_CHANGE_DIFF_MULTI_LABELS: dict[str, set[str]] = {
    "parcel_relation": {"新增地块关联", "移除地块关联"},
}


def _repair_mojibake_label(value: str, allowed: set[str]) -> str | None:
    """链式 `gbk -> utf-8` 还原；仅当结果命中白名单时返回（避免误改正常中文）。"""
    current = value
    for _ in range(4):
        decoded: str | None = None
        for encoding in ("gb18030", "gbk"):
            try:
                decoded = current.encode(encoding).decode("utf-8")
                break
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
        if not decoded or decoded == current:
            return None
        current = decoded
        if current in allowed:
            return current
    return None


def _backfill_change_diff_field_label(engine: Engine) -> None:
    """把 survey_change_diffs 中历史乱码 field_label 还原成正确中文（幂等）。

    只改写"当前值确实需要变"的行，正常中文标签不受影响；重复执行无副作用。
    """
    inspector = inspect(engine)
    if not inspector.has_table("survey_change_diffs"):
        return
    columns = {column["name"] for column in inspector.get_columns("survey_change_diffs")}
    if not {"field_name", "field_label"}.issubset(columns):
        return
    with engine.begin() as connection:
        rows = connection.exec_driver_sql(
            "SELECT DISTINCT field_name, field_label FROM survey_change_diffs"
        ).fetchall()
        for field_name, field_label in rows:
            if not field_label:
                continue
            correct = _CHANGE_DIFF_FIELD_LABELS.get(field_name)
            if correct is None:
                allowed = _CHANGE_DIFF_MULTI_LABELS.get(field_name)
                correct = _repair_mojibake_label(field_label, allowed) if allowed else None
            if not correct or correct == field_label:
                continue
            connection.exec_driver_sql(
                "UPDATE survey_change_diffs SET field_label = %s "
                "WHERE field_name = %s AND field_label = %s",
                (correct, field_name, field_label),
            )


def _migrate_legacy_cbf_tables_to_survey(engine: Engine) -> None:
    inspector = inspect(engine)
    if not inspector.has_table("cbf"):
        if inspector.has_table("cbf_jtcy"):
            with engine.begin() as connection:
                connection.exec_driver_sql("DROP TABLE IF EXISTS cbf_jtcy")
        return
    if not inspector.has_table("survey_batches") or not inspector.has_table("survey_cbf_base") or not inspector.has_table("survey_cbf_result"):
        return

    uuid_expr = (
        "LOWER(SUBSTR(MD5(%s), 1, 8) || '-' || SUBSTR(MD5(%s), 9, 4) || '-' || "
        "SUBSTR(MD5(%s), 13, 4) || '-' || SUBSTR(MD5(%s), 17, 4) || '-' || SUBSTR(MD5(%s), 21, 12))"
    )
    with engine.begin() as connection:
        batch_id = connection.exec_driver_sql("SELECT id FROM survey_batches WHERE batch_no = 'SURLEGACYCBF'").scalar()
        if batch_id is None:
            batch_id = connection.exec_driver_sql(
                """
                INSERT INTO survey_batches (
                    tenant_code, region_code, batch_no, batch_name, region_name, survey_type, status, started_at, created_at, updated_at, remark
                )
                SELECT
                    COALESCE(MIN(tenant_code), LEFT(MIN(cbfbm), 6), '321324'),
                    COALESCE(MIN(region_code), LEFT(MIN(cbfbm), 12), '321324'),
                    'SURLEGACYCBF',
                    '承包方历史数据迁移批次',
                    '历史迁移',
                    'legacy_import',
                    'active',
                    NOW(),
                    NOW(),
                    NOW(),
                    '由 cbf/cbf_jtcy 迁移生成'
                FROM cbf
                RETURNING id
                """
            ).scalar()
        if batch_id is None:
            connection.exec_driver_sql("DROP TABLE IF EXISTS cbf_jtcy")
            connection.exec_driver_sql("DROP TABLE IF EXISTS cbf")
            return

        contractor_uid_expr = uuid_expr % tuple([f"'survey:' || {batch_id} || ':cbf:' || c.cbfbm"] * 5)
        connection.exec_driver_sql(
            f"""
            INSERT INTO survey_cbf_base (
                tenant_code, region_code, batch_id, contractor_uid, source_cbfbm, cbfbm, cbflx, cbfmc,
                cbfzjlx, cbfzjhm, cbfdz, yzbm, lxdh, cbfcysl, cbfdcrq, cbfdcy, cbfdcjs,
                gsjs, gsjsr, gsshrq, gsshr, group_region_code, group_region_name,
                source_import_batch_id, source_import_row_id, last_import_batch_id, last_import_row_id,
                initialized_from_table, initialized_from_key, initialized_at, snapshot_at, created_at, updated_at
            )
            SELECT
                c.tenant_code, c.region_code, {batch_id}, {contractor_uid_expr}, c.cbfbm, c.cbfbm, c.cbflx, c.cbfmc,
                c.cbfzjlx, c.cbfzjhm, c.cbfdz, c.yzbm, c.lxdh, c.cbfcysl, c.cbfdcrq, c.cbfdcy, c.cbfdcjs,
                c.gsjs, c.gsjsr, c.gsshrq, c.gsshr, c.group_region_code, c.group_region_name,
                c.source_import_batch_id, c.source_import_row_id, c.last_import_batch_id, c.last_import_row_id,
                'cbf', c.cbfbm, COALESCE(c.imported_at, NOW()), NOW(), NOW(), NOW()
            FROM cbf AS c
            WHERE NOT EXISTS (
                SELECT 1 FROM survey_cbf_base AS b
                WHERE b.batch_id = {batch_id} AND b.source_cbfbm = c.cbfbm
            )
            """
        )
        connection.exec_driver_sql(
            f"""
            INSERT INTO survey_cbf_result (
                tenant_code, region_code, contractor_uid, base_id, cbfbm, cbflx, cbfmc,
                cbfzjlx, cbfzjhm, cbfdz, yzbm, lxdh, cbfcysl, cbfdcrq, cbfdcy, cbfdcjs,
                gsjs, gsjsr, gsshrq, gsshr, group_region_code, group_region_name,
                survey_status, result_status, is_changed, change_type,
                source_import_batch_id, source_import_row_id, last_import_batch_id, last_import_row_id,
                initialized_from_base_id, initialized_at, created_at, updated_at
            )
            SELECT
                b.tenant_code, b.region_code, b.contractor_uid, b.id, b.cbfbm, b.cbflx, b.cbfmc,
                b.cbfzjlx, b.cbfzjhm, b.cbfdz, b.yzbm, b.lxdh, b.cbfcysl, b.cbfdcrq, b.cbfdcy, b.cbfdcjs,
                b.gsjs, b.gsjsr, b.gsshrq, b.gsshr, b.group_region_code, b.group_region_name,
                'not_surveyed', 'normal', FALSE, 'none',
                b.source_import_batch_id, b.source_import_row_id, b.last_import_batch_id, b.last_import_row_id,
                b.id, b.initialized_at, NOW(), NOW()
            FROM survey_cbf_base AS b
            WHERE b.batch_id = {batch_id}
              AND NOT EXISTS (
                  SELECT 1 FROM survey_cbf_result AS r
                  WHERE r.base_id = b.id
              )
            """
        )
        # survey_contractor_tasks removed - task fields now in survey_cbf_base
        # Legacy migration no longer inserts into survey_contractor_tasks
        if inspector.has_table("cbf_jtcy") and inspector.has_table("survey_cbf_jtcy_base") and inspector.has_table("survey_cbf_jtcy_result"):
            member_uid_expr = uuid_expr % tuple([f"'survey:' || {batch_id} || ':member:' || m.cbfbm || ':' || m.cyzjhm"] * 5)
            connection.exec_driver_sql(
                f"""
                INSERT INTO survey_cbf_jtcy_base (
                    tenant_code, region_code, batch_id, contractor_uid, member_uid, base_contractor_code, base_member_id_no,
                    cbfbm, cyxm, cyzjlx, cyzjhm, cyxb, yhzgx, cybz, sfgyr, cybzsm,
                    source_import_batch_id, source_import_row_id, last_import_batch_id, last_import_row_id,
                    initialized_from_table, initialized_from_key, initialized_at, snapshot_at, created_at, updated_at
                )
                SELECT
                    COALESCE(m.tenant_code, b.tenant_code), COALESCE(m.region_code, b.region_code),
                    {batch_id}, b.contractor_uid, {member_uid_expr}, m.cbfbm, m.cyzjhm,
                    m.cbfbm, m.cyxm, m.cyzjlx, m.cyzjhm, m.cyxb, m.yhzgx, m.cybz, m.sfgyr, m.cybzsm,
                    m.source_import_batch_id, m.source_import_row_id, m.last_import_batch_id, m.last_import_row_id,
                    'cbf_jtcy', m.cbfbm || ':' || m.cyzjhm, COALESCE(m.imported_at, NOW()), NOW(), NOW(), NOW()
                FROM cbf_jtcy AS m
                JOIN survey_cbf_base AS b ON b.batch_id = {batch_id} AND b.source_cbfbm = m.cbfbm
                WHERE NOT EXISTS (
                    SELECT 1 FROM survey_cbf_jtcy_base AS mb
                    WHERE mb.batch_id = {batch_id}
                      AND mb.base_contractor_code = m.cbfbm
                      AND mb.base_member_id_no = m.cyzjhm
                )
                """
            )
            connection.exec_driver_sql(
                f"""
                INSERT INTO survey_cbf_jtcy_result (
                    tenant_code, region_code, contractor_uid, member_uid, base_id,
                    cbfbm, cyxm, cyzjlx, cyzjhm, cyxb, yhzgx, cybz, sfgyr, cybzsm,
                    member_result_status, survey_status, is_changed, is_household_head,
                    is_urban_settled, is_married_out_woman, is_deceased, is_five_guarantees,
                    source_import_batch_id, source_import_row_id, last_import_batch_id, last_import_row_id,
                    initialized_from_base_id, initialized_at, created_at, updated_at
                )
                SELECT
                    mb.tenant_code, mb.region_code, mb.contractor_uid, mb.member_uid, mb.id,
                    mb.cbfbm, mb.cyxm, mb.cyzjlx, mb.cyzjhm, mb.cyxb, mb.yhzgx, mb.cybz, mb.sfgyr, mb.cybzsm,
                    'normal', 'not_surveyed', FALSE,
                    CASE WHEN mb.yhzgx = '02' THEN TRUE ELSE FALSE END,
                    FALSE, FALSE, FALSE, FALSE,
                    mb.source_import_batch_id, mb.source_import_row_id, mb.last_import_batch_id, mb.last_import_row_id,
                    mb.id, mb.initialized_at, NOW(), NOW()
                FROM survey_cbf_jtcy_base AS mb
                WHERE mb.batch_id = {batch_id}
                  AND NOT EXISTS (
                      SELECT 1 FROM survey_cbf_jtcy_result AS mr
                      WHERE mr.base_id = mb.id
                  )
                """
            )
        connection.exec_driver_sql("DROP TABLE IF EXISTS cbf_jtcy")
        connection.exec_driver_sql("DROP TABLE IF EXISTS cbf")


def _drop_survey_result_batch_ids(engine: Engine) -> None:
    inspector = inspect(engine)
    result_tables = (
        "survey_cbf_result",
        "survey_cbf_jtcy_result",
        "survey_fbf_result",
        "survey_cbdkxx_result",
        "survey_dk_result",
    )
    existing_tables = [table_name for table_name in result_tables if inspector.has_table(table_name)]
    if not existing_tables:
        return
    # Pre-compute columns BEFORE the transaction to avoid deadlock with inspector
    table_columns = {}
    for table_name in existing_tables:
        table_columns[table_name] = {column["name"] for column in inspector.get_columns(table_name)}
    with engine.begin() as connection:
        legacy_indexes = (
            "ix_survey_cbf_result_batch_id",
            "ix_survey_cbf_result_batch_base_id",
            "ix_survey_cbf_jtcy_result_batch_id",
            "ix_survey_cbf_jtcy_result_batch_base_id",
            "ix_survey_fbf_result_batch_id",
            "ix_survey_fbf_result_batch_base_id",
            "ix_survey_fbf_result_batch_fbfbm",
            "ix_survey_cbdkxx_result_batch_id",
            "ix_survey_cbdkxx_result_batch_base_id",
            "ix_survey_cbdkxx_result_batch_fbfbm_cbfbm",
            "ix_survey_dk_result_batch_id",
            "ix_survey_dk_result_batch_base_id",
        )
        for index_name in legacy_indexes:
            connection.exec_driver_sql(f"DROP INDEX IF EXISTS {index_name}")
        for table_name in existing_tables:
            columns = table_columns[table_name]
            if "batch_id" in columns:
                connection.exec_driver_sql(f"ALTER TABLE {table_name} DROP COLUMN IF EXISTS batch_id")
        if "survey_cbf_result" in existing_tables:
            connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_survey_cbf_result_cbfbm_id ON survey_cbf_result(cbfbm, id DESC)")
        if "survey_cbf_jtcy_result" in existing_tables:
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_survey_cbf_jtcy_result_cbfbm_cyzjhm_id ON survey_cbf_jtcy_result(cbfbm, cyzjhm, id DESC)"
            )
        if "survey_fbf_result" in existing_tables:
            connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_survey_fbf_result_fbfbm_id ON survey_fbf_result(fbfbm, id DESC)")
        if "survey_cbdkxx_result" in existing_tables:
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_survey_cbdkxx_result_dkbm_cbfbm_id ON survey_cbdkxx_result(dkbm, cbfbm, id DESC)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_survey_cbdkxx_result_fbfbm_cbfbm ON survey_cbdkxx_result(fbfbm, cbfbm)"
            )
        if "survey_dk_result" in existing_tables:
            connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_survey_dk_result_dkbm_id ON survey_dk_result(dkbm, id DESC)")


def _upgrade_survey_phase2(engine: Engine) -> None:
    inspector = inspect(engine)
    target_columns = [
        ("generated_request_id", "INTEGER"),
        ("generated_request_no", "VARCHAR(64)"),
        ("generated_request_at", "TIMESTAMP WITH TIME ZONE"),
    ]
    with engine.begin() as connection:
        for table_name in ("survey_cbf_result", "survey_change_records"):
            if not inspector.has_table(table_name):
                continue
            columns = {column["name"] for column in inspector.get_columns(table_name)}
            for column_name, column_type in target_columns:
                if column_name not in columns:
                    connection.exec_driver_sql(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}")
            connection.exec_driver_sql(
                f"CREATE INDEX IF NOT EXISTS ix_{table_name}_generated_request_id ON {table_name}(generated_request_id)"
            )


def _upgrade_map_layers(engine: Engine) -> None:
    inspector = inspect(engine)
    if inspector.has_table("map_layers"):
        columns = {column["name"] for column in inspector.get_columns("map_layers")}
        statements: list[str] = []
        if "service_config" not in columns:
            statements.append("ALTER TABLE map_layers ADD COLUMN service_config TEXT")

        with engine.begin() as connection:
            for statement in statements:
                connection.exec_driver_sql(statement)
            connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_map_layers_key ON map_layers(key)")
            connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_map_layers_category ON map_layers(category)")
        return

    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE map_layers (
                id SERIAL PRIMARY KEY,
                name VARCHAR(120) NOT NULL,
                key VARCHAR(64) NOT NULL UNIQUE,
                layer_type VARCHAR(32) NOT NULL,
                category VARCHAR(16) NOT NULL,
                group_name VARCHAR(64),
                service_config TEXT,
                service_url TEXT NOT NULL,
                projection VARCHAR(32),
                default_visible BOOLEAN NOT NULL DEFAULT FALSE,
                is_default BOOLEAN NOT NULL DEFAULT FALSE,
                sort_order INTEGER NOT NULL DEFAULT 0,
                enabled BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
            )
            """
        )
        connection.exec_driver_sql("CREATE INDEX ix_map_layers_key ON map_layers(key)")
        connection.exec_driver_sql("CREATE INDEX ix_map_layers_category ON map_layers(category)")


def _upgrade_tenants(engine: Engine) -> None:
    inspector = inspect(engine)
    if inspector.has_table("tenants"):
        return

    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE tenants (
                code VARCHAR(12) PRIMARY KEY,
                name VARCHAR(100) NOT NULL,
                region_code VARCHAR(32) UNIQUE,
                status VARCHAR(32) NOT NULL DEFAULT 'active',
                description TEXT,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
            )
            """
        )
        connection.exec_driver_sql("CREATE INDEX ix_tenants_code ON tenants(code)")
        connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_tenants_region_code ON tenants(region_code)")


def _upgrade_regions(engine: Engine) -> None:
    inspector = inspect(engine)
    if not inspector.has_table("regions"):
        return

    columns = {column["name"] for column in inspector.get_columns("regions")}
    statements: list[str] = []
    if "tenant_code" not in columns:
        statements.append("ALTER TABLE regions ADD COLUMN tenant_code VARCHAR(12)")
    if "status" not in columns:
        statements.append("ALTER TABLE regions ADD COLUMN status VARCHAR(32) NOT NULL DEFAULT 'active'")
    if "sort_order" not in columns:
        statements.append("ALTER TABLE regions ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")
    if "remark" not in columns:
        statements.append("ALTER TABLE regions ADD COLUMN remark TEXT")
    if "qs_full_name" not in columns:
        statements.append("ALTER TABLE regions ADD COLUMN qs_full_name VARCHAR(255)")

    with engine.begin() as connection:
        for statement in statements:
            connection.exec_driver_sql(statement)
        connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_regions_tenant_code ON regions(tenant_code)")
        connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_regions_status ON regions(status)")
        connection.exec_driver_sql(
            """
            UPDATE regions
            SET tenant_code = CASE
                WHEN level = 'county' THEN LEFT(code, 6)
                WHEN level IN ('town', 'village') THEN LEFT(code, 6)
                ELSE tenant_code
            END
            WHERE tenant_code IS NULL
            """
        )
        # qs_full_name 回填：本列引入前 regions.name 对县/镇/村存的就是代码表
        # 全名（qs 导入覆盖过），直接取 name；排除「<码> 县域/镇级区域」等
        # 占位名。组级行不回填（村级发包方伪组行待清理，真组行 name 是组名
        # 而非代码表全名）。幂等：后续 qs 导入写入的值非空，不会被覆盖。
        # ⛔ psycopg exec_driver_sql 里 % 必须写成 %%（占位符转义）。
        connection.exec_driver_sql(
            """
            UPDATE regions
            SET qs_full_name = name
            WHERE qs_full_name IS NULL
              AND level IN ('county', 'town', 'village')
              AND name NOT LIKE '%%' || code || ' %%'
              AND name NOT LIKE '%%级区域'
              AND name NOT LIKE '%%县域'
            """
        )


def _upgrade_users(engine: Engine) -> None:
    inspector = inspect(engine)
    if not inspector.has_table("users"):
        return

    columns = {column["name"] for column in inspector.get_columns("users")}
    statements: list[str] = []
    if "tenant_code" not in columns:
        statements.append("ALTER TABLE users ADD COLUMN tenant_code VARCHAR(12)")
    if "current_survey_batch_id" not in columns:
        statements.append("ALTER TABLE users ADD COLUMN current_survey_batch_id INTEGER")
    # 全新库允许先只建 admin、暂不初始化区域（region_id 为空），
    # 老库这里幂等地去掉 NOT NULL 约束。
    region_column = next((c for c in inspector.get_columns("users") if c["name"] == "region_id"), None)
    drop_region_not_null = bool(region_column) and not region_column.get("nullable", True)

    with engine.begin() as connection:
        for statement in statements:
            connection.exec_driver_sql(statement)
        if drop_region_not_null:
            connection.exec_driver_sql("ALTER TABLE users ALTER COLUMN region_id DROP NOT NULL")
        connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_users_tenant_code ON users(tenant_code)")
        # ⛔ 回填前先补县级租户：业务导入（sync_regions_from_business_codes）建的
        # 县级区域在导入会话内可能还没有对应 tenants 行，直接回填 users.tenant_code
        # 会撞 fk_users_tenant_code_tenants 外键，后端启动直接失败（2026-12-12 部署机实锤）。
        connection.exec_driver_sql(
            """
            INSERT INTO tenants (code, name, region_code, status)
            SELECT LEFT(r.code, 6), r.name, r.code, 'active'
            FROM regions AS r
            WHERE r.level = 'county'
              AND NOT EXISTS (SELECT 1 FROM tenants AS t WHERE t.code = LEFT(r.code, 6))
            """
        )
        # ⛔ 回填只认县级及以下：省（150000）/市（150500）节点不建租户（tenants 只按
        # 县级建，ensure_tenants 同口径）。所属区域落在省/市的用户保持 tenant_code=NULL
        # （NULL 不参与外键校验），照旧回填成省/市码会必然违约。
        connection.exec_driver_sql(
            """
            UPDATE users AS u
            SET tenant_code = LEFT(r.code, 6)
            FROM regions AS r
            WHERE u.region_id = r.id
              AND u.tenant_code IS NULL
              AND r.level IN ('county', 'town', 'village', 'group')
              AND EXISTS (SELECT 1 FROM tenants AS t WHERE t.code = LEFT(r.code, 6))
            """
        )


def _upgrade_request_cases(engine: Engine) -> None:
    inspector = inspect(engine)
    if not inspector.has_table("request_cases"):
        return

    columns = {column["name"] for column in inspector.get_columns("request_cases")}
    alter_statements: list[str] = []

    if "request_title" not in columns:
        alter_statements.append("ALTER TABLE request_cases ADD COLUMN request_title VARCHAR(120)")
    if "issuer_code" not in columns:
        alter_statements.append("ALTER TABLE request_cases ADD COLUMN issuer_code VARCHAR(14)")
    if "issuer_name" not in columns:
        alter_statements.append("ALTER TABLE request_cases ADD COLUMN issuer_name VARCHAR(50)")
    if "tenant_code" not in columns:
        alter_statements.append("ALTER TABLE request_cases ADD COLUMN tenant_code VARCHAR(12)")
    if "region_code" not in columns:
        alter_statements.append("ALTER TABLE request_cases ADD COLUMN region_code VARCHAR(16)")
    if "contractor_code" not in columns:
        alter_statements.append("ALTER TABLE request_cases ADD COLUMN contractor_code VARCHAR(18)")
    if "contract_code" not in columns:
        alter_statements.append("ALTER TABLE request_cases ADD COLUMN contract_code VARCHAR(19)")
    if "workflow_state" not in columns:
        alter_statements.append("ALTER TABLE request_cases ADD COLUMN workflow_state TEXT")
    if "workflow_code" not in columns:
        alter_statements.append("ALTER TABLE request_cases ADD COLUMN workflow_code VARCHAR(32)")
    if "workflow_version_id" not in columns:
        alter_statements.append("ALTER TABLE request_cases ADD COLUMN workflow_version_id INTEGER")
    if "workflow_version_no" not in columns:
        alter_statements.append("ALTER TABLE request_cases ADD COLUMN workflow_version_no VARCHAR(16)")
    if "submitted_at" not in columns:
        alter_statements.append("ALTER TABLE request_cases ADD COLUMN submitted_at TIMESTAMP")
    if "completed_at" not in columns:
        alter_statements.append("ALTER TABLE request_cases ADD COLUMN completed_at TIMESTAMP")

    with engine.begin() as connection:
        for statement in alter_statements:
            connection.exec_driver_sql(statement)
        connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_request_cases_tenant_code ON request_cases(tenant_code)")
        connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_request_cases_region_code ON request_cases(region_code)")
        connection.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_request_cases_workflow_version_id ON request_cases(workflow_version_id)"
        )

        connection.exec_driver_sql("ALTER TABLE request_cases ALTER COLUMN issuer_id DROP NOT NULL")
        connection.exec_driver_sql(
            """
            UPDATE request_cases AS rc
            SET issuer_code = i.code,
                issuer_name = i.name
            FROM issuers AS i
            WHERE rc.issuer_id = i.id
              AND (rc.issuer_code IS NULL OR rc.issuer_name IS NULL)
            """
        )
        connection.exec_driver_sql(
            """
            UPDATE request_cases
            SET request_title = request_type || '-' || contractor_name
            WHERE request_title IS NULL
            """
        )
        connection.exec_driver_sql(
            """
            UPDATE request_cases
            SET workflow_code = 'rural_contract'
            WHERE workflow_code IS NULL
            """
        )
        connection.exec_driver_sql("ALTER TABLE request_cases ALTER COLUMN workflow_code TYPE VARCHAR(64)")
        connection.exec_driver_sql(
            """
            UPDATE request_cases
            SET tenant_code = LEFT(COALESCE(issuer_code, contractor_code, contract_code), 6)
            WHERE tenant_code IS NULL
              AND COALESCE(issuer_code, contractor_code, contract_code) IS NOT NULL
            """
        )
        connection.exec_driver_sql(
            """
            UPDATE request_cases
            SET region_code = LEFT(COALESCE(issuer_code, contractor_code), 12)
            WHERE region_code IS NULL
              AND COALESCE(issuer_code, contractor_code) IS NOT NULL
            """
        )


def _upgrade_request_case_participants(engine: Engine) -> None:
    inspector = inspect(engine)
    if not inspector.has_table("request_case_participants"):
        with engine.begin() as connection:
            connection.exec_driver_sql(
                """
                CREATE TABLE request_case_participants (
                    id SERIAL PRIMARY KEY,
                    case_id INTEGER NOT NULL REFERENCES request_cases(id),
                    user_id INTEGER NOT NULL REFERENCES users(id),
                    tenant_code VARCHAR(12),
                    action VARCHAR(32) NOT NULL,
                    step_name VARCHAR(64),
                    comment TEXT,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
                )
                """
            )
            connection.exec_driver_sql(
                "CREATE INDEX ix_request_case_participants_case_id ON request_case_participants(case_id)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX ix_request_case_participants_user_id ON request_case_participants(user_id)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX ix_request_case_participants_tenant_code ON request_case_participants(tenant_code)"
            )
        return

    columns = {column["name"] for column in inspector.get_columns("request_case_participants")}
    statements: list[str] = []
    if "tenant_code" not in columns:
        statements.append("ALTER TABLE request_case_participants ADD COLUMN tenant_code VARCHAR(12)")

    with engine.begin() as connection:
        for statement in statements:
            connection.exec_driver_sql(statement)
        connection.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_request_case_participants_tenant_code ON request_case_participants(tenant_code)"
        )
        connection.exec_driver_sql(
            """
            UPDATE request_case_participants AS p
            SET tenant_code = rc.tenant_code
            FROM request_cases AS rc
            WHERE p.case_id = rc.id
              AND p.tenant_code IS NULL
            """
        )


def _upgrade_request_case_attachments(engine: Engine) -> None:
    inspector = inspect(engine)
    if inspector.has_table("request_case_attachments"):
        return

    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE request_case_attachments (
                id SERIAL PRIMARY KEY,
                case_id INTEGER NOT NULL REFERENCES request_cases(id),
                tenant_code VARCHAR(12),
                category VARCHAR(64),
                stage_code VARCHAR(64),
                original_name VARCHAR(255) NOT NULL,
                stored_name VARCHAR(255) NOT NULL UNIQUE,
                content_type VARCHAR(128),
                file_size INTEGER NOT NULL DEFAULT 0,
                storage_path VARCHAR(500) NOT NULL,
                uploaded_by_id INTEGER REFERENCES users(id),
                created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
            )
            """
        )
        connection.exec_driver_sql(
            "CREATE INDEX ix_request_case_attachments_case_id ON request_case_attachments(case_id)"
        )
        connection.exec_driver_sql(
            "CREATE INDEX ix_request_case_attachments_tenant_code ON request_case_attachments(tenant_code)"
        )
        connection.exec_driver_sql(
            "CREATE INDEX ix_request_case_attachments_uploaded_by_id ON request_case_attachments(uploaded_by_id)"
        )


def _upgrade_request_workflow_mappings(engine: Engine) -> None:
    inspector = inspect(engine)
    if not inspector.has_table("request_workflow_mappings"):
        with engine.begin() as connection:
            connection.exec_driver_sql(
                """
                CREATE TABLE request_workflow_mappings (
                    id SERIAL PRIMARY KEY,
                    tenant_code VARCHAR(12) REFERENCES tenants(code),
                    request_type VARCHAR(32) NOT NULL,
                    workflow_key VARCHAR(64) NOT NULL,
                    workflow_version_id INTEGER REFERENCES workflow_definition_versions(id),
                    workflow_version_no INTEGER,
                    enabled BOOLEAN NOT NULL DEFAULT TRUE,
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    remark TEXT,
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
                )
                """
            )
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX uq_request_workflow_mappings_tenant_request_type ON request_workflow_mappings(tenant_code, request_type)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX ix_request_workflow_mappings_tenant_code ON request_workflow_mappings(tenant_code)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX ix_request_workflow_mappings_request_type ON request_workflow_mappings(request_type)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX ix_request_workflow_mappings_workflow_key ON request_workflow_mappings(workflow_key)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX ix_request_workflow_mappings_workflow_version_id ON request_workflow_mappings(workflow_version_id)"
            )
        return

    columns = {column["name"] for column in inspector.get_columns("request_workflow_mappings")}
    statements: list[str] = []
    if "workflow_version_id" not in columns:
        statements.append("ALTER TABLE request_workflow_mappings ADD COLUMN workflow_version_id INTEGER")
    if "workflow_version_no" not in columns:
        statements.append("ALTER TABLE request_workflow_mappings ADD COLUMN workflow_version_no INTEGER")

    with engine.begin() as connection:
        for statement in statements:
            connection.exec_driver_sql(statement)
        connection.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_request_workflow_mappings_workflow_version_id ON request_workflow_mappings(workflow_version_id)"
        )


def _upgrade_workflow_definition_versions(engine: Engine) -> None:
    inspector = inspect(engine)
    if inspector.has_table("workflow_definition_versions"):
        return

    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE workflow_definition_versions (
                id SERIAL PRIMARY KEY,
                workflow_key VARCHAR(64) NOT NULL,
                version_no INTEGER NOT NULL,
                name VARCHAR(120) NOT NULL,
                process_ids TEXT NOT NULL,
                content TEXT NOT NULL,
                remark TEXT,
                is_active BOOLEAN NOT NULL DEFAULT FALSE,
                published_by_id INTEGER REFERENCES users(id),
                created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
            )
            """
        )
        connection.exec_driver_sql(
            "CREATE UNIQUE INDEX uq_workflow_definition_versions_workflow_key_version_no ON workflow_definition_versions(workflow_key, version_no)"
        )
        connection.exec_driver_sql(
            "CREATE INDEX ix_workflow_definition_versions_workflow_key ON workflow_definition_versions(workflow_key)"
        )
        connection.exec_driver_sql(
            "CREATE INDEX ix_workflow_definition_versions_published_by_id ON workflow_definition_versions(published_by_id)"
        )
def _upgrade_request_attachment_templates(engine: Engine) -> None:
    inspector = inspect(engine)
    if inspector.has_table("request_attachment_templates"):
        columns = {item["name"] for item in inspector.get_columns("request_attachment_templates")}
        with engine.begin() as connection:
            if "parent_id" not in columns:
                connection.exec_driver_sql(
                    "ALTER TABLE request_attachment_templates ADD COLUMN parent_id INTEGER REFERENCES request_attachment_templates(id) ON DELETE CASCADE"
                )
                connection.exec_driver_sql(
                    "CREATE INDEX ix_request_attachment_templates_parent_id ON request_attachment_templates(parent_id)"
                )
        return

    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            CREATE TABLE request_attachment_templates (
                id SERIAL PRIMARY KEY,
                tenant_code VARCHAR(12) REFERENCES tenants(code),
                parent_id INTEGER REFERENCES request_attachment_templates(id) ON DELETE CASCADE,
                request_type VARCHAR(32) NOT NULL,
                stage_code VARCHAR(64) NOT NULL,
                stage_name VARCHAR(100),
                category VARCHAR(64) NOT NULL,
                name VARCHAR(120) NOT NULL,
                required BOOLEAN NOT NULL DEFAULT TRUE,
                description TEXT,
                example_file_name VARCHAR(255),
                sort_order INTEGER NOT NULL DEFAULT 0,
                enabled BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL
            )
            """
        )
        connection.exec_driver_sql(
            "CREATE INDEX ix_request_attachment_templates_tenant_code ON request_attachment_templates(tenant_code)"
        )
        connection.exec_driver_sql(
            "CREATE INDEX ix_request_attachment_templates_parent_id ON request_attachment_templates(parent_id)"
        )
        connection.exec_driver_sql(
            "CREATE INDEX ix_request_attachment_templates_request_type ON request_attachment_templates(request_type)"
        )
        connection.exec_driver_sql(
            "CREATE INDEX ix_request_attachment_templates_stage_code ON request_attachment_templates(stage_code)"
        )


def _upgrade_spatial_tables(engine: Engine) -> None:
    inspector = inspect(engine)
    # 兜底改名（pre_create_schema_fixups 正常已在 create_all 前处理）
    with engine.begin() as connection:
        exists_old = connection.exec_driver_sql(
            "SELECT to_regclass('public.yjjbntbhtb') IS NOT NULL"
        ).scalar()
        exists_new = connection.exec_driver_sql(
            "SELECT to_regclass('public.jbntbhq') IS NOT NULL"
        ).scalar()
        if exists_old and not exists_new:
            connection.exec_driver_sql("ALTER TABLE public.yjjbntbhtb RENAME TO jbntbhq")
            logger.info("空间底图表改名完成（兜底路径）：yjjbntbhtb → jbntbhq")
    missing = [
        table
        for table in ("czkfbj", "dltb", "gdbhmb", "stbhhx", "xzq", "xzqjx", "jbntbhq")
        if not inspector.has_table(table)
    ]

    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS postgis")

        if "czkfbj" in missing:
            connection.exec_driver_sql(
                f"""
                CREATE TABLE public.czkfbj (
                    "OBJECTID" int8 NOT NULL,
                    "Shape" public.geometry(multipolygon, {TARGET_SRID}) NULL,
                    "BSM" varchar(18) NULL,
                    "YSDM" varchar(10) NULL,
                    "XZQDM" varchar(12) NULL,
                    "XZQMC" varchar(100) NULL,
                    "GHFQDM" varchar(3) NULL,
                    "GHFQMC" varchar(50) NULL,
                    "MJ" numeric NULL,
                    "BZ" varchar(255) NULL,
                    "Shape_Length" numeric NULL,
                    "Shape_Area" numeric NULL,
                    "MJ_YS" numeric NULL,
                    "MJ_YS_DOUBLE" numeric NULL,
                    "MJ_TQ" numeric NULL,
                    CONSTRAINT czkfbj_pkey PRIMARY KEY ("OBJECTID")
                )
                """
            )

        if "dltb" in missing:
            connection.exec_driver_sql(
                f"""
                CREATE TABLE public.dltb (
                    "OBJECTID" int8 NOT NULL,
                    "Shape" public.geometry(multipolygon, {TARGET_SRID}) NULL,
                    "BSM" varchar(18) NULL,
                    "YSDM" varchar(10) NULL,
                    "TBYBH" varchar(18) NULL,
                    "TBBH" varchar(8) NULL,
                    "DLBM" varchar(5) NULL,
                    "DLMC" varchar(60) NULL,
                    "QSXZ" varchar(2) NULL,
                    "QSDWDM" varchar(19) NULL,
                    "ZLDWDM" varchar(19) NULL,
                    "ZLDWMC" varchar(255) NULL,
                    "TBMJ" numeric NULL,
                    "KCDLBM" varchar(5) NULL,
                    "KCXS" numeric NULL,
                    "KCMJ" numeric NULL,
                    "TBDLMJ" numeric NULL,
                    "GDLX" varchar(2) NULL,
                    "GDPDJB" varchar(2) NULL,
                    "XZDWKD" numeric NULL,
                    "TBXHMC" varchar(100) NULL,
                    "ZZSXDM" varchar(30) NULL,
                    "ZZSXMC" varchar(100) NULL,
                    "GDDB" int4 NULL,
                    "FRDBS" varchar(1) NULL,
                    "CZCSXM" varchar(4) NULL,
                    "SJNF" int4 NULL,
                    "MSSM" varchar(2) NULL,
                    "HDMC" varchar(100) NULL,
                    "BZ" varchar(255) NULL,
                    "TBXHDM" varchar(30) NULL,
                    "Shape_Length" numeric NULL,
                    "Shape_Area" numeric NULL,
                    CONSTRAINT dltb_pkey PRIMARY KEY ("OBJECTID")
                )
                """
            )

        if "gdbhmb" in missing:
            connection.exec_driver_sql(
                f"""
                CREATE TABLE public.gdbhmb (
                    "OBJECTID" int8 NOT NULL,
                    "Shape" public.geometry(multipolygon, {TARGET_SRID}) NULL,
                    "BSM" varchar(18) NULL,
                    "YSDM" varchar(10) NULL,
                    "TBYBH" varchar(18) NULL,
                    "TBBH" varchar(8) NULL,
                    "DLBM" varchar(5) NULL,
                    "DLMC" varchar(60) NULL,
                    "QSXZ" varchar(2) NULL,
                    "QSDWDM" varchar(19) NULL,
                    "QSDWMC" varchar(255) NULL,
                    "ZLDWDM" varchar(19) NULL,
                    "ZLDWMC" varchar(255) NULL,
                    "TBMJ" numeric NULL,
                    "KCDLBM" varchar(5) NULL,
                    "KCXS" numeric NULL,
                    "KCMJ" numeric NULL,
                    "TBDLMJ" numeric NULL,
                    "GDLX" varchar(2) NULL,
                    "SFWHTD" int4 NULL,
                    "GDPDJB" varchar(2) NULL,
                    "TBXHDM" varchar(6) NULL,
                    "TBXHMC" varchar(20) NULL,
                    "ZZSXDM" varchar(6) NULL,
                    "ZZSXMC" varchar(20) NULL,
                    "GDDB" int4 NULL,
                    "FRDBS" varchar(1) NULL,
                    "SJNF" int4 NULL,
                    "ORIG_FID" int4 NULL,
                    "TBMJ_YS" numeric NULL,
                    "TBDLMJ_YS" numeric NULL,
                    "KCMJ_YS" numeric NULL,
                    "Shape_Length" numeric NULL,
                    "Shape_Area" numeric NULL,
                    CONSTRAINT gdbhmb_pkey PRIMARY KEY ("OBJECTID")
                )
                """
            )

        # stbhhx（生态保护红线）例外：数据源是经纬度（地理坐标系 EPSG:4490），
        # 仅作底图展示、不参与调查成果的量算与判重，保持原坐标系不随 TARGET_SRID 变。
        if "stbhhx" in missing:
            connection.exec_driver_sql(
                """
                CREATE TABLE public.stbhhx (
                    "OBJECTID" int8 NOT NULL,
                    "Shape" public.geometry(multipolygon, 4490) NULL,
                    "BSM" varchar(255) NULL,
                    "YSDM" varchar(255) NULL,
                    "XZQDM" varchar(255) NULL,
                    "XZQMC" varchar(255) NULL,
                    "SHENG" varchar(255) NULL,
                    "SHI" varchar(255) NULL,
                    "XIAN" varchar(255) NULL,
                    "HXBM" varchar(255) NULL,
                    "HXMC" varchar(255) NULL,
                    "HXLX" varchar(255) NULL,
                    "LXBM" varchar(255) NULL,
                    "MJ" numeric NULL,
                    "ZRBHDMC" varchar(255) NULL,
                    "ZRBHDJB" varchar(255) NULL,
                    "ZRBHDLX" varchar(255) NULL,
                    "ZRBHDFQ" varchar(255) NULL,
                    "XTYZBLX" varchar(255) NULL,
                    "GKCS" varchar(255) NULL,
                    "SZXJXZQDM" varchar(255) NULL,
                    "SZXJXZQMC" varchar(255) NULL,
                    "BZ" varchar(255) NULL,
                    "MJ_YS" numeric NULL,
                    "MJ_YS_DOUBLE" numeric NULL,
                    "MJ_TQ" numeric NULL,
                    "Shape_Length" numeric NULL,
                    "Shape_Area" numeric NULL,
                    CONSTRAINT stbhhx_pkey PRIMARY KEY ("OBJECTID")
                )
                """
            )

        if "xzq" in missing:
            connection.exec_driver_sql(
                f"""
                CREATE TABLE public.xzq (
                    "OBJECTID" int8 NOT NULL,
                    "SHAPE" public.geometry(multipolygon, {TARGET_SRID}) NULL,
                    "BSM" varchar(18) NULL,
                    "YSDM" varchar(10) NULL,
                    "XZQDM" varchar(9) NULL,
                    "XZQMC" varchar(100) NULL,
                    "DCMJ" numeric NULL,
                    "JSMJ" numeric NULL,
                    "MSSM" varchar(2) NULL,
                    "HDMC" varchar(100) NULL,
                    "BZ" varchar(255) NULL,
                    "SHAPE_Length" numeric NULL,
                    "SHAPE_Area" numeric NULL,
                    CONSTRAINT xzq_pkey PRIMARY KEY ("OBJECTID")
                )
                """
            )

        if "xzqjx" in missing:
            connection.exec_driver_sql(
                f"""
                CREATE TABLE public.xzqjx (
                    "OBJECTID" int8 NOT NULL,
                    "SHAPE" public.geometry(multilinestring, {TARGET_SRID}) NULL,
                    "BSM" varchar(18) NULL,
                    "YSDM" varchar(10) NULL,
                    "JXLX" varchar(6) NULL,
                    "JXXZ" varchar(6) NULL,
                    "JXSM" varchar(100) NULL,
                    "BZ" varchar(255) NULL,
                    "SHAPE_Length" numeric NULL,
                    CONSTRAINT xzqjx_pkey PRIMARY KEY ("OBJECTID")
                )
                """
            )

        if "jbntbhq" in missing:
            connection.exec_driver_sql(
                f"""
                CREATE TABLE public.jbntbhq (
                    "OBJECTID" int8 NOT NULL,
                    "Shape" public.geometry(multipolygon, {TARGET_SRID}) NULL,
                    "BSM" varchar(18) NULL,
                    "YSDM" varchar(10) NULL,
                    "XZQDM" varchar(12) NULL,
                    "XZQMC" varchar(100) NULL,
                    "BHQBH" varchar(13) NULL,
                    "YJJBNTTBBH" varchar(20) NULL,
                    "TBBH" varchar(8) NULL,
                    "DLBM" varchar(5) NULL,
                    "DLMC" varchar(60) NULL,
                    "QSXZ" varchar(2) NULL,
                    "QSDWDM" varchar(19) NULL,
                    "ZLDWDM" varchar(19) NULL,
                    "YJJBNTTBMJ" numeric NULL,
                    "KCDLBM" varchar(5) NULL,
                    "KCXS" numeric NULL,
                    "KCMJ" numeric NULL,
                    "JBNTMJ" numeric NULL,
                    "JBNTMJM" numeric NULL,
                    "GDLX" varchar(2) NULL,
                    "GDPDJB" varchar(2) NULL,
                    "GGBZL" varchar(10) NULL,
                    "TBXHDM" varchar(6) NULL,
                    "TBXHMC" varchar(20) NULL,
                    "ZZSXDM" varchar(6) NULL,
                    "ZZSXMC" varchar(20) NULL,
                    "GDDB" int4 NULL,
                    "GDDJ" int4 NULL,
                    "ZLFLDM" varchar(12) NULL,
                    "FRDBS" varchar(1) NULL,
                    "SJNF" int4 NULL,
                    "CFZR" varchar(20) NULL,
                    "ZMC" varchar(50) NULL,
                    "ZZRR" varchar(20) NULL,
                    "ZRRZJHM" varchar(18) NULL,
                    "ZRRMC" varchar(20) NULL,
                    "LXDH" varchar(20) NULL,
                    "JZDZ" varchar(50) NULL,
                    "BHKSSJ" timestamp NULL,
                    "BHJSSJ" timestamp NULL,
                    "SJBH" varchar(20) NULL,
                    "SJMC" varchar(50) NULL,
                    "ZRSYX" varchar(100) NULL,
                    "WDGD" varchar(10) NULL,
                    "SFWYYJJBNT" varchar(10) NULL,
                    "BZ" varchar(50) NULL,
                    "QSDWMC" varchar(255) NULL,
                    "ZLDWMC" varchar(255) NULL,
                    "FWDGDHRLY" varchar(255) NULL,
                    "ORIG_FID" int4 NULL,
                    "YJJBNTTBMJ_YS" numeric NULL,
                    "YJJBNTMJ_YS" numeric NULL,
                    "KCMJ_YS" numeric NULL,
                    "Shape_Length" numeric NULL,
                    "Shape_Area" numeric NULL,
                    "WDGD_YS" varchar(10) NULL,
                    CONSTRAINT jbntbhq_pkey PRIMARY KEY ("OBJECTID")
                )
                """
            )

        # 改名升级路径：旧 jbntbhq（原 yjjbntbhtb）缺规范字段时补齐
        if "jbntbhq" not in missing:
            columns = _columns_of(connection, "jbntbhq")
            if columns and "BHQBH" not in columns:
                connection.exec_driver_sql('ALTER TABLE public.jbntbhq ADD COLUMN "BHQBH" varchar(13)')
            if columns and "JBNTMJM" not in columns:
                connection.exec_driver_sql('ALTER TABLE public.jbntbhq ADD COLUMN "JBNTMJM" numeric')

        # 底图表 OBJECTID 挂序列默认值：规范导入（XJXZQ/QYJX/JBNTBHQ 层）按
        # BSM 覆盖写入时需要服务端生成主键；游标顶过存量最大值。
        for table_name in ("xzq", "xzqjx", "jbntbhq"):
            if not inspector.has_table(table_name):
                continue
            seq_name = f"{table_name}_objectid_seq"
            connection.exec_driver_sql(f'CREATE SEQUENCE IF NOT EXISTS "{seq_name}"')
            floor = connection.exec_driver_sql(
                f'SELECT coalesce(max("OBJECTID"), 0) FROM public.{table_name}'
            ).scalar() or 0
            row = connection.exec_driver_sql(f'SELECT last_value, is_called FROM "{seq_name}"').first()
            consumed = int(row[0]) if row and row[1] else (int(row[0]) - 1 if row else 0)
            if floor > consumed:
                connection.exec_driver_sql(f'SELECT setval(\'"{seq_name}"\', {int(floor)}, true)')
            connection.exec_driver_sql(
                f'ALTER TABLE public.{table_name} ALTER COLUMN "OBJECTID" '
                f"SET DEFAULT nextval('{seq_name}')"
            )

        spatial_index_specs = (
            ("czkfbj", "Shape"),
            ("dltb", "Shape"),
            ("gdbhmb", "Shape"),
            ("stbhhx", "Shape"),
            ("xzq", "SHAPE"),
            ("xzqjx", "SHAPE"),
            ("jbntbhq", "Shape"),
        )

        # NY/T 2539 规范空间层（ORM 建表，模型不含几何列）：
        # create_all 之后补 Shape 几何列 + GiST 索引
        spec_spatial_layers = (
            ("kzd", "point"),
            ("xjqy", "multipolygon"),
            ("cjqy", "multipolygon"),
            ("zjqy", "multipolygon"),
            ("dzdw", "point"),
            ("xzdw", "multilinestring"),
            ("mzdw", "multipolygon"),
            ("zj", "point"),
        )
        for table_name, geom_type in spec_spatial_layers:
            if not inspector.has_table(table_name):
                continue
            columns = _columns_of(connection, table_name)
            if columns and "shape" not in {c.lower() for c in columns}:
                connection.exec_driver_sql(
                    f'ALTER TABLE public.{table_name} ADD COLUMN "Shape" '
                    f"public.geometry({geom_type}, {TARGET_SRID})"
                )
            spatial_index_specs = spatial_index_specs + ((table_name, "Shape"),)

        for table_name, geom_column in spatial_index_specs:
            if not inspector.has_table(table_name) and table_name not in missing:
                continue
            connection.exec_driver_sql(
                f"""
                CREATE INDEX IF NOT EXISTS ix_{table_name}_{geom_column.lower()}_gist
                ON public.{table_name}
                USING GIST ("{geom_column}")
                WHERE "{geom_column}" IS NOT NULL
                """
            )
            connection.exec_driver_sql(f"ANALYZE public.{table_name}")

def _upgrade_survey_base_result_refactor(engine: Engine) -> None:
    """Refactor: base tables get result_id + task fields, result tables drop base_id, drop survey_contractor_tasks."""
    inspector = inspect(engine)

    # If survey_cbf_base doesn't exist yet (fresh install), skip - SQLAlchemy create_all handles it
    if not inspector.has_table("survey_cbf_base"):
        return

    base_tables = [
        ("survey_cbf_base", "result_id", "INTEGER", False),
        ("survey_cbf_jtcy_base", "result_id", "INTEGER", True),
        ("survey_fbf_base", "result_id", "INTEGER", False),
        ("survey_cbdkxx_base", "result_id", "INTEGER", False),
        ("survey_dk_base", "result_id", "INTEGER", False),
    ]

    task_fields = [
        ("task_status", "VARCHAR(32) NOT NULL DEFAULT 'not_started'"),
        ("has_change", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("change_count", "INTEGER NOT NULL DEFAULT 0"),
        ("assigned_to", "INTEGER"),
        ("assigned_to_name", "VARCHAR(50)"),
        ("assigned_at", "TIMESTAMPTZ"),
        ("reviewed_at", "TIMESTAMPTZ"),
        ("skip_reason", "TEXT"),
    ]

    result_tables = [
        "survey_cbf_result",
        "survey_cbf_jtcy_result",
        "survey_fbf_result",
        "survey_cbdkxx_result",
        "survey_dk_result",
    ]

    base_result_pairs = [
        ("survey_cbf_base", "survey_cbf_result", "cbf"),
        ("survey_cbf_jtcy_base", "survey_cbf_jtcy_result", "jtcy"),
        ("survey_fbf_base", "survey_fbf_result", "fbf"),
        ("survey_cbdkxx_base", "survey_cbdkxx_result", "cbdkxx"),
        ("survey_dk_base", "survey_dk_result", "dk"),
    ]

    with engine.begin() as connection:
        # Step 1: Add result_id to base tables
        for table, col, col_type, nullable in base_tables:
            columns = {c["name"] for c in inspector.get_columns(table)}
            if col not in columns:
                connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")
                print(f"  Added {col} to {table}")

        # Step 2: Add task fields to all base tables
        all_base_tables = [t for t, _, _, _ in base_tables]
        for base_tbl in all_base_tables:
            if not inspector.has_table(base_tbl):
                continue
            tbl_columns = {c["name"] for c in inspector.get_columns(base_tbl)}
            for field_name, field_type in task_fields:
                if field_name not in tbl_columns:
                    connection.exec_driver_sql(f"ALTER TABLE {base_tbl} ADD COLUMN {field_name} {field_type}")
                    print(f"  Added {field_name} to {base_tbl}")

        # Step 3: Migrate data from result.base_id to base.result_id
        for base_table, result_table, label in base_result_pairs:
            result_cols = {c["name"] for c in inspector.get_columns(result_table)} if inspector.has_table(result_table) else set()
            if "base_id" in result_cols:
                connection.exec_driver_sql(
                    f"UPDATE {base_table} b SET result_id = r.id FROM {result_table} r WHERE r.base_id = b.id AND b.result_id IS NULL"
                )
                print(f"  Migrated result_id for {label}")

        # Step 4: Set NOT NULL on result_id where needed (cbf, fbf, cbdkxx, dk)
        for table in ["survey_cbf_base", "survey_fbf_base", "survey_cbdkxx_base", "survey_dk_base"]:
            try:
                connection.exec_driver_sql(f"ALTER TABLE {table} ALTER COLUMN result_id SET NOT NULL")
            except Exception:
                pass  # Already NOT NULL or has NULLs

        # Step 5: Migrate task data from survey_contractor_tasks to survey_cbf_base
        if inspector.has_table("survey_contractor_tasks"):
            task_cols = {c["name"] for c in inspector.get_columns("survey_contractor_tasks")}
            connection.exec_driver_sql("""
                UPDATE survey_cbf_base b SET
                    task_status = COALESCE(t.task_status, 'not_started'),
                    has_change = COALESCE(t.has_change, FALSE),
                    change_count = COALESCE(t.change_count, 0),
                    assigned_to = t.assigned_to,
                    assigned_to_name = t.assigned_to_name,
                    assigned_at = t.assigned_at,
                    reviewed_at = t.reviewed_at,
                    skip_reason = t.skip_reason
                FROM survey_contractor_tasks t
                WHERE t.batch_id = b.batch_id AND t.contractor_uid = b.contractor_uid
                  AND b.task_status = 'not_started'
            """)
            print("  Migrated task data to survey_cbf_base")

        # Step 6: Drop base_id and initialized_from_base_id from result tables
        for table in result_tables:
            cols = {c["name"] for c in inspector.get_columns(table)} if inspector.has_table(table) else set()
            if "base_id" in cols:
                connection.exec_driver_sql(f"ALTER TABLE {table} DROP COLUMN base_id")
                print(f"  Dropped base_id from {table}")
            if "initialized_from_base_id" in cols:
                connection.exec_driver_sql(f"ALTER TABLE {table} DROP COLUMN initialized_from_base_id")
                print(f"  Dropped initialized_from_base_id from {table}")

        # Step 7: Drop survey_contractor_tasks table
        if inspector.has_table("survey_contractor_tasks"):
            connection.exec_driver_sql("DROP TABLE survey_contractor_tasks")
            print("  Dropped survey_contractor_tasks")


def _upgrade_survey_contractor_lock(engine: Engine) -> None:
    """锁户标记：承包方成果表增加 is_locked（CS 版锁定/解锁户）。"""
    inspector = inspect(engine)
    if not inspector.has_table("survey_cbf_result"):
        return
    with engine.begin() as connection:
        columns = {column["name"] for column in inspector.get_columns("survey_cbf_result")}
        _add_column_if_missing(
            connection,
            columns,
            "survey_cbf_result",
            "is_locked",
            "BOOLEAN NOT NULL DEFAULT FALSE",
        )


def _upgrade_survey_cbf_base_task_columns(engine: Engine) -> None:
    """Add investigated_at and remark to survey_cbf_base if missing."""
    inspector = inspect(engine)
    if not inspector.has_table('survey_cbf_base'):
        return
    columns = {c['name'] for c in inspector.get_columns('survey_cbf_base')}
    with engine.begin() as connection:
        if 'investigated_at' not in columns:
            connection.exec_driver_sql('ALTER TABLE survey_cbf_base ADD COLUMN investigated_at TIMESTAMPTZ')
        if 'remark' not in columns:
            connection.exec_driver_sql('ALTER TABLE survey_cbf_base ADD COLUMN remark TEXT')


def _upgrade_survey_parcel_uniqueness(engine: Engine) -> None:
    """Enforce the business keys used by current-result and batch-snapshot tables."""
    inspector = inspect(engine)
    specs = (
        ("survey_dk_result", "uq_survey_dk_result_tenant_dkbm", "tenant_code, dkbm"),
        ("survey_dk_result", "uq_survey_dk_result_tenant_parcel_uid", "tenant_code, parcel_uid"),
        ("survey_dk_base", "uq_survey_dk_base_tenant_batch_dkbm", "tenant_code, batch_id, dkbm"),
        ("survey_dk_base", "uq_survey_dk_base_tenant_batch_parcel_uid", "tenant_code, batch_id, parcel_uid"),
        ("survey_cbdkxx_base", "uq_survey_cbdkxx_base_tenant_batch_relation", "tenant_code, batch_id, dkbm, cbfbm"),
        ("survey_cbdkxx_base", "uq_survey_cbdkxx_base_tenant_batch_info_uid", "tenant_code, batch_id, parcel_info_uid"),
        ("survey_cbdkxx_result", "uq_survey_cbdkxx_result_tenant_relation", "tenant_code, dkbm, cbfbm"),
    )
    with engine.begin() as connection:
        for table_name, index_name, columns in specs:
            if inspector.has_table(table_name):
                connection.exec_driver_sql(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS {index_name} ON {table_name} ({columns})"
                )


def _upgrade_survey_parcel_image_number(engine: Engine) -> None:
    """承包地块结果表补「图幅编号」与地块调查信息列；界址线补邻宗地信息列。"""
    inspector = inspect(engine)
    if inspector.has_table("survey_dk_result"):
        columns = {c["name"] for c in inspector.get_columns("survey_dk_result")}
        additions = (
            ("image_number", "VARCHAR(255)"),
            ("survey_person", "VARCHAR(50)"),
            ("survey_date", "DATE"),
            ("survey_note", "VARCHAR(300)"),
            ("check_person", "VARCHAR(50)"),
            ("check_date", "DATE"),
            ("check_opinion", "VARCHAR(300)"),
        )
        with engine.begin() as connection:
            for name, column_type in additions:
                _add_column_if_missing(
                    connection, columns, "survey_dk_result", name, column_type
                )
    if inspector.has_table("survey_jzx_result"):
        jzx_columns = {c["name"] for c in inspector.get_columns("survey_jzx_result")}
        with engine.begin() as connection:
            _add_column_if_missing(
                connection, jzx_columns, "survey_jzx_result", "neighbor_person", "VARCHAR(100)"
            )
            _add_column_if_missing(
                connection, jzx_columns, "survey_jzx_result", "neighbor_refer", "VARCHAR(100)"
            )


def _upgrade_survey_boundary_uniqueness(engine: Engine) -> None:
    """界址点/界址线的业务键：两者都是"共享实体"，判重范围是全租户而非单个地块。

    - 界址点：``(tenant_code, x, y)`` 保证**共点只存一条**（坐标毫米对齐），
      ``(tenant_code, jzdh)`` 保证全库唯一编号不重复。
    - 界址线：``(tenant_code, qdjzdh, zdjzdh)`` 保证**共线只存一条**；两端在
      写入时已按字典序规范化，所以 A→B 与 B→A 会命中同一行。

    这样相邻地块共用界址点/界址线时不会各存一份，正是"共点共线不重复生成"。
    """
    inspector = inspect(engine)
    specs = (
        ("survey_jzd_result", "uq_survey_jzd_result_tenant_jzdh", "tenant_code, jzdh"),
        ("survey_jzd_result", "uq_survey_jzd_result_tenant_xy", "tenant_code, x, y"),
        ("survey_jzx_result", "uq_survey_jzx_result_tenant_points", "tenant_code, qdjzdh, zdjzdh"),
    )
    with engine.begin() as connection:
        for table_name, index_name, columns in specs:
            if inspector.has_table(table_name):
                connection.exec_driver_sql(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS {index_name} ON {table_name} ({columns})"
                )


def _upgrade_cbht_contract_columns(engine: Engine) -> None:
    """延包业务：给 cbht 补"合同版本"相关列（幂等）。

    一条承包方在同一批次里可以有多份合同：
    - ``contract_status``：``active`` 现行 / ``history`` 历史（历史合同仍可查看、打印）；
    - ``contract_source``：``imported`` 导入的原始承包合同 / ``generated`` 平台生成的延包合同；
    - ``survey_batch_id`` + ``contractor_uid``：生成合同归属的调查批次与承包方；
    - ``ycbhtbm`` 已有列沿用为"上一份合同编码"，串起延包链路。

    历史数据（导入的合同）默认视为 ``active`` + ``imported``；
    有多个合同并存时由业务侧把旧合同改成 ``history``。
    """
    inspector = inspect(engine)
    if not inspector.has_table("cbht"):
        return
    columns = {c["name"] for c in inspector.get_columns("cbht")}
    with engine.begin() as connection:
        if "contract_status" not in columns:
            connection.exec_driver_sql(
                "ALTER TABLE cbht ADD COLUMN contract_status VARCHAR(16) NOT NULL DEFAULT 'active'"
            )
            print("  Added contract_status to cbht")
        if "contract_source" not in columns:
            connection.exec_driver_sql(
                "ALTER TABLE cbht ADD COLUMN contract_source VARCHAR(16) NOT NULL DEFAULT 'imported'"
            )
            print("  Added contract_source to cbht")
        if "survey_batch_id" not in columns:
            connection.exec_driver_sql("ALTER TABLE cbht ADD COLUMN survey_batch_id INTEGER")
            print("  Added survey_batch_id to cbht")
        if "contractor_uid" not in columns:
            connection.exec_driver_sql("ALTER TABLE cbht ADD COLUMN contractor_uid VARCHAR(36)")
            print("  Added contractor_uid to cbht")
        if "generated_at" not in columns:
            connection.exec_driver_sql("ALTER TABLE cbht ADD COLUMN generated_at TIMESTAMPTZ")
            print("  Added generated_at to cbht")
        if "generated_by" not in columns:
            connection.exec_driver_sql("ALTER TABLE cbht ADD COLUMN generated_by VARCHAR(50)")
            print("  Added generated_by to cbht")
        connection.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_cbht_cbfbm_contract_status ON cbht (cbfbm, contract_status)"
        )
        connection.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_cbht_survey_contractor ON cbht (survey_batch_id, contractor_uid)"
        )


def _seed_survey_org_setting(engine: Engine) -> None:
    """预置「调查单位（机构）」字典项（幂等）。

    地籍调查表封面上的调查单位原先写死在渲染代码里。改为从字典项
    ``survey_org`` 读取后，这里补一条默认种子数据；默认值不再写死为
    某家公司名，而是占位提示"坤元智图（请在字典中设置）"，运维需在
    「字典管理」页把它改成实际调查单位，改完重新打印即生效。

    - 只在库中不存在任何 ``survey_org`` 条目时插入，绝不覆盖人工维护的值；
    - 历史版本种过旧默认值「江苏中天吉奥信息技术股份有限公司」，
      这里把仍是该旧默认值的条目统一刷成新默认值（幂等）；
      人工改过的其他取值不受影响。
    """
    inspector = inspect(engine)
    if not inspector.has_table("dictionary_items"):
        return
    with engine.begin() as connection:
        connection.exec_driver_sql(
            """
            UPDATE dictionary_items
            SET item_name = '坤元智图（请在字典中设置）'
            WHERE dict_type = 'survey_org'
              AND item_name = '江苏中天吉奥信息技术股份有限公司'
            """
        )
        connection.exec_driver_sql(
            """
            INSERT INTO dictionary_items
                (dict_type, dict_name, item_value, item_name, sort_order, enabled, remark)
            SELECT
                'survey_org',
                '调查单位（机构）',
                'default',
                '坤元智图（请在字典中设置）',
                0,
                TRUE,
                '打印模板（地籍调查表等）封面「调查单位（机构）」显示的名称，请在字典管理页改成实际调查单位，改完重新打印即生效。'
            WHERE NOT EXISTS (
                SELECT 1 FROM dictionary_items WHERE dict_type = 'survey_org'
            )
            """
        )


def _seed_app_download_setting(engine: Engine) -> None:
    """预置「手机App下载地址（外网）」字典项（幂等，逐项补缺）。

    PC 端右上角「下载App」二维码指向外网下载服务器，IP / 端口 / 路径
    全部走字典 ``app_download`` 配置，不在代码里写死。这里只在对应键
    **完全不存在**时补种一条空值项（item_name 留空 = 未配置），
    绝不覆盖运维在「字典管理」页填过的值——删掉某一项也会被重新补上，
    想停用二维码请把该项停用（enabled = FALSE）而不是删除。
    """
    inspector = inspect(engine)
    if not inspector.has_table("dictionary_items"):
        return
    presets = [
        ("ip", 0, "外网下载服务器的 IP 或域名。例：221.226.214.70"),
        ("port", 1, "外网下载端口，留空按默认 80。例：8090"),
        ("path", 2, "下载路径（URL 中 IP:端口 后面的部分）。安装包放 backend\\storage\\app-downloads\\ 下，填 /downloads/<文件名>，例：/downloads/rural.apk"),
    ]
    with engine.begin() as connection:
        for key, sort_order, remark in presets:
            connection.execute(
                text(
                    """
                    INSERT INTO dictionary_items
                        (dict_type, dict_name, item_value, item_name, sort_order, enabled, remark)
                    SELECT
                        'app_download',
                        '手机App下载地址（外网）',
                        CAST(:key AS VARCHAR(100)),
                        '',
                        CAST(:sort_order AS INTEGER),
                        TRUE,
                        CAST(:remark AS TEXT)
                    WHERE NOT EXISTS (
                        SELECT 1 FROM dictionary_items
                        WHERE dict_type = 'app_download'
                          AND item_value = CAST(:key AS VARCHAR(100))
                    )
                    """
                ),
                {"key": key, "sort_order": sort_order, "remark": remark},
            )
        # 旧版 path 项的 remark 示例指向不存在的 /app/ 路径；只覆写与旧预设
        # 完全一致的文本，运维改过的 remark 不动。
        connection.execute(
            text(
                """
                UPDATE dictionary_items
                SET remark = '下载路径（URL 中 IP:端口 后面的部分）。安装包放 backend\\storage\\app-downloads\\ 下，填 /downloads/<文件名>，例：/downloads/rural.apk'
                WHERE dict_type = 'app_download'
                  AND item_value = 'path'
                  AND remark = '下载路径（URL 中 IP:端口 后面的部分）。例：/app/rural.apk'
                """
            )
        )
