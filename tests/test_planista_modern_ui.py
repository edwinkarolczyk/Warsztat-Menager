import os
import tkinter as tk

import pytest

import planista_modern_ui as presentation


def test_local_view_preference_is_reversible(monkeypatch, tmp_path):
    preference = tmp_path / "view.json"
    monkeypatch.setattr(presentation, "_preference_file", lambda: preference)
    assert presentation.load_modern_preference()
    presentation.save_modern_preference(False)
    assert not presentation.load_modern_preference()
    presentation.save_modern_preference(True)
    assert presentation.load_modern_preference()
    assert list(tmp_path.iterdir()) == [preference]


def test_switching_layout_reuses_widgets_and_preserves_catalog_draft(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    root.geometry("1560x900")
    try:
        import gui_planowanie  # rejestruje produkcyjne wejścia
        import gui_magazyn_bom as catalog
        import gui_planista_panel as ui
        from config_manager import ConfigManager
        data = tmp_path / "data"
        preference = tmp_path / "view.json"
        monkeypatch.setattr(ConfigManager, "path_data", lambda self: str(data))
        monkeypatch.setattr(catalog, "_data_dir", lambda: data)
        monkeypatch.setattr(catalog, "get_path", lambda name: None)
        monkeypatch.setattr(ui.PlanistaPanel, "_update_clock", lambda self: None)
        monkeypatch.setattr(presentation, "_preference_file", lambda: preference)
        model = catalog.WarehouseModel()
        model.add_or_update_produkt({"symbol": "PT-01", "nazwa": "Wózek", "BOM": []})
        before = (data / "produkty" / "PT-01.json").read_bytes()
        panel = ui.PlanistaPanel(root)
        panel.pack(fill="both", expand=True)
        root.update()
        assert panel.nb.cget("style") == presentation.HIDDEN_NOTEBOOK
        assert panel._modern_navigation.winfo_ismapped()
        assert bool(panel._order_preview.winfo_ismapped()) == (
            panel._orders_table_host.winfo_width() >= 1170
        )
        panel._place_order_preview(1600)
        assert panel._order_preview.winfo_manager() == "grid"
        panel._place_order_preview(1000)
        assert not panel._order_preview.winfo_manager()
        panel._place_order_preview()
        assert set(panel._catalog_buttons) == {
            "Produkty", "Półprodukty", "Surowce", "Rodzaje surowców", "Operacje technologiczne",
        }
        panel._catalog_buttons["Operacje technologiczne"].invoke()
        root.update()
        assert panel.nb.tab(panel.nb.select(), "text") == "Operacje technologiczne"
        operations = panel._catalog_hosts["Operacje technologiczne"].winfo_children()[0]
        assert operations.tree_operations.winfo_ismapped()
        panel._orders_nav.invoke()
        root.update()
        assert "wydruk" in panel.tree.cget("displaycolumns")
        panel._columns_mode.set("all")
        panel._set_order_columns()
        assert tuple(panel.tree.cget("displaycolumns")) == ("#all",)

        panel._catalog_nav.invoke()
        root.update()
        assert panel.nb.tab(panel.nb.select(), "text") == "Operacje technologiczne"
        panel._catalog_buttons["Produkty"].invoke()
        root.update()
        host = panel._catalog_hosts["Produkty"]
        editor = host.winfo_children()[0]
        tree = editor.tree_pr
        item = tree.get_children()[0]
        tree.selection_set(item)
        root.update()
        layout = editor._catalog_layouts["product"]
        assert tree.winfo_ismapped()
        assert layout["side_by_side"] == (
            layout["parent"].winfo_width() >= max(1150, editor.pr_photo.winfo_reqwidth() + 372)
        )
        # Exercise the wide arrangement even on a low-resolution Windows test desktop.
        editor._place_catalog("product", max(1600, editor.pr_photo.winfo_reqwidth() + 372))
        assert layout["side_by_side"] and tree.pack_info()["in"] == layout["holder"]
        assert layout["form"].rowconfigure(4)["weight"] == 1
        assert editor.pr_bom_tree.grid_info()["sticky"] == "nesw"
        assert editor.pr_bom_tree.master.rowconfigure(2)["weight"] == 1
        assert editor.pr_bom_tree.cget("yscrollcommand")
        editor.pr_vars["nazwa"].set("Niezapisany szkic")
        assert editor.pr_draft.pending
        button = editor.pr_draft.button
        assert "CatalogDirty" in button.cget("style")

        panel._set_modern_layout(False)
        root.update()
        assert not presentation.load_modern_preference()
        assert not panel._modern_navigation.winfo_ismapped()
        assert host.winfo_children()[0] is editor and editor.tree_pr is tree
        assert not layout["side_by_side"] and tree.selection() == (item,)
        assert layout["form"].rowconfigure(4)["weight"] == 0
        assert editor.pr_vars["nazwa"].get() == "Niezapisany szkic"
        assert "CatalogDirty" in button.cget("style")
        panel._set_modern_layout(True)
        root.update()
        editor._place_catalog("product", max(1600, editor.pr_photo.winfo_reqwidth() + 372))
        assert layout["side_by_side"] and tree.selection() == (item,)
        assert editor.pr_draft.pending
        editor._place_catalog("product", 1000)
        assert not layout["side_by_side"]
        assert editor.pr_vars["nazwa"].get() == "Niezapisany szkic"
        assert (data / "produkty" / "PT-01.json").read_bytes() == before

        panel._catalog_buttons["Półprodukty"].invoke()
        root.update()
        semi = panel._catalog_hosts["Półprodukty"].winfo_children()[0]
        semi_layout = semi._catalog_layouts["semi"]
        semi._place_catalog("semi", max(1600, semi_layout["form"].winfo_reqwidth() + 340))
        assert semi_layout["side_by_side"]
        assert semi_layout["form"].rowconfigure(5)["weight"] == 1
        assert semi.pp_operation_grid.grid_info()["sticky"] == "nesw"
        assert semi.pp_operation_grid.grid_info()["columnspan"] == 3
        semi._place_catalog("semi", 1000)
        assert not semi_layout["side_by_side"]
        assert semi_layout["form"].rowconfigure(5)["weight"] == 0
    finally:
        root.destroy()
