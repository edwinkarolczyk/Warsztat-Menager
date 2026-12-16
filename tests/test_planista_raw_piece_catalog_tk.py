"""Piece-mode catalog choices and unit labels in the actual Planista card."""
import os
import tkinter as tk

import pytest


@pytest.mark.parametrize("modern", [True, False])
def test_piece_catalog_reaches_open_raw_card(tmp_path, monkeypatch, modern):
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
        model = catalog.WarehouseModel()
        model.save_raw_kinds([{"nazwa": "Śruba", "pole": "szt", "wymiary": []},
                              {"nazwa": "Profil", "pole": "wymiar", "wymiary": ["40x40x2"]}])
        model.add_or_update_surowiec(dict(kod="SUR-001", rodzaj="śruba", nazwa="Śruba", rozmiar="M6", jednostka="szt"))
        panel = ui.PlanistaPanel(root)
        panel.pack(fill="both", expand=True)
        panel._set_modern_layout(modern, remember=False)
        raw_host = panel._catalog_hosts["Surowce"]
        kinds_host = panel._catalog_hosts["Rodzaje surowców"]
        panel.nb.select(raw_host)
        root.update()
        raw = raw_host.winfo_children()[0]
        raw.tree_sr.selection_set(raw.tree_sr.get_children()[0])
        root.update()
        assert raw.s_vars["rodzaj"].get() == "Śruba"
        assert not raw.s_size_list.winfo_ismapped()
        raw.s_vars["prog_alertu"].set("17")
        assert raw.raw_draft.pending

        panel.nb.select(kinds_host)
        root.update()
        kinds = kinds_host.winfo_children()[0]
        kinds.tree_raw_kinds.selection_set("0")
        root.update()
        assert kinds.raw_kind_mode.get() == "Szt."
        kinds.raw_kind_dimensions.set("M8, M10; M12")
        kinds.raw_kind_draft.button.invoke()
        assert not kinds.raw_kind_draft.pending

        panel.nb.select(raw_host)
        root.update()
        assert raw_host.winfo_children()[0] is raw
        assert raw.s_size_label.cget("text") == "Rozmiar / oznaczenie"
        assert raw.s_size_list.winfo_ismapped()
        assert raw.s_size_list.get(0, "end") == ("M8", "M10", "M12", "M6")
        assert raw.s_vars["prog_alertu"].get() == "17"
        assert raw.raw_draft.pending
        raw.s_size_list.selection_clear(0, "end")
        raw.s_size_list.selection_set(1)
        raw.s_size_list.event_generate("<<ListboxSelect>>")
        root.update()
        assert raw.s_vars["rozmiar"].get() == "M10"
        raw.raw_draft.button.invoke()
        saved = catalog.WarehouseModel().surowce["SUR-001"]
        assert saved["rozmiar"] == "M10" and saved["jednostka"] == "szt"
        assert not saved.get("dlugosc_sztangi_mm")
        assert "fi" not in saved and "wymiar" not in saved
        raw._new_surowiec()
        raw.s_kind_combo.set("Śruba")
        raw.s_kind_combo.event_generate("<<ComboboxSelected>>")
        root.update()
        assert raw.s_vars["stan"].get() == "0 szt"
        assert raw.s_vars["dostepne"].get() == "0 szt"
        assert all(not w.winfo_ismapped() for w in raw._raw_length_controls)
        assert raw._raw_stock_count_label.cget("text") == "Liczba sztuk z Magazynu"
        assert raw.s_size_list.get(0, "end") == ("M8", "M10", "M12")
        assert not raw.raw_draft.pending

        raw.s_kind_combo.set("Profil")
        raw.s_kind_combo.event_generate("<<ComboboxSelected>>")
        root.update()
        assert raw.s_size_label.cget("text") == "Wymiar"
        assert all(w.winfo_ismapped() for w in raw._raw_length_controls)
        assert raw.s_size_list.get(0, "end") == ("40x40x2",)
    finally:
        root.destroy()
