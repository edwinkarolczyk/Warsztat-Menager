"""Regresje automatycznego rozliczania braków surowca po PZ."""

import dyspozycje_magazyn as dm
import dyspozycje_store as DS
import logika_magazyn as LM
import zlecenia_logika as ZL


def _row(identifier, order_id, *, status="nowa", source="zlecenia"):
    return {
        "id": identifier,
        "typ_dyspozycji": "magazyn",
        "modul_zrodlowy": source,
        "obiekt_id": f"zlecenie:{order_id}:surowiec:SUR-001",
        "status": status,
        "meta": {"zlecenie_id": order_id, "surowiec": "SUR-001", "brakuje": 10},
    }


def _arrange(monkeypatch, *, quantity, reservations=0, rows=None, orders=None, stock_unit="mm"):
    from contextlib import nullcontext
    import planista_audit_runtime as audit

    monkeypatch.setattr(audit, "warehouse_full_operation", nullcontext)
    monkeypatch.setattr(dm, "_catalog_unit", lambda *_args: "")
    stock = {"stan": quantity, "rezerwacje": reservations, "jednostka": stock_unit}
    records = rows if rows is not None else [_row("D-1", "Z-1")]
    orders = orders or {
        "Z-1": {
            "zapotrzebowanie_surowce": {"SUR-001": {"ilosc": 10, "jednostka": "mm"}},
            "rezerwacje_surowce": {},
        }
    }
    history = []
    monkeypatch.setattr(LM, "get_item", lambda code: stock if code == "SUR-001" else None)
    monkeypatch.setattr(DS, "load_dyspozycje", lambda **_kwargs: records)
    monkeypatch.setattr(ZL, "_order_path", lambda order_id: order_id)
    monkeypatch.setattr(ZL, "_read_json", lambda order_id: orders[order_id])

    def transition(identifier, target, **kwargs):
        row = next(r for r in records if r["id"] == identifier)
        history.append((identifier, row["status"], target))
        row["status"] = target
        return dict(row)

    monkeypatch.setattr(DS, "set_dyspozycja_status", transition)
    return history, stock, records


def test_full_receipt_closes_only_linked_shortage_once(monkeypatch):
    rows = [
        _row("D-1", "Z-1"),
        _row("D-MANUAL", "Z-1", source="magazyn"),
        _row("D-HOLD", "Z-1", status="wstrzymana"),
    ]
    history, _stock, records = _arrange(monkeypatch, quantity=13, rows=rows)
    assert dm.close_fulfilled_material_dispositions("SUR-001") == ["D-1"]
    assert history == [
        ("D-1", "nowa", "w_toku"),
        ("D-1", "w_toku", "zamknieta"),
    ]
    assert records[1]["status"] == "nowa"
    assert records[2]["status"] == "wstrzymana"
    assert dm.close_fulfilled_material_dispositions("SUR-001") == []


def test_partial_receipt_does_not_close(monkeypatch):
    history, _stock, _rows = _arrange(monkeypatch, quantity=8)
    assert dm.close_fulfilled_material_dispositions("SUR-001") == []
    assert history == []


def test_two_orders_must_not_double_count_same_warehouse_stock(monkeypatch):
    rows = [_row("D-1", "Z-1"), _row("D-2", "Z-2")]
    orders = {
        key: {
            "zapotrzebowanie_surowce": {"SUR-001": {"ilosc": 10, "jednostka": "mm"}},
            "rezerwacje_surowce": {},
        }
        for key in ("Z-1", "Z-2")
    }
    history, stock, _rows = _arrange(
        monkeypatch, quantity=13, rows=rows, orders=orders
    )
    assert dm.close_fulfilled_material_dispositions("SUR-001") == []
    stock["stan"] = 20
    assert dm.close_fulfilled_material_dispositions("SUR-001") == ["D-1", "D-2"]
    assert len(history) == 4


def test_order_reservation_counts_towards_its_own_requirement(monkeypatch):
    orders = {
        "Z-1": {
            "zapotrzebowanie_surowce": {"SUR-001": {"ilosc": 10, "jednostka": "mm"}},
            "rezerwacje_surowce": {"SUR-001": 5},
        }
    }
    history, _stock, _rows = _arrange(
        monkeypatch, quantity=10, reservations=5, orders=orders
    )
    assert dm.close_fulfilled_material_dispositions("SUR-001") == ["D-1"]
    assert len(history) == 2


