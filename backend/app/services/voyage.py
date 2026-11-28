"""航次编排领域服务：跨模块业务链路（船舶+航线→航次、租船合约→航次、航次→货物/舱单）校验。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.cross_module import (
    charter_active_for_vessel,
    loaded_cargo_basis,
    route_confirmed,
    vessel_confirmed,
    voyage_complete_triggers_manifest,
)


class VoyageService(BaseModuleService):
    MODULE = "voyage"
    ENTITY = "航次"
    OPERATION_TERM = "签认航次"
    LIST_FIELDS = ["船舶编号", "航线编号", "计划离港", "计划到港", "实际离港", "实际到港", "航次状态", "备注说明"]
    REQUIRED_FIELDS = ["船舶编号", "航线编号", "计划离港"]
    STATUS_ORDER = ["草稿", "待签认", "已签认", "已完成"]
    ACTION_RULES = {"签认航次": "已签认", "推迟离港": "待签认", "标记完成": "已完成"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]] | tuple[dict[str, Any] | None, str]:
        # 基础必填校验
        entry, missing = super().create_entry(values)
        if entry is None:
            return None, missing

        # 跨模块校验：船舶必须已确认
        vessel_id = values.get("船舶编号", "")
        ok, msg = vessel_confirmed(vessel_id)
        if not ok:
            return None, f"创建航次失败：{msg}"

        # 跨模块校验：航线必须已确认
        route_id = values.get("航线编号", "")
        ok, msg = route_confirmed(route_id)
        if not ok:
            return None, f"创建航次失败：{msg}"

        # 跨模块校验：租船合约必须有效
        ok, msg = charter_active_for_vessel(vessel_id)
        if not ok:
            return None, f"创建航次失败：{msg}"

        return entry, []

    def run_action(
        self,
        entry_id: int,
        action: str,
        *,
        context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        # 标记完成时触发舱单待签发；已装载判断只在本动作开始时取一次，
        # 状态更新与提示都基于同一份依据，避免同一次动作出现两种结论。
        if action == "标记完成":
            voyage_id = (self.get_entry(entry_id) or {}).get("id", entry_id)
            basis = loaded_cargo_basis(voyage_id)
            context = dict(context or {})
            context["loaded_basis"] = basis

        result, msg = super().run_action(entry_id, action, context=context)
        if result is not None and action == "标记完成":
            basis = (context or {}).get("loaded_basis")
            if voyage_complete_triggers_manifest(entry_id, basis):
                msg = "航次已完成，请关注舱单编制"
            if basis is not None:
                result["完成时已装载货票"] = ",".join(str(cid) for cid in basis.cargo_ids)
        return result, msg
