import os
import tkinter as tk
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("modern", [False, True])
def test_product_opens_exact_existing_component_without_losing_drafts(tmp_path, monkeypatch, modern):
    import gui_planowanie  # noqa: F401
    import gui_magazyn_bom as catalog
    import planista_catalog_draft as drafts
    from gui_planista_panel import PlanistaPanel

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    root.geometry("1480x940")
    try:
        monkeypatch.setattr(catalog, "_data_dir", lambda: tmp_path / "data")
        monkeypatch.setattr(catalog, "get_path", lambda name: None)
        monkeypatch.setattr(PlanistaPanel, "refresh", lambda self: None)
        monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)
        model = catalog.WarehouseModel()
        model.add_or_update_surowiec({"kod": "SUR-001", "nazwa": "Profil", "jednostka": "mm"})
        for code, size in (("POL-089", 30), ("POL-090", 45)):
            model.add_or_update_polprodukt({"kod": code, "nazwa": "Rączka", "surowiec": {
                "kod": "SUR-001", "jednostka": "mm", "ilosc_na_szt": size,
            }})
        model.add_or_update_produkt({"symbol": "PR-001", "nazwa": "Wózek", "BOM": [
            {"kod": "POL-089", "ilosc_na_sztuke": 2},
            {"kod": "POL-090", "ilosc_na_sztuke": 1},
        ]})
        panel = PlanistaPanel(root)
        panel._set_modern_layout(modern, remember=False)
        panel.pack(fill="both", expand=True)
        products = panel._catalog_hosts["Produkty"]
        semis = panel._catalog_hosts["Półprodukty"]
        panel.nb.select(products)
        root.update()
        editor = products.winfo_children()[0]
        editor.tree_pr.selection_set(editor.tree_pr.get_children()[0])
        root.update()
        editor.pr_vars["nazwa"].set("Wózek, szkic")
        assert editor.pr_draft.pending

        item = next(iid for iid in editor.pr_bom_tree.get_children()
                    if editor.pr_bom_tree.item(iid, "values")[-1] == "POL-089")
        editor.pr_bom_tree.selection_set(item)
        root.update()
        assert len(editor.pr_bom_tree.selection()) == 1
        assert not editor.pr_bom_open_card.instate(["disabled"])
        quantity_calls = []
        monkeypatch.setattr(editor, "_edit_bom_qty", lambda: quantity_calls.append(item))
        for column, calls in (("ilosc", [item]), ("nazwa", [item])):
            x, y, w, h = editor.pr_bom_tree.bbox(item, column)
            assert w and h
            assert editor._edit_bom_qty_cell(SimpleNamespace(x=x + w // 2, y=y + h // 2)) == "break"
            assert quantity_calls == calls
        root.update()

        assert panel.nb.select() == str(semis)
        destination = semis.winfo_children()[0]
        assert destination.pp_vars["kod"].get() == "POL-089"
        assert destination.pp_vars["sr_ilosc"].get() == "30"
        assert len(destination.tree_pp.selection()) == 1
        destination.pp_vars["nazwa"].set("Rączka, szkic")

        panel.nb.select(products)
        root.update()
        assert products.winfo_children()[0] is editor
        assert editor.pr_vars["nazwa"].get() == "Wózek, szkic"
        prompts = []
        monkeypatch.setattr(drafts.messagebox, "askyesno", lambda *a, **k: prompts.append(a) or False)

        editor.pr_bom_open_card.invoke()
        root.update()
        assert not prompts and panel.nb.select() == str(semis)
        assert destination.pp_vars["nazwa"].get() == "Rączka, szkic"
        panel.nb.select(products)
        root.update()
        second = next(iid for iid in editor.pr_bom_tree.get_children()
                      if editor.pr_bom_tree.item(iid, "values")[-1] == "POL-090")
        editor.pr_bom_tree.selection_set(second)
        root.update()
        editor.pr_bom_open_card.invoke()
        root.update()
        assert len(prompts) == 1 and panel.nb.select() == str(products)
        assert destination.pp_vars["kod"].get() == "POL-089"
        assert destination.pp_vars["nazwa"].get() == "Rączka, szkic"
        monkeypatch.setattr(drafts.messagebox, "askyesno", lambda *a, **k: True)
        editor.pr_bom_open_card.invoke()
        root.update()
        assert panel.nb.select() == str(semis)
        assert destination.pp_vars["kod"].get() == "POL-090"
        assert destination.pp_vars["nazwa"].get() == "Rączka"
        assert not destination.pp_draft.pending
    finally:
        root.destroy()
