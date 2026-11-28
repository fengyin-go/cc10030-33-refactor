"""已装载货物依据与卸货核对链路测试。

覆盖：
1. 舱单签发与航次完成共用同一份已装载判断，已卸货货票不再进入新的依据；
2. 签发先到、卸货回执后到，两处结果各自独立且不互相矛盾；
3. 拒签的舱单不能作为离港凭据；
4. 挂靠申报离港只能沿本挂靠的核对单，按实际回件数核对；
5. 另一挂靠的核对单被退回，该港状态保持原样。
"""
from __future__ import annotations

import warnings

import pytest

warnings.filterwarnings("ignore")

from fastapi.testclient import TestClient

from app.main import app
from app.services.cross_module import loaded_cargo_basis
from app.store import store


@pytest.fixture()
def client():
    return TestClient(app)


def _post(client, module, values):
    payload = client.post(f"/api/{module}", json={"values": values}).json()
    assert payload["ok"], payload["message"]
    return payload["entry"]


def _act(client, module, entry_id, action, context=None):
    return client.post(
        f"/api/{module}/{entry_id}/actions",
        json={"action": action, "context": context or {}},
    ).json()


def _get(client, module, entry_id):
    return client.get(f"/api/{module}/{entry_id}").json()


def _voyage_with_vessel(client, name):
    vessel = _post(client, "vessel", {"船名": name, "总吨位": "1", "载重吨": "50000"})
    assert _act(client, "vessel", vessel["id"], "确认档案")["ok"]
    voyage = _post(client, "voyage", {
        "船舶编号": vessel["id"], "航线编号": 3, "计划离港": "2026-12-01",
    })
    return voyage["id"]


def _loaded_cargo(client, voyage_id, name, pieces, tonnage="1"):
    cargo = _post(client, "cargo", {
        "货物品名": name, "托运方": "测试", "件数": str(pieces),
        "总吨数": tonnage, "装载航次": voyage_id, "卸货港": "上海港",
    })
    assert _act(client, "cargo", cargo["id"], "确认装载")["ok"]
    return cargo["id"]


class TestLoadedCargoBasis:
    def test_basis_only_contains_loaded_bills(self, client):
        voyage_id = _voyage_with_vessel(client, "依据测试船A")
        a = _loaded_cargo(client, voyage_id, "A", 2)
        b = _loaded_cargo(client, voyage_id, "B", 5)
        draft = _post(client, "cargo", {
            "货物品名": "C", "托运方": "测试", "件数": "9",
            "总吨数": "1", "装载航次": voyage_id,
        })

        basis = loaded_cargo_basis(voyage_id)
        assert basis.has_loaded
        assert basis.cargo_ids == [a, b]
        assert basis.piece_total == 7
        assert draft["id"] not in basis.cargo_ids

    def test_discharged_bill_leaves_new_basis(self, client):
        voyage_id = _voyage_with_vessel(client, "依据测试船B")
        a = _loaded_cargo(client, voyage_id, "A", 4)
        b = _loaded_cargo(client, voyage_id, "B", 6)
        assert _act(client, "cargo", a, "确认卸货")["ok"]

        basis = loaded_cargo_basis(voyage_id)
        assert a not in basis.cargo_ids
        assert basis.cargo_ids == [b]
        assert basis.piece_total == 6

    def test_signing_and_completion_share_one_basis(self, client):
        voyage_id = _voyage_with_vessel(client, "依据测试船C")
        _loaded_cargo(client, voyage_id, "A", 2)
        manifest = _post(client, "manifest", {
            "航次编号": voyage_id, "货物清单": "A", "托运方汇总": "测试",
        })
        signed = _act(client, "manifest", manifest["id"], "签发舱单")
        assert signed["ok"], signed["message"]
        completed = _act(client, "voyage", voyage_id, "标记完成")
        assert completed["ok"], completed["message"]
        assert "已完成" == completed["entry"]["status"]
        # 航次完成的提示口径保持原样
        assert "请关注舱单编制" in completed["message"]
        # 两个动作报告的是同一批已装载货票
        assert completed["entry"]["完成时已装载货票"] == signed["entry"]["纳入货票编号"]


class TestSignThenDischarge:
    def test_manifest_keeps_bills_that_were_loaded_at_sign_time(self, client):
        voyage_id = _voyage_with_vessel(client, "签发卸货船A")
        a = _loaded_cargo(client, voyage_id, "A", 4)
        manifest = _post(client, "manifest", {
            "航次编号": voyage_id, "货物清单": "A", "托运方汇总": "测试",
        })
        assert _act(client, "manifest", manifest["id"], "签发舱单")["ok"]

        # 签发结果回送之前补报最后一票卸货
        assert _act(client, "cargo", a, "确认卸货")["ok"]
        assert _act(client, "voyage", voyage_id, "标记完成")["ok"]

        detail = _get(client, "manifest", manifest["id"])
        assert detail["纳入货票编号"] == str(a)
        assert detail["纳入件数"] == 4
        assert [bill["id"] for bill in detail["纳入货票"]] == [a]
        assert detail["status"] == "已签发"

    def test_port_call_detail_shows_whether_bill_was_included(self, client):
        voyage_id = _voyage_with_vessel(client, "签发卸货船B")
        a = _loaded_cargo(client, voyage_id, "A", 4)
        manifest = _post(client, "manifest", {
            "航次编号": voyage_id, "货物清单": "A", "托运方汇总": "测试",
        })
        assert _act(client, "manifest", manifest["id"], "签发舱单")["ok"]
        assert _act(client, "cargo", a, "确认卸货")["ok"]

        port_call = _post(client, "port_call", {
            "航次编号": voyage_id, "挂靠港口": "上海港", "预计到港": "2026-12-02",
        })
        assert _act(client, "port_call", port_call["id"], "生成卸货核对")["ok"]

        detail = _get(client, "port_call", port_call["id"])
        check = detail["卸货核对单"][0]
        assert check["实卸件数"] == "4"
        row = next(item for item in check["核对明细"] if item["货票编号"] == a)
        assert row["舱单纳入"] is True


