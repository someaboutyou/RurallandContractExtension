from pydantic import BaseModel, Field


class ContractTemplateRead(BaseModel):
    key: str | None = None
    title: str | None = None
    name: str
    content: str
    updatedAt: str | None = None
    size: int = 0
    # 区域变体命中信息（仅 regionCode 查询时返回）
    hit: str | None = None  # default / town / county
    hitRegionCode: str | None = None
    hitRegionName: str | None = None


class ContractTemplateUpdate(BaseModel):
    content: str = Field(min_length=1)


class ContractTemplatePreviewRequest(BaseModel):
    content: str = Field(min_length=1)


class ContractTemplatePreviewRead(BaseModel):
    renderedHtml: str


class PrintTemplateListItem(BaseModel):
    """打印模板管理页左侧清单条目。"""

    key: str
    title: str
    group: str
    filename: str
    note: str | None = None
    updatedAt: str | None = None
    size: int = 0
    available: bool = True
    overrideCount: int = 0


class PrintTemplateOverrideItem(BaseModel):
    """打印模板区域变体条目（清单与单读共用）。"""

    key: str
    regionCode: str
    regionName: str | None = None
    level: str | None = None  # town / county
    content: str | None = None
    updatedAt: str | None = None
    updatedBy: str | None = None
    size: int | None = None


class PrintTemplateOverrideSave(BaseModel):
    content: str = Field(min_length=1)


class PrintTemplateOverrideDelete(BaseModel):
    key: str
    regionCode: str
    regionName: str | None = None
