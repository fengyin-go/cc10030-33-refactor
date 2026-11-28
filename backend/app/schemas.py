"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    # 允许调用方在动作载荷里直接附加跨模块凭据（如 核对单编号 / 实卸件数），
    # 这些字段会被归并进 context，领域服务按需读取。
    model_config = ConfigDict(extra="allow")

    action: str
    remark: str | None = None
    # 动作附带的跨模块凭据（如离港申报携带本次挂靠的核对单编号与实卸件数）
    context: dict[str, Any] = Field(default_factory=dict)

    def merged_context(self) -> dict[str, Any]:
        merged = dict(self.context)
        extras = self.model_extra or {}
        for key, value in extras.items():
            if key not in ("action", "remark"):
                merged.setdefault(key, value)
        return merged
