import tkinter as tk
from tkinter import ttk

import pytest

import gui_planowanie  # rejestruje ścieżkę WM, w tym zapis transakcyjny
import zlecenia_logika as ZL
import zlecenia_progress as ZP
from config_manager import ConfigManager
from planista_order_version import comparison_lines, newer_version, preview_change
from planista_print_history import PRINT_CHANGED, PRINT_PENDING, PRINT_SENT, print_status, record_print_event


@pytest.fixture
def case(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setattr(ConfigManager, "path_data", lambda self: str(data))
    monkeypatch.setattr(ZL, "_sync_execution_disposition", lambda *a, **k: None)
    monkeypatch.setattr(ZL, "_sync_material_dispositions", lambda *a, **k: None)
    monkeypatch.setattr(ZP, "_sync_material_dispositions", lambda *a, **k: None)

    def put(directory, name, value):
        path = data / directory / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        ZL._write_json(path, value)

    put("magazyn", "surowce", [{"kod": "SR1", "nazwa": "Profil", "jednostka": "mm", "dlugosc_sztangi_mm": 6000}])
    for code, size in (("POL-A", 535), ("POL-B", 565)):
        put("polprodukty", code, {
            "kod": code, "nazwa": f"Drut {size}",
            "surowiec": {"kod": "SR1", "ilosc_na_szt": size, "jednostka": "mm"},
            "czynnosci": ["Cięcie"],
        })
    put("produkty", "G550__v1.0", {
        "symbol": "G550", "version": "1.0", "is_default": False,
        "BOM": [{"kod": "POL-A", "ilosc_na_sztuke": 1}],
    })
    put("produkty", "G550", {
        "symbol": "G550", "nazwa": "Gaśnicówka", "version": "1.1", "is_default": True,
        "BOM": [{"kod": "POL-B", "ilosc_na_sztuke": 2}],
    })
    def create():
        return ZL.create_zlecenie("G550", 10, version="1.0", partie=[4, 6], auto_dyspozycje=False)[0]
    return put, create


def test_preview_is_read_only_and_updates_only_selected_order(case):
    _, create = case
    old, untouched = create(), create()
    path = ZL._order_path(old["id"])
    other_path = ZL._order_path(untouched["id"])
    before, other_before = path.read_bytes(), other_path.read_bytes()
    record_print_event(old, PRINT_SENT)
    assert newer_version(old) == "1.1"
    preview = preview_change(old, "1.1")
    assert path.read_bytes() == before and not preview["blocked"]
    text = "\n".join(comparison_lines(old, preview))
    assert "POL-A" in text and "POL-B" in text and "Partia 2" in text
    assert "535" in text and "565" in text
    saved = ZP.update_zlecenie(old["id"], version_change=("1.1", preview["token"]), kto="test")
    assert saved["version"] == "1.1"
    assert saved["partie"] == [4, 6] and saved["ilosc"] == 10
    assert saved["plan_polprodukty"]["POL-B"]["potrzeba"] == 20
    assert "POL-A" not in saved["plan_polprodukty"]
    assert other_path.read_bytes() == other_before
    assert "1.0 → 1.1" in saved["historia"][-1]["co"]
    assert print_status(saved) == PRINT_CHANGED

    from planista_order_parts import order_parts_for_mobile
    from gui_planista import _work_order_html
    mobile = order_parts_for_mobile(saved)
    assert [part["polprodukty"]["POL-B"]["potrzeba"] for part in mobile] == [8, 12]
    assert "Wersja BOM:</b> 1.1" in _work_order_html(saved)
    assert "Wersja BOM:</b> 1.0" in _work_order_html(untouched)


@pytest.mark.parametrize("progress", [
    {"wykonano": 1}, {"wykonano_polprodukty": {"POL-A": 1}},
    {"postep_operacji_partii": {"POL-A": {"checks": {"1": ["Cięcie"]}}}},
    {"materialy_rozliczono_do": 1}, {"status": "zakończone"},
])
def test_started_or_closed_order_is_unchanged(case, progress):
    _, create = case
    old = create()
    preview = preview_change(old, "1.1")
    path = ZL._order_path(old["id"])
    ZL._write_json(path, {**old, **progress})
    before = path.read_bytes()
    with pytest.raises(ValueError, match="ruszyła|zakończone"):
        ZP.update_zlecenie(old["id"], version_change=("1.1", preview["token"]))
    assert path.read_bytes() == before


def test_changed_snapshot_or_pending_print_requires_new_preview(case):
    put, create = case
    old = create()
    preview = preview_change(old, "1.1")
    path = ZL._order_path(old["id"])
    before = path.read_bytes()
    put("produkty", "G550", {
        "symbol": "G550", "version": "1.1", "is_default": True,
        "BOM": [{"kod": "POL-B", "ilosc_na_sztuke": 3}],
    })
    with pytest.raises(ValueError, match="po podglądzie"):
        ZP.update_zlecenie(old["id"], version_change=("1.1", preview["token"]))
    record_print_event(old, PRINT_PENDING)
    fresh = preview_change(old, "1.1")
    assert "kolejce" in fresh["blocked"]
    with pytest.raises(ValueError, match="kolejce"):
        ZP.update_zlecenie(old["id"], version_change=("1.1", fresh["token"]))
    assert path.read_bytes() == before


def test_order_editor_applies_new_version_only_from_comparison(case, monkeypatch):
    from gui_planista_panel import PlanistaPanel

    _, create = case
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        import os
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    root.geometry("1280x820")
    try:
        old = create()
        path = ZL._order_path(old["id"])
        monkeypatch.setattr(PlanistaPanel, "_selected", lambda self: old)
        monkeypatch.setattr(PlanistaPanel, "refresh", lambda self: None)
        monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)
        panel = PlanistaPanel(root)
        panel.pack(fill="both", expand=True)
        panel.edit_order()
        root.update()

        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        def button(label):
            return next(w for w in descendants(root)
                        if isinstance(w, ttk.Button) and w.cget("text") == label)

        button("Porównaj i zmień wersję").invoke()
        root.update()
        assert ZL._read_json(path)["version"] == "1.0"
        button("Zapisz wersję 1.1").invoke()
        root.update()
        assert ZL._read_json(path)["version"] == "1.1"
    finally:
        root.destroy()


