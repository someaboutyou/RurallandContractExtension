from datetime import datetime

from pydantic import BaseModel


class TifImageryRead(BaseModel):
    id: int
    name: str
    sizeBytes: int
    epsg: int | None
    width: int | None
    height: int | None
    overviewLevels: str | None
    hasOverviews: bool
    uploadedBy: str | None
    source: str
    createdAt: datetime


class TifImageryScanResult(BaseModel):
    registered: list[str]
    removed: list[str]
