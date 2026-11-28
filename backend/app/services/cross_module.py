"""跨模块查询与校验辅助函数：航次编排业务链路中的交叉验证逻辑。

每个函数都基于真实数据流设计，用于各领域服务在登记和动作执行时
检查跨模块约束。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.store import store


# 货票快照字段：判定“已装载”时一次性拷贝，后续货物状态变化不影响这份依据。
_BILL_FIELDS = ("货物品名", "托运方", "件数", "总吨数", "装货港", "卸货港")


def _as_int(value: Any, default: int = 0) -> int:
    """把件数等字段转成整数；无法解析时退回默认值。"""
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    """把吨位等字段转成浮点数；无法解析时退回默认值。"""
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@dataclass(frozen=True)
class LoadedCargoBasis:
    """本航次的一份已装载货物依据。

    依据里的货票在判定瞬间完成拷贝：即使签发的同一时刻有货票补报卸货，
    本次动作后续所有效果（校验、舱单内容、核对单）都只读这一份快照，
    不会出现签发结果与卸货回执互相矛盾。
    """

    voyage_id: str
    bills: tuple[dict[str, Any], ...]
    captured_at: str

    def __bool__(self) -> bool:
        return bool(self.bills)

    @property
    def has_loaded(self) -> bool:
        return bool(self.bills)

    @property
    def cargo_ids(self) -> list[int]:
        return [int(bill["id"]) for bill in self.bills if "id" in bill]

    @property
    def piece_total(self) -> int:
        return sum(_as_int(bill.get("件数")) for bill in self.bills)

    @property
    def tonnage_total(self) -> float:
        return round(sum(_as_float(bill.get("总吨数")) for bill in self.bills), 3)

    def bills_copy(self) -> list[dict[str, Any]]:
        """返回可安全落库的依据快照，调用方修改不会回写。"""
        return [dict(bill) for bill in self.bills]

    def as_dict(self) -> dict[str, Any]:
        return {
            "voyage_id": self.voyage_id,
            "captured_at": self.captured_at,
            "cargo_ids": self.cargo_ids,
            "piece_total": self.piece_total,
            "tonnage_total": self.tonnage_total,
            "bills": self.bills_copy(),
        }


def loaded_cargo_basis(voyage_id: str | int) -> LoadedCargoBasis:
    """统一判定本航次的已装载货物，返回由已装载货票组成的「已装载货物依据」。

    只有状态为「已装载」的货票会进入依据；已确认卸货的货票按现有规则
    不再进入新的已装载集合。舱单签发与航次完成都必须从这里取得判断。
    """
    voyage_key = str(voyage_id)
    bills: list[dict[str, Any]] = []
    for cargo_row in store.rows("cargo"):
        if str(cargo_row.get("装载航次", "")) != voyage_key:
            continue
        if cargo_row.get("status") != "已装载":
            continue
        snapshot: dict[str, Any] = {"id": int(cargo_row.get("id", 0))}
        snapshot.update({field: cargo_row.get(field) for field in _BILL_FIELDS})
        snapshot["纳入时状态"] = cargo_row.get("status")
        bills.append(snapshot)
    bills.sort(key=lambda bill: int(bill.get("id", 0)))
    return LoadedCargoBasis(voyage_id=voyage_key, bills=tuple(bills), captured_at=_now())


def require_entity(module: str, entity_id: str | int, label: str = "") -> dict[str, Any] | None:
    """按编号查找目标模块记录，未找到返回 None。"""
    try:
        entry_id = int(entity_id) if isinstance(entity_id, str) and entity_id.isdigit() else int(entity_id)
    except (ValueError, TypeError):
        return None
    return store.find(module, entry_id)


def entity_matches_status(
    module: str,
    entity_id: str | int,
    expected_statuses: list[str],
) -> tuple[bool, str]:
    """校验目标记录是否存在且状态在预期集合内。"""
    entry = require_entity(module, entity_id)
    if entry is None:
        return False, f"{module} 记录 {entity_id} 不存在"
    current_status = entry.get("status", "")
    if current_status not in expected_statuses:
        return False, f"{module} 记录 {entity_id} 状态为「{current_status}」，要求是 {expected_statuses}"
    return True, ""


def vessel_confirmed(vessel_id: str | int) -> tuple[bool, str]:
    """船舶必须已确认才能用于创建航次。"""
    return entity_matches_status("vessel", vessel_id, ["已确认"])


def route_confirmed(route_id: str | int) -> tuple[bool, str]:
    """航线必须已确认才能用于创建航次。"""
    return entity_matches_status("route", route_id, ["已确认"])


def vessel_not_sealed(vessel_id: str | int) -> tuple[bool, str]:
    """船舶未被封存才能创建航次。"""
    entry = require_entity("vessel", vessel_id)
    if entry is None:
        return False, f"船舶 {vessel_id} 不存在"
    if entry.get("status") == "已封存":
        return False, f"船舶 {vessel_id} 已被封存，不能创建新航次"
    return True, ""


def voyage_not_completed(voyage_id: str | int) -> tuple[bool, str]:
    """航次未完成才能关联新货物或船员排班。"""
    entry = require_entity("voyage", voyage_id)
    if entry is None:
        return False, f"航次 {voyage_id} 不存在"
    if entry.get("status") == "已完成":
        return False, f"航次 {voyage_id} 已完成，不允许新增关联记录"
    return True, ""


def voyage_exists(voyage_id: str | int) -> tuple[bool, str]:
    """航次存在性检查。"""
    entry = require_entity("voyage", voyage_id)
    if entry is None:
        return False, f"航次 {voyage_id} 不存在"
    return True, ""


def check_cargo_tonnage(voyage_id: str | int, cargo_tonnage: float) -> tuple[bool, str]:
    """货物登记时校验航次上全部货物总吨位不超船舶载重吨。"""
    voyage = require_entity("voyage", voyage_id)
    if voyage is None:
        return False, f"航次 {voyage_id} 不存在"

    vessel_id = voyage.get("船舶编号", "")
    vessel = require_entity("vessel", vessel_id)
    if vessel is None:
        return False, f"船舶 {vessel_id} 不存在"

    dwt_str = str(vessel.get("载重吨", "0"))
    try:
        dwt = float(dwt_str) if dwt_str.replace(".", "").isdigit() else 0
    except (ValueError, TypeError):
        dwt = 0

    # 计算现有货物总吨位
    existing_tonnage = 0.0
    for cargo_row in store.rows("cargo"):
        if str(cargo_row.get("装载航次", "")) == str(voyage_id) and cargo_row.get("status") != "已卸货":
            try:
                existing_tonnage += float(str(cargo_row.get("总吨数", 0)))
            except (ValueError, TypeError):
                pass

    if existing_tonnage + cargo_tonnage > dwt:
        return False, f"货物总吨位 {existing_tonnage + cargo_tonnage} 超过船舶载重吨 {dwt}"
    return True, ""


def check_crew_shift_overlap(
    crew_name: str,
    embark_date: str,
    disembark_date: str,
    exclude_voyage_id: str | int | None = None,
) -> tuple[bool, str]:
    """同一船员不能同时在两个重叠航次中排班。"""
    from datetime import date as date_type

    try:
        new_start = date_type.fromisoformat(embark_date)
        new_end = date_type.fromisoformat(disembark_date)
    except (ValueError, TypeError):
        # 日期格式无法解析时不拦截（让基础校验处理）
        return True, ""

    for shift_row in store.rows("crew_shift"):
        if str(shift_row.get("船员姓名", "")) != crew_name:
            continue
        if shift_row.get("status") == "已下船":
            continue
        if exclude_voyage_id is not None and str(shift_row.get("id")) == str(exclude_voyage_id):
            continue

        exist_embark = str(shift_row.get("上船日期", ""))
        exist_disembark = str(shift_row.get("下船日期", ""))
        try:
            exist_start = date_type.fromisoformat(exist_embark)
            exist_end = date_type.fromisoformat(exist_disembark)
        except (ValueError, TypeError):
            continue

        # 日期重叠检测
        if new_start <= exist_end and new_end >= exist_start:
            return False, f"船员 {crew_name} 在 {embark_date} 至 {disembark_date} 与已有排班（{exist_embark} 至 {exist_disembark}）重叠"
    return True, ""


def port_call_in_sequence(voyage_id: str | int) -> tuple[bool, str]:
    """港口挂靠必须按航线顺序：前一个挂靠未离港不能新增后续挂靠。"""
    voyage = require_entity("voyage", voyage_id)
    if voyage is None:
        return True, ""  # 存在性由基础逻辑校验

    port_calls = [
        row for row in store.rows("port_call")
        if str(row.get("航次编号", "")) == str(voyage_id)
    ]
    # 按 id 模拟顺序
    port_calls.sort(key=lambda r: int(r.get("id", 0)))

    for i in range(len(port_calls) - 1):
        prev = port_calls[i]
        if prev.get("status") != "已离港":
            return False, f"前一个挂靠（{prev.get('挂靠港口', '')}）尚未离港，不能新增后续挂靠"
    return True, ""


def check_fuel_consumption_between_refuels(
    voyage_id: str | int,
    previous_fuel_qty: float,
) -> tuple[bool, str]:
    """同航次上一次加油后消耗未核验，不能新增燃料记录。"""
    fuel_logs = [
        row for row in store.rows("fuel_log")
        if str(row.get("船舶编号", "")) == str(voyage_id) or True
    ]
    # 查找最近一次待核验或草稿状态的燃料记录
    for log in fuel_logs:
        if log.get("status") in ("草稿", "待核验"):
            return False, "同航次存在未核验的燃料记录，请先完成核验"
    return True, ""


def weather_affects_voyage(sea_area: str) -> list[dict[str, Any]]:
    """气象预警影响特定海域后，返回经过该海域的未完成航次列表。"""
    affected_voyages: list[dict[str, Any]] = []
    for voyage_row in store.rows("voyage"):
        if voyage_row.get("status") == "已完成":
            continue
        # 通过航线查海域
        route_id = voyage_row.get("航线编号", "")
        route = require_entity("route", route_id)
        if route is None:
            continue
        # 检查航线经停港口是否涉及预警海域
        via_ports = str(route.get("经停港口", ""))
        if sea_area in via_ports:
            affected_voyages.append(voyage_row)
    return affected_voyages


def port_call_arrived(port_call_id: str | int) -> tuple[bool, str]:
    """港口挂靠已到达才能发起通关申报。"""
    return entity_matches_status("port_call", port_call_id, ["已确认"])


def clearance_approved_required(voyage_id: str | int) -> tuple[bool, str]:
    """航次有通关申报且审核通过才能允许装卸。"""
    for clearance_row in store.rows("clearance"):
        if str(clearance_row.get("航次编号", "")) == str(voyage_id):
            if clearance_row.get("status") != "审核通过":
                return False, f"航次 {voyage_id} 通关申报未审核通过"
    return True, ""


def actual_discharge_receipts(
    voyage_id: str | int,
) -> list[dict[str, Any]]:
    """取本航次已确认卸货的货票，作为卸货核对的“实际回执”。

    回执按航次归集：只要货票状态为「已卸货」就是一笔实际回执，
    挂靠记录只是把本航次这些回执汇总成一张可申报的核对单。
    """
    receipts: list[dict[str, Any]] = []
    for cargo_row in store.rows("cargo"):
        if str(cargo_row.get("装载航次", "")) != str(voyage_id):
            continue
        if cargo_row.get("status") != "已卸货":
            continue
        snapshot: dict[str, Any] = {"id": int(cargo_row.get("id", 0))}
        snapshot.update({field: cargo_row.get(field) for field in _BILL_FIELDS})
        snapshot["纳入时状态"] = cargo_row.get("status")
        receipts.append(snapshot)
    receipts.sort(key=lambda receipt: int(receipt.get("id", 0)))
    return receipts


def signed_manifest_for_voyage(voyage_id: str | int) -> dict[str, Any] | None:
    """取本航次已经生效（已签发/已归档）的舱单。"""
    for manifest_row in store.rows("manifest"):
        if str(manifest_row.get("航次编号", "")) != str(voyage_id):
            continue
        if manifest_row.get("status") in ("已签发", "已归档"):
            return manifest_row
    return None


def manifest_credential_state(voyage_id: str | int) -> tuple[bool, str]:
    """校验航次舱单凭据是否生效。

    只有已签发/已归档的舱单才能作为离港凭据；拒签（仍为草稿/待签发）时，
    港代理不能把失败回执当成生效过的舱单凭据。
    """
    manifests = [
        row for row in store.rows("manifest")
        if str(row.get("航次编号", "")) == str(voyage_id)
    ]
    if not manifests:
        return True, ""
    if any(row.get("status") in ("已签发", "已归档") for row in manifests):
        return True, ""
    return False, f"航次 {voyage_id} 的舱单尚未签发，失败回执不能作为离港凭据"


def discharge_reconciliation_values(
    voyage_id: str | int,
    port_call_id: str | int,
) -> dict[str, Any]:
    """按实际回执与已签发舱单生成一份卸货核对依据。

    实际回执来自货物状态「已卸货」；舱单信息来自签发时落库的
    已装载货物依据快照。两者分开到达时也按各自快照并列记录，
    不互相覆盖，因此不会得到矛盾的核对结果。
    """
    receipts = actual_discharge_receipts(voyage_id)
    receipt_pieces = sum(_as_int(receipt.get("件数")) for receipt in receipts)
    receipt_ids = [int(receipt["id"]) for receipt in receipts]

    manifest = signed_manifest_for_voyage(voyage_id)
    manifest_ids: list[int] = []
    manifest_pieces = 0
    manifest_id = ""
    if manifest is not None:
        manifest_id = str(manifest.get("id", ""))
        basis_snapshot = manifest.get("已装载货物依据")
        if isinstance(basis_snapshot, dict):
            manifest_ids = [int(cid) for cid in basis_snapshot.get("cargo_ids", [])]
            manifest_pieces = _as_int(basis_snapshot.get("piece_total"))
        else:
            manifest_ids = [
                int(cid) for cid in str(manifest.get("纳入货票编号", "")).split(",") if str(cid).strip().isdigit()
            ]
            manifest_pieces = _as_int(manifest.get("件数合计"))

    if manifest is None:
        summary = f"实际回执 {len(receipts)} 票 / {receipt_pieces} 件；舱单未签发"
    else:
        summary = (
            f"实际回执 {len(receipts)} 票 / {receipt_pieces} 件；"
            f"舱单 {manifest_id} 已签发纳入 {len(manifest_ids)} 票 / {manifest_pieces} 件"
        )
        matched = sum(
            1 for receipt in receipts
            if int(receipt.get("id", 0)) in manifest_ids
        )
        if matched:
            summary += f"，其中 {matched} 票已在舱单内"

    # 逐票列出：这张回执是否确实被签发的舱单纳入，经办人可直接核对。
    # 回执按实际卸货状态汇总；舱单内容按签发时落库的快照展示，二者并列，
    # 因此签发与卸货结果分开到达时也不会得到互相矛盾的核对依据。
    details: list[dict[str, Any]] = []
    for receipt in receipts:
        bill_id = int(receipt.get("id", 0))
        details.append({
            "货票编号": bill_id,
            "货物品名": receipt.get("货物品名", ""),
            "件数": _as_int(receipt.get("件数")),
            "舱单纳入": bill_id in manifest_ids,
        })
    for missing_id in manifest_ids:
        if any(item["货票编号"] == missing_id for item in details):
            continue
        details.append({
            "货票编号": missing_id,
            "货物品名": "",
            "件数": 0,
            "舱单纳入": True,
        })

    return {
        "挂靠记录编号": str(port_call_id),
        "航次编号": str(voyage_id),
        "实卸件数": str(receipt_pieces),
        "核对依据": summary,
        "核对明细": details,
        "舱单编号": manifest_id,
        "舱单纳入货票": ",".join(str(cid) for cid in manifest_ids),
        "舱单纳入件数": str(manifest_pieces),
        "实际回执货票": ",".join(str(cid) for cid in receipt_ids),
        "实际回执件数": str(receipt_pieces),
        "备注说明": "",
    }


def upsert_discharge_check(port_call_id: str | int, values: dict[str, Any]) -> dict[str, Any]:
    """同一挂靠只保留一张待核对单，重复办理时刷新依据而不新增。"""
    rows = store.aux_rows("discharge_check")
    for row in rows:
        if str(row.get("挂靠记录编号", "")) != str(port_call_id):
            continue
        if row.get("status") == "已核对":
            continue
        row.update({key: value for key, value in values.items() if key not in ("status", "id", "pending", "abnormal")})
        row["pending"] = True
        return row

    entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
    entry.update(values)
    entry.setdefault("status", "待核对")
    entry["pending"] = True
    entry["abnormal"] = False
    rows.append(entry)
    return entry


def all_cargo_loaded_for_voyage(voyage_id: str | int) -> tuple[bool, list[dict[str, Any]]]:
    """兼容入口：返回 (是否存在已装载货物, 已装载货票明细)。

    判断本身统一由 loaded_cargo_basis 完成，保留原有输入输出供既有链路使用。
    """
    basis = loaded_cargo_basis(voyage_id)
    return basis.has_loaded, basis.bills_copy()


def charter_active_for_vessel(vessel_name: str) -> tuple[bool, str]:
    """租船合约已签认且未终止才能创建新航次。"""
    for charter_row in store.rows("charter"):
        if str(charter_row.get("租用船舶", "")) == vessel_name:
            if charter_row.get("status") == "已终止":
                return False, f"船舶 {vessel_name} 的租船合约已终止，不能创建新航次"
            if charter_row.get("status") == "已签认":
                return True, ""
    # 没有找到租船合约时允许（自营船舶）
    return True, ""


def crew_cert_valid_for_shift(crew_name: str) -> tuple[bool, str]:
    """船员证书过期或即将到期时不能排入新航次。"""
    from datetime import date as date_type

    today = date_type.today()
    for cert_row in store.rows("crew_cert"):
        if str(cert_row.get("船员姓名", "")) == crew_name:
            expiry_str = str(cert_row.get("有效期至", ""))
            try:
                expiry = date_type.fromisoformat(expiry_str)
            except (ValueError, TypeError):
                continue
            if expiry <= today:
                return False, f"船员 {crew_name} 的证书已到期（{expiry_str}），不能排入新航次"
            # 证书状态为已到期也拦截
            if cert_row.get("status") == "已到期":
                return False, f"船员 {crew_name} 的证书已标记到期，不能排入新航次"
    return True, ""


def seal_vessel_cascade(vessel_id: str | int) -> tuple[bool, str]:
    """船舶封存后级联检查所有进行中航次。"""
    for voyage_row in store.rows("voyage"):
        if str(voyage_row.get("船舶编号", "")) == str(vessel_id):
            if voyage_row.get("status") not in ("已完成",):
                return False, f"船舶 {vessel_id} 存在未完成航次 {voyage_row.get('id', '')}，不能封存"
    return True, ""


def duplicate_manifest_check(voyage_id: str | int) -> tuple[bool, str]:
    """重复签认同一舱单不重复更新（幂等）。"""
    for manifest_row in store.rows("manifest"):
        if str(manifest_row.get("航次编号", "")) == str(voyage_id):
            if manifest_row.get("status") == "已签发":
                return False, f"航次 {voyage_id} 舱单已签发，不能重复签认"
    return True, ""


def voyage_complete_triggers_manifest(
    voyage_id: str | int,
    basis: LoadedCargoBasis | None = None,
) -> bool:
    """航次标记完成后自动检查是否需要生成舱单。

    `basis` 由调用方在同一次动作开始时取得，保证完成动作的全部后续效果
    都基于同一份已装载判断；未传入时才现场判定一次。
    """
    if basis is None:
        basis = loaded_cargo_basis(voyage_id)
    return basis.has_loaded


def concurrent_voyage_modification_check(
    voyage_id: str | int,
    expected_status: str,
) -> tuple[bool, str]:
    """并发修改航次的冲突检测：校验当前状态与预期是否一致。"""
    voyage = require_entity("voyage", voyage_id)
    if voyage is None:
        return False, f"航次 {voyage_id} 不存在"
    if voyage.get("status") != expected_status:
        return False, f"航次 {voyage_id} 状态已变更为「{voyage.get('status')}」，预期「{expected_status}」"
    return True, ""


# 10条业务链路的完整校验流水线
CROSS_CHAINS = {
    "vessel_route_to_voyage": {
        "description": "船舶已确认+航线已确认→创建航次",
        "checks": [vessel_confirmed, route_confirmed],
    },
    "voyage_to_cargo": {
        "description": "货物登记→关联未完成航次→总吨位不超载重吨",
        "checks": [voyage_not_completed],
        "tonnage_check": check_cargo_tonnage,
    },
    "voyage_to_crew_shift": {
        "description": "船员排班→指定航次→同一船员不跨重叠航次",
        "checks": [voyage_not_completed],
        "crew_overlap_check": check_crew_shift_overlap,
        "crew_cert_check": crew_cert_valid_for_shift,
    },
    "voyage_to_port_call": {
        "description": "港口挂靠→按航线顺序→前一个挂靠未离港不能新增后续",
        "checks": [voyage_exists],
        "sequence_check": port_call_in_sequence,
    },
    "voyage_to_fuel_log": {
        "description": "燃料记录→关联航次→同航次两次加油消耗核验",
        "consumption_check": check_fuel_consumption_between_refuels,
    },
    "weather_to_voyage": {
        "description": "气象预警→影响海域→自动标记未完成航次",
        "affected_voyages": weather_affects_voyage,
    },
    "port_call_to_clearance": {
        "description": "港口挂靠到达→港口代理发起通关申报→审核通过后允许装卸",
        "checks": [port_call_arrived],
    },
    "cargo_to_manifest": {
        "description": "全部货物装载→编制舱单→汇总件数和吨位",
        "loaded_check": all_cargo_loaded_for_voyage,
        "duplicate_check": duplicate_manifest_check,
    },
    "charter_to_voyage": {
        "description": "租船合约签认→船舶可创建新航次→合约到期后禁止",
        "checks": [charter_active_for_vessel],
    },
    "crew_cert_to_shift": {
        "description": "船员证书到期/过期→该船员不能排入新航次",
        "checks": [crew_cert_valid_for_shift],
    },
}