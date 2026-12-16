import os
import tkinter as tk

import pytest


@pytest.mark.parametrize("modern", [True, False])
def test_raw_search_only_filters_visible_rows_and_preserves_a_draft(tmp_path, monkeypatch, modern):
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
        for code, name, fields in (
            ("SUR-001", "Profil stalowy", {"rodzaj": "Profil", "rozmiar": "40 × 20 × 2,5"}),
            ("SUR-002", "Profil aluminiowy", {"rodzaj": "Profil", "wymiar": "40x40x2"}),
            ("SUR-003", "Pręt", {"rodzaj": "Pręt", "fi": "12"}),
        ):
            model.add_or_update_surowiec(dict(kod=code, nazwa=name, **fields))
        before = model.src_file.read_bytes()
        panel = ui.PlanistaPanel(root)
        panel.pack(fill="both", expand=True)
        panel._set_modern_layout(modern, remember=False)
        host = panel._catalog_hosts["Surowce"]
        panel.nb.select(host)
        root.update()
        card = host.winfo_children()[0]
        tree = card.tree_sr

        def ids():
            return [tree.item(row, "values")[-1] for row in tree.get_children()]

        original = ids()
        assert set(original) == {"SUR-001", "SUR-002", "SUR-003"}
        row = next(row for row in tree.get_children() if tree.item(row, "values")[-1] == "SUR-001")
        tree.selection_set(row)
        root.update()
        card.s_vars["dlugosc_sztangi_mm"].set("4500")
        assert card.raw_draft.pending
        assert "CatalogDirty" in card.raw_draft.button.cget("style")

        def must_not_sync():
            pytest.fail("Typing in search touched stock synchronization")

        monkeypatch.setattr(stock, "sync_raw_material_cards", must_not_sync)
        for query, expected in (
            ("PROFIL", [key for key in original if key != "SUR-003"]),
            ("profil 40x20x2.5", ["SUR-001"]),
            ("40 X 40", ["SUR-002"]),
            ("pret Fi 12", ["SUR-003"]),
            ("nie istnieje", []),
            ("", original),
        ):
            card.raw_search.set(query)
            root.update()
            assert ids() == expected, query
            assert card.s_vars["dlugosc_sztangi_mm"].get() == "4500"
            assert card.raw_draft.pending
            assert "CatalogDirty" in card.raw_draft.button.cget("style")
        assert model.src_file.read_bytes() == before
    finally:
        root.destroy()
