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


def _start_for_automatic_settlement(configure, *, need):
    configure(need=need)
    audit._install_warehouse_write_transactions()
    audit._install_full_transactions()
    path = ZL._order_path("A")
    order = ZL._read_json(path)
    ZL._write_json(path, {**order, "wykonano": 0, "ilosc": 2, "pozostalo": 2,
                         "status": "nowe", "zlec_wew": "WEW-42"})
    return path


def test_final_wm_report_settles_and_releases_unused_reservation_once(warehouse):
    from planista_stock_view import automatic_settlement_message

    _, code, configure = warehouse
    path = _start_for_automatic_settlement(configure, need=20000)
    other = ZL._order_path("B").read_bytes()
    first = ZL.report_wykonano("A", 1, kto="Edwin")
    assert first["status"] == "w trakcie"
    assert LM.get_item(code)["stan"] == 100000
    final = ZL.report_wykonano("A", 2, kto="Edwin")
    assert final["status"] == "zakończone"
    assert final["materialy_rozliczono_do"] == 2
    assert final["pozostalo"] == 0
    assert final["rezerwacje_surowce"] == {}
    assert ZL._read_json(path) == final
    rec = LM.get_item(code)
    assert (rec["stan"], rec["rezerwacje"]) == (80000, 60000)
    msg = automatic_settlement_message(first, final)
    assert "WEW-42" in msg and "20 m" in msg and "10 m" in msg
    assert "Zwolniono niewykorzystaną rezerwację" in msg
    assert not automatic_settlement_message(final, final)
    assert ZL.report_wykonano("A", 2) == final
    assert ZL.rozlicz_material("A") == final
    assert LM.get_item(code) == rec
    assert ZL._order_path("B").read_bytes() == other


def test_final_wm_report_keeps_order_open_when_material_is_short(warehouse):
    folder, _code, configure = warehouse
    path = _start_for_automatic_settlement(configure, need=50000)
    paths = (path, folder / "magazyn.json")
    before = [p.read_bytes() for p in paths]
    with pytest.raises(ValueError, match="nie zostało zakończone.*(?s:.*)brakuje 10 m"):
        ZL.report_wykonano("A", 2)
    assert [p.read_bytes() for p in paths] == before


def test_final_wm_report_rolls_back_if_order_save_fails(warehouse, monkeypatch):
    folder, code, configure = warehouse
    path = _start_for_automatic_settlement(configure, need=20000)
    (folder / "stany.json").write_text("{}", encoding="utf-8")
    paths = (path, folder / "magazyn.json", folder / "stany.json")
    before = [p.read_bytes() for p in paths]

    def fail(_path, order, *args, **kwargs):
        assert order["materialy_rozliczono_do"] == 2
        assert LM.get_item(code)["stan"] == 80000
        assert path.read_bytes() == before[0]
        raise OSError("zapis zlecenia nieudany")

    monkeypatch.setattr(ZL, "_write_json", fail)
    with pytest.raises(ValueError, match="zlecenie|Zlecenie"):
        ZL.report_wykonano("A", 2)
    assert [p.read_bytes() for p in paths] == before


def test_final_wm_report_after_partial_settlement_consumes_only_remainder(warehouse, monkeypatch):
    from planista_stock_view import automatic_settlement_message

    _, code, configure = warehouse
    _start_for_automatic_settlement(configure, need=20000)

    def remaining(order, *_a, **_kw):
        order["pozostalo"] = 1
        order["zapotrzebowanie_surowce"][code]["ilosc"] = 10000
        return order

    monkeypatch.setattr(ZP, "_replan_remaining", remaining)
    first = ZL.report_wykonano("A", 1)
    assert first["materialy_rozliczono_do"] == 0
    partial = ZL.rozlicz_material("A")
    assert partial["materialy_rozliczono_do"] == 1
    assert LM.get_item(code)["stan"] == 90000
    final = ZL.report_wykonano("A", 2)
    assert LM.get_item(code)["stan"] == 80000
    assert "10 m" in automatic_settlement_message(partial, final)
    assert final["materialy_rozliczono_do"] == 2


def test_existing_closed_order_is_not_automatically_rebooked(warehouse):
    _, code, configure = warehouse
    path = _start_for_automatic_settlement(configure, need=20000)
    order = {**ZL._read_json(path), "status": "zakończone", "wykonano": 2}
    ZL._write_json(path, order)
    assert ZL.report_wykonano("A", 2) == order
    assert LM.get_item(code)["stan"] == 100000


def test_final_wm_report_preserves_piece_units(warehouse):
    _, code, configure = warehouse
    path = _start_for_automatic_settlement(configure, need=20000)
    state = LM.load_magazyn(include_external=False)
    state["items"][code]["jednostka"] = "szt"
    LM.save_magazyn(state)
    old = ZL._read_json(path)
    old["zapotrzebowanie_surowce"][code]["jednostka"] = "szt"
    ZL._write_json(path, old)
    final = ZL.report_wykonano("A", 2)
    from planista_stock_view import automatic_settlement_message

    assert "20000 szt" in automatic_settlement_message(old, final)


def test_final_wm_report_preserves_confirmed_surplus_and_its_history(warehouse, monkeypatch):
    _, code, configure = warehouse
    path = _start_for_automatic_settlement(configure, need=20000)
    order = {**ZL._read_json(path), "produkt": "PRD-A", "zezwol_nadprodukcja": True}
    ZL._write_json(path, order)
    LM.upsert_item({"id": "PRD-A", "typ": "produkt", "jednostka": "szt", "stan": 0})
    monkeypatch.setattr(ZP, "_unreserved_consumption", lambda *_a: ({}, {code: 5000}))
    final = ZL.report_wykonano("A", 3)
    assert final["nadprodukcja_wyrobu_zaksiegowana"] == 1
    assert LM.get_item("PRD-A")["stan"] == 1
    assert LM.get_item(code)["stan"] == 75000
    events = [entry["co"] for entry in final["historia"]]
    assert "wykonano -> 3 (z automatycznym rozliczeniem)" in events
    assert "nadprodukcja wyrobu -> Magazyn (1 szt.)" in events
    ZL.report_wykonano("A", 3)
    assert LM.get_item("PRD-A")["stan"] == 1
