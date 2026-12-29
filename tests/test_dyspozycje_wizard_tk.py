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
    root.active_role = "admin"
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
def test_wizard_exact_entry_description_optional_and_back_keeps_scope(form, monkeypatch, tmp_path, kind, type_code, source_id, entry):
    root, win, warnings, saved = form
    from dyspozycje_exact_source import entry_choices
    from dyspozycje_equipment_picker import EquipmentChoice
    import dyspozycje_equipment_picker as equipment
    import dysp_creator_window_runtime as photo_preview
    from PIL import Image

    sample = tmp_path / "sprzet.jpg"
    Image.new("RGB", (36, 24), "red").save(sample)
    monkeypatch.setattr(photo_preview, "_row_for_object", lambda *_args: {"nazwa": kind})
    monkeypatch.setattr(photo_preview, "_resolve_image_path", lambda *_args: sample)
    monkeypatch.setattr(creator, "load_exact_entries", lambda kind, oid: [entry] if (kind, oid) == (type_code, source_id) else [])
    monkeypatch.setattr(equipment, "build_equipment_choices", lambda typ, choices: (
        [EquipmentChoice(oid, label, (entry,)) for oid, label in choices], False))
    find(win, ttk.Button, kind).invoke()
    root.update()
    assert root.grab_current() is win
    tree = next(w for w in walk(win) if isinstance(w, ttk.Treeview) and w.winfo_ismapped())
    assert tree.winfo_toplevel() is win
    parent, = tree.get_children()
    exact, = tree.get_children(parent)
    assert entry.kind in tree.item(exact, "tags")
    tree.selection_set(exact)
    root.update()
    combo = next(w for w in walk(win) if isinstance(w, ttk.Combobox) and entry.label in w.cget("values"))
    assert combo.get() == next(iter(entry_choices([entry])))
    thumbnail = next(w for w in walk(win) if isinstance(w, ttk.Label) and getattr(w, "photo", None))
    assert thumbnail.winfo_ismapped() and str(thumbnail.cget("cursor")) == "hand2"
    thumbnail.event_generate("<Button-1>")
    root.update()
    zoom = root.grab_current()
    assert zoom.title() == "Zdjęcie obiektu"
    find(zoom, ttk.Button, "Zamknij").invoke()
    root.update()
    assert root.grab_current() is win
    find(win, ttk.Button, "Dalej »").invoke()
    root.update()
    recipient = next(w for w in walk(win) if isinstance(w, ttk.Combobox)
                     and "Dla wszystkich" in w.cget("values"))
    assert recipient.get() == "Dla wszystkich" and recipient.winfo_ismapped()
    assert find(win, ttk.Label, "Opis (opcjonalny):").winfo_ismapped()
    find(win, ttk.Button, "« Cofnij").invoke()
    root.update()
    assert combo.get() == entry.label and not saved
    find(win, ttk.Button, "Dalej »").invoke()
    find(win, ttk.Button, "Zapisz").invoke()
    assert saved, warnings
    row, = saved
    assert row["obiekt_id"] == source_id and row["typ_dyspozycji"] == type_code
    assert row["meta"]["source_entry"]["id"] == entry.id
    assert row["tytul"] == entry.title and not warnings
    assert row["dla_wszystkich"] and row["przypisane_do"] == ""


def test_wizard_task_without_source_requires_description_and_keeps_draft(form):
    root, win, warnings, saved = form
    find(win, ttk.Button, "Inne zadanie").invoke()
    root.update()
    recipient = next(w for w in walk(win) if isinstance(w, ttk.Combobox)
                     and "Dla wszystkich" in w.cget("values"))
    assert recipient.get() == "Dla wszystkich" and recipient.winfo_ismapped()
    find(win, ttk.Button, "Zapisz").invoke()
    assert not saved and "Opis" in warnings[-1]
    description = next(w for w in walk(win) if isinstance(w, tk.Text))
    description.insert("1.0", "Przygotuj stanowisko")
    find(win, ttk.Button, "« Cofnij").invoke()
    find(win, ttk.Button, "Inne zadanie").invoke()
    assert description.get("1.0", "end").strip() == "Przygotuj stanowisko"
    find(win, ttk.Button, "Zapisz").invoke()
    assert saved, warnings
    row, = saved
    assert row["obiekt_id"] == "ogolne:inne"
    assert row["tytul"] == "Przygotuj stanowisko"
    assert row["dla_wszystkich"] and row["przypisane_do"] == ""


def test_wizard_without_explicit_target_cannot_advance(form):
    root, win, warnings, saved = form
    find(win, ttk.Button, "Maszyna").invoke()
    find(win, ttk.Button, "Dalej »").invoke()
    assert warnings == ["Wybierz powiązanie przed przejściem dalej."] and not saved