def test_invalid_reservations_cannot_close_dispositions(monkeypatch):
    rows = [_row("D-1", "Z-1"), _row("D-2", "Z-2")]
    orders = {
        key: {
            "zapotrzebowanie_surowce": {"SUR-001": {"ilosc": 10, "jednostka": "mm"}},
            "rezerwacje_surowce": {"SUR-001": 10},
        }
        for key in ("Z-1", "Z-2")
    }
    history, _stock, _rows = _arrange(
        monkeypatch, quantity=10, reservations=10, rows=rows, orders=orders
    )
    assert dm.close_fulfilled_material_dispositions("SUR-001") == []
    assert history == []

def test_1760_millimetres_never_compare_with_2000_pieces(monkeypatch):
    plans = {"Z-1": {"zapotrzebowanie_surowce": {"SUR-001": {"ilosc": 1760, "jednostka": "mm"}}}}
    history, stock, records = _arrange(monkeypatch, quantity=2000, orders=plans, stock_unit="szt.")
    result = dm.reconcile_material_dispositions("SUR-001")
    assert result.closed == [] and history == []
    assert records[0]["status"] == "nowa" and stock["stan"] == 2000
    assert result.warnings == ["Z-1 / SUR-001: Niezgodna jednostka: plan mm, Magazyn szt."]


def test_catalog_mismatch_blocks_even_matching_physical_unit(monkeypatch):
    history, _stock, _rows = _arrange(monkeypatch, quantity=20)
    monkeypatch.setattr(dm, "_catalog_unit", lambda *_args: "szt")
    result = dm.reconcile_material_dispositions("SUR-001")
    assert result.closed == [] and history == []
    assert "kartoteka szt." in result.warnings[0]


def test_unknown_plan_unit_blocks_other_demands_on_same_stock(monkeypatch):
    orders = {
        "Z-1": {"zapotrzebowanie_surowce": {"SUR-001": {"ilosc": 10, "jednostka": "milimetry"}}},
        "Z-2": {"zapotrzebowanie_surowce": {"SUR-001": {"ilosc": 10}}},
    }
    history, _stock, _rows = _arrange(
        monkeypatch, quantity=25, rows=[_row("D-1", "Z-1"), _row("D-2", "Z-2")], orders=orders,
    )
    assert dm.reconcile_material_dispositions("SUR-001").warnings == [
        "Z-2 / SUR-001: Brak jednostki w zapisanym planie zlecenia.",
    ]
    assert history == []
    orders["Z-2"]["zapotrzebowanie_surowce"]["SUR-001"]["jednostka"] = "mm"
    assert dm.close_fulfilled_material_dispositions("SUR-001") == ["D-1", "D-2"]


def test_wm_dialog_shows_warning_without_mutating_dispatch(monkeypatch):
    from tkinter import messagebox

    history, _stock, _rows = _arrange(monkeypatch, quantity=2000, stock_unit="szt")
    warnings = []
    monkeypatch.setattr(messagebox, "showwarning", lambda title, message, **_kw: warnings.append((title, message)))
    dm.warn_material_dispatch_conflicts("SUR-001", parent=None)
    assert not history and len(warnings) == 1
    assert "Stan zapisany" in warnings[0][0]
    assert "Niezgodna jednostka: plan mm, Magazyn szt." in warnings[0][1]


def test_auto_transition_never_closes_newly_held_dispatch(tmp_path, monkeypatch):
    monkeypatch.setattr(DS, "get_dyspozycje_path", lambda: tmp_path / "dyspozycje.json")
    dispatch = DS.add_dyspozycja(DS.make_dyspozycja(typ_dyspozycji="magazyn", tytul="Surowiec"))
    did = dispatch["id"]
    DS.set_dyspozycja_status(did, "w_toku")
    DS.set_dyspozycja_status(did, "wstrzymana")
    assert DS.set_dyspozycja_status(did, "zamknieta", expected_status="w_toku") is None
    assert DS.get_dyspozycja(did)["status"] == "wstrzymana"
