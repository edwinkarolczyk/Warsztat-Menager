import tkinter as tk
from tkinter import ttk

import pytest

import dyspozycje_equipment_picker as picker
from dyspozycje_exact_source import SourceEntry


ACTIVE = SourceEntry("machine_failure", "123", "Awaria: łożysko", "2026-12-29", "Aktualna")
CLOSED = SourceEntry("machine_review", "456", "Serwis", active=False)


def test_lists_active_entries_first_with_one_catalog_read(monkeypatch):
    calls = []

    def catalog(typ):
        calls.append(typ)
        return [{"id": "042", "entries": [ACTIVE, CLOSED]}, {"id": "007", "entries": []}], (
            lambda row: row["id"]), lambda row: row["entries"]

    monkeypatch.setattr(picker, "_catalog", catalog)
    result, limited = picker.build_equipment_choices(
        "maszyna", [("7", "A Prasa"), ("42", "Z Piła")])
    assert calls == ["maszyna"]
    assert not limited
    assert [(row.id, row.entries) for row in result] == [("42", (ACTIVE,)), ("7", ())]


def test_search_can_mix_number_name_and_entry_without_polish_diacritics():
    choices = [picker.EquipmentChoice("042", "Piła", (ACTIVE,)),
               picker.EquipmentChoice("7", "Tokarka")]
    assert list(picker.filter_equipment_choices(choices, "42 pila lozysko")) == [(choices[0], (ACTIVE,))]
    assert list(picker.filter_equipment_choices(choices, "tokarka")) == [(choices[1], ())]
    assert list(picker.filter_equipment_choices(choices, "serwis")) == []


def test_bad_entry_and_ambiguous_source_do_not_hide_equipment(monkeypatch):
    def read(row):
        if row["id"] == "7":
            raise ValueError("damaged source")
        return [ACTIVE]

    monkeypatch.setattr(picker, "_catalog", lambda _typ: (
        [{"id": "042"}, {"id": "42"}, {"id": "7"}, {"id": "8"}], lambda row: row["id"], read))
    result, limited = picker.build_equipment_choices(
        "maszyna", [("42", "Piła"), ("7", "Stare"), ("8", "Prasa"), ("9", "Nieznane")])
    assert limited
    assert result[0].id == "8"
    assert {row.id: row.entries for row in result} == {"42": (), "7": (), "8": (ACTIVE,), "9": ()}


@pytest.mark.parametrize("choose_entry", [True, False])
def test_modal_only_confirms_explicit_choice(monkeypatch, choose_entry):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))
    root.withdraw()
    try:
        monkeypatch.setattr(picker, "build_equipment_choices", lambda *_args: (
            [picker.EquipmentChoice("42", "42 · Piła", (ACTIVE,))], False))
        received = []
        win = picker.open_equipment_picker(root, typ="maszyna", choices=[], query="łożysko",
                                           selected_id="", callback=lambda *args: received.append(args))
        root.update()
        children = [widget for child in win.winfo_children() for widget in child.winfo_children()]
        tree = next(widget for widget in children if isinstance(widget, ttk.Treeview))
        confirm = next(widget for widget in children if isinstance(widget, ttk.Button)
                       and widget.cget("text") == "Wybierz zakres")
        assert not received
        assert confirm.instate(["disabled"])
        group = tree.get_children()[0]
        tree.selection_set(tree.get_children(group)[0] if choose_entry else group)
        root.update()
        confirm.invoke()
        assert received == [("42", ACTIVE if choose_entry else None)]
    finally:
        root.destroy()


def test_tool_progress_color_comes_from_dashboard_semantics():
    from narzedzia_ui.list_panel import TOOL_PROGRESS_ROW_COLORS

    def tool(completed, total):
        return {"zadania": [{"done": i < completed} for i in range(total)]}

    assert picker._tool_dashboard_color(tool(5, 8)) == TOOL_PROGRESS_ROW_COLORS["progress_mid"]
    assert picker._tool_dashboard_color(tool(3, 8)) == TOOL_PROGRESS_ROW_COLORS["progress_low"]
    assert picker._tool_dashboard_color(tool(0, 0)) == TOOL_PROGRESS_ROW_COLORS["progress_0"]