def test_order_wizard_preserves_typed_quantity_and_rechecks_at_save(form, monkeypatch):
    import bom
    import zlecenia_logika as ZL

    root, win, warnings, saved = form
    row = {"id": "0081", "produkt": "5.FAM", "zlec_wew": "1018", "status": "nowe", "ilosc": 20}
    monkeypatch.setattr(ZL, "list_zlecenia", lambda: [row])
    monkeypatch.setattr(bom, "get_produkt", lambda *_a, **_kw: {"nazwa": "Rama"})

    # Przejdź do innego typu i wróć, żeby odczytać kartotekę z fixture.
    find(win, ttk.Button, "Maszyna").invoke()
    find(win, ttk.Button, "« Cofnij").invoke()
    find(win, ttk.Button, "Zlecenie").invoke()
    find(win, ttk.Button, "Wybierz z drzewka…").invoke()
    root.update()
    modal = root.grab_current()
    tree = next(w for w in walk(modal) if isinstance(w, ttk.Treeview))
    group, = tree.get_children()
    position, = tree.get_children(group)
    assert tree.item(group, "text") == "1018"
    assert tree.item(position, "text") == "0081 · Rama"
    from planista_modern_ui import ORDER_ROW_COLORS, ROW_COLORS
    row_tag, = tree.item(position, "tags")
    assert tree.tag_configure(row_tag)["foreground"] == ROW_COLORS[ORDER_ROW_COLORS[row_tag]]
    tree.selection_set(position)
    root.update()
    find(modal, ttk.Button, "Wybierz zakres").invoke()
    root.update()
    selected_combo = next(w for w in walk(win) if isinstance(w, ttk.Combobox)
                          and w.get() == "0081 · 1018 · Rama")
    assert selected_combo.winfo_ismapped()
    selected_combo.tk.call("ttk::combobox::Post", selected_combo._w)
    root.update()
    popup = selected_combo.tk.call("ttk::combobox::PopdownWindow", selected_combo._w)
    assert selected_combo.tk.call(f"{popup}.f.l", "itemcget", 0, "-foreground") == ROW_COLORS[ORDER_ROW_COLORS[row_tag]]
    selected_combo.tk.call("ttk::combobox::Unpost", selected_combo._w)
    root.update()
    qty = next(w for w in walk(win) if isinstance(w, ttk.Entry) and w.winfo_ismapped() and int(w.cget("width")) == 12)
    qty.delete(0, "end")
    qty.insert(0, "3")
    search = next(w for w in walk(win) if type(w) is ttk.Entry and w.winfo_ismapped() and w is not qty)
    search.insert(0, "rama")
    assert qty.get() == "3"
    find(win, ttk.Button, "Dalej »").invoke()
    recipient = next(w for w in walk(win) if isinstance(w, ttk.Combobox)
                     and "Dla wszystkich" in w.cget("values"))
    recipient.set("Dawid")
    recipient.event_generate("<<ComboboxSelected>>")
    next(w for w in walk(win) if isinstance(w, tk.Text)).insert("1.0", "Przygotuj trzy")
    find(win, ttk.Button, "« Cofnij").invoke()
    assert qty.get() == "3"
    find(win, ttk.Button, "Dalej »").invoke()
    row["wykonano"] = 18
    find(win, ttk.Button, "Zapisz").invoke()
    assert not saved and "pozostałe 2" in warnings[-1]
    row["wykonano"] = 17
    find(win, ttk.Button, "Zapisz").invoke()
    assert saved[0]["meta"]["ilosc_do_wykonania"] == 3
    assert saved[0]["przypisane_do"] == "Dawid" and not saved[0]["dla_wszystkich"]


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


def test_navigation_is_centered_in_order_and_cancel_never_saves(form):
    root, win, warnings, saved = form
    past = find(win, ttk.Button, "« Cofnij")
    cancel = find(win, ttk.Button, "Anuluj")
    ahead = find(win, ttk.Button, "Dalej »")
    assert past.master is cancel.master is ahead.master
    assert [int(widget.grid_info()["column"]) for widget in (past, cancel, ahead)] == [0, 1, 2]
    assert past.instate(["disabled"]) and ahead.instate(["disabled"])
    midpoint = (past.winfo_rootx() + ahead.winfo_rootx() + ahead.winfo_width()) / 2
    assert abs(midpoint - (win.winfo_rootx() + win.winfo_width()/2)) < 8
    find(win, ttk.Button, "Inne zadanie").invoke()
    root.update()
    assert find(win, ttk.Button, "Zapisz").winfo_ismapped()
    assert not past.instate(["disabled"])
    cancel.invoke()
    assert not win.winfo_exists() and not saved and not warnings


