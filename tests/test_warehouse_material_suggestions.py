from copy import deepcopy
import os

import pytest

from warehouse_material_suggestions import material_suggestions


def card(name, *, kind="profil", size="40x20x2", unit="mm", length=6000, **extra):
    return {"typ": "surowiec", "nazwa": name, "rodzaj": kind, "rozmiar": size,
            "jednostka": unit, "dlugosc_sztangi_mm": length, **extra}


def test_spacing_polish_characters_and_dimensions_detect_possible_duplicate_without_writes():
    items = [("SUR-02", card(" PŁASKOWNIK   40 × 20 × 2 mm ")),
             ("SUR-01", card("Plaskownik 40x20x2", size="40 × 20 × 2 mm"))]
    before = deepcopy(items)
    rows = material_suggestions(items)
    assert len(rows) == 1
    assert (rows[0][0], rows[0][1], rows[0][3]) == ("Możliwy duplikat", "SUR-01", "SUR-02")
    assert items == before


def test_same_spec_other_name_suggests_comparison_not_merge():
    matches = material_suggestions([
        ("1", card("Rura konstrukcyjna", kind="rura", size="Fi 26,9 × 2")),
        ("2", card("Rura czarna", kind="rura", size="Ø26.9x2 mm")),
        ("3", card("Pręt", kind="pręt", size="Ø26.9x2 mm")),
    ])
    assert len(matches) == 1
    assert matches[0][0] == "Porównaj karty"
    assert "ujednolicenie nazw" in matches[0][-1]


def test_same_name_with_distinct_lengths_units_grades_or_sizes_warns():
    rows = material_suggestions([
        ("1", card("Profil", gatunek="S235")),
        ("2", card("Profil", size="40x20x3", unit="szt", length=3000, gatunek="S355")),
    ])
    assert len(rows) == 1
    assert rows[0][0] == "Sprawdź różnice"
    assert "wymiar, jednostka, długość sztangi, gatunek" in rows[0][-1]


def test_missing_specs_and_generated_names_do_not_count_as_duplicate():
    rows = material_suggestions([("A", card("Profil", size="")), ("B", card("Profil", size=""))])
    assert rows[0][0] == "Porównaj karty"
    assert "brak danych: wymiar" in rows[0][-1]
    assert not material_suggestions([("A", {"nazwa": "A"}), ("B", {"nazwa": "B"})])


def test_button_uses_all_raw_cards_but_no_finished_products_or_write(monkeypatch, tmp_path):
    import tkinter as tk
    from tkinter import ttk
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.getenv("WM_REQUIRE_TK_TESTS"):
            pytest.fail(str(exc))
        pytest.skip(str(exc))
    try:
        import gui_magazyn as gui
        import zlecenia_logika as orders

        cards = {"SUR-01": card("Profil 40x20"), "SUR-02": card("Profil 40 × 20"),
                 "PP-01": {**card("Profil 40x20"), "typ": "półprodukt"}}
        monkeypatch.setattr(gui, "_stock_files_revision", lambda: ())
        monkeypatch.setattr(gui, "_load_data", lambda: (deepcopy(cards), list(cards)))
        monkeypatch.setattr(orders, "list_zlecenia", lambda: [])
        def fail_write(*args, **kwargs):
            pytest.fail("podgląd nie może zapisywać Magazynu")
        monkeypatch.setattr(gui.LM, "save_magazyn", fail_write)
        frame = gui.MagazynFrame(root)
        frame.pack(fill="both", expand=True)
        frame._filter_query.set("ukrywa wszystkie")
        frame._apply_filters()
        assert not frame.tree.get_children()

        def descendants(widget):
            yield widget
            for child in widget.winfo_children():
                yield from descendants(child)

        widgets = descendants(frame)
        button = next(w for w in widgets if isinstance(w, ttk.Button) and str(w.cget("text")).startswith("Sugestie surowców"))
        assert button.cget("text") == "Sugestie surowców (1)"
        assert not frame.tree.selection()
        # Dodatkowa karta o tych samych parametrach tworzy dwie nowe pary.
        cards["SUR-03"] = card("Profil 40x20")
        frame.refresh()
        assert button.cget("text") == "Sugestie surowców (3)"
        del cards["SUR-03"]
        frame.refresh()
        assert button.cget("text") == "Sugestie surowców (1)"
        button.invoke()
        window = next(w for w in descendants(root) if isinstance(w, tk.Toplevel) and w.title() == "Sugestie surowców")
        table = next(w for w in descendants(window) if isinstance(w, ttk.Treeview))
        assert len(table.get_children()) == 1
        values = table.item(table.get_children()[0], "values")
        assert values[1].startswith("SUR-01")
        assert values[2].startswith("SUR-02")
        table.selection_set(table.get_children()[0])
        root.update()
        assert any(isinstance(w, ttk.Label) and "sztanga [mm]: 6000" in str(w.cget("text"))
                   for w in descendants(window))
    finally:
        root.destroy()
