"""Settlement through WM and real WMM intake, with a disposable stock and orders."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

import logika_magazyn as LM
import planista_audit_runtime as audit
import planista_safety_runtime as safety
import planista_transaction_runtime as transactions
import zlecenia_logika as ZL
import zlecenia_progress as ZP
from services import wmm_api_impl
from services.wmm_warehouse_mobile import receive_existing_material


@pytest.fixture
def warehouse(tmp_path, monkeypatch):
    folder = tmp_path / "magazyn"
    folder.mkdir()
    catalog = folder / "surowce.json"
    code = "SUR-AUDIT"
    raw = {"id": code, "nazwa": "Profil testowy", "typ": "surowiec", "jednostka": "mm"}
    catalog.write_text(json.dumps([raw]), encoding="utf-8")
    monkeypatch.setattr(LM, "MAGAZYN_PATH", str(folder / "magazyn.json"))
    monkeypatch.setattr(LM, "_surowce_path", lambda: str(catalog))
    monkeypatch.setattr(LM, "_polprodukty_path", lambda: str(folder / "polprodukty.json"))
    monkeypatch.setattr(wmm_api_impl, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(ZL, "_order_path", lambda oid: tmp_path / f"{oid}.json")
    monkeypatch.setattr(ZL, "_sync_execution_disposition", lambda *a, **k: None)
    monkeypatch.setattr(ZP, "_sync_material_dispositions", lambda *a, **k: None)
    monkeypatch.setattr(ZP, "_replan_remaining", lambda order, *_a, **_kw: order)
    monkeypatch.setattr(audit, "_disposition_snapshot", lambda: (None, None))
    for module, names in (
        (LM, ("add_item_type", "remove_item_type", "set_order", "upsert_item",
              "delete_item", "zuzyj", "zwrot", "rezerwuj", "zwolnij_rezerwacje", "rezerwuj_materialy")),
        (ZP, ("update_zlecenie", "report_wykonano", "rozlicz_material")),
        (ZL, ("create_zlecenie", "update_zlecenie", "report_wykonano", "rozlicz_material")),
        (transactions, ("_warehouse_snapshot", "_restore_warehouse")),
        (safety, ("_restore_reservations",)),
    ):
        for name in names:
            monkeypatch.setattr(module, name, getattr(module, name, None), raising=False)

    def configure(*, need=50000, stock=100000):
        LM.save_magazyn({"items": {code: {**raw, "stan": stock, "rezerwacje": 90000}}})
        for oid, owned in (("A", 30000), ("B", 60000)):
            order = {"id": oid, "ilosc": 1, "pozostalo": 1, "wykonano": int(oid == "A"),
                     "materialy_rozliczono_do": 0, "rezerwacje_surowce": {code: owned},
                     "zapotrzebowanie_surowce": {code: {"ilosc": need, "jednostka": "mm"}}}
            ZL._write_json(ZL._order_path(oid), order)
    return folder, code, configure


def test_settlement_blocks_use_of_another_orders_stock(warehouse):
    folder, _code, configure = warehouse
    configure()
    audit._install_warehouse_write_transactions()
    audit._install_full_transactions()
    paths = (folder / "magazyn.json", ZL._order_path("A"), ZL._order_path("B"))
    snapshots = [p.read_bytes() for p in paths]
    with pytest.raises(ValueError, match="brakuje 10 m"):
        ZL.rozlicz_material("A")
    assert [p.read_bytes() for p in paths] == snapshots
    assert not (folder / "stany.json").exists()


def test_settlement_uses_own_reservation_plus_free_stock_once(warehouse):
    _, code, configure = warehouse
    configure(need=40000)
    audit._install_warehouse_write_transactions()
    audit._install_full_transactions()
    other = ZL._order_path("B").read_bytes()
    result = ZL.rozlicz_material("A")
    assert result["materialy_rozliczono_do"] == 1
    ZL.rozlicz_material("A")
    rec = LM.get_item(code)
    assert (rec["stan"], rec["rezerwacje"]) == (60000, 60000)
    assert ZL._order_path("B").read_bytes() == other


@pytest.mark.parametrize("full_runtime", [False, True])
def test_failed_settlement_never_undoes_concurrent_wmm_receipt(warehouse, monkeypatch, full_runtime):
    folder, code, configure = warehouse
    configure(need=40000)
    audit._install_warehouse_write_transactions()
    transactions.install_planista_transaction_runtime()
    if full_runtime:
        audit._install_full_transactions()

    receipt_started = Event()
    receipt_finished = Event()
    def receive():
        receipt_started.set()
        try:
            return receive_existing_material(
                wmm_api_impl, wmm_api_impl._warehouse, code, {"qty": 25000}, "WMM",
            )
        finally:
            receipt_finished.set()

    order_before = ZL._order_path("A").read_bytes()
    other_before = ZL._order_path("B").read_bytes()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = None
        def fail_after_consumption(*_args, **_kwargs):
            nonlocal future
            assert LM.get_item(code)["stan"] == 60000
            future = pool.submit(receive)
            assert receipt_started.wait(2)
            assert not receipt_finished.wait(.2), "WMM must wait for the settlement rollback"
            raise RuntimeError("awaria po odpisaniu materiału")

        monkeypatch.setattr(ZP, "_replan_remaining", fail_after_consumption)
        with pytest.raises(RuntimeError, match="awaria po odpisaniu materiału"):
            ZL.rozlicz_material("A")
        _, receipt = future.result(timeout=3)
    current = LM.get_item(code)
    assert (current["stan"], current["rezerwacje"]) == (125000, 90000)
    assert (receipt["stan_przed"], receipt["stan_po"]) == (100000, 125000)
    assert len(json.loads((folder / "przyjecia.json").read_text())) == 1
    assert ZL._order_path("A").read_bytes() == order_before
    assert ZL._order_path("B").read_bytes() == other_before


def test_late_failure_restores_order_and_both_stock_files_exactly(warehouse, monkeypatch):
    folder, _code, configure = warehouse
    configure(need=40000)
    audit._install_warehouse_write_transactions()
    audit._install_full_transactions()
    (folder / "stany.json").write_text('{"legacy": {"stan": 300, "historia": []}}', encoding="utf-8")
    paths = (folder / "magazyn.json", folder / "stany.json", ZL._order_path("A"))
    snapshots = [path.read_bytes() for path in paths]

    def fail_after_order_write(oid, **_kw):
        assert oid["materialy_rozliczono_do"] == 1
        assert ZL._order_path("A").read_bytes() != snapshots[2]
        raise RuntimeError("awaria po zapisie zlecenia")

    monkeypatch.setattr(ZL, "_sync_execution_disposition", fail_after_order_write)
    with pytest.raises(RuntimeError, match="awaria po zapisie"):
        ZL.rozlicz_material("A")
    assert [path.read_bytes() for path in paths] == snapshots
