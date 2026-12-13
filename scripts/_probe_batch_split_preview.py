# -*- coding: utf-8 -*-
"""复现前端 preview 调用，打印完整响应体，定位 200 下的异常。"""
import os, sys, json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _line in (ROOT / "runtime" / ".state" / "runtime.env").read_text(encoding="utf-8-sig").splitlines():
    _line = _line.strip()
    if _line and not _line.startswith("#") and "=" in _line:
        _k, _v = _line.split("=", 1)
        os.environ.setdefault(_k.strip(), _v.strip())
os.environ.setdefault("DATABASE_PORT", "15432")
sys.path.insert(0, str(ROOT / "backend"))

from app.db.session import SessionLocal
from app.services.survey_service import survey_service
from app.services import user_service
from app.core.security import create_access_token
from fastapi import HTTPException

db = SessionLocal()
# 与后端权限口径一致的管理员
from app.models.user import User
admin = db.query(User).filter(User.username == "admin").first()
if admin is None:
    admin = db.query(User).first()
print("admin:", admin.id, admin.username)

# 批次 14 第一个承包户任务
from app.services.survey.base import SurveyServiceBase
batch = survey_service._ensure_batch(db, 14)
print("batch ok:", batch.id)

# 合成大地块：位于用户截图区域(120.603, 44.403 附近)，约 174.44 亩 = 116293.4 ㎡
import math
lng0, lat0 = 120.600, 44.400
d_lng = 0.010  # ~0.78km
d_lat = 0.011  # ~1.22km
big = {
    "type": "Polygon",
    "coordinates": [[
        [lng0, lat0], [lng0 + d_lng, lat0],
        [lng0 + d_lng, lat0 + d_lat], [lng0, lat0 + d_lat],
        [lng0, lat0],
    ]],
}

# 取批次承包户 uid
from sqlalchemy import select
from app.models.survey import SurveyCbfBase
rows = db.scalars(select(SurveyCbfBase).where(SurveyCbfBase.batch_id == 14).limit(3)).all()
uids = [r.contractor_uid for r in rows]
print("uids:", uids)
if not uids:
    print("NO CONTRACTORS"); sys.exit(0)

# 大地块实测面积 → 分配 174.4409 亩
summary = None
try:
    result = survey_service.preview_batch_split(db, 14, {
        "bigParcelGeometry": big,
        "bigParcelGeometrySrid": 4326,
        "bigParcelName": "probe",
        "direction": {"type": "edge", "edgeIndex": 0},
        "allocations": [{"contractorUid": u, "areaMu": 58.1469} for u in uids],
        "namePrefix": "探针",
    }, admin)
    summary = result
except HTTPException as e:
    print("HTTPException:", e.status_code, e.detail)
    sys.exit(0)

print("=== summary keys:", sorted(summary.keys()))
print(json.dumps({k: v for k, v in summary.items() if k != "parts"}, ensure_ascii=False, default=str)[:800])
part0 = (summary.get("parts") or [{}])[0]
print("=== part0 keys:", sorted(part0.keys()))
print("=== part0 geometry type:", (part0.get("geometry") or {}).get("type"))
print("=== part0 index:", part0.get("index"), "partAreaMu:", part0.get("partAreaMu"))
