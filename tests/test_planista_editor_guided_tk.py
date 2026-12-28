"""Real Tk smoke for the approved UI-only Planista order editor."""
import os
import sys
import pytest
import ui_theme
import types
import tkinter as tk
from tkinter import ttk

import planista_editor_runtime as editor
import planista_semi_progress_runtime as PS
import zlecenia_logika as ZL


def _widgets(widget):
    yield widget
    for child in widget.winfo_children():
        yield from _widgets(child)


@pytest.mark.parametrize("conflict", [False, True])
@pytest.mark.parametrize("modern", [True, False])
@pytest.mark.parametrize("scheme", ["default", "warm", "christmas"])
def test_order_editor_guides_semi_operations_without_changing_order(monkeypatch, modern, scheme, conflict):
    order = {
        "id": "000014", "produkt": "2", "version": "1.0",
        "ilosc": 10, "wykonano": 0, "status": "w trakcie",
        "plan_polprodukty": {
            "POL-003": {"nazwa": "Rurka", "potrzeba": 11},
            "POL-002": {"nazwa": "Zawleczka", "potrzeba": 11},
        },
    }
    if conflict:
        order["zapotrzebowanie_surowce"] = {"SUR-01": {"ilosc": 1760, "jednostka": "mm"}}
        order["braki"] = [{"kod": "SUR-01", "brakuje": 1760, "jednostka": "mm"}]
    before = repr(order)
    rows = [
        {"kod": "POL-003", "nazwa": "Rurka", "potrzeba": 11,
         "z_magazynu": 0, "do_wykonania": 11, "wykonano": 0, "pozostalo": 11},
        {"kod": "POL-002", "nazwa": "Zawleczka", "potrzeba": 11,
         "z_magazynu": 0, "do_wykonania": 11, "wykonano": 0, "pozostalo": 11},
    ]
    import planista_stock_view as stock_view
    monkeypatch.setattr(stock_view, "order_material_rows", lambda _order: [
        {"code": "SUR-01", "name": "Profil 40×20", "unit": "mm",
         **({"reserved": None, "shortage": None,
             "status": "Niezgodna jednostka: plan mm, kartoteka szt.", "unit_conflict": True}
            if conflict else {"reserved": 6000, "shortage": 12000, "status": "Zamówić"})},
    ])
    monkeypatch.setattr(ZL, "_order_path", lambda _id: "dummy.json")
    monkeypatch.setattr(ZL, "_read_json", lambda _path: dict(order))
    monkeypatch.setattr(PS, "semi_progress_rows", lambda _order: list(rows))
    monkeypatch.setattr(PS, "_full_semi_targets", lambda _order: {
        "POL-003": {"potrzeba": 11, "czynnosci": ["Cięcie", "Wiercenie"]},
        "POL-002": {"potrzeba": 11, "czynnosci": []},
    })
    monkeypatch.setattr(PS, "pending_semi_surplus", lambda _order, _code: 0)
    monkeypatch.setattr(PS, "proposed_product_completion", lambda _order: {
        "available": True, "complete_sets": 0, "planned": 10, "additional": 0,
        "from_semis": 0, "reason": "Nie ma gotowych kompletów.",
    })

    fake = types.ModuleType("gui_planista_panel")
    fake._display_date = lambda _value: ""
    fake._fmt_amount = lambda qty, unit: f"{qty} {unit}"
    fake._iso_date = lambda value: value

    class Panel:
        _build_orders = lambda self, parent: None

        def __init__(self, root):
            self.root = root
            self.login = "Edwin"
            self.rola = "brygadzista"
            self.tree = ttk.Treeview(root)
            self.refresh = lambda: None

        def _selected(self):
            return order

    fake.PlanistaPanel = Panel
    monkeypatch.setitem(sys.modules, "gui_planista_panel", fake)
    editor._install_order_editor()

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    try:
        monkeypatch.setattr(ui_theme, "_ACTIVE_THEME_NAME", ui_theme._ACTIVE_THEME_NAME)
        monkeypatch.setattr(ui_theme, "_ACTIVE_PALETTE", ui_theme._ACTIVE_PALETTE)
        monkeypatch.setattr(ui_theme, "_THEME_STYLES_CONFIGURED", None)
        ui_theme.apply_theme(root, scheme=scheme)
        root._wm_planista_modern = modern
        panel = Panel(root)
        panel.edit_order(open_materials=conflict)
        root.update_idletasks()
        window = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
        widgets = list(_widgets(window))
        notebook, details = [w for w in widgets if isinstance(w, ttk.Notebook)]
        if conflict:
            assert notebook.tab(notebook.select(), "text") == "Szczegóły"
            assert details.tab(details.select(), "text") == "Materiały"
            notebook.select(notebook.tabs()[0])
            root.update_idletasks()
        material_tree = next(w for w in widgets if isinstance(w, ttk.Treeview)
                             and "rezerwacja" in w["columns"])
        assert material_tree.winfo_ismapped()
        item, = material_tree.get_children()
        expected = ("Profil 40×20 · SUR-01", "—", "Niezgodna jednostka: plan mm, kartoteka szt.") if conflict else (
            "Profil 40×20 · SUR-01", "6 m", "Brakuje 12 m"
        )
        assert material_tree.item(item, "values") == expected
        label_button = next(w for w in widgets if isinstance(w, ttk.Button)
                            and w.cget("text") == "Drukuj etykiety…")
        assert label_button.winfo_ismapped()
        read_order_paths = []
        monkeypatch.setattr(ZL, "_order_path", lambda oid: read_order_paths.append(oid) or "dummy.json")
        label_button.invoke()
        root.update()
        labels = next(w for w in window.winfo_children() if isinstance(w, tk.Toplevel))
        label_tree = next(w for w in _widgets(labels) if isinstance(w, ttk.Treeview))
        assert {label_tree.set(i, "code") for i in label_tree.get_children()} == {"POL-003", "POL-002"}
        assert read_order_paths == ["000014"]
        assert root.grab_current() is labels
        next(w for w in _widgets(labels) if isinstance(w, ttk.Button)
             and w.cget("text") == "Zamknij").invoke()
        root.update()
        assert root.grab_current() is window

        assert [notebook.tab(w, "text") for w in notebook.tabs()] == ["Ogólne", "Szczegóły"]
        notebook.select(notebook.tabs()[1])
        if conflict:
            materials = next(w for w in details.tabs() if details.tab(w, "text") == "Materiały")
            details.select(materials)
            text = next(w for w in _widgets(window.nametowidget(materials)) if isinstance(w, tk.Text))
            assert "plan mm, kartoteka szt." in text.get("1.0", "end")
            assert "Zamówić" not in text.get("1.0", "end")
            assert "BRAKI SUROWCA:" not in text.get("1.0", "end")
        semi_tab = next(w for w in details.tabs() if details.tab(w, "text") == "Półprodukty")
        details.select(semi_tab)
        root.update()
        tree = next(w for w in widgets if isinstance(w, ttk.Treeview) and "nazwa" in w["columns"])
        assert tree.selection() == ("POL-003",)
        operations = next(w for w in widgets if isinstance(w, ttk.Treeview) and "operacja" in w["columns"])
        assert [operations.item(i, "values")[0] for i in operations.get_children()] == ["Cięcie", "Wiercenie"]
        unit = next(w for w in widgets if isinstance(w, ttk.Button) and w.cget("text") == "Dopisz sztuki…")
        assert unit.winfo_ismapped()
        save = next(w for w in widgets if isinstance(w, ttk.Button) and w.cget("text") == "Zapisz zmiany")
        surplus = next(w for w in widgets if isinstance(w, ttk.Button) and w.cget("text") == "Przekaż nadwyżkę")
        assert save.instate(["disabled"])
        assert not surplus.winfo_ismapped()
        tree.selection_set("POL-002")
        root.update()
        assert tree.selection() == ("POL-002",)
        assert save.instate(["disabled"])
        assert repr(order) == before

        toggle = next(w for w in widgets if isinstance(w, ttk.Button) and w.cget("text").startswith("Korekty półproduktu"))
        toggle.invoke()
        root.update()
        target_label = next(w for w in widgets if isinstance(w, ttk.Label) and w.cget("text").startswith("Plan półproduktu"))
        target = next(w for w in target_label.master.winfo_children() if isinstance(w, ttk.Entry))
        target.setvar(target.cget("textvariable"), "12")
        root.update()
        style = ttk.Style(root)
        assert not save.instate(["disabled"])
        warnings = []
        monkeypatch.setattr(editor.messagebox, "showwarning", lambda *args, **kwargs: warnings.append(args))
        label_button.invoke()
        assert "Najpierw zapisz zmiany" in warnings[0][1]
        assert not any(isinstance(w, tk.Toplevel) for w in window.winfo_children())

        assert style.lookup(save.cget("style"), "background", ()) == "#ffeb00"
        assert style.lookup(save.cget("style"), "foreground", ()) == "#111111"
        assert style.lookup(save.cget("style"), "foreground", ("active",)) == "#111111"
        notebook.select(notebook.tabs()[0])
        root.update()
        notebook.select(notebook.tabs()[1])
        root.update()
        assert target.get() == "12"
        assert save.cget("style") == "WM.CatalogDirty.TButton"
        monkeypatch.setattr(editor.messagebox, "askyesno", lambda *args, **kwargs: False)
        assert not window._wm_confirm_order_draft()
        target.setvar(target.cget("textvariable"), "11")
        root.update()
        assert save.instate(["disabled"])
        assert save.cget("style") != "WM.CatalogDirty.TButton"
        assert repr(order) == before
    finally:
        root.destroy()