class TestPortCallDeparture:
    def _signed_voyage(self, client, name, pieces=4):
        voyage_id = _voyage_with_vessel(client, name)
        cargo_id = _loaded_cargo(client, voyage_id, "货", pieces)
        manifest = _post(client, "manifest", {
            "航次编号": voyage_id, "货物清单": "货", "托运方汇总": "测试",
        })
        assert _act(client, "manifest", manifest["id"], "签发舱单")["ok"]
        assert _act(client, "cargo", cargo_id, "确认卸货")["ok"]
        return voyage_id, cargo_id

    def test_cannot_use_another_port_calls_check(self, client):
        voyage_a, _ = self._signed_voyage(client, "离港测试船A")
        voyage_b = _voyage_with_vessel(client, "离港测试船B")
        call_a = _post(client, "port_call", {
            "航次编号": voyage_a, "挂靠港口": "上海港", "预计到港": "2026-12-02",
        })
        call_b = _post(client, "port_call", {
            "航次编号": voyage_b, "挂靠港口": "宁波港", "预计到港": "2026-12-03",
        })
        assert _act(client, "port_call", call_a["id"], "生成卸货核对")["ok"]
        assert _act(client, "port_call", call_b["id"], "生成卸货核对")["ok"]
        check_a = _get(client, "port_call", call_a["id"])["卸货核对单"][0]["id"]

        rejected = _act(
            client, "port_call", call_b["id"], "申报离港",
            {"核对单编号": check_a, "实卸件数": "4"},
        )
        assert not rejected["ok"]
        assert "不属于本次挂靠" in rejected["message"]
        # 该港保留原状态
        assert _get(client, "port_call", call_b["id"])["status"] == "草稿"

    def test_departure_reports_actual_pieces(self, client):
        voyage_id, _ = self._signed_voyage(client, "离港测试船C", pieces=4)
        port_call = _post(client, "port_call", {
            "航次编号": voyage_id, "挂靠港口": "上海港", "预计到港": "2026-12-02",
        })
        assert _act(client, "port_call", port_call["id"], "生成卸货核对")["ok"]
        check_id = _get(client, "port_call", port_call["id"])["卸货核对单"][0]["id"]

        departed = _act(
            client, "port_call", port_call["id"], "申报离港",
            {"核对单编号": check_id, "实卸件数": "4"},
        )
        assert departed["ok"], departed["message"]

        detail = _get(client, "port_call", port_call["id"])
        assert detail["status"] == "已离港"
        assert detail["实卸件数"] == "4"
        assert detail["卸货核对单"][0]["确认实卸件数"] == "4"

    def test_refused_manifest_cannot_be_departure_credential(self, client):
        voyage_id = _voyage_with_vessel(client, "拒签测试船")
        cargo_id = _loaded_cargo(client, voyage_id, "货", 4)
        manifest = _post(client, "manifest", {
            "航次编号": voyage_id, "货物清单": "货", "托运方汇总": "测试",
        })
        # 先正常签发，随后拒签（退回修正）：舱单上的签发快照必须一并撤销。
        signed = _act(client, "manifest", manifest["id"], "签发舱单")
        assert signed["ok"], signed["message"]
        rejected_sign = _act(client, "manifest", manifest["id"], "退回修正")
        assert rejected_sign["ok"], rejected_sign["message"]
        assert "已装载货物依据" not in rejected_sign["entry"]
        assert "纳入货票编号" not in rejected_sign["entry"]
        assert _get(client, "manifest", manifest["id"])["status"] == "草稿"

        # 拒签后重新走一次退回，确保草稿态同样不能作为凭据
        assert _act(client, "manifest", manifest["id"], "退回修正")["ok"]
        assert _act(client, "cargo", cargo_id, "确认卸货")["ok"]

        port_call = _post(client, "port_call", {
            "航次编号": voyage_id, "挂靠港口": "上海港", "预计到港": "2026-12-02",
        })
        assert _act(client, "port_call", port_call["id"], "生成卸货核对")["ok"]
        check_id = _get(client, "port_call", port_call["id"])["卸货核对单"][0]["id"]

        rejected = _act(
            client, "port_call", port_call["id"], "申报离港",
            {"核对单编号": check_id, "实卸件数": "4"},
        )
        assert not rejected["ok"]
        assert "尚未签发" in rejected["message"]
        assert _get(client, "port_call", port_call["id"])["status"] == "草稿"
