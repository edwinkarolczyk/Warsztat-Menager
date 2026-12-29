"""Trzy prawdziwe kroki Tk, współdzielony zapis i klasyczny kreator bez zmian."""
import tkinter as tk
from tkinter import ttk

import pytest

import gui_dyspozycje_creator as creator
from dyspozycje_exact_source import SourceEntry


def walk(widget):
    for child in widget.winfo_children():
        yield child
        yield from walk(child)


def find(widget, kind, text):
    return next(w for w in walk(widget) if isinstance(w, kind) and w.cget("text") == text)


@pytest.fixture
def form(monkeypatch):
    monkeypatch.setattr(creator, "_load_user_logins", lambda: ["Dawid"])
    monkeypatch.setattr(creator, "load_dyspozycje", lambda: [])
    monkeypatch.setattr(creator, "load_machine_choices", lambda: [("42", "42 - Strugarka")])
    monkeypatch.setattr(creator, "load_tool_choices", lambda: [("08", "08 - Narzędzie")])
    monkeypatch.setattr(creator, "_find_machine_preview", lambda _id: {})
    monkeypatch.setattr(creator, "_find_tool_preview", lambda _id: {})
    monkeypatch.setattr(creator.messagebox, "showinfo", lambda *_a, **_kw: None)
    warnings = []
    saved = []
    monkeypatch.setattr(creator.messagebox, "showwarning", lambda _t, m, **_kw: warnings.append(m))
    monkeypatch.setattr(creator, "make_dyspozycja", lambda **payload: {"id": "test", **payload})
    monkeypatch.setattr(creator, "add_dyspozycja", lambda payload: saved.append(payload))
    root = tk.Tk()
    root.geometry("1000x760")
    try:
        win = creator.open_dyspozycje_creator(root, autor="Edwin", context={
            "kreator_krokowy": True, "typ_dyspozycji": "zlecenie_ogolne",
        })
        root.update()
        yield root, win, warnings, saved
    finally:
        root.destroy()


@pytest.mark.parametrize("kind,type_code,source_id,entry", [
    ("Maszyna", "maszyna", "42", SourceEntry("machine_cycle", "2027-01", "Przegląd cykliczny", when="2027-01-21")),
    ("Narzędzie", "narzedzie", "08", SourceEntry("tool_task", "task-1", "Zadanie: ostrzenie")),
])
def test_wizard_exact_entry_description_optional_and_back_keeps_scope(form, monkeypatch, kind, type_code, source_id, entry):
    root, win, warnings, saved = form
    from dyspozycje_exact_source import entry_choices
    from dyspozycje_equipment_picker import EquipmentChoice
    import dyspozycje_equipment_picker as equipment

    monkeypatch.setattr(creator, "load_exact_entries", lambda kind, oid: [entry] if (kind, oid) == (type_code, source_id) else [])
    monkeypatch.setattr(equipment, "build_equipment_choices", lambda typ, choices: (
        [EquipmentChoice(oid, label, (entry,)) for oid, label in choices], False))
    find(win, ttk.Radiobutton, kind).invoke()
    find(win, ttk.Button, "Dalej").invoke()
    root.update()
    assert root.grab_current() is win
    find(win, ttk.Button, "Wybierz obiekt i wpis…").invoke()
    root.update()
    modal = root.grab_current()
    tree = next(w for w in walk(modal) if isinstance(w, ttk.Treeview))
    parent, = tree.get_children()
    exact, = tree.get_children(parent)
    tree.selection_set(exact)
    root.update()
    find(modal, ttk.Button, "Wybierz zakres").invoke()
    root.update()
    combo = next(w for w in walk(win) if isinstance(w, ttk.Combobox) and entry.label in w.cget("values"))
    assert combo.get() == next(iter(entry_choices([entry])))
    find(win, ttk.Button, "Dalej").invoke()
    root.update()
    check = find(win, ttk.Checkbutton, "Dyspozycja dla wszystkich")
    if not check.instate(["selected"]):
        check.invoke()
    root.update()
    assert find(win, ttk.Label, "Opis (opcjonalny):").winfo_ismapped()
    find(win, ttk.Button, "Wstecz").invoke()
    root.update()
    assert combo.get() == entry.label and not saved
    find(win, ttk.Button, "Dalej").invoke()
    find(win, ttk.Button, "Zapisz").invoke()
    assert saved, warnings
    row, = saved
    assert row["obiekt_id"] == source_id and row["typ_dyspozycji"] == type_code
    assert row["meta"]["source_entry"]["id"] == entry.id
    assert row["tytul"] == entry.title and not warnings


