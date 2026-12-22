import json
import os

import pytest

from warehouse_item_history import history_display_values, read_item_history


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def history_files(tmp_path):
    warehouse = tmp_path / "magazyn.json"
    orders = tmp_path / "zlecenia"
    orders.mkdir()
    raw = {"id": "SUR-004", "nazwa": "Profil testowy", "typ": "surowiec", "jednostka": "mm"}
    def event(hour, before, after, **fields):
        return {"item_id": "SUR-004", "ts": f"2026-12-20T{hour:02d}:00:00",
                "stan_przed": before * 1000, "stan_po": after * 1000, "user": "Brygadzista", **fields}

    pz1 = event(8, 0, 180, op="PZ", id="PZ-1", qty=180000)
    pz2 = event(10, 22, 352, op="PZ", id="PZ-2", qty=330000)
    corrections = [event(hour, before, after, op="ADJUST")
                   for hour, before, after in ((9, 180, 22), (11, 352, 50), (12, 50, 100))]
    movements = [
        pz1, pz2, event(14, 100, 80, op="RW", qty=20000, comment="rozliczenie-materialu:0001"),
        {"item_id": "SUR-004", "op": "RESERVE", "qty": 20000, "comment": "zlecenie:0001",
         "ts": "2026-12-20T13:00:00", "user": "Planista"},
        {"item_id": "SUR-004", "op": "UNRESERVE", "qty": 20000, "comment": "rozliczenie-materialu:0001",
         "ts": "2026-12-20T14:00:00", "user": "Planista"},
        {"item_id": "INNY", "op": "RW", "qty": 1000},
    ]
    _write(warehouse, {"items": {"SUR-004": {**raw, "stan": 80000, "historia": [
        pz1, pz2, {"operacja": "zuzycie", "ilosc": 20000},
        {"operacja": "rezerwacja", "ilosc": 20000}, {"operacja": "zwolnienie", "ilosc": 20000},
    ]}}})
    _write(tmp_path / "stany.json", {"SUR-004": {"stan": 80000, "historia": corrections}})
    _write(tmp_path / "przyjecia.json", [pz1, {**pz2, "document": "FV-2"}])
    _write(tmp_path / "magazyn_history.json", movements)
    _write(orders / "0001.json", {"id": "0001", "zlec_wew": "ZW-12/26"})
    return warehouse, orders, raw


def test_history_merges_mobile_and_desktop_and_preserves_input(history_files):
    warehouse, orders, _ = history_files
    before = {p: p.read_bytes() for p in warehouse.parent.rglob("*.json")}
    moves, reserved, warnings = read_item_history("SUR-004", warehouse_path=warehouse, orders_dir=orders)
    assert not warnings
    assert [(m["before"], m["after"]) for m in reversed(moves)] == [
        (0, 180000), (180000, 22000), (22000, 352000), (352000, 50000),
        (50000, 100000), (100000, 80000),
    ]
    assert [row["op"] for row in reserved] == ["UNRESERVE", "RESERVE"]
    assert reserved[-1]["ref"] == moves[0]["ref"] == "ZW-12/26"
    assert moves[3]["document"] == "FV-2"
    assert history_display_values(moves[0])[1:7] == (
        "Zużycie", "-20 m", "100 m", "80 m", "Brygadzista", "ZW-12/26",
    )
    assert history_display_values(reserved[-1], reservation=True)[1:5] == (
        "Rezerwacja", "+20 m", "Planista", "ZW-12/26",
    )
    assert before == {p: p.read_bytes() for p in warehouse.parent.rglob("*.json")}


def test_legacy_repeated_receipts_are_not_lost_and_unknown_balances_not_invented(tmp_path):
    warehouse = tmp_path / "magazyn.json"
    receipt = {"item_id": "A", "ts": "2026-12-20T15:00:00", "user": "Operator", "qty": 5}
    _write(tmp_path / "przyjecia.json", [receipt, receipt])
    _write(tmp_path / "magazyn_history.json", [
        {**receipt, "op": "PZ"},
        {"item_id": "A", "op": "RESERVE", "comment": "rezerwuj_materialy", "qty": 2},
    ])
    _write(warehouse, {"pozycje": {"A": {"jednostka": "szt", "historia": [
        {"operacja": "zuzycie", "ilosc": 4},
    ]}}})
    moves, reserved, warnings = read_item_history("A", warehouse_path=warehouse, orders_dir=tmp_path)
    assert [r["op"] for r in moves].count("PZ") == 2
    assert [r["qty"] for r in moves if r["op"] == "RW"] == [-2, -4]
    assert not reserved and not warnings
    assert history_display_values(moves[0])[2:5] == ("+5 szt", "—", "—")


