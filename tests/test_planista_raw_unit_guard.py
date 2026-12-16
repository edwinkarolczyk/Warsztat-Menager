"""Planista may change raw definitions, never reinterpret an existing quantity."""
import copy
import os
import tkinter as tk

import pytest


@pytest.fixture
def warehouse(tmp_path, monkeypatch):
    import gui_planowanie  # Registers actual Planista entry points.
    import gui_magazyn_bom as catalog
    import planista_stock_runtime as stock
    import logika_magazyn as LM
    from config_manager import ConfigManager

    class TestWarehouse:
        @staticmethod
        def save_magazyn(_warehouse):
            pass

    data = tmp_path / "data"
    items = {}
    payload = {"items": items}
    monkeypatch.setattr(catalog, "_data_dir", lambda: data)
    monkeypatch.setattr(catalog, "get_path", lambda name: None)
    monkeypatch.setattr(ConfigManager, "path_data", lambda self: str(data))
    monkeypatch.setattr(LM, "_warehouse_path", lambda: data / "magazyn" / "magazyn.json")
    monkeypatch.setattr(stock, "_physical_items", lambda: (TestWarehouse, payload, items))
    model = catalog.WarehouseModel()
    model.save_raw_kinds([
        {"nazwa": "Profil", "pole": "wymiar", "wymiary": []},
        {"nazwa": "Śruba", "pole": "szt", "wymiary": ["M10"]},
        {"nazwa": "Łańcuch", "pole": "oczka", "wymiary": []},
    ])
    for code in ("SUR-001", "SUR-002"):
        model.add_or_update_surowiec(dict(
            kod=code, rodzaj="Profil", rozmiar="40x40", nazwa="Profil",
            jednostka="mm", dlugosc_sztangi_mm=6000,
        ))
    return catalog, model, stock, items


@pytest.mark.parametrize(("state", "reserved"), [(6000, 0), (0, 1000), (6000, 1000)])
@pytest.mark.parametrize(("kind", "unit", "size"), [("Śruba", "szt", "M10"), ("Łańcuch", "oczek", "8")])
def test_model_rejects_reinterpreting_physical_quantity(warehouse, state, reserved, kind, unit, size):
    catalog, model, stock, items = warehouse
    items["SUR-001"].update(stan=state, rezerwacje=reserved)
    physical_before = copy.deepcopy(items)
    definitions_before = model.src_file.read_bytes()
    with pytest.raises(stock.RawUnitChangeError, match="SUR-001"):
        model.add_or_update_surowiec(dict(
            model.surowce["SUR-001"], rodzaj=kind, rozmiar=size, jednostka=unit,
        ))
    assert items == physical_before
    assert model.src_file.read_bytes() == definitions_before
    assert catalog.WarehouseModel().surowce["SUR-001"]["jednostka"] == "mm"


def test_same_unit_metadata_edit_and_empty_unit_change_are_allowed(warehouse):
    _, model, _stock, items = warehouse
    items["SUR-001"].update(stan=6000, rezerwacje=1000)
    model.add_or_update_surowiec(dict(model.surowce["SUR-001"], rozmiar="45x45"))
    assert items["SUR-001"]["rozmiar"] == "45x45"
    assert (items["SUR-001"]["stan"], items["SUR-001"]["rezerwacje"]) == (6000, 1000)
    model.add_or_update_surowiec(dict(
        model.surowce["SUR-002"], rodzaj="Śruba", rozmiar="M10", jednostka="szt.",
    ))
    assert items["SUR-002"]["jednostka"] == "szt"
    assert items["SUR-002"]["stan"] == 0


def test_reading_catalog_does_not_overwrite_old_physical_unit_mismatch(warehouse):
    catalog, model, stock, items = warehouse
    items["SUR-001"].update(stan=6000, rezerwacje=1000, jednostka="oczek")
    definitions_before = model.src_file.read_bytes()
    catalog.WarehouseModel()  # Runs the normal metadata sync.
    assert (items["SUR-001"]["stan"], items["SUR-001"]["rezerwacje"], items["SUR-001"]["jednostka"]) == (6000, 1000, "oczek")
    assert model.src_file.read_bytes() == definitions_before


def test_planista_buttons_keep_drafts_and_do_not_partly_save_kind(warehouse, tmp_path, monkeypatch):
    catalog, model, _stock, items = warehouse
    from gui_planista_panel import PlanistaPanel
    import planista_modern_ui as presentation

    # The first member could legally change unit; the second has a reservation.
    items["SUR-002"].update(stan=0, rezerwacje=1000)
    definitions_before = model.src_file.read_bytes()
    kinds_before = model.raw_kinds_file.read_bytes()
    original_state = copy.deepcopy(items)
    messages = []
    monkeypatch.setattr(catalog, "_msg_error", lambda parent, title, msg: messages.append(msg))
    monkeypatch.setattr(presentation, "_preference_file", lambda: tmp_path / "view.json")
    monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    try:
        panel = PlanistaPanel(root)
        panel.pack(fill="both", expand=True)
        kinds_host = panel._catalog_hosts["Rodzaje surowców"]
        panel.nb.select(kinds_host)
        root.update()
        kinds = kinds_host.winfo_children()[0]
        kinds.tree_raw_kinds.selection_set("0")
        root.update()
        kinds.raw_kind_mode.set("Szt.")
        kinds.raw_kind_draft.button.invoke()
        assert messages and "SUR-002" in messages[-1]
        assert kinds.raw_kind_mode.get() == "Szt." and kinds.raw_kind_draft.pending
        assert model.raw_kinds_file.read_bytes() == kinds_before
        assert model.src_file.read_bytes() == definitions_before
        assert items == original_state

        raw_host = panel._catalog_hosts["Surowce"]
        panel.nb.select(raw_host)
        root.update()
        raw = raw_host.winfo_children()[0]
        tree = raw.tree_sr
        row = next(iid for iid in tree.get_children() if tree.item(iid, "values")[-1] == "SUR-002")
        tree.selection_set(row)
        root.update()
        raw.s_kind_combo.set("Śruba")
        raw.s_kind_combo.event_generate("<<ComboboxSelected>>")
        root.update()
        raw.s_size_list.selection_set(0)
        raw.s_size_list.event_generate("<<ListboxSelect>>")
        raw.raw_draft.button.invoke()
        assert len(messages) == 2 and "SUR-002" in messages[-1]
        assert raw.raw_draft.pending and raw.s_vars["rozmiar"].get() == "M10"
        assert model.src_file.read_bytes() == definitions_before
        assert items == original_state
    finally:
        root.destroy()
