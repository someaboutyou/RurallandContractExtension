from typing import Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResponse(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    pageSize: int
    # 承包方管理列表「只看未调查」开关旁的批次底数（{notStarted, surveyed}）。
    # 只有 survey 任务列表接口会填充它；其余分页接口不传 → 序列化时自动省略。
    # ⛔ 必须声明在这里：FastAPI 的 response_model 是白名单，未声明的字段会被
    #    pydantic 静默滤掉（服务层返回了、HTTP 响应里却没有）。
    surveySummary: dict | None = Field(default=None, serialization_alias=None, description="批次内未调查/已调查户数")