def setup_equipment_batch(form, monkeypatch):
    from dyspozycje_equipment_picker import EquipmentChoice
    import dyspozycje_equipment_picker as equipment
    from dyspozycje_store import make_dyspozycja

    root, win, warnings, saved = form
    entries = [
        SourceEntry("tool_task", "task-1", "Ostrzenie"),
        SourceEntry("tool_task", "task-2", "Pomiar"),
        SourceEntry("tool_task", "task-3", "Czyszczenie"),
    ]
    catalogue = [("08", "08 - Narzędzie A"), ("09", "09 - Narzędzie B")]
    monkeypatch.setattr(creator, "load_tool_choices", lambda: catalogue)
    monkeypatch.setattr(creator, "load_exact_entries", lambda _kind, oid: entries if oid == "08" else [])
    monkeypatch.setattr(equipment, "build_equipment_choices", lambda _kind, choices: (
        [EquipmentChoice(oid, label, tuple(entries) if oid == "08" else ()) for oid, label in choices], False))
    monkeypatch.setattr(creator, "make_dyspozycja", make_dyspozycja)
    monkeypatch.setattr(creator, "add_dyspozycje_batch", lambda items: saved.extend(items) or items)
    find(win, ttk.Button, "Narzędzie").invoke()
    root.update()
    tree = next(w for w in walk(win) if isinstance(w, ttk.Treeview) and w.winfo_ismapped())
    a, b = tree.get_children()
    return tree, a, b, entries


