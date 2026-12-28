# version: 1.0
import types

import gui_magazyn as gm


def test_format_row_handles_optional_fields():
    item = {
        "typ": "",
        "nazwa": "Elem",
        "stan": "5",
        "jednostka": "kg",
        "zadania": ["cut", " weld ", ""],
    }
    row = gm._format_row("ID1", item)
    assert row == (
        "ID1",
        "Elem",
        "-",
        "5",
        "0",
        "5",
        "-",
        "-",
        "kg",
        "-",
        "-",
    )


def test_open_panel_magazyn_passes_parent_config(monkeypatch):
    called = {}
    fake_container = object()

    class DummyFrame:
        def __init__(self, master, config=None):
            called["args"] = (master, config)
            called["frame"] = self

        def pack(self, *a, **kw):
            called["packed"] = True

    monkeypatch.setattr(gm, "MagazynFrame", DummyFrame)
    monkeypatch.setattr(
        gm, "_resolve_container", lambda parent, notebook=None, container=None: fake_container
    )

    parent = types.SimpleNamespace(config={"x": 1})
    frame = gm.open_panel_magazyn(parent)
    assert called["args"] == (fake_container, {"x": 1})
    assert frame is called["frame"]


def test_load_data_prefers_io(monkeypatch):
    class DummyIO:
        @staticmethod
        def load():
            return {"items": {"A": {"nazwa": "A"}}, "meta": {"order": ["A"]}}

    monkeypatch.setattr(gm, "magazyn_io", DummyIO)
    monkeypatch.setattr(gm, "HAVE_MAG_IO", True)
    items, order = gm._load_data()
    assert items == {"A": {"nazwa": "A"}}
    assert order == ["A"]



def test_format_row_avoids_scientific_notation_and_shows_bar_data():
    item = {
        "typ": "surowiec",
        "rozmiar": "10",
        "nazwa": "Śruba M10 - 10",
        "stan": 9_999_910,
        "rezerwacje": 2_220,
        "jednostka": "mm",
        "dlugosc_sztangi_mm": 10,
        "zadania": [],
    }

    row = gm._format_row("SUR-015", item)

    assert row[1] == "Śruba M10"
    assert row[3] == "≈999 991 sztang (9 999,91 m)"
    assert row[4] == "≈222 sztang (2,22 m)"
    assert row[5] == "≈999 769 sztang (9 997,69 m)"
    assert row[6] == "≈999 769"
    assert row[7] == "10 mm (0,01 m)"


def test_existing_fi_name_is_presented_with_diameter_symbol():
    row = gm._format_row(
        "SUR-001",
        {
            "typ": "surowiec",
            "nazwa": "Pręt Fi 8",
            "rozmiar": "8",
            "stan": 6000,
            "jednostka": "mm",
            "dlugosc_sztangi_mm": 6000,
        },
    )
    assert row[1] == "Pręt Ø8"

def test_stock_labels_use_bars_and_preserve_exact_linear_quantities():
    item = dict(stan=29_373, rezerwacje=5_586, jednostka="mm", dlugosc_sztangi_mm=6000)
    row = gm._format_row("SUR-005", item)
    assert row[3:7] == (
        "≈4,896 sztang (29,373 m)", "≈0,931 sztang (5,586 m)",
        "≈3,965 sztang (23,787 m)", "≈3,965",
    )
    assert item["stan"] == 29_373 and item["rezerwacje"] == 5_586


def test_stock_labels_choose_mm_for_small_lengths_and_keep_fractional_mm():
    assert gm._stock_quantity_label(450, "mm", 6000) == "≈0,075 sztang (450 mm)"
    assert gm._stock_quantity_label(1200.5, "mm", 0) == "1,2005 m"
    assert gm._stock_quantity_label(999.5, "mm", 0) == "999,5 mm"
    assert gm._stock_quantity_label(1000, "mm", 0) == "1 m"
    assert gm._stock_quantity_label(0, "mm", 6000) == "0 sztang (0 mm)"


def test_stock_labels_do_not_turn_pieces_or_eyes_into_bars():
    for unit in ("szt", "oczek", "kg"):
        row = gm._format_row("X", dict(stan=2500, jednostka=unit, dlugosc_sztangi_mm=3000))
        assert row[3:9] == ("2 500", "0", "2 500", "-", "-", unit)
    row = gm._format_row("X", dict(stan=12, rezerwacje=0.25, jednostka="mb", dlugosc_sztangi_mm=6000))
    assert row[3] == "≈2 sztang (12 m)"
    assert row[4] == "≈0,042 sztang (250 mm)"


def test_stock_table_shows_units_and_scrolls_in_list_view(monkeypatch, tmp_path):
    import os
    import tkinter as tk

    import pytest
    import zlecenia_logika as orders

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    row = dict(nazwa="Rura", typ="surowiec", stan=6000, rezerwacje=0,
               jednostka="mm", dlugosc_sztangi_mm=6000)
    monkeypatch.setattr(gm, "_load_data", lambda: ({"SUR-005": row}, ["SUR-005"]))
    monkeypatch.setattr(gm, "_stock_files_revision", lambda: ())
    monkeypatch.setattr(orders, "list_zlecenia", lambda: [])
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.getenv("WM_REQUIRE_TK_TESTS"):
            pytest.fail(str(exc))
        pytest.skip(str(exc))
    try:
        root.geometry("1000x600")
        frame = gm.MagazynFrame(root)
        frame.pack(fill="both", expand=True)
        root.update()
        node = frame._stock_leaf_nodes["SUR-005"]
        assert frame.tree.set(node, "dostepne") == "≈1 sztanga (6 m)"
        assert frame._stock_view.get() == "list"
        assert frame._stock_hbar.winfo_ismapped()
        frame.tree.xview_moveto(1)
        root.update()
        assert frame.tree.xview()[1] == 1
        assert frame.tree.xview()[0] > 0
    finally:
        root.destroy()
