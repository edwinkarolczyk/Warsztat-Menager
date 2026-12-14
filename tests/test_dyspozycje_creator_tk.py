# version: 1.0
from __future__ import annotations

import tkinter as tk

import gui_dyspozycje_creator as creator


def test_dyspozycje_creator_opens_for_add(monkeypatch):
    monkeypatch.setattr(creator, "load_tool_choices", lambda: [("001", "001 - Test")])
    monkeypatch.setattr(creator, "_load_user_logins", lambda: ["brygadzista"])

    root = tk.Tk()
    root.withdraw()
    try:
        win = creator.open_dyspozycje_creator(
            root,
            autor="brygadzista",
            context={"modul_zrodlowy": "test", "typ_dyspozycji": "narzedzie"},
        )
        root.update_idletasks()
        assert win.winfo_exists()
        assert "Dyspozycj" in win.title()
        win.destroy()
    finally:
        root.destroy()


def test_dyspozycje_creator_opens_for_edit(monkeypatch):
    monkeypatch.setattr(creator, "load_machine_choices", lambda: [("42", "42 - Test")])
    monkeypatch.setattr(creator, "_load_user_logins", lambda: ["brygadzista"])
    monkeypatch.setattr(creator, "_find_machine_preview", lambda _mid: {"ID": "42"})
    monkeypatch.setattr(creator, "_find_recent_dyspozycje_for_object", lambda *a, **k: [])

    root = tk.Tk()
    root.withdraw()
    try:
        win = creator.open_dyspozycje_creator(
            root,
            autor="brygadzista",
            context={
                "id": "D-test",
                "edit_mode": True,
                "typ_dyspozycji": "maszyna",
                "obiekt_id": "42",
                "opis": "Test",
            },
        )
        root.update_idletasks()
        assert win.winfo_exists()
        assert "Edytuj" in win.title()
        win.destroy()
    finally:
        root.destroy()


def test_machine_and_tool_only_once_in_new_creator_but_existing_general_links_remain(monkeypatch):
    from tkinter import ttk

    import dyspozycje_pracownicze as employee
    import dyspozycje_sources as sources

    monkeypatch.setattr(creator, "_load_user_logins", lambda: [])
    monkeypatch.setattr(creator, "load_machine_choices", lambda: [("42", "42 - Maszyna")])
    monkeypatch.setattr(creator, "load_tool_choices", lambda: [("01", "01 - Narzędzie")])
    monkeypatch.setattr(sources, "load_machine_choices", creator.load_machine_choices)
    targets = employee.general_targets
    monkeypatch.setattr(employee, "general_targets", lambda scope, **kw: (
        targets(scope, **kw) if scope == "Maszyna" else {}
    ))
    root = tk.Tk()
    root.withdraw()

    def comboboxes(win):
        for child in win.winfo_children():
            if isinstance(child, ttk.Combobox):
                yield child
            yield from comboboxes(child)

    try:
        win = creator.open_dyspozycje_creator(
            root, autor="brygadzista", context={"typ_dyspozycji": "zlecenie_ogolne"},
        )
        choices = list(comboboxes(win))
        scope = next(c for c in choices if "Inne zadanie" in c.cget("values"))
        types = next(c for c in choices if "Zlecenie ogólne" in c.cget("values"))
        assert set(scope.cget("values")) == {
            "Zlecenie – konkretna pozycja", "Zlecenie – całość", "Inne zadanie",
        }
        for kind, option in (("Maszyna", "42 - Maszyna"), ("Narzędzie", "01 - Narzędzie")):
            assert kind in types.cget("values")
            types.set(kind)
            types.event_generate("<<ComboboxSelected>>")
            root.update()
            assert not scope.master.winfo_manager()
            assert any(c.get() == option for c in choices)
        win.destroy()

        win = creator.open_dyspozycje_creator(
            root, autor="brygadzista", context={
                "id": "D-LEGACY", "edit_mode": True, "typ_dyspozycji": "zlecenie_ogolne",
                "obiekt_id": "ogolne:Maszyna:42",
                "meta": {"zakres_ogolny": "Maszyna", "powiazanie_id": "42", "object_label": "42 - Maszyna"},
            },
        )
        choices = list(comboboxes(win))
        scope = next(c for c in choices if "Inne zadanie" in c.cget("values"))
        assert scope.get() == "Maszyna"
        assert "Narzędzie" not in scope.cget("values")
        assert any(c.get() == "42 - Maszyna" for c in choices)
    finally:
        root.destroy()
