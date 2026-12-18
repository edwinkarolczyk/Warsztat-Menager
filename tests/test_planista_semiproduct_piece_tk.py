"""Piece quantities in the actual Planista semi-product card."""
import os
import tkinter as tk

import pytest


@pytest.mark.parametrize("modern", [True, False])
def test_semiproduct_piece_quantity_in_planista(tmp_path, monkeypatch, modern):
    import gui_planowanie  # Registers actual Planista widgets.
    import gui_magazyn_bom as catalog
    import gui_planista_panel as ui
    import planista_modern_ui as presentation
    import planista_stock_runtime as stock
    from config_manager import ConfigManager

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    try:
        data = tmp_path / "data"
        monkeypatch.setattr(ConfigManager, "path_data", lambda self: str(data))
        monkeypatch.setattr(catalog, "_data_dir", lambda: data)
        monkeypatch.setattr(catalog, "get_path", lambda name: None)
        monkeypatch.setattr(presentation, "_preference_file", lambda: tmp_path / "view.json")
        monkeypatch.setattr(ui.PlanistaPanel, "_update_clock", lambda self: None)
        monkeypatch.setattr(stock, "sync_raw_material_cards", lambda: None)
        monkeypatch.setattr(stock, "physical_raw_states", lambda: {})
        errors = []
        monkeypatch.setattr(catalog, "_msg_error", lambda *args: errors.append(args))
        model = catalog.WarehouseModel()
        model.save_raw_kinds([
            {"nazwa": "Blacha z lasera", "pole": "szt"},
            {"nazwa": "Profil", "pole": "wymiar"},
            {"nazwa": "Łańcuszek", "pole": "oczka"},
        ])
        for code, kind, size, unit in [
            ("SUR-001", "Blacha z lasera", "Zawias", "szt"),
            ("SUR-002", "Profil", "40x40x2", "mm"),
            ("SUR-003", "Łańcuszek", "R40", "oczek"),
        ]:
            model.add_or_update_surowiec(dict(kod=code, rodzaj=kind, nazwa=kind, rozmiar=size, jednostka=unit))

        panel = ui.PlanistaPanel(root)
        panel.pack(fill="both", expand=True)
        panel._set_modern_layout(modern, remember=False)
        host = panel._catalog_hosts["Półprodukty"]
        panel.nb.select(host)
        root.update()
        card = host.winfo_children()[0]
        qty = card.pp_vars["sr_ilosc"]

        def choose(code):
            card.pp_raw_combo.set(card._raw_id_to_display[code])
            card.pp_raw_combo.event_generate("<<ComboboxSelected>>")
            root.update()

        card.pp_vars["nazwa"].set("Zawias")
        choose("SUR-002")
        qty.set("400")
        assert "długość" in card.pp_qty_label.cget("text")
        assert card.pp_qty_entry.winfo_manager() == "pack"
        assert not card.pp_qty_button.winfo_manager()
        choose("SUR-001")
        assert card.pp_qty_label.cget("text") == "Sztuki surowca na 1 półprodukt"
        assert qty.get() == "1"
        assert not card.pp_qty_entry.winfo_manager()
        assert not card.pp_qty_label.winfo_manager()
        assert not card.pp_qty_help.winfo_manager()
        assert card.pp_qty_button.cget("text") == "Zmień zużycie surowca…"
        card.pp_qty_button.invoke()
        assert card.pp_qty_entry.winfo_manager() == "pack"
        assert card.pp_qty_label.winfo_manager() == "grid"
        assert card.pp_qty_button.cget("text") == "Schowaj"
        card.pp_qty_button.invoke()
        assert not card.pp_qty_entry.winfo_manager()
        card.pp_draft.button.invoke()
        assert not errors
        record = catalog.WarehouseModel().polprodukty["POL-001"]
        assert record["surowiec"] == {"kod": "SUR-001", "ilosc_na_szt": 1, "jednostka": "szt"}

        def select_saved():
            card.tree_pp.selection_set(card.tree_pp.get_children()[0])
            root.update()

        select_saved()
        assert "Sztuki" in card.pp_qty_label.cget("text")
        assert not card.pp_qty_entry.winfo_manager()
        card.pp_qty_button.invoke()
        qty.set("2,1255")
        card.pp_qty_button.invoke()
        assert not card.pp_qty_entry.winfo_manager()
        card.pp_draft.button.invoke()
        select_saved()
        assert not card.pp_qty_entry.winfo_manager()
        assert qty.get() == "2.1255"
        card.pp_vars["nazwa"].set("Zawias poprawiona nazwa")
        card.pp_draft.button.invoke()
        assert catalog.WarehouseModel().polprodukty["POL-001"]["surowiec"]["ilosc_na_szt"] == 2.1255

        select_saved()
        choose("SUR-003")
        assert qty.get() == ""
        assert card.pp_qty_label.cget("text") == "Ilość oczek"
        assert card.pp_qty_entry.winfo_manager() == "pack"
        assert not card.pp_qty_button.winfo_manager()
        card.pp_draft.button.invoke()
        assert len(errors) == 1
        qty.set("13")
        card.pp_draft.button.invoke()
        assert catalog.WarehouseModel().polprodukty["POL-001"]["surowiec"] == {
            "kod": "SUR-003", "ilosc_na_szt": 13, "jednostka": "oczek",
        }
    finally:
        root.destroy()
