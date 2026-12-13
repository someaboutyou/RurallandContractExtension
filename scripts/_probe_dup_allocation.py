# -*- coding: utf-8 -*-
import os, sys, json
from pathlib import Path
ROOT = Path(r"E:/Work/RurallandContractExtension")
for _line in (ROOT / "runtime" / ".state" / "runtime.env").read_text(encoding="utf-8-sig").splitlines():
    _line = _line.strip()
    if _line and not _line.startswith("#") and "=" in _line:
        _k, _v = _line.split("=", 1)
        os.environ.setdefault(_k.strip(), _v.strip())
sys.path.insert(0, str(ROOT / "backend"))

from app.db.session import SessionLocal
from app.services.survey_service import survey_service
from app.models.user import User
from sqlalchemy import select
from app.models.survey import SurveyCbfBase

db = SessionLocal()
admin = db.query(User).filter(User.username == "admin").first()
uids = db.scalars(select(SurveyCbfBase.contractor_uid).where(SurveyCbfBase.batch_id == 14).limit(2)).all()
# 重复承包户：第一户出现两次 + 第二户一次；自定义名称
big = {"type": "Polygon", "coordinates": [[[120.600,44.400],[120.610,44.400],[120.610,44.411],[120.600,44.411],[120.600,44.400]]]}
r = survey_service.preview_batch_split(db, 14, {
    "bigParcelGeometry": big, "bigParcelGeometrySrid": 4326, "bigParcelName": "probe2",
    "direction": {"type": "edge", "edgeIndex": 0},
    "allocations": [
        {"contractorUid": uids[0], "areaMu": 10.0, "dkmc": "东头地"},
        {"contractorUid": uids[0], "areaMu": 20.0, "dkmc": None},
        {"contractorUid": uids[1], "areaMu": 30.0},
    ],
    "namePrefix": "probe2",
}, admin)
print("parts:", len(r["parts"]))
print("rows uid重复:", [p["contractorUid"][:8] for p in r["parts"]])
print("part geometry ok:", all(p.get("geometry") for p in r["parts"]))
print("PASS: 重复承包户预览可用")
