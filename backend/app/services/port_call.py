"""港口挂靠领域服务：跨模块业务链路（航次→挂靠、挂靠→通关、挂靠→卸货核对）校验。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.cross_module import (
    discharge_reconciliation_values,
    manifest_credential_state,
    port_call_in_sequence,
    upsert_discharge_check,
    voyage_exists,
)
from app.store import store


class PortCallService(BaseModuleService):
    MODULE = "port_call"
    ENTITY = "挂靠记录"
    OPERATION_TERM = "确认挂靠"
    LIST_FIELDS = ["航次编号", "挂靠港口", "预计到港", "实际到港", "离港时间", "停留原因", "代理人员", "备注说明"]
    REQUIRED_FIELDS = ["航次编号", "挂靠港口", "预计到港"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已离港"]
    ACTION_RULES = {"确认挂靠": "已确认", "延长停留": "待确认", "申报离港": "已离港"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]] | tuple[dict[str, Any] | None, str]:
        # 跨模块校验必须在创建条目之前执行，避免自身条目影响顺序判断

        # 跨模块校验：航次必须存在
        voyage_id = values.get("航次编号", "")
        if voyage_id:
            ok, msg = voyage_exists(voyage_id)
            if not ok:
                return None, f"挂靠登记失败：{msg}"

        # 跨模块校验：前一个挂靠必须已离港
        if voyage_id:
            ok, msg = port_call_in_sequence(voyage_id)
            if not ok:
                return None, f"挂靠登记失败：{msg}"

        # 基础必填校验和创建
        entry, missing = super().create_entry(values)
        if entry is None:
            return None, missing
        return entry, []

    def _build_check(self, entry: dict[str, Any]) -> dict[str, Any]:
        values = discharge_reconciliation_values(
            entry.get("航次编号", ""),
            entry.get("id", ""),
        )
        return upsert_discharge_check(entry.get("id", ""), values)

    def run_action(
        self,
        entry_id: int,
        action: str,
        *,
        context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        context = dict(context or {})

        if action == "生成卸货核对":
            check = self._build_check(entry)
            return entry, f"已生成卸货核对单 {check['id']}：{check['核对依据']}"

        if action == "申报离港":
            voyage_id = entry.get("航次编号", "")

            # 拒签的舱单回执不能当作出港凭据
            ok, msg = manifest_credential_state(voyage_id)
            if not ok:
                return None, f"申报离港失败：{msg}"

            # 没有指定核对单时，默认取本挂靠自己最新的一张待核对单
            check_id = str(context.get("核对单编号") or "").strip()
            own_checks = [
                row for row in store.aux_rows("discharge_check")
                if str(row.get("挂靠记录编号", "")) == str(entry_id)
            ]
            if not check_id and own_checks:
                check_id = str(own_checks[-1].get("id", ""))
            if not check_id:
                return None, "申报离港失败：尚未生成本次挂靠的卸货核对单"

            check = next(
                (row for row in store.aux_rows("discharge_check") if str(row.get("id", "")) == check_id),
                None,
            )
            if check is None:
                return None, f"申报离港失败：核对单 {check_id} 不存在"
            # 另一挂靠的核对单不能拿来申报本次离港，页面退回且该港保留原状态
            if str(check.get("挂靠记录编号", "")) != str(entry_id):
                return None, f"申报离港失败：核对单 {check_id} 不属于本次挂靠，请在当前挂靠重新办理"
            if check.get("status") == "已核对":
                return None, f"申报离港失败：核对单 {check_id} 已完成卸货核对"

            # 实卸件数必须与核对单上的实际回执一致
            reported = str(context.get("实卸件数") or "").strip()
            try:
                reported_pieces = int(reported)
            except (TypeError, ValueError):
                return None, "申报离港失败：请按核对单填写实卸件数"
            if reported_pieces != int(check.get("实卸件数", 0)):
                return None, (
                    f"申报离港失败：申报实卸 {reported_pieces} 件与核对单实际回执 "
                    f"{check.get('实卸件数', 0)} 件不一致"
                )

            result, msg = super().run_action(entry_id, action, context=context)
            if result is None:
                return None, msg
            result["实卸件数"] = str(reported_pieces)
            result["核对单编号"] = check_id
            check["status"] = "已核对"
            check["pending"] = False
            check["确认实卸件数"] = str(reported_pieces)
            return result, f"挂靠记录已申报离港，确认实卸 {reported_pieces} 件"

        return super().run_action(entry_id, action, context=context)

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        rows, total = super().list_entries(
            filters=filters, keyword=keyword, status=status, page=page, size=size)
        return [self.detail_view(row) for row in rows], total

    def detail_view(self, entry: dict[str, Any]) -> dict[str, Any]:
        view = dict(entry)
        checks = [
            dict(row) for row in store.aux_rows("discharge_check")
            if str(row.get("挂靠记录编号", "")) == str(entry.get("id", ""))
        ]
        view["卸货核对单"] = checks
        confirmed = [row for row in checks if row.get("status") == "已核对"]
        if confirmed:
            view["实卸件数"] = confirmed[-1].get("确认实卸件数", confirmed[-1].get("实卸件数", ""))
        return view
