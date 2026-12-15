"""Tk smoke for the saved-batch view used from the order editor."""
import tkinter as tk
from tkinter import ttk

import pytest

import gui_planista_panel as GPP
import planista_editor_runtime as editor
import planista_semi_progress_runtime as PS
import zlecenia_logika as ZL


def _widgets(widget):
    yield widget
    for child in widget.winfo_children():
        yield from _widgets(child)


def test_order_editor_shows_saved_parts_and_part_operations(monkeypatch, tmp_path):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))
    order = {
        "id": "T072", "produkt": "TEST", "ilosc": 500, "wykonano": 0,
        "partie": [90, 410], "termin": "2026-12-24",
        "plan_polprodukty": {
            "P01": {"nazwa": "Detal", "do_wykonania": 500, "czynnosci": ["Cięcie"]},
        },
        "postep_operacji_polproduktow": {"P01": {"Cięcie": 22}},
    }
    rows = [{"kod": "P01", "nazwa": "Detal", "potrzeba": 500,
             "z_magazynu": 0, "do_wykonania": 500, "wykonano": 0, "pozostalo": 500}]
    from PIL import Image
    import bom

    pic = tmp_path / "produkt.png"
    Image.new("RGB", (192, 84), "green").save(pic)
    monkeypatch.setattr(ZL, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(bom, "get_produkt", lambda code, version=None: {
        "nazwa": "Przykładowy detal", "zdjecie": "produkt.png",
    })
    monkeypatch.setattr(ZL, "_read_json", lambda _path: dict(order))
    monkeypatch.setattr(PS, "semi_progress_rows", lambda _order: rows)
    monkeypatch.setattr(PS, "_full_semi_targets", lambda _order: order["plan_polprodukty"])
    monkeypatch.setattr(PS, "pending_semi_surplus", lambda *_args: 0)

    class Panel:
        _build_orders = lambda self, parent: None

        def __init__(self):
            self.root = root
            self.login = "Test"
            self.tree = ttk.Treeview(root)

        def _selected(self):
            return order

        def refresh(self):
            pass

    monkeypatch.setattr(GPP, "PlanistaPanel", Panel)
    try:
        editor._install_order_editor()
        Panel().edit_order()
        root.update()
        windows = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)]
        widgets = list(_widgets(windows[0]))
        notebook, details = [w for w in widgets if isinstance(w, ttk.Notebook)]
        basic = {notebook.tab(w, "text"): w for w in notebook.tabs()}
        tabs = {details.tab(w, "text"): w for w in details.tabs()}
        assert {"Plan i partie", "Gotowy produkt", "Półprodukty"} <= tabs.keys()
        product_name = next(w for w in widgets if isinstance(w, ttk.Label)
                            and w.cget("text") == "Przykładowy detal [TEST]")
        button = next(w for w in product_name.master.winfo_children() if isinstance(w, ttk.Button))
        assert product_name.winfo_ismapped() and button.winfo_ismapped()
        assert button.image.width() <= 68
        button.invoke()
        root.update_idletasks()
        viewer = next(w for w in windows[0].winfo_children() if isinstance(w, tk.Toplevel))
        assert viewer.title().startswith("Zdjęcie produktu")
        viewer.destroy()
        notebook.select(basic["Szczegóły"])
        details.select(tabs["Gotowy produkt"])
        root.update()
        part_rows = next(w for w in widgets if isinstance(w, ttk.Treeview) and w["columns"] == ("part", "qty"))
        assert part_rows.winfo_ismapped()
        assert [tuple(map(str, part_rows.item(i, "values"))) for i in part_rows.get_children()] == [
            ("Partia 1/2", "90"), ("Partia 2/2", "410"),
        ]
        details.select(tabs["Półprodukty"])
        root.update()
        selector = next(w for w in widgets if isinstance(w, ttk.Combobox) and "Całe zlecenie" in w["values"])
        operations = next(w for w in widgets if isinstance(w, ttk.Treeview) and "operacja" in w["columns"])
        assert selector.winfo_ismapped()
        selector.current(0)
        selector.event_generate("<<ComboboxSelected>>")
        root.update()
        assert tuple(map(str, operations.item("0", "values"))) == ("Cięcie", "500", "22", "478")
        for index, qty in [(1, "90"), (2, "410")]:
            selector.current(index)
            selector.event_generate("<<ComboboxSelected>>")
            root.update()
            # Starszy zapis 22 szt. nie wskazuje fizycznej partii i nie może
            # pojawić się jako 22 szt. wykonania w żadnej z nich.
            for row in operations.get_children():
                assert str(operations.item(row, "values")[2]) != "22"
        assert order["postep_operacji_polproduktow"]["P01"]["Cięcie"] == 22
    finally:
        root.destroy()