def click_row(root, tree, iid, modifier=""):
    x, y, width, height = tree.bbox(iid, "#0")
    prefix = f"{modifier}-" if modifier else ""
    tree.event_generate(f"<{prefix}ButtonPress-1>", x=x+max(40, width//2), y=y+height//2)
    tree.event_generate(f"<{prefix}ButtonRelease-1>", x=x+max(40, width//2), y=y+height//2)
    root.update()


def test_equipment_shift_and_control_save_exact_records(form, monkeypatch):
    root, win, warnings, saved = form
    tree, parent, _other, entries = setup_equipment_batch(form, monkeypatch)
    first, middle, last = tree.get_children(parent)
    click_row(root, tree, first)
    click_row(root, tree, last, "Shift")
    assert set(tree.selection()) == {first, middle, last}
    click_row(root, tree, middle, "Control")
    assert set(tree.selection()) == {first, last}
    assert not saved
    find(win, ttk.Button, "Dalej »").invoke()
    root.update()
    review = next(w for w in walk(win) if isinstance(w, ttk.Treeview) and w.winfo_ismapped())
    assert [review.item(iid, "values")[1] for iid in review.get_children()] == ["Ostrzenie", "Czyszczenie"]
    find(win, ttk.Button, "« Cofnij").invoke()
    root.update()
    assert set(tree.selection()) == {first, last}
    find(win, ttk.Button, "Dalej »").invoke()
    find(win, ttk.Button, "Zapisz").invoke()
    assert not warnings
    assert [(row["obiekt_id"], row["meta"]["source_entry"]["id"]) for row in saved] == [
        ("08", entries[0].id), ("08", entries[2].id),
    ]
    assert len({row["id"] for row in saved}) == 2


def test_equipment_batch_checks_overlap_description_and_inactive_entry(form, monkeypatch):
    root, win, warnings, saved = form
    tree, parent, other, entries = setup_equipment_batch(form, monkeypatch)
    first = tree.get_children(parent)[0]
    tree.selection_set(parent, first)
    root.update()
    find(win, ttk.Button, "Dalej »").invoke()
    assert "nie oba jednocześnie" in warnings[-1]
    tree.selection_set(first, other)
    root.update()
    find(win, ttk.Button, "Dalej »").invoke()
    find(win, ttk.Button, "Zapisz").invoke()
    assert "Opis" in warnings[-1]
    description = next(w for w in walk(win) if isinstance(w, tk.Text))
    description.insert("1.0", "Sprawdź po zmianie.")
    entries.pop(0)
    find(win, ttk.Button, "Zapisz").invoke()
    assert "nie jest już aktywny" in warnings[-1] and not saved


def test_equipment_filter_never_saves_hidden_selection(form, monkeypatch):
    root, win, warnings, saved = form
    tree, parent, other, _entries = setup_equipment_batch(form, monkeypatch)
    tree.selection_set(parent, other)
    root.update()
    search = next(w for w in walk(win) if type(w) is ttk.Entry and w.winfo_ismapped())
    search.insert(0, "08")
    root.update()
    assert len(tree.selection()) == 1
    assert tree.item(tree.selection()[0], "text") == "08 - Narzędzie A"
    search.delete(0, "end")
    root.update()
    assert len(tree.selection()) == 1


def test_machine_batch_keeps_cycle_and_failure_separate(form, monkeypatch):
    from dyspozycje_equipment_picker import EquipmentChoice
    import dyspozycje_equipment_picker as equipment
    from dyspozycje_store import make_dyspozycja

    root, win, warnings, saved = form
    review = SourceEntry("machine_cycle", "2027-01", "Przegląd", cycle_meta={"cycle_id": "id-1"})
    failure = SourceEntry("machine_failure", "aw-6", "Awaria")
    monkeypatch.setattr(creator, "load_exact_entries", lambda _kind, _oid: [review, failure])
    monkeypatch.setattr(equipment, "build_equipment_choices", lambda _kind, choices: (
        [EquipmentChoice(oid, label, (review, failure)) for oid, label in choices], False))
    monkeypatch.setattr(creator, "make_dyspozycja", make_dyspozycja)
    monkeypatch.setattr(creator, "add_dyspozycje_batch", lambda items: saved.extend(items) or items)
    find(win, ttk.Button, "Maszyna").invoke()
    root.update()
    tree = next(w for w in walk(win) if isinstance(w, ttk.Treeview) and w.winfo_ismapped())
    parent, = tree.get_children()
    tree.selection_set(tree.get_children(parent))
    root.update()
    find(win, ttk.Button, "Dalej »").invoke()
    find(win, ttk.Button, "Zapisz").invoke()
    assert not warnings
    records = {record["meta"]["source_entry"]["id"]: record for record in saved}
    assert [row["obiekt_id"] for row in saved] == ["42", "42"]
    assert records["2027-01"]["meta"]["cycle_id"] == "id-1"
    assert "cycle_id" not in records["aw-6"]["meta"]


def test_wizard_keeps_draft_when_dispatch_store_is_unreadable(form, monkeypatch, tmp_path):
    from dyspozycje_store import DispatchStorageError

    root, win, warnings, saved = form
    errors = []
    monkeypatch.setattr(creator.messagebox, "showerror", lambda _title, text, **_kw: errors.append(text))

    def fail(_item):
        raise DispatchStorageError(tmp_path / "dyspozycje.json")

    monkeypatch.setattr(creator, "add_dyspozycja", fail)
    find(win, ttk.Button, "Inne zadanie").invoke()
    description = next(w for w in walk(win) if isinstance(w, tk.Text))
    description.insert("1.0", "Przygotuj stanowisko")
    find(win, ttk.Button, "Zapisz").invoke()
    assert len(errors) == 1 and "kopię zapasową" in errors[0]
    assert win.winfo_exists() and description.get("1.0", "end").strip() == "Przygotuj stanowisko"
    assert not saved and not warnings


def test_wizard_semi_product_saves_without_manual_description(form, monkeypatch):
    import bom
    import zlecenia_logika as ZL

    root, win, warnings, saved = form
    row = {"id": "0081", "produkt": "5.FAM", "zlec_wew": "1018", "status": "nowe", "ilosc": 20,
           "plan_polprodukty": {"POL-01": {"nazwa": "Drut ruchomy", "do_wykonania": 20}}}
    monkeypatch.setattr(ZL, "list_zlecenia", lambda: [row])
    monkeypatch.setattr(bom, "get_produkt", lambda *_a, **_kw: {"nazwa": "Rama"})

    find(win, ttk.Button, "Maszyna").invoke()
    find(win, ttk.Button, "« Cofnij").invoke()
    find(win, ttk.Button, "Zlecenie").invoke()
    find(win, ttk.Button, "Wybierz z drzewka…").invoke()
    root.update()
    modal = root.grab_current()
    tree = next(w for w in walk(modal) if isinstance(w, ttk.Treeview))
    group, = tree.get_children()
    position, = tree.get_children(group)
    semi, = tree.get_children(position)
    tree.selection_set(semi)
    root.update()
    find(modal, ttk.Button, "Wybierz zakres").invoke()
    find(win, ttk.Button, "Dalej »").invoke()
    root.update()
    assert find(win, ttk.Label, "Opis (opcjonalny):").winfo_ismapped()
    find(win, ttk.Button, "Zapisz").invoke()
    assert saved, warnings
    record, = saved
    assert record["meta"]["polprodukt_kod"] == "POL-01"
    assert record["tytul"] == record["opis"] == "Wykonaj półprodukt Drut ruchomy · 20 szt."
