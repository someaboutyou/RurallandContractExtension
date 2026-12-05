"""Single-row import logic for each entity type, plus geometry and recount utilities."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.crs import get_target_srid
from app.models.cbht import CONTRACT_SOURCE_IMPORTED, CONTRACT_STATUS_ACTIVE, Cbht
from app.models.data_import import DataImportBatch, DataImportFile, DataImportRow
from app.models.fbf import Fbf
from app.models.nyt2539 import (
    Cbjyqz,
    CbjyqzQzbf,
    CbjyqzQzhf,
    CbjyqzQzzx,
    Cbjyqzdjb,
    Cjqy,
    Dzdw,
    Kzd,
    Lzht,
    Mzdw,
    Qslyzlfj,
    Xjqy,
    Xzdw,
    Zj,
    Zjqy,
)
from app.models.survey import (
    SurveyBatch,
    SurveyCbfJtcyResult,
    SurveyCbfResult,
    SurveyCbdkxxResult,
    SurveyDkResult,
    SurveyFbfResult,
)
from app.models.user import User
from app.services.data_access_service import data_access_service

from .helpers import (
    chunks,
    ensure_required,
    parse_decimal,
    parse_int,
    parse_datetime,
    record_operation,
    resolve_group_region,
    resolve_effective_import_region,
    snapshot_model,
)

logger = logging.getLogger(__name__)


def import_row(db, batch, import_file, row_record, file_type, data, current_user, now, geometry=None, context=None):
    """Dispatch to the correct entity importer and return (operation, target_id)."""
    from .core_helpers import ensure_import_survey_batch
    survey_batch = context["survey_batch"] if context and context.get("survey_batch") else ensure_import_survey_batch(db, batch, current_user, now)
    if context and context.get("gdb_result_only"):
        return import_gdb_result_row(db, batch, survey_batch, row_record, file_type, data, current_user, now, geometry, context)
    if file_type == "cbf":
        return _import_cbf_row(db, batch, survey_batch, row_record, data, current_user, now, context)
    if file_type == "fbf":
        return _import_fbf_row(db, batch, survey_batch, row_record, data, current_user, now, context)
    if file_type == "cbdkxx":
        return _import_cbdkxx_row(db, batch, survey_batch, row_record, data, current_user, now, context)
    if file_type == "dk":
        return _import_dk_row(db, batch, survey_batch, row_record, data, current_user, now, geometry, context)
    if file_type == "cbf_jtcy":
        return _import_member_row(db, batch, survey_batch, row_record, data, current_user, now, context)
    raise ValueError(f"unsupported data type: {file_type}")


def _import_cbf_row(db, batch, survey_batch, row_record, data, current_user, now, context=None):
    chunk_no = max(1, (row_record.row_no - 1) // 5000 + 1)
    required = ["cbfbm", "region_code", "cbflx", "cbfmc", "cbfzjlx", "cbfzjhm", "cbfdz", "yzbm", "cbfdcy"]
    ensure_required(data, required)
    data_access_service.ensure_code_in_scope(current_user, data["cbfbm"], detail="out of scope")
    # ⛔ 不过声明区域闸（原 resolve_import_region）：CBF 表无 REGION_CODE 列时
    # apply_gdb_region_defaults 会回填批次县级码，license 授权到镇级时必 403。
    # 行区域直接由 cbfbm 严格判定（resolve_effective_import_region）。
    group_region_code, group_region_name = resolve_group_region(db, data, current_user)
    region_code = resolve_effective_import_region(batch, current_user, group_region_code, data["cbfbm"])
    tenant_code = data_access_service.derive_tenant_code(region_code)
    contractor_uid = str(uuid5(NAMESPACE_URL, f"survey:cbf:{data['cbfbm']}"))
    if context and "cbf_result_by_cbfbm" in context:
        result = context["cbf_result_by_cbfbm"].get(data["cbfbm"])
    else:
        result = db.scalar(select(SurveyCbfResult).where(SurveyCbfResult.cbfbm == data["cbfbm"]).order_by(SurveyCbfResult.id.desc()))
    operation = "update" if result else "insert"
    result_before = snapshot_model(result) if result else None
    if result is None:
        result = SurveyCbfResult(tenant_code=tenant_code, region_code=group_region_code or region_code, contractor_uid=contractor_uid, initialized_at=now)
        db.add(result)
    result.tenant_code = tenant_code
    result.region_code = group_region_code or region_code
    result.contractor_uid = contractor_uid
    result.cbfbm = data["cbfbm"]
    result.cbflx = data["cbflx"]
    result.cbfmc = data["cbfmc"]
    result.cbfzjlx = data["cbfzjlx"]
    result.cbfzjhm = data["cbfzjhm"]
    result.cbfdz = data["cbfdz"]
    result.yzbm = data["yzbm"]
    result.lxdh = data.get("lxdh")
    result.cbfcysl = parse_int(data.get("cbfcysl"), default=0)
    result.cbfdcrq = parse_datetime(data.get("cbfdcrq")) or datetime.now()
    result.cbfdcy = data.get("cbfdcy") or current_user.real_name
    result.cbfdcjs = data.get("cbfdcjs")
    result.gsjs = data.get("gsjs")
    result.gsjsr = data.get("gsjsr")
    result.gsshrq = parse_datetime(data.get("gsshrq"))
    result.gsshr = data.get("gsshr")
    result.group_region_code = group_region_code
    result.group_region_name = group_region_name
    result.source_import_batch_id = result.source_import_batch_id or batch.id
    result.source_import_row_id = result.source_import_row_id or row_record.id
    result.last_import_batch_id = batch.id
    result.last_import_row_id = row_record.id
    db.flush()
    record_operation(db, batch, row_record, result, operation, result_before, chunk_no)
    return operation, result.cbfbm


def _normalize_yes_no(value):
    """C.19 是否代码表字段归一（1=是，2=否）。

    旧版前端把"否"硬编码写 ``'0'``，不在国标值域内；导入时一律归一为 '2'。
    适用于 sfgyr（是否共有人）/ sfjbnt（是否基本农田）/ sfqqqg（是否确权确股）。
    """
    return "2" if value == "0" else value


def _import_member_row(db, batch, survey_batch, row_record, data, current_user, now, context=None):
    chunk_no = max(1, (row_record.row_no - 1) // 5000 + 1)
    # 宽松导入：与 _gdb_member 同口径——cbfbm/cyzjhm 缺失也落库（导入即整理）。
    cbfbm = data.get("cbfbm") or ""
    cyzjhm = data.get("cyzjhm") or ""
    if cbfbm:
        data_access_service.ensure_code_in_scope(current_user, cbfbm, detail="out of scope")
        if context and "contractor_result_by_cbfbm" in context:
            contractor_result = context["contractor_result_by_cbfbm"].get(cbfbm)
        else:
            contractor_result = db.scalar(select(SurveyCbfResult).where(SurveyCbfResult.cbfbm == cbfbm).order_by(SurveyCbfResult.id.desc()))
    else:
        contractor_result = None
    # ⛔ 承包方尚未入库（如 cbf 行 403 失败）时，uid 不能落空串：
    # 承包方 contractor_uid = uuid5("survey:cbf:{cbfbm}")（确定性），成员提前用同一
    # 算法推导，承包方后续导入/重导成功后自动挂上链；否则成员永远成孤儿行
    # （2026-11-10 现场：1812 条成员 contractor_uid='' 全孤儿）。
    fallback_contractor_uid = str(uuid5(NAMESPACE_URL, f"survey:cbf:{cbfbm}")) if cbfbm else ""
    tenant_code = contractor_result.tenant_code if contractor_result else (data_access_service.get_tenant_code(current_user) or data_access_service.derive_tenant_code(batch.region_code))
    region_code = contractor_result.region_code if contractor_result else batch.region_code
    member_uid = str(uuid5(NAMESPACE_URL, f"survey:member:{cbfbm}:{cyzjhm}"))
    if cbfbm and cyzjhm:
        if context and "member_result_by_cbfbm_member" in context:
            result = context["member_result_by_cbfbm_member"].get((cbfbm, cyzjhm))
        else:
            result = db.scalar(select(SurveyCbfJtcyResult).where(SurveyCbfJtcyResult.cbfbm == cbfbm, SurveyCbfJtcyResult.cyzjhm == cyzjhm).order_by(SurveyCbfJtcyResult.id.desc()))
    else:
        # 缺键行没有稳定身份，直接插入为独立行
        result = None
    operation = "update" if result else "insert"
    result_before = snapshot_model(result) if result else None
    if result is None:
        result = SurveyCbfJtcyResult(tenant_code=tenant_code, region_code=region_code, contractor_uid=contractor_result.contractor_uid if contractor_result else fallback_contractor_uid, member_uid=member_uid, initialized_at=now)
        db.add(result)
    result.tenant_code = tenant_code
    result.region_code = region_code
    result.contractor_uid = contractor_result.contractor_uid if contractor_result else (fallback_contractor_uid or result.contractor_uid or "")
    result.member_uid = member_uid
    result.cbfbm = cbfbm or (result.cbfbm or "")
    result.cyxm = data.get("cyxm") or (result.cyxm or "")
    result.cyzjlx = data.get("cyzjlx") or (result.cyzjlx or "")
    result.cyzjhm = cyzjhm or (result.cyzjhm or "")
    result.cyxb = data.get("cyxb") or (result.cyxb or "")
    result.yhzgx = data.get("yhzgx") or (result.yhzgx or "")
    result.cybz = data.get("cybz")
    result.sfgyr = _normalize_yes_no(data.get("sfgyr"))
    result.cybzsm = data.get("cybzsm")
    result.source_import_batch_id = result.source_import_batch_id or batch.id
    result.source_import_row_id = result.source_import_row_id or row_record.id
    result.last_import_batch_id = batch.id
    result.last_import_row_id = row_record.id
    db.flush()
    record_operation(db, batch, row_record, result, operation, result_before, chunk_no)
    return operation, result.cbfbm


def _import_fbf_row(db, batch, survey_batch, row_record, data, current_user, now, context=None):
    chunk_no = max(1, (row_record.row_no - 1) // 5000 + 1)
    required = ["fbfbm", "fbfmc", "fbffzrxm", "fzrzjlx", "fzrzjhm", "fbfdz", "yzbm", "fbfdcy", "fbfdcrq"]
    ensure_required(data, required)
    data_access_service.ensure_code_in_scope(current_user, data["fbfbm"], detail="out of scope")
    region_code = resolve_effective_import_region(batch, current_user, data["fbfbm"], data.get("region_code"), batch.region_code)
    tenant_code = data_access_service.derive_tenant_code(region_code)
    issuer_uid = str(uuid5(NAMESPACE_URL, f"survey:fbf:{data['fbfbm']}"))
    survey_date = parse_datetime(data.get("fbfdcrq")) or datetime.now()
    if context and "fbf_result_by_fbfbm" in context:
        result = context["fbf_result_by_fbfbm"].get(data["fbfbm"])
    else:
        result = db.scalar(select(SurveyFbfResult).where(SurveyFbfResult.fbfbm == data["fbfbm"]).order_by(SurveyFbfResult.id.desc()))
    operation = "update" if result else "insert"
    result_before = snapshot_model(result) if result else None
    if result is None:
        result = SurveyFbfResult(tenant_code=tenant_code, region_code=region_code, issuer_uid=issuer_uid, initialized_at=now)
        db.add(result)
    result.tenant_code = tenant_code
    result.region_code = region_code
    result.issuer_uid = issuer_uid
    result.fbfbm = data["fbfbm"]
    result.fbfmc = data["fbfmc"]
    result.fbffzrxm = data["fbffzrxm"]
    result.fzrzjlx = data["fzrzjlx"]
    result.fzrzjhm = data["fzrzjhm"]
    result.lxdh = data.get("lxdh")
    result.fbfdz = data["fbfdz"]
    result.yzbm = data["yzbm"]
    result.fbfdcy = data["fbfdcy"]
    result.fbfdcrq = survey_date
    result.fbfdcjs = data.get("fbfdcjs")
    result.source_import_batch_id = result.source_import_batch_id or batch.id
    result.source_import_row_id = result.source_import_row_id or row_record.id
    result.last_import_batch_id = batch.id
    result.last_import_row_id = row_record.id
    db.flush()
    record_operation(db, batch, row_record, result, operation, result_before, chunk_no)
    return operation, result.fbfbm


def _import_cbdkxx_row(db, batch, survey_batch, row_record, data, current_user, now, context=None):
    chunk_no = max(1, (row_record.row_no - 1) // 5000 + 1)
    required = ["dkbm", "fbfbm", "cbfbm", "cbjyqqdfs", "htmj", "cbhtbm", "cbjyqzbm"]
    ensure_required(data, required)
    data_access_service.ensure_code_in_scope(current_user, data["cbfbm"], detail="out of scope")
    region_code = resolve_effective_import_region(batch, current_user, data["cbfbm"], data.get("region_code"), batch.region_code)
    tenant_code = data_access_service.derive_tenant_code(region_code)
    parcel_info_uid = str(uuid5(NAMESPACE_URL, f"survey:cbdkxx:{data['dkbm']}:{data['cbfbm']}"))
    if context and "cbdkxx_result_by_key" in context:
        result = context["cbdkxx_result_by_key"].get((data["dkbm"], data["cbfbm"]))
    else:
        result = db.scalar(select(SurveyCbdkxxResult).where(SurveyCbdkxxResult.dkbm == data["dkbm"], SurveyCbdkxxResult.cbfbm == data["cbfbm"]).order_by(SurveyCbdkxxResult.id.desc()))
    operation = "update" if result else "insert"
    result_before = snapshot_model(result) if result else None
    if result is None:
        result = SurveyCbdkxxResult(tenant_code=tenant_code, region_code=region_code, parcel_info_uid=parcel_info_uid, initialized_at=now)
        db.add(result)
    result.tenant_code = tenant_code
    result.region_code = region_code
    result.parcel_info_uid = parcel_info_uid
    result.dkbm = data["dkbm"]
    result.fbfbm = data["fbfbm"]
    result.cbfbm = data["cbfbm"]
    result.cbjyqqdfs = data["cbjyqqdfs"]
    result.htmj = parse_decimal(data.get("htmj"), required=True)
    result.cbhtbm = data["cbhtbm"]
    result.lzhtbm = data.get("lzhtbm")
    result.cbjyqzbm = data["cbjyqzbm"]
    result.yhtmj = parse_decimal(data.get("yhtmj"))
    result.htmjm = parse_decimal(data.get("htmjm"))
    result.yhtmjm = parse_decimal(data.get("yhtmjm"))
    result.sfqqqg = _normalize_yes_no(data.get("sfqqqg"))
    result.source_import_batch_id = result.source_import_batch_id or batch.id
    result.source_import_row_id = result.source_import_row_id or row_record.id
    result.last_import_batch_id = batch.id
    result.last_import_row_id = row_record.id
    db.flush()
    record_operation(db, batch, row_record, result, operation, result_before, chunk_no)
    return operation, f"{result.dkbm}:{result.cbfbm}"


def _import_dk_row(db, batch, survey_batch, row_record, data, current_user, now, geometry=None, context=None):
    chunk_no = max(1, (row_record.row_no - 1) // 5000 + 1)
    required = ["ysdm", "dkbm", "dkmc", "dklb", "dldj", "tdyt", "sfjbnt", "scmj"]
    ensure_required(data, required)
    data_access_service.ensure_code_in_scope(current_user, data["dkbm"], detail="out of scope")
    region_code = resolve_effective_import_region(batch, current_user, data["dkbm"], data.get("region_code"), batch.region_code)
    tenant_code = data_access_service.derive_tenant_code(region_code)
    parcel_uid = str(uuid5(NAMESPACE_URL, f"survey:dk:{data['dkbm']}"))
    if context and "dk_result_by_dkbm" in context:
        result = context["dk_result_by_dkbm"].get(data["dkbm"])
    else:
        result = db.scalar(select(SurveyDkResult).where(SurveyDkResult.dkbm == data["dkbm"]).order_by(SurveyDkResult.id.desc()))
    operation = "update" if result else "insert"
    result_before = snapshot_model(result) if result else None
    if result is None:
        result = SurveyDkResult(tenant_code=tenant_code, region_code=region_code, parcel_uid=parcel_uid, initialized_at=now)
        db.add(result)
    result.tenant_code = tenant_code
    result.region_code = region_code
    result.parcel_uid = parcel_uid
    result.bsm = parse_int(data.get("bsm"), default=0) if data.get("bsm") else None
    result.ysdm = data["ysdm"]
    result.dkbm = data["dkbm"]
    result.dkmc = data["dkmc"]
    result.syqxz = data.get("syqxz")
    result.dklb = data["dklb"]
    result.tdlylx = data.get("tdlylx")
    result.dldj = data["dldj"]
    result.tdyt = data["tdyt"]
    result.sfjbnt = _normalize_yes_no(data["sfjbnt"])
    result.scmj = parse_decimal(data.get("scmj"), required=True)
    result.dkdz = data.get("dkdz")
    result.dkxz = data.get("dkxz")
    result.dknz = data.get("dknz")
    result.dkbz = data.get("dkbz")
    result.dkbzxx = data.get("dkbzxx")
    result.zjrxm = data.get("zjrxm")
    result.source_import_batch_id = result.source_import_batch_id or batch.id
    result.source_import_row_id = result.source_import_row_id or row_record.id
    result.last_import_batch_id = batch.id
    result.last_import_row_id = row_record.id
    db.flush()
    if geometry and result.id:
        write_dk_geometries(db, "survey_dk_result", {result.id: geometry})
    record_operation(db, batch, row_record, result, operation, result_before, chunk_no)
    return operation, result.dkbm


def import_gdb_result_row(db, batch, survey_batch, row_record, file_type, data, current_user, now, geometry, context=None):
    chunk_no = max(1, (row_record.row_no - 1) // 5000 + 1)
    if file_type == "cbf":
        return _gdb_cbf(db, batch, row_record, data, current_user, now, chunk_no)
    if file_type == "cbf_jtcy":
        return _gdb_member(db, batch, row_record, data, current_user, now, chunk_no)
    if file_type == "fbf":
        return _gdb_fbf(db, batch, row_record, data, current_user, now, chunk_no)
    if file_type == "cbdkxx":
        return _gdb_cbdkxx(db, batch, row_record, data, current_user, now, chunk_no)
    if file_type == "cbht":
        return _gdb_cbht(db, batch, row_record, data, current_user, now, chunk_no)
    if file_type == "dk":
        return _gdb_dk(db, batch, row_record, data, current_user, now, geometry, chunk_no)
    if file_type in NYT2539_ATTR_SPECS:
        return _import_nyt2539_attr_row(db, batch, row_record, file_type, data, current_user, now, chunk_no)
    if file_type in NYT2539_SPATIAL_MODELS:
        return _import_nyt2539_spatial_row(db, batch, row_record, file_type, data, current_user, now, geometry, chunk_no)
    if file_type in _NYT2539_RAW_LAYERS:
        return _import_nyt2539_raw_layer_row(db, batch, row_record, file_type, data, current_user, now, geometry, chunk_no)
    raise ValueError(f"unsupported data type: {file_type}")


def _gdb_cbht(db, batch, row_record, data, current_user, now, chunk_no):
    """国标包权属 mdb 的 CBHT（承包合同）落库。

    Cbht 主键即 cbhtbm；承包方 uid 从已导入的承包方成果反查（cbf 先于 cbht
    导入，查不到时只留空不报错——合同本身仍是完整数据）。
    """
    required = ["cbhtbm"]
    ensure_required(data, required)
    region_code = resolve_effective_import_region(
        batch, current_user, data.get("cbfbm"), batch.region_code
    )
    tenant_code = data_access_service.get_tenant_code(current_user) or data_access_service.derive_tenant_code(region_code)
    result = db.scalar(
        select(Cbht).where(Cbht.tenant_code == tenant_code, Cbht.cbhtbm == data["cbhtbm"])
    )
    operation = "update" if result else "insert"
    before = snapshot_model(result) if result else None
    if result is None:
        result = Cbht(tenant_code=tenant_code, cbhtbm=data["cbhtbm"])
        db.add(result)
    result.tenant_code = tenant_code
    result.ycbhtbm = data.get("ycbhtbm")
    result.fbfbm = data.get("fbfbm")
    result.cbfbm = data.get("cbfbm")
    result.cbfs = data.get("cbfs")
    result.cbqxq = parse_datetime(data.get("cbqxq"))
    result.cbqxz = parse_datetime(data.get("cbqxz"))
    result.htzmj = parse_decimal(data.get("htzmj"))
    result.cbdkzs = parse_int(data.get("cbdkzs")) if data.get("cbdkzs") else None
    result.qdsj = parse_datetime(data.get("qdsj"))
    result.htzmjm = parse_decimal(data.get("htzmjm"))
    result.yhtzmj = parse_decimal(data.get("yhtzmj"))
    result.yhtzmjm = parse_decimal(data.get("yhtzmjm"))
    result.contract_status = CONTRACT_STATUS_ACTIVE
    result.contract_source = CONTRACT_SOURCE_IMPORTED
    contractor_uid = None
    if data.get("cbfbm"):
        contractor = db.scalar(
            select(SurveyCbfResult).where(
                SurveyCbfResult.tenant_code == tenant_code,
                SurveyCbfResult.cbfbm == data["cbfbm"],
            ).order_by(SurveyCbfResult.id.desc())
        )
        contractor_uid = contractor.contractor_uid if contractor else None
    result.contractor_uid = contractor_uid
    result.survey_batch_id = None
    result.source_import_batch_id = result.source_import_batch_id or batch.id
    result.last_import_batch_id = batch.id
    db.flush()
    record_operation(db, batch, row_record, result, operation, before, chunk_no)
    return operation, result.cbhtbm


def _gdb_cbf(db, batch, row_record, data, current_user, now, chunk_no):
    required = ["cbfbm", "region_code", "cbflx", "cbfmc", "cbfzjlx", "cbfzjhm", "cbfdz", "yzbm", "cbfdcy"]
    ensure_required(data, required)
    data_access_service.ensure_code_in_scope(current_user, data["cbfbm"], detail="out of scope")
    # ⛔ 不过声明区域闸（原 resolve_import_region）：CBF 表无 REGION_CODE 列时
    # apply_gdb_region_defaults 会回填批次县级码，license 授权到镇级时必 403。
    # 行区域直接由 cbfbm 严格判定（resolve_effective_import_region）。
    group_region_code, group_region_name = resolve_group_region(db, data, current_user)
    region_code = resolve_effective_import_region(batch, current_user, group_region_code, data["cbfbm"])
    tenant_code = data_access_service.get_tenant_code(current_user) or data_access_service.derive_tenant_code(region_code)
    contractor_uid = str(uuid5(NAMESPACE_URL, f"survey:cbf:{data['cbfbm']}"))
    result = db.scalar(select(SurveyCbfResult).where(SurveyCbfResult.tenant_code == tenant_code, SurveyCbfResult.cbfbm == data["cbfbm"]).order_by(SurveyCbfResult.id.desc()))
    operation = "update" if result else "insert"
    before = snapshot_model(result) if result else None
    if result is None:
        result = SurveyCbfResult(tenant_code=tenant_code, region_code=group_region_code or region_code, contractor_uid=contractor_uid, initialized_at=now)
        db.add(result)
    result.tenant_code = tenant_code
    result.region_code = group_region_code or region_code
    result.contractor_uid = contractor_uid
    result.cbfbm = data["cbfbm"]
    result.cbflx = data["cbflx"]
    result.cbfmc = data["cbfmc"]
    result.cbfzjlx = data["cbfzjlx"]
    result.cbfzjhm = data["cbfzjhm"]
    result.cbfdz = data["cbfdz"]
    result.yzbm = data["yzbm"]
    result.lxdh = data.get("lxdh")
    result.cbfcysl = parse_int(data.get("cbfcysl"), default=0)
    result.cbfdcrq = parse_datetime(data.get("cbfdcrq")) or datetime.now()
    result.cbfdcy = data.get("cbfdcy") or current_user.real_name
    result.cbfdcjs = data.get("cbfdcjs")
    result.gsjs = data.get("gsjs")
    result.gsjsr = data.get("gsjsr")
    result.gsshrq = parse_datetime(data.get("gsshrq"))
    result.gsshr = data.get("gsshr")
    result.group_region_code = group_region_code
    result.group_region_name = group_region_name
    result.source_import_batch_id = result.source_import_batch_id or batch.id
    result.source_import_row_id = result.source_import_row_id or row_record.id
    result.last_import_batch_id = batch.id
    result.last_import_row_id = row_record.id
    db.flush()
    record_operation(db, batch, row_record, result, operation, before, chunk_no)
    return operation, result.cbfbm


def _gdb_member(db, batch, row_record, data, current_user, now, chunk_no):
    """成员行宽松导入：cbfbm/cyzjhm 等字段缺失也落库（导入即整理）。

    - 缺 cbfbm：挂不上承包方，tenant/region 退回批次/用户，contractor_uid 落空串；
    - 缺 cyzjhm：构不成稳定去重键，不做 upsert、直接插入为独立行，保住每一行待清洗；
    - upsert 命中时来源空值不覆盖已有非空值（缺则补、不清空）。
    """
    cbfbm = data.get("cbfbm") or ""
    cyzjhm = data.get("cyzjhm") or ""
    if cbfbm:
        data_access_service.ensure_code_in_scope(current_user, cbfbm, detail="out of scope")
        contractor = db.scalar(select(SurveyCbfResult).where(SurveyCbfResult.cbfbm == cbfbm).order_by(SurveyCbfResult.id.desc()))
    else:
        contractor = None
    # ⛔ 同 _import_member_row：承包方未入库时推导确定性 uid，避免成员成孤儿行。
    fallback_contractor_uid = str(uuid5(NAMESPACE_URL, f"survey:cbf:{cbfbm}")) if cbfbm else ""
    tenant_code = contractor.tenant_code if contractor else (data_access_service.get_tenant_code(current_user) or data_access_service.derive_tenant_code(batch.region_code))
    region_code = contractor.region_code if contractor else batch.region_code
    member_uid = str(uuid5(NAMESPACE_URL, f"survey:member:{cbfbm}:{cyzjhm}"))
    if cbfbm and cyzjhm:
        result = db.scalar(select(SurveyCbfJtcyResult).where(SurveyCbfJtcyResult.tenant_code == tenant_code, SurveyCbfJtcyResult.cbfbm == cbfbm, SurveyCbfJtcyResult.cyzjhm == cyzjhm))
    else:
        result = None
    operation = "update" if result else "insert"
    before = snapshot_model(result) if result else None
    if result is None:
        result = SurveyCbfJtcyResult(tenant_code=tenant_code, region_code=region_code, contractor_uid=contractor.contractor_uid if contractor else fallback_contractor_uid, member_uid=member_uid, initialized_at=now)
        db.add(result)
    result.tenant_code = tenant_code
    result.region_code = region_code
    result.contractor_uid = contractor.contractor_uid if contractor else (fallback_contractor_uid or result.contractor_uid or "")
    result.member_uid = member_uid
    result.cbfbm = cbfbm or (result.cbfbm or "")
    result.cyxm = data.get("cyxm") or (result.cyxm or "")
    result.cyzjlx = data.get("cyzjlx") or (result.cyzjlx or "")
    result.cyzjhm = cyzjhm or (result.cyzjhm or "")
    result.cyxb = data.get("cyxb") or (result.cyxb or "")
    result.yhzgx = data.get("yhzgx") or (result.yhzgx or "")
    result.cybz = data.get("cybz")
    result.sfgyr = _normalize_yes_no(data.get("sfgyr"))
    result.cybzsm = data.get("cybzsm")
    result.source_import_batch_id = result.source_import_batch_id or batch.id
    result.source_import_row_id = result.source_import_row_id or row_record.id
    result.last_import_batch_id = batch.id
    result.last_import_row_id = row_record.id
    db.flush()
    record_operation(db, batch, row_record, result, operation, before, chunk_no)
    return operation, f"{result.cbfbm}:{result.cyzjhm}"


def _gdb_fbf(db, batch, row_record, data, current_user, now, chunk_no):
    required = ["fbfbm", "fbfmc", "fbffzrxm", "fzrzjlx", "fzrzjhm", "fbfdz", "yzbm", "fbfdcy", "fbfdcrq"]
    ensure_required(data, required)
    data_access_service.ensure_code_in_scope(current_user, data["fbfbm"], detail="out of scope")
    region_code = resolve_effective_import_region(batch, current_user, data["fbfbm"], data.get("region_code"), batch.region_code)
    tenant_code = data_access_service.get_tenant_code(current_user) or data_access_service.derive_tenant_code(region_code)
    issuer_uid = str(uuid5(NAMESPACE_URL, f"survey:fbf:{data['fbfbm']}"))
    result = db.scalar(select(SurveyFbfResult).where(SurveyFbfResult.tenant_code == tenant_code, SurveyFbfResult.fbfbm == data["fbfbm"]).order_by(SurveyFbfResult.id.desc()))
    operation = "update" if result else "insert"
    before = snapshot_model(result) if result else None
    if result is None:
        result = SurveyFbfResult(tenant_code=tenant_code, region_code=region_code, issuer_uid=issuer_uid, initialized_at=now)
        db.add(result)
    result.tenant_code = tenant_code
    result.region_code = region_code
    result.issuer_uid = issuer_uid
    result.fbfbm = data["fbfbm"]
    result.fbfmc = data["fbfmc"]
    result.fbffzrxm = data["fbffzrxm"]
    result.fzrzjlx = data["fzrzjlx"]
    result.fzrzjhm = data["fzrzjhm"]
    result.lxdh = data.get("lxdh")
    result.fbfdz = data["fbfdz"]
    result.yzbm = data["yzbm"]
    result.fbfdcy = data["fbfdcy"]
    result.fbfdcrq = parse_datetime(data.get("fbfdcrq")) or datetime.now()
    result.fbfdcjs = data.get("fbfdcjs")
    result.source_import_batch_id = result.source_import_batch_id or batch.id
    result.source_import_row_id = result.source_import_row_id or row_record.id
    result.last_import_batch_id = batch.id
    result.last_import_row_id = row_record.id
    db.flush()
    record_operation(db, batch, row_record, result, operation, before, chunk_no)
    legacy = db.get(Fbf, data["fbfbm"])
    legacy_before = snapshot_model(legacy) if legacy else None
    if legacy is None:
        legacy = Fbf(fbfbm=data["fbfbm"])
        db.add(legacy)
    legacy.tenant_code = tenant_code
    legacy.region_code = region_code
    legacy.fbfmc = data["fbfmc"]
    legacy.fbffzrxm = data["fbffzrxm"]
    legacy.fzrzjlx = data["fzrzjlx"]
    legacy.fzrzjhm = data["fzrzjhm"]
    legacy.lxdh = data.get("lxdh")
    legacy.fbfdz = data["fbfdz"]
    legacy.yzbm = data["yzbm"]
    legacy.fbfdcy = data["fbfdcy"]
    legacy.fbfdcrq = result.fbfdcrq
    legacy.fbfdcjs = data.get("fbfdcjs")
    db.flush()
    record_operation(db, batch, row_record, legacy, "update" if legacy_before else "insert", legacy_before, chunk_no)
    return operation, result.fbfbm


def _gdb_cbdkxx(db, batch, row_record, data, current_user, now, chunk_no):
    required = ["dkbm", "fbfbm", "cbfbm", "cbjyqqdfs", "htmj", "cbhtbm", "cbjyqzbm"]
    ensure_required(data, required)
    data_access_service.ensure_code_in_scope(current_user, data["cbfbm"], detail="out of scope")
    region_code = resolve_effective_import_region(batch, current_user, data["cbfbm"], data.get("region_code"), batch.region_code)
    tenant_code = data_access_service.get_tenant_code(current_user) or data_access_service.derive_tenant_code(region_code)
    parcel_info_uid = str(uuid5(NAMESPACE_URL, f"survey:cbdkxx:{data['dkbm']}:{data['cbfbm']}"))
    result = db.scalar(select(SurveyCbdkxxResult).where(SurveyCbdkxxResult.tenant_code == tenant_code, SurveyCbdkxxResult.dkbm == data["dkbm"], SurveyCbdkxxResult.cbfbm == data["cbfbm"]).order_by(SurveyCbdkxxResult.id.desc()))
    operation = "update" if result else "insert"
    before = snapshot_model(result) if result else None
    if result is None:
        result = SurveyCbdkxxResult(tenant_code=tenant_code, region_code=region_code, parcel_info_uid=parcel_info_uid, initialized_at=now)
        db.add(result)
    result.tenant_code = tenant_code
    result.region_code = region_code
    result.parcel_info_uid = parcel_info_uid
    result.dkbm = data["dkbm"]
    result.fbfbm = data["fbfbm"]
    result.cbfbm = data["cbfbm"]
    result.cbjyqqdfs = data["cbjyqqdfs"]
    result.htmj = parse_decimal(data.get("htmj"), required=True)
    result.cbhtbm = data["cbhtbm"]
    result.lzhtbm = data.get("lzhtbm")
    result.cbjyqzbm = data["cbjyqzbm"]
    result.yhtmj = parse_decimal(data.get("yhtmj"))
    result.htmjm = parse_decimal(data.get("htmjm"))
    result.yhtmjm = parse_decimal(data.get("yhtmjm"))
    result.sfqqqg = _normalize_yes_no(data.get("sfqqqg"))
    result.source_import_batch_id = result.source_import_batch_id or batch.id
    result.source_import_row_id = result.source_import_row_id or row_record.id
    result.last_import_batch_id = batch.id
    result.last_import_row_id = row_record.id
    db.flush()
    record_operation(db, batch, row_record, result, operation, before, chunk_no)
    return operation, f"{result.dkbm}:{result.cbfbm}"


def _gdb_dk(db, batch, row_record, data, current_user, now, geometry, chunk_no):
    required = ["ysdm", "dkbm", "dkmc", "dklb", "dldj", "tdyt", "sfjbnt", "scmj"]
    ensure_required(data, required)
    data_access_service.ensure_code_in_scope(current_user, data["dkbm"], detail="out of scope")
    region_code = resolve_effective_import_region(batch, current_user, data["dkbm"], data.get("region_code"), batch.region_code)
    tenant_code = data_access_service.get_tenant_code(current_user) or data_access_service.derive_tenant_code(region_code)
    parcel_uid = str(uuid5(NAMESPACE_URL, f"survey:dk:{data['dkbm']}"))
    result = db.scalar(select(SurveyDkResult).where(SurveyDkResult.tenant_code == tenant_code, SurveyDkResult.dkbm == data["dkbm"]).order_by(SurveyDkResult.id.desc()))
    operation = "update" if result else "insert"
    before = snapshot_model(result) if result else None
    if result is None:
        result = SurveyDkResult(tenant_code=tenant_code, region_code=region_code, parcel_uid=parcel_uid, initialized_at=now)
        db.add(result)
    result.tenant_code = tenant_code
    result.region_code = region_code
    result.parcel_uid = parcel_uid
    result.bsm = parse_int(data.get("bsm"), default=0) if data.get("bsm") else None
    result.ysdm = data["ysdm"]
    result.dkbm = data["dkbm"]
    result.dkmc = data["dkmc"]
    result.syqxz = data.get("syqxz")
    result.dklb = data["dklb"]
    result.tdlylx = data.get("tdlylx")
    result.dldj = data["dldj"]
    result.tdyt = data["tdyt"]
    result.sfjbnt = _normalize_yes_no(data["sfjbnt"])
    result.scmj = parse_decimal(data.get("scmj"), required=True)
    result.dkdz = data.get("dkdz")
    result.dkxz = data.get("dkxz")
    result.dknz = data.get("dknz")
    result.dkbz = data.get("dkbz")
    result.dkbzxx = data.get("dkbzxx")
    result.zjrxm = data.get("zjrxm")
    result.source_import_batch_id = result.source_import_batch_id or batch.id
    result.source_import_row_id = result.source_import_row_id or row_record.id
    result.last_import_batch_id = batch.id
    result.last_import_row_id = row_record.id
    db.flush()
    write_dk_geometries(db, "survey_dk_result", {result.id: geometry})
    record_operation(db, batch, row_record, result, operation, before, chunk_no)
    return operation, result.dkbm


def write_dk_geometries(db, table_name, geometries_by_id):
    """把 GeoJSON 几何写入 geom 列。

    ⛔ 这里是"打标签"不是"投影转换"：调用方（progress.process_gdb_layers 的
    源坐标系闸门）已保证源 GDB 的坐标系 == 系统目标坐标系（TARGET_SRID），
    所以直接按目标 SRID 入库；闸门拦不住的错带数据在这里会静默存错坐标。
    """
    if not geometries_by_id:
        return
    stmt = text(f"""
        UPDATE {table_name}
        SET geom = CASE
            WHEN CAST(:geojson AS text) IS NULL THEN NULL
            ELSE ST_Multi(ST_SetSRID(ST_GeomFromGeoJSON(:geojson), {get_target_srid()}))
        END
        WHERE id = :row_id
    """)
    for row_id, geometry in geometries_by_id.items():
        db.execute(stmt, {"row_id": row_id, "geojson": json.dumps(geometry, ensure_ascii=False) if geometry else None})
    # 图幅编号自动生成：随图形写入重算（派生字段，2026-12-04）。
    if table_name == "survey_dk_result":
        from app.services.survey.image_number import refresh_parcel_image_numbers

        refresh_parcel_image_numbers(db, geometries_by_id.keys())


def recount_member_counts(db, contractor_codes, survey_batch_id=None):
    if not contractor_codes:
        return
    for code_chunk in chunks(list(contractor_codes), 500):
        counts = dict(db.execute(select(SurveyCbfJtcyResult.cbfbm, func.count(SurveyCbfJtcyResult.id)).where(SurveyCbfJtcyResult.cbfbm.in_(code_chunk)).group_by(SurveyCbfJtcyResult.cbfbm).execution_options(skip_tenant_scope=True)).all())
        results = db.scalars(select(SurveyCbfResult).where(SurveyCbfResult.cbfbm.in_(code_chunk)).execution_options(skip_tenant_scope=True)).all()
        for result in results:
            count = counts.get(result.cbfbm, 0)
            if result.cbfcysl != count:
                result.cbfcysl = count
    db.flush()


def recount_result_member_counts(db, contractor_codes, survey_batch_id):
    if not contractor_codes:
        return
    for code_chunk in chunks(list(contractor_codes), 5000):
        counts = dict(db.execute(select(SurveyCbfJtcyResult.cbfbm, func.count(SurveyCbfJtcyResult.id)).where(SurveyCbfJtcyResult.cbfbm.in_(code_chunk)).group_by(SurveyCbfJtcyResult.cbfbm)).all())
        contractors = db.scalars(select(SurveyCbfResult).where(SurveyCbfResult.cbfbm.in_(code_chunk)).order_by(SurveyCbfResult.cbfbm.asc(), SurveyCbfResult.id.desc())).all()
        for contractor in contractors:
            if not contractor.is_changed and contractor.survey_status == "not_surveyed":
                contractor.cbfcysl = counts.get(contractor.cbfbm, 0)


# ===========================================================================
# NY/T 2539 规范补齐表（2026-11-25）：属性表 upsert + 规范空间层落库
# ===========================================================================


def _raw(value):
    return value


def _dt(value):
    return parse_datetime(value)


def _dec(value):
    return parse_decimal(value)


def _int(value):
    return parse_int(value) if value not in (None, "") else None


def _bytes_field(value):
    if value in (None, ""):
        return None
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if isinstance(value, memoryview):
        return value.tobytes()
    # 二进制经 json_safe 变形（str/base64 文本）的不收，保持 NULL
    return None


def _bsm_int(value):
    if value in (None, ""):
        return None
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return None


def _attr_spec_converters(model):
    """按 ORM 列类型给字段挑转换器（Numeric→dec、Integer→int、其余→原样）。"""
    from sqlalchemy import inspect as sa_inspect

    converters = {}
    for attr in sa_inspect(model).mapper.column_attrs:
        python_type = attr.columns[0].type.python_type
        if python_type is Decimal:
            converters[attr.key] = _dec
        elif python_type is int:
            converters[attr.key] = _int
        elif python_type in (bytes, bytearray):
            converters[attr.key] = _bytes_field
        else:
            converters[attr.key] = _raw
    return converters


#: 属性表 upsert 规格：file_type → (模型, 判重键(字段, 转换器), 导入列集合)
NYT2539_ATTR_SPECS: dict = {
    "lzht": (Lzht, (("lzhtbm", _raw),), None),
    "cbjyqzdjb": (Cbjyqzdjb, (("cbjyqzbm", _raw),), None),
    "cbjyqz": (Cbjyqz, (("cbjyqzbm", _raw),), None),
    "cbjyqz_qzbf": (CbjyqzQzbf, (("cbjyqzbm", _raw), ("bfrq", _dt)), None),
    "cbjyqz_qzhf": (CbjyqzQzhf, (("cbjyqzbm", _raw), ("hfrq", _dt)), None),
    "cbjyqz_qzzx": (CbjyqzQzzx, (("cbjyqzbm", _raw), ("zxrq", _dt)), None),
    "qslyzlfj": (Qslyzlfj, (("cbjyqzbm", _raw), ("zlfjbh", _raw)), None),
}


def _import_nyt2539_attr_row(db, batch, row_record, file_type, data, current_user, now, chunk_no):
    """规范属性表（LZHT/CBJYQZDJB/CBJYQZ/QZBF/QZHF/QZZX/QSLYZLFJ）upsert。

    判重键与 entity_key 对齐：lzhtbm / cbjyqzbm / (cbjyqzbm+日期) / (cbjyqzbm+附件编号)。
    租户取导入人所在租户；区域按 cbfbm/fbfbm/lzhtbm 严格判定（与 _gdb_cbht 同口径）。
    """
    model, key_fields, _ = NYT2539_ATTR_SPECS[file_type]
    ensure_required(data, [name for name, _ in key_fields])
    tenant_code = (
        data_access_service.get_tenant_code(current_user)
        or data_access_service.derive_tenant_code(batch.region_code)
    )
    region_code = resolve_effective_import_region(
        batch, current_user,
        data.get("cbfbm"), data.get("fbfbm"), data.get("cfbbm"), batch.region_code,
    )
    converters = _attr_spec_converters(model)
    key_values = {name: conv(data.get(name)) for name, conv in key_fields}
    result = None
    if all(value is not None for value in key_values.values()):
        filters = [getattr(model, name) == value for name, value in key_values.items()]
        result = db.scalar(
            select(model)
            .where(model.tenant_code == tenant_code, *filters)
            .execution_options(skip_tenant_scope=True)
        )
    operation = "update" if result else "insert"
    before = snapshot_model(result) if result else None
    if result is None:
        result = model(tenant_code=tenant_code, region_code=region_code)
        db.add(result)
    result.tenant_code = tenant_code
    result.region_code = region_code
    for name, conv in key_fields:
        setattr(result, name, key_values[name])
    skip = {"id", "tenant_code", "region_code", "source_import_batch_id", "last_import_batch_id", "created_at", "updated_at"} | set(key_values)
    for name, converter in converters.items():
        if name in skip:
            continue
        setattr(result, name, converter(data.get(name)))
    result.source_import_batch_id = result.source_import_batch_id or batch.id
    result.last_import_batch_id = batch.id
    db.flush()
    record_operation(db, batch, row_record, result, operation, before, chunk_no)
    return operation, ":".join(str(key_values[name]) for name, _ in key_fields)


#: 规范空间层（ORM 建模、Shape 几何列在 migrations 上）：file_type → 模型
NYT2539_SPATIAL_MODELS: dict = {
    "kzd": Kzd,
    "xjqy": Xjqy,
    "cjqy": Cjqy,
    "zjqy": Zjqy,
    "dzdw": Dzdw,
    "xzdw": Xzdw,
    "mzdw": Mzdw,
    "zj": Zj,
}

#: 规范空间层的几何类型（决定 Shape 写入是否 ST_Multi）
NYT2539_SPATIAL_GEOM_TYPE: dict = {
    "kzd": "point",
    "xjqy": "multipolygon",
    "cjqy": "multipolygon",
    "zjqy": "multipolygon",
    "dzdw": "point",
    "xzdw": "multilinestring",
    "mzdw": "multipolygon",
    "zj": "point",
}


def write_spec_layer_geometry(db, table_name, row_id, geometry, geom_kind):
    """规范空间层几何落库（Shape 列，与 write_dk_geometries 同一"打标签"口径）。"""
    if not geometry or row_id is None:
        return
    if geom_kind == "point":
        geom_expr = f"ST_SetSRID(ST_GeomFromGeoJSON(:geojson), {get_target_srid()})"
    else:
        geom_expr = f"ST_Multi(ST_SetSRID(ST_GeomFromGeoJSON(:geojson), {get_target_srid()}))"
    stmt = text(
        f'UPDATE {table_name} SET "Shape" = {geom_expr} WHERE objectid = :row_id'
    )
    db.execute(
        stmt,
        {
            "row_id": row_id,
            "geojson": json.dumps(geometry, ensure_ascii=False) if geometry else None,
        },
    )


def _import_nyt2539_spatial_row(db, batch, row_record, file_type, data, current_user, now, geometry, chunk_no):
    """规范空间层（KZD/XJQY/CJQY/ZJQY/DZDW/XZDW/MZDW/ZJ）按 BSM upsert。

    GIS 图层数据无租户归属；同 BSM 重导覆盖（先查后改）。几何写 Shape 列。
    """
    model = NYT2539_SPATIAL_MODELS[file_type]
    bsm = _bsm_int(data.get("bsm"))
    if bsm is None:
        raise ValueError("missing required field: bsm")
    result = db.scalar(select(model).where(model.bsm == bsm).execution_options(skip_tenant_scope=True))
    operation = "update" if result else "insert"
    before = snapshot_model(result) if result else None
    if result is None:
        result = model()
        db.add(result)
    result.bsm = bsm
    result.ysdm = data.get("ysdm")
    converters = _attr_spec_converters(model)
    skip = {"objectid", "bsm", "ysdm", "source_import_batch_id", "last_import_batch_id"}
    for name, converter in converters.items():
        if name in skip:
            continue
        setattr(result, name, converter(data.get(name)))
    result.source_import_batch_id = result.source_import_batch_id or batch.id
    result.last_import_batch_id = batch.id
    db.flush()
    write_spec_layer_geometry(
        db, model.__tablename__, result.objectid, geometry, NYT2539_SPATIAL_GEOM_TYPE[file_type]
    )
    record_operation(db, batch, row_record, result, operation, before, chunk_no)
    return operation, str(bsm)


#: 底图口径的规范层（raw SQL 表，非 ORM）：file_type → (表名, 几何列, 列清单)
_NYT2539_RAW_LAYERS: dict = {
    "xjxzq": (
        "xzq", "SHAPE",
        ('"BSM"', '"YSDM"', '"XZQDM"', '"XZQMC"'),
        ("bsm", "ysdm", "xzqdm", "xzqmc"),
    ),
    "qyjx": (
        "xzqjx", "SHAPE",
        ('"BSM"', '"YSDM"', '"JXLX"', '"JXXZ"'),
        ("bsm", "ysdm", "jxlx", "jxxz"),
    ),
    "jbntbhq": (
        "jbntbhq", "Shape",
        ('"BSM"', '"YSDM"', '"BHQBH"', '"XZQDM"', '"XZQMC"', '"TBBH"', '"DLBM"', '"DLMC"', '"JBNTMJ"', '"BZ"'),
        ("bsm", "ysdm", "bhqbh", "xzqdm", "xzqmc", "tbbh", "dlbm", "dlmc", "jbntmj", "bz"),
    ),
}


def _import_nyt2539_raw_layer_row(db, batch, row_record, file_type, data, current_user, now, geometry, chunk_no):
    """底图口径规范层（XJXZQ→xzq / QYJX→xzqjx / JBNTBHQ→jbntbhq）按 BSM 覆盖导入。

    这三张表是 raw SQL 底图层（OBJECTID 走序列 DEFAULT），无法走 ORM 回滚框架：
    同 BSM 重导覆盖（先删后插），**批次回滚不还原这三层**（与 xzq/dltb 等底图层的
    管理口径一致，重导即恢复）。DataImportRow 记录保留实体键做追溯。
    """
    table_name, geom_col, columns, fields = _NYT2539_RAW_LAYERS[file_type]
    bsm = data.get("bsm")
    if bsm in (None, ""):
        raise ValueError("missing required field: bsm")
    bsm = str(bsm).strip()
    db.execute(text(f'DELETE FROM public.{table_name} WHERE "BSM" = :bsm'), {"bsm": bsm})
    params = {"bsm": bsm}
    for column, field in zip(columns[1:], fields[1:]):
        params[field] = data.get(field)
    col_sql = ", ".join(columns)
    placeholder_sql = ", ".join(f":{field}" for field in fields)
    objectid = db.execute(
        text(f'INSERT INTO public.{table_name} ({col_sql}) VALUES ({placeholder_sql}) RETURNING "OBJECTID"'),
        params,
    ).scalar()
    if geometry and objectid:
        geojson = json.dumps(geometry, ensure_ascii=False)
        db.execute(
            text(
                f'UPDATE public.{table_name} SET "{geom_col}" = '
                f"ST_Multi(ST_SetSRID(ST_GeomFromGeoJSON(:geojson), {get_target_srid()})) "
                f'WHERE "OBJECTID" = :row_id'
            ),
            {"row_id": objectid, "geojson": geojson},
        )
    db.flush()
    record_operation(db, batch, row_record, None, "insert", None, chunk_no)
    return "insert", bsm
