"""舱单编制领域服务：跨模块业务链路（货物→舱单→幂等）校验。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.cross_module import (
    duplicate_manifest_check,
    loaded_cargo_basis,
    voyage_exists,
)


class ManifestService(BaseModuleService):
    MODULE = "manifest"
    ENTITY = "舱单"
    OPERATION_TERM = "签发舱单"
    LIST_FIELDS = ["航次编号", "货物清单", "托运方汇总", "件数合计", "吨位合计", "编制日期", "签发人员", "备注说明"]
    REQUIRED_FIELDS = ["航次编号", "货物清单", "托运方汇总"]
    STATUS_ORDER = ["草稿", "待签发", "已签发", "已归档"]
    ACTION_RULES = {"签发舱单": "已签发", "退回修正": "草稿", "归档舱单": "已归档"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]] | tuple[dict[str, Any] | None, str]:
        # 基础必填校验
        entry, missing = super().create_entry(values)
        if entry is None:
            return None, missing

        # 跨模块校验：航次必须存在
        voyage_id = values.get("航次编号", "")
        if voyage_id:
            ok, msg = voyage_exists(voyage_id)
            if not ok:
                return None, f"舱单编制失败：{msg}"

        return entry, []

    def run_action(
        self,
        entry_id: int,
        action: str,
        *,
        context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        # 幂等校验：重复签认同一舱单不重复更新
        if action == "签发舱单":
            entry = self.get_entry(entry_id)
            if entry:
                voyage_id = entry.get("航次编号", "")
                if voyage_id:
                    ok, msg = duplicate_manifest_check(voyage_id)
                    if not ok:
                        # 检查当前舱单是否已经是已签发
                        if entry.get("status") == "已签发":
                            return entry, "舱单已签发，无需重复操作"
                        return None, f"签发失败：{msg}"

                # 统一从「已装载货物依据」取判断：依据在本次动作开始时抓取一次，
                # 之后即使有货票补报卸货，重读依据也不会改变这次签发的内容。
                if voyage_id:
                    basis = loaded_cargo_basis(voyage_id)
                    context = dict(context or {})
                    context["loaded_basis"] = basis
                    if not basis.has_loaded:
                        return None, f"签发失败：航次 {voyage_id} 没有已装载货物"

        result, msg = super().run_action(entry_id, action, context=context)
        if result is not None and action == "签发舱单":
            basis = (context or {}).get("loaded_basis")
            if basis is not None:
                # 把本次签发所依据的整份快照与纳入货票编号落到舱单上，
                # 供经办人核对“该票是否确实被这份签发纳入”。
                result["已装载货物依据"] = basis.as_dict()
                result["纳入货票编号"] = ",".join(str(cid) for cid in basis.cargo_ids)
                result["受理编号"] = f"MANI-SIGN-{result.get('id', '')}"
        if result is not None and action == "退回修正":
            # 退回即拒签：撤掉上一次的签发快照，失败回执不能继续当作生效凭据。
            for field in ("已装载货物依据", "纳入货票编号", "受理编号"):
                result.pop(field, None)
        return result, msg

    def detail_view(self, entry: dict[str, Any]) -> dict[str, Any]:
        # 已签发的舱单以此快照为准展示纳入的货票，不随之后卸货而变化。
        view = dict(entry)
        basis = entry.get("已装载货物依据")
        if isinstance(basis, dict):
            view["纳入货票"] = basis.get("bills", [])
            view["纳入件数"] = basis.get("piece_total")
            view["纳入吨位"] = basis.get("tonnage_total")
            view["依据抓取时间"] = basis.get("captured_at")
        return view