def test_wizard_task_without_source_requires_description_and_keeps_draft(form):
    root, win, warnings, saved = form
    find(win, ttk.Radiobutton, "Inne zadanie").invoke()
    find(win, ttk.Button, "Dalej").invoke()
    root.update()
    check = find(win, ttk.Checkbutton, "Dyspozycja dla wszystkich")
    if not check.instate(["selected"]):
        check.invoke()
    root.update()
    find(win, ttk.Button, "Zapisz").invoke()
    assert not saved and "Opis" in warnings[-1]
    description = next(w for w in walk(win) if isinstance(w, tk.Text))
    description.insert("1.0", "Przygotuj stanowisko")
    find(win, ttk.Button, "Wstecz").invoke()
    find(win, ttk.Button, "Dalej").invoke()
    assert description.get("1.0", "end").strip() == "Przygotuj stanowisko"
    find(win, ttk.Button, "Zapisz").invoke()
    assert saved, warnings
    row, = saved
    assert row["obiekt_id"] == "ogolne:inne"
    assert row["tytul"] == "Przygotuj stanowisko"


def test_wizard_without_explicit_target_cannot_advance(form):
    root, win, warnings, saved = form
    find(win, ttk.Radiobutton, "Maszyna").invoke()
    find(win, ttk.Button, "Dalej").invoke()
    find(win, ttk.Button, "Dalej").invoke()
    assert warnings == ["Wybierz powiązanie przed przejściem dalej."] and not saved


def test_order_wizard_preserves_typed_quantity_and_rechecks_at_save(form, monkeypatch):
    import bom
    import zlecenia_logika as ZL

    root, win, warnings, saved = form
    row = {"id": "0081", "produkt": "5.FAM", "zlec_wew": "1018", "status": "nowe", "ilosc": 20}
    monkeypatch.setattr(ZL, "list_zlecenia", lambda: [row])
    monkeypatch.setattr(bom, "get_produkt", lambda *_a, **_kw: {"nazwa": "Rama"})

    # Przejdź do innego typu i wróć, żeby odczytać kartotekę z fixture.
    find(win, ttk.Radiobutton, "Maszyna").invoke()
    find(win, ttk.Button, "Dalej").invoke()
    find(win, ttk.Button, "Wstecz").invoke()
    find(win, ttk.Radiobutton, "Zlecenie").invoke()
    find(win, ttk.Button, "Dalej").invoke()
    find(win, ttk.Button, "Wybierz z drzewka…").invoke()
    root.update()
    modal = root.grab_current()
    tree = next(w for w in walk(modal) if isinstance(w, ttk.Treeview))
    group, = tree.get_children()
    position, = tree.get_children(group)
    tree.selection_set(position)
    root.update()
    find(modal, ttk.Button, "Wybierz zakres").invoke()
    root.update()
    qty = next(w for w in walk(win) if isinstance(w, ttk.Entry) and w.winfo_ismapped() and int(w.cget("width")) == 12)
    qty.delete(0, "end")
    qty.insert(0, "3")
    search = next(w for w in walk(win) if type(w) is ttk.Entry and w.winfo_ismapped() and w is not qty)
    search.insert(0, "rama")
    assert qty.get() == "3"
    find(win, ttk.Button, "Dalej").invoke()
    find(win, ttk.Checkbutton, "Dyspozycja dla wszystkich").invoke()
    next(w for w in walk(win) if isinstance(w, tk.Text)).insert("1.0", "Przygotuj trzy")
    find(win, ttk.Button, "Wstecz").invoke()
    assert qty.get() == "3"
    find(win, ttk.Button, "Dalej").invoke()
    row["wykonano"] = 18
    find(win, ttk.Button, "Zapisz").invoke()
    assert not saved and "pozostałe 2" in warnings[-1]
    row["wykonano"] = 17
    find(win, ttk.Button, "Zapisz").invoke()
    assert saved[0]["meta"]["ilosc_do_wykonania"] == 3


def test_separate_add_button_method_reuses_role_and_old_entry(monkeypatch):
    from types import SimpleNamespace
    import dyspozycje_access
    import gui_zlecenia as orders

    calls = []
    view = SimpleNamespace(_login_role="test", _login_user="Edwin",
                           _open_order_creator=lambda _self, **kw: calls.append(kw))
    view._open_add_dialog = lambda **kwargs: orders.ZleceniaView._open_add_dialog(view, **kwargs)
    monkeypatch.setattr(dyspozycje_access, "is_role_action_allowed", lambda *_: True)
    orders.ZleceniaView._on_add_wizard(view)
    view._open_add_dialog()
    assert calls[0]["context"]["kreator_krokowy"] is True
    assert "kreator_krokowy" not in calls[1]["context"]
    notices = []
    monkeypatch.setattr(orders.messagebox, "showwarning", lambda *_a, **_kw: notices.append(1))
    monkeypatch.setattr(dyspozycje_access, "is_role_action_allowed", lambda *_: False)
    orders.ZleceniaView._on_add_wizard(view)
    assert len(calls) == 2 and notices == [1]