def test_reservations_release_only_this_order_and_roll_back_on_failed_save(case, monkeypatch):
    import logika_magazyn as LM

    put, create = case
    warehouse = {"items": {
        "SR1": {"id": "SR1", "kod": "SR1", "nazwa": "Profil", "typ": "surowiec", "jednostka": "mm",
                "stan": 30000, "rezerwacje": 0},
        "POL-A": {"id": "POL-A", "kod": "POL-A", "nazwa": "Drut 535", "typ": "polprodukt", "jednostka": "szt",
                  "stan": 12, "rezerwacje": 0},
    }}
    LM.save_magazyn(warehouse)
    old, other = create(), create()
    path = ZL._order_path(old["id"])
    preview = preview_change(old, "1.1")
    before = path.read_bytes()
    inventory = LM.load_magazyn(include_external=False)
    assert inventory["items"]["POL-A"]["rezerwacje"] == 12

    def fail(*a, **k):
        raise RuntimeError("próba: zapis nieudany")

    with monkeypatch.context() as m:
        m.setattr(ZP, "_sync_material_dispositions", fail)
        with pytest.raises(RuntimeError, match="zapis nieudany"):
            ZP.update_zlecenie(old["id"], version_change=("1.1", preview["token"]))
    assert path.read_bytes() == before
    assert LM.load_magazyn(include_external=False) == inventory
    saved = ZP.update_zlecenie(old["id"], version_change=("1.1", preview["token"]))
    assert saved["rezerwacje_surowce"]["SR1"] > 0
    assert LM.load_magazyn(include_external=False)["items"]["POL-A"]["rezerwacje"] == 2
    assert ZL._read_json(ZL._order_path(other["id"]))["version"] == "1.0"


def test_unified_save_merges_only_edited_semiproduct_codes(case):
    put, create = case
    put("produkty", "G550__v1.0", {
        "symbol": "G550", "version": "1.0", "is_default": False,
        "BOM": [{"kod": "POL-A", "ilosc_na_sztuke": 1}, {"kod": "POL-B", "ilosc_na_sztuke": 2}],
    })
    old = create()
    a = ZP.semi_target_save_state(old, "POL-A", target=10)
    b = ZP.semi_target_save_state(old, "POL-B", target=20)
    first = ZP.update_zlecenie(old["id"], uwagi="Wspólny zapis",
                              semi_target_patch={"POL-A": (a, 11)})
    assert first["uwagi"] == "Wspólny zapis"
    assert first["korekty_polproduktow"] == {"POL-A": 11}
    second = ZP.update_zlecenie(old["id"], semi_target_patch={"POL-B": (b, 22)})
    assert second["korekty_polproduktow"] == {"POL-A": 11, "POL-B": 22}
    assert [second["plan_polprodukty"][code]["potrzeba"] for code in ("POL-A", "POL-B")] == [11, 22]
    with pytest.raises(ValueError, match="podczas edycji"):
        ZP.update_zlecenie(old["id"], semi_target_patch={"POL-A": (a, 12)})
    assert ZL._read_json(ZL._order_path(old["id"])) == second
