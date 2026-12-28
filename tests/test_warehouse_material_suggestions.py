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


def test_same_name_and_size_with_distinct_lengths_units_or_grades_warns():
    rows = material_suggestions([
        ("1", card("Profil", gatunek="S235")),
        ("2", card("Profil", unit="szt", length=3000, gatunek="S355")),
    ])
    assert len(rows) == 1
    assert rows[0][0] == "Sprawdź różnice"
    assert "jednostka, długość sztangi, gatunek" in rows[0][-1]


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


def test_legacy_drut_name_and_diameter_are_a_pair_but_other_sizes_are_variants():
    items = [
        ("drut f8", card("drut", kind="", size="8", unit="mb", length=0)),
        ("SUR-001", card("Drut – Ø8", kind="Drut", size="Ø8", length=3000)),
        ("SUR-006", card("Drut", kind="Drut", size="6")),
        ("SUR-013", card("Drut INOX", kind="Drut", size="8")),
        ("SUR-017", card("Profil", size="25x25x2")),
        ("SUR-019", card("Profil", size="30x30x1,5")),
    ]
    rows = material_suggestions(items)
    actual = next(row for row in rows if {row[1], row[3]} == {"drut f8", "SUR-001"})
    assert actual[0] == "Sprawdź różnice"
    assert "jednostka" in actual[-1]
    assert not any("SUR-006" in {r[1], r[3]} or "SUR-017" in {r[1], r[3]} for r in rows)


def test_stock_tree_switch_search_and_group_safety(monkeypatch, tmp_path):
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

        cards = {
            "SUR-017": card("Profil", size="25x25x2"),
            "SUR-019": card("Profil", size="30x30x1,5"),
            "drut f8": card("drut", kind="", size="8", unit="mb", length=0, stan=60),
            "SUR-001": card("Drut – Ø8", kind="Drut", size="Ø8", stan=183000, rezerwacje=183000),
            "POL-003": {**card("Rurka"), "typ": "półprodukt"},
        }
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        monkeypatch.setattr(gui, "_stock_files_revision", lambda: ())
        monkeypatch.setattr(gui, "_load_data", lambda: (deepcopy(cards), list(cards)))
        monkeypatch.setattr(orders, "list_zlecenia", lambda: [])
        frame = gui.MagazynFrame(root)
        frame.pack(fill="both", expand=True)
        edit_calls = []
        monkeypatch.setattr(gui, "open_edit_dialog",
                            lambda _parent, item_id, **_kw: edit_calls.append(item_id))
        assert len(frame.tree.get_children()) == 5
        assert frame.focus_object("SUR-019")

        def descendants(widget):
            yield widget
            for child in widget.winfo_children():
                yield from descendants(child)

        buttons = {w.cget("text"): w for w in descendants(frame) if isinstance(w, ttk.Radiobutton)}
        buttons["Drzewko"].invoke()
        root.update()
        assert frame._selected_item_id() == "SUR-019"
        assert set(frame._stock_group_nodes) >= {("profil",), ("profil", "25x25x2"), ("profil", "30x30x1.5")}
        pair = frame._stock_group_nodes["drut", "8"]
        assert "⚠" in frame.tree.item(pair, "text")
        assert not frame.tree.item(pair, "values")
        units = {frame.tree.set(child, "jednostka") for child in frame.tree.get_children(pair)}
        assert units == {"mb", "mm"}
        frame.tree.selection_set(pair)
        assert frame._selected_item_id() is None
        root.update()
        assert edit_calls == []

        frame._filter_query.set("30×30")
        frame._apply_filters()
        assert set(frame._stock_leaf_nodes) == {"SUR-019"}
        assert all(frame.tree.item(node, "open") for node in frame._stock_group_nodes.values())
        assert frame.focus_object("SUR-019")
        frame._edit_selected_item()
        assert edit_calls == ["SUR-019"]
        buttons["Lista"].invoke()
        assert len(frame.tree.get_children()) == 5
        assert frame._selected_item_id() == "SUR-019"
    finally:
        root.destroy()


def test_stock_view_is_restored_after_reopening(monkeypatch, tmp_path):
    import tkinter as tk
    from tkinter import ttk

    import gui_magazyn as gui
    import zlecenia_logika as orders

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    preference = tmp_path / "WarsztatMenager" / "magazyn_view.json"
    monkeypatch.setattr(gui, "_stock_files_revision", lambda: ())
    monkeypatch.setattr(gui, "_load_data", lambda: ({}, []))
    monkeypatch.setattr(orders, "list_zlecenia", lambda: [])

    def check_view(mode, click=None):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            if os.getenv("WM_REQUIRE_TK_TESTS"):
                pytest.fail(str(exc))
            pytest.skip(str(exc))
        try:
            frame = gui.MagazynFrame(root)
            show = set(map(str, frame.tree.cget("show")))
            assert frame._stock_view.get() == mode
            assert ("tree" in show) == (mode == "tree")
            assert (frame._stock_hbar.winfo_manager() == "pack") == (mode == "tree")
            if click is not None:
                toolbar = frame._suggestions_button.master
                buttons = {
                    button.cget("text"): button
                    for container in toolbar.winfo_children()
                    for button in container.winfo_children()
                    if isinstance(button, ttk.Radiobutton)
                }
                buttons[click].invoke()
        finally:
            root.destroy()

    check_view("list", "Drzewko")
    check_view("tree", "Lista")
    check_view("list")
    preference.write_text("invalid json", encoding="utf-8")
    check_view("list")
    assert preference.read_text(encoding="utf-8") == "invalid json"
