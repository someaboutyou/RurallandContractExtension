from datetime import datetime

from pydantic import BaseModel, Field


class DataImportBatchCreate(BaseModel):
    importName: str = Field(min_length=1, max_length=120)
    importType: str = Field(default="initial_build", max_length=32)
    sourceType: str = Field(default="csv", max_length=32)
    sourceOrg: str | None = Field(default=None, max_length=120)
    regionCode: str | None = Field(default=None, max_length=32)
    regionName: str | None = Field(default=None, max_length=120)
    remark: str | None = None


class DataImportBatchRead(BaseModel):
    id: int
    importNo: str
    importName: str
    importType: str
    sourceType: str
    sourceName: str | None = None
    sourceOrg: str | None = None
    regionCode: str | None = None
    regionName: str | None = None
    status: str
    totalCount: int
    successCount: int
    failedCount: int
    warningCount: int
    linkedSurveyBatchId: int | None = None
    importedByName: str | None = None
    importedAt: datetime | None = None
    remark: str | None = None
    createdAt: datetime


class DataImportFileRead(BaseModel):
    id: int
    importBatchId: int
    fileType: str
    originalName: str
    parseStatus: str
    rowCount: int
    errorCount: int
    uploadedAt: datetime | None = None


class DataImportRowRead(BaseModel):
    id: int
    rowNo: int
    entityType: str
    entityKey: str | None = None
    operationType: str
    status: str
    targetTable: str | None = None
    targetId: str | None = None
    errorMessage: str | None = None
    warningMessage: str | None = None
    rawData: dict | None = None
    normalizedData: dict | None = None
    createdAt: datetime


class DataImportRowReimport(BaseModel):
    """失败行人工修正后重新导入：data 为修正后的字段值（覆盖原 normalized_data）。"""

    data: dict


class DataImportRowsBatchReimport(BaseModel):
    """批量重试导入失败行：rowIds 为空 = 重试批次内全部失败行。"""

    rowIds: list[int] | None = None


class DataImportJobRead(BaseModel):
    batchId: int
    jobId: str
    status: str
    # 预检扩展字段：标准包无冲突 started=True 直接进后台；需要用户确认时
    # status="needs_confirmation" + confirmReason（region_conflict=区域占用
    # 冲突 / non_standard=非标准包发现清单），携带已落盘文件名等确认后
    # 走 confirm 接口导入
    started: bool = True
    confirmReason: str | None = None
    kind: str | None = None
    storedFile: str | None = None
    inspection: dict | None = None
    # 区域占用冲突提示文案（只提示不拦截，确认后才导入）
    warnings: list[str] = []


class DataImportConfirmRequest(BaseModel):
    """确认后导入：storedFile 为上传接口返回的已落盘文件名；kind 区分 GDB / 国标包。"""

    storedFile: str = Field(min_length=1, max_length=255)
    kind: str = Field(default="gb_package", pattern="^(gb_package|gdb)$")


class DataImportProgressRead(BaseModel):
    batchId: int
    jobId: str | None = None
    status: str
    currentLayer: str | None = None
    totalRows: int = 0
    processedRows: int = 0
    successRows: int = 0
    failedRows: int = 0
    percent: float = 0
    message: str | None = None
    cancelRequested: bool = False
    startedAt: str | None = None
    updatedAt: str | None = None