def test_partial_history_warns_if_a_source_is_unreadable(history_files):
    warehouse, orders, _ = history_files
    orders.joinpath("0001.json").unlink()
    warehouse.with_name("stany.json").write_text("{", encoding="utf-8")
    moves, reserved, warnings = read_item_history("SUR-004", warehouse_path=warehouse, orders_dir=orders)
    assert warnings == ["stany.json"]
    assert len(moves) == 3 and len(reserved) == 2
    assert moves[0]["ref"] == "WM 0001"


def test_real_warehouse_movement_records_balances_and_rollback_clears_failed_log(tmp_path, monkeypatch):
    import logika_magazyn as LM
    import magazyn_io
    from planista_audit_runtime import settlement_rollback

    path = tmp_path / "magazyn.json"
    order = tmp_path / "0001.json"
    journal = tmp_path / "magazyn_history.json"
    monkeypatch.setattr(LM, "MAGAZYN_PATH", str(path))
    monkeypatch.setattr(magazyn_io, "HISTORY_PATH", str(journal))
    monkeypatch.setattr(LM, "_surowce_path", lambda: str(tmp_path / "surowce.json"))
    monkeypatch.setattr(LM, "_polprodukty_path", lambda: str(tmp_path / "polprodukty.json"))
    _write(order, {"id": "0001", "zlec_wew": "ZW-12/26"})
    LM.save_magazyn({"items": {"A": {"id": "A", "stan": 100000, "jednostka": "mm"}}})
    LM.zuzyj("A", 20000, "Operator", kontekst="rozliczenie-materialu:0001")
    with pytest.raises(RuntimeError, match="anuluj"), settlement_rollback(order):
        LM.zuzyj("A", 15000, "Operator", kontekst="rozliczenie-materialu:0001")
        raise RuntimeError("anuluj")
    moves, _, _ = read_item_history("A", warehouse_path=path, orders_dir=tmp_path)
    assert len(moves) == 1
    assert history_display_values(moves[0])[1:7] == ("Zużycie", "-20 m", "100 m", "80 m", "Operator", "ZW-12/26")
    assert LM.get_item("A")["stan"] == 80000


def test_history_opens_from_selected_warehouse_row_with_two_tabs(history_files, monkeypatch):
    import tkinter as tk
    from tkinter import ttk

    import gui_magazyn as gui
    import zlecenia_logika as ZL

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.getenv("WM_REQUIRE_TK_TESTS"):
            pytest.fail(str(exc))
        pytest.skip(str(exc))
    try:
        warehouse, orders, raw = history_files
        monkeypatch.setattr(gui.LM, "MAGAZYN_PATH", str(warehouse))
        monkeypatch.setattr(ZL, "_data_dir", lambda: orders.parent)
        # Match the production directory layout while using only test data.
        monkeypatch.setattr(gui, "_load_data", lambda: ({"SUR-004": {**raw, "stan": 80000}}, ["SUR-004"]))
        frame = gui.MagazynFrame(root)
        frame.pack(fill="both", expand=True)
        frame.tree.selection_set(frame.tree.get_children()[0])

        def children(widget):
            yield widget
            for child in widget.winfo_children():
                yield from children(child)

        button = next(w for w in children(frame) if isinstance(w, ttk.Button) and w.cget("text") == "Historia surowca")
        button.invoke()
        window = next(w for w in children(root) if isinstance(w, tk.Toplevel) and w.title() == "Historia surowca")
        tabs = next(w for w in children(window) if isinstance(w, ttk.Notebook))
        assert [tabs.tab(tab, "text") for tab in tabs.tabs()] == ["Ruchy magazynowe", "Rezerwacje"]
        trees = [w for w in children(tabs) if isinstance(w, ttk.Treeview)]
        assert [len(w.get_children()) for w in trees] == [6, 2]
        assert "Stan przed" == trees[0].heading("before", "text")
        assert "before" not in trees[1]["columns"]
        assert trees[0].item(trees[0].get_children()[0], "values")[6] == "ZW-12/26"
    finally:
        root.destroy()
