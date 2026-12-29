from copy import deepcopy

import pytest

import logika_magazyn as LM
import zlecenia_logika as ZL
import zlecenia_progress as ZP
from planista_bom_preview import preview_bom
from tests.test_planista_work_revision import job


def fixture_count(job, monkeypatch, *, norm_unit="szt"):
    order, data = job
    monkeypatch.setattr(LM, "MAGAZYN_PATH", str(data / "magazyn" / "magazyn.json"))
    path = data / "magazyn" / "surowce.json"
    ZL._write_json(path, [{"kod": "SR1", "nazwa": "Blacha z lasera", "jednostka": "szt"},
                          {"kod": "SR2", "jednostka": "mm", "dlugosc_sztangi_mm": 6000}])
    semi_path = data / "polprodukty" / "POL-A.json"
    semi = ZL._read_json(semi_path)
    semi["surowiec"].update(jednostka=norm_unit, ilosc_na_szt=2)
    ZL._write_json(semi_path, semi)
    LM.upsert_item({"id": "SR1", "nazwa": "Blacha", "typ": "surowiec", "jednostka": "szt", "stan": 18})
    LM.rezerwuj("SR1", 3, "test", kontekst="zlecenie:inne")
    order["zapotrzebowanie_surowce"]["SR1"]["ilosc"] = 1760
    ZL._write_json(ZL._order_path(order["id"]), order)
    return order, data


def apply(order, proposal):
    return ZP.update_zlecenie(order["id"], przelicz_bom=True, bom_preview_token=proposal["token"])


def snapshot(data):
    return {p.relative_to(data): p.read_bytes() for p in data.rglob("*.json")}


def test_preview_is_read_only_then_apply_reserves_count_without_releasing_another_order(job, monkeypatch):
    order, data = fixture_count(job, monkeypatch)
    before = snapshot(data)
    original = deepcopy(order)
    proposal = preview_bom(order)
    assert order == original and snapshot(data) == before
    assert proposal["remaining"] == 10
    assert next(row for row in proposal["rows"] if row[0] == "SR1")[2:] == (1760, "mm", 20, "szt", 0, 15, 5)
    result = apply(order, proposal)
    assert result["zapotrzebowanie_surowce"]["SR1"]["ilosc"] == 20
    assert result["zapotrzebowanie_surowce"]["SR1"]["jednostka"] == "szt"
    assert result["rezerwacje_surowce"]["SR1"] == 15
    assert LM.get_item("SR1")["stan"] == 18
    assert LM.get_item("SR1")["rezerwacje"] == 18


def test_card_without_confirmed_piece_norm_names_exact_semi_and_never_writes(job, monkeypatch):
    order, data = fixture_count(job, monkeypatch, norm_unit="mm")
    before = snapshot(data)
    with pytest.raises(ValueError, match=r"POL-A.*SR1.*mm.*szt.*Zmień zużycie"):
        preview_bom(order)
    assert snapshot(data) == before


@pytest.mark.parametrize("changed", ["stock", "card", "order"])
def test_new_stock_card_or_order_invalidates_confirmation(job, monkeypatch, changed):
    order, data = fixture_count(job, monkeypatch)
    proposal = preview_bom(order)
    if changed == "stock":
        LM.rezerwuj("SR1", 1, "test", kontekst="zlecenie:nowe")
    elif changed == "card":
        path = data / "polprodukty" / "POL-A.json"
        semi = ZL._read_json(path)
        semi["surowiec"]["ilosc_na_szt"] = 1
        ZL._write_json(path, semi)
    else:
        ZP.update_zlecenie(order["id"], uwagi="Edycja z innego komputera")
    before = snapshot(data)
    with pytest.raises(ValueError, match="zmieniły"):
        apply(order, proposal)
    assert snapshot(data) == before


def test_preview_preserves_already_settled_output_and_only_sizes_remainder(job, monkeypatch):
    order, _ = fixture_count(job, monkeypatch)
    order.update(wykonano=4, materialy_rozliczono_do=4)
    ZL._write_json(ZL._order_path(order["id"]), order)
    proposal = preview_bom(order)
    assert proposal["remaining"] == 6
    result = apply(order, proposal)
    assert result["wykonano"] == result["materialy_rozliczono_do"] == 4
    assert result["pozostalo"] == 6
    assert result["zapotrzebowanie_surowce"]["SR1"]["ilosc"] == 12


def test_old_unit_with_pending_consumption_must_not_be_replanned(job, monkeypatch):
    order, data = fixture_count(job, monkeypatch)
    order["wykonano"] = 4
    before = snapshot(data)
    with pytest.raises(ValueError, match=r"SR1.*nierozliczone"):
        preview_bom(order)
    assert snapshot(data) == before


@pytest.mark.parametrize("modern", [True, False])
def test_order_editor_suggests_preview_cancel_and_apply(job, monkeypatch, modern):
    import os
    import tkinter as tk
    from tkinter import messagebox, ttk
    from gui_planista_panel import PlanistaPanel

    order, data = fixture_count(job, monkeypatch)
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    root.geometry("1280x820")
    root._wm_planista_modern = modern

    def descendants(widget):
        for child in widget.winfo_children():
            yield child
            yield from descendants(child)

    def shown_button(widget, label):
        return next(w for w in descendants(widget) if isinstance(w, ttk.Button)
                    and w.cget("text") == label and w.winfo_ismapped())

    try:
        monkeypatch.setattr(PlanistaPanel, "_selected", lambda self: order)
        monkeypatch.setattr(PlanistaPanel, "refresh", lambda self: None)
        monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)
        def fail_dialog(_title, message, **_kwargs):
            pytest.fail(message)
        monkeypatch.setattr(messagebox, "showerror", fail_dialog)
        monkeypatch.setattr(messagebox, "showwarning", fail_dialog)
        panel = PlanistaPanel(root)
        panel.pack(fill="both", expand=True)
        panel.edit_order(open_materials=True)
        root.update()
        editor = root.grab_current()
        before = snapshot(data)
        for action in ("Anuluj", "Zastosuj przeliczenie"):
            shown_button(editor, "Podejrzyj przeliczenie…").invoke()
            root.update()
            preview = root.grab_current()
            assert preview is not editor
            report = next(w for w in descendants(preview) if isinstance(w, tk.Text))
            assert "1760 mm → 20 szt" in report.get("1.0", "end")
            assert "Rezerwacja zlecenia: 0 → 15 szt" in report.get("1.0", "end")
            assert snapshot(data) == before
            shown_button(preview, action).invoke()
            root.update()
            assert root.grab_current() is editor
        assert ZL._read_json(ZL._order_path(order["id"]))["rezerwacje_surowce"]["SR1"] == 15
        assert not any(w.winfo_ismapped() for w in descendants(editor) if isinstance(w, ttk.Button)
                       and w.cget("text") == "Podejrzyj przeliczenie…")
    finally:
        root.destroy()


def test_unexpected_reservation_rolls_back_order_warehouse_and_history(job, monkeypatch):
    order, data = fixture_count(job, monkeypatch)
    proposal = preview_bom(order)
    before = snapshot(data)
    original = LM.rezerwuj

    def wrong_amount(code, qty, actor, **kwargs):
        return original(code, qty - 6 if code == "SR1" else qty, actor, **kwargs)

    monkeypatch.setattr(LM, "rezerwuj", wrong_amount)
    with pytest.raises(ValueError, match="rezerwacje zmieniły"):
        apply(order, proposal)
    assert snapshot(data) == before
