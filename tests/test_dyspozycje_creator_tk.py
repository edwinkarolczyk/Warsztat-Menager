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


def test_edit_position_picker_distinguishes_same_product_and_saves_same_link(monkeypatch):
    from tkinter import ttk

    import bom
    import ui_theme
    import zlecenia_logika as ZL

    rows = [
        {"id": "0081", "produkt": "5.FAM", "zlec_wew": "1032", "termin": "2027-01-20",
         "status": "nowe", "ilosc": 20, "wykonano": 0},
        {"id": "0083", "produkt": "5.FAM", "zlec_wew": "989", "termin": "2026-12-29",
         "status": "zakończone", "ilosc": 20, "wykonano": 20},
    ]
    monkeypatch.setattr(ZL, "list_zlecenia", lambda: rows)
    monkeypatch.setattr(bom, "get_produkt", lambda code, **_kw: {"nazwa": "Rama testowa"})
    monkeypatch.setattr(creator, "_load_user_logins", lambda: ["Dawid"])
    monkeypatch.setattr(creator, "load_dyspozycje", lambda: [])
    monkeypatch.setattr(creator.messagebox, "showinfo", lambda *_a, **_kw: None)

    def unexpected_dialog(_title, message, **_kw):
        raise AssertionError(message)

    monkeypatch.setattr(creator.messagebox, "showwarning", unexpected_dialog)
    monkeypatch.setattr(creator.messagebox, "showerror", unexpected_dialog)
    saved = []
    monkeypatch.setattr(creator, "update_dyspozycja", lambda oid, payload: saved.append((oid, payload)) or payload)
    monkeypatch.setattr(ui_theme, "_THEME_STYLES_CONFIGURED", None)
    root = tk.Tk()
    root.withdraw()
    ui_theme.apply_theme(root, scheme="default")

    def walk(widget):
        for child in widget.winfo_children():
            yield child
            yield from walk(child)

    try:
        win = creator.open_dyspozycje_creator(root, autor="brygadzista", context={
            "id": "D-1", "edit_mode": True, "typ_dyspozycji": "zlecenie_ogolne",
            "obiekt_id": "ogolne:pozycja:0081", "opis": "Wykonaj tę pozycję",
            "przypisane_do": "Dawid", "meta": {"zakres_ogolny": "Zlecenie – konkretna pozycja",
                                              "ilosc_do_wykonania": 1},
        })
        root.update()
        combo = next(w for w in walk(win) if isinstance(w, ttk.Combobox)
                     and any(val.startswith("ID 0081") for val in w.cget("values")))
        active, done = combo.cget("values")
        assert "Nr wew. 1032" in active and "20.01.2027" in active and "Nowe" in active
        assert "Nr wew. 989" in done and "29.12.2026" in done and "Zakończone" in done
        assert all("Rama testowa [5.FAM]" in item for item in (active, done))
        assert combo.get() == active
        assert not saved
        combo.tk.call("ttk::combobox::Post", combo._w)
        root.update()
        popup = combo.tk.call("ttk::combobox::PopdownWindow", combo._w)
        listing = f"{popup}.f.l"
        assert combo.tk.call("winfo", "ismapped", popup)
        style = ttk.Style(root)
        assert combo.tk.call(listing, "cget", "-background") == style.lookup("WM.Treeview", "fieldbackground")
        assert combo.tk.call(listing, "cget", "-selectforeground") == style.lookup("WM.Treeview", "foreground", ("selected",))
        assert tuple(combo.tk.call(listing, "get", 0, "end")) == (active, done)
        combo.tk.call("ttk::combobox::Unpost", combo._w)
        root.update()

        scope = next(w for w in walk(win) if isinstance(w, ttk.Combobox)
                     and "Zlecenie – całość" in w.cget("values"))
        scope.set("Zlecenie – całość")
        scope.event_generate("<<ComboboxSelected>>")
        root.update()
        assert tuple(label.split(" · ")[0] for label in combo.cget("values")) == ("Nr wew. 1032", "Nr wew. 989")
        assert combo.cget("postcommand")
        scope.set("Zlecenie – konkretna pozycja")
        scope.event_generate("<<ComboboxSelected>>")
        root.update()
        assert combo.get() == active
        next(w for w in walk(win) if isinstance(w, ttk.Button) and w.cget("text") == "Zapisz").invoke()
        oid, payload = saved[0]
        assert oid == "D-1" and payload["obiekt_id"] == "ogolne:pozycja:0081"
        assert payload["meta"]["powiazanie_id"] == "0081"
        assert payload["meta"]["object_label"] == "0081 — 5.FAM — pozostało 20/20 szt."
    finally:
        root.destroy()


def test_create_dispatch_tree_searches_by_name_and_saves_exact_semi(monkeypatch):
    from tkinter import ttk

    import bom
    import ui_theme
    import zlecenia_logika as ZL

    def order(technical, internal, product):
        return {"id": technical, "zlec_wew": internal, "produkt": product, "status": "nowe",
                "ilosc": 20, "wykonano": 0, "termin": "2027-01-20",
                "plan_polprodukty": {"POL-17": {"nazwa": "Rączka skrzyni", "do_wykonania": 42}},
                "wykonano_polprodukty": {"POL-17": 5}}

    rows = [order("0081", "1018", "5.FAM"), order("0083", "1042", "5.FAM"),
            order("1018", "", "7.BAM")]
    monkeypatch.setattr(ZL, "list_zlecenia", lambda: rows)
    monkeypatch.setattr(bom, "get_produkt", lambda code, **_kw: {"nazwa": f"Rama {code}"})
    monkeypatch.setattr(creator, "_load_user_logins", lambda: [])
    monkeypatch.setattr(creator, "load_dyspozycje", lambda: [])
    monkeypatch.setattr(creator.messagebox, "showinfo", lambda *_a, **_kw: None)
    warnings = []
    monkeypatch.setattr(creator.messagebox, "showwarning", lambda _t, m, **_kw: warnings.append(m))
    saved = []
    monkeypatch.setattr(creator, "make_dyspozycja", lambda **payload: payload)
    monkeypatch.setattr(creator, "add_dyspozycja", lambda payload: saved.append(payload))
    monkeypatch.setattr(ui_theme, "_THEME_STYLES_CONFIGURED", None)
    root = tk.Tk()
    root.withdraw()
    ui_theme.apply_theme(root, scheme="christmas")

    def walk(widget):
        for child in widget.winfo_children():
            yield child
            yield from walk(child)

    def button(widget, label):
        return next(w for w in walk(widget) if isinstance(w, ttk.Button) and w.cget("text") == label)

    try:
        win = creator.open_dyspozycje_creator(root, autor="Edwin", context={
            "typ_dyspozycji": "zlecenie_ogolne", "opis": "Wykonaj rączki", "dla_wszystkich": True,
        })
        root.update()
        combo = next(w for w in walk(win) if isinstance(w, ttk.Combobox)
                     and any(val.startswith("ID 0081") for val in w.cget("values")))
        assert "Nr wew. 1018" in combo.cget("values")[0] and combo.get() == ""
        scope = next(w for w in walk(win) if isinstance(w, ttk.Combobox)
                     and "Zlecenie – całość" in w.cget("values"))
        scope.set("Zlecenie – całość")
        scope.event_generate("<<ComboboxSelected>>")
        root.update()
        assert len(combo.cget("values")) == 1 and "Nr wew. 1042" in combo.cget("values")[0]
        button(win, "Wybierz z drzewka…").invoke()
        root.update()
        popup = root.grab_current()
        tree = next(w for w in walk(popup) if isinstance(w, ttk.Treeview))
        first, safe, unnumbered = tree.get_children()
        assert tree.item(first, "text") == "Nr wew. 1018"
        assert tree.item(unnumbered, "text") == "Bez nr wew. · ID 1018"
        tree.selection_set(first)
        root.update()
        assert button(popup, "Wybierz zakres").instate(["disabled"])
        tree.selection_set(safe)
        root.update()
        button(popup, "Wybierz zakres").invoke()
        root.update()
        assert combo.get().startswith("Nr wew. 1042")
        assert root.grab_current() is win and not saved

        scope.set("Zlecenie – konkretna pozycja")
        scope.event_generate("<<ComboboxSelected>>")
        root.update()
        button(win, "Wybierz z drzewka…").invoke()
        popup = root.grab_current()
        search = next(w for w in walk(popup) if isinstance(w, ttk.Entry))
        search.insert(0, "rączka 1042")
        root.update()
        tree = next(w for w in walk(popup) if isinstance(w, ttk.Treeview))
        group, = tree.get_children()
        product, = tree.get_children(group)
        semi, = tree.get_children(product)
        assert tree.item(group, "text") == "Nr wew. 1042"
        assert tree.item(semi, "values")[2] == "37 szt."
        tree.selection_set(semi)
        root.update()
        button(popup, "Wybierz zakres").invoke()
        assert root.grab_current() is win
        assert combo.get().startswith("Półprodukt: Rączka skrzyni")
        check = next(w for w in walk(win) if isinstance(w, ttk.Checkbutton)
                     and w.cget("text") == "Dyspozycja dla wszystkich")
        if not check.instate(["selected"]):
            check.invoke()

        # WM rereads the exact saved position and refuses a stale quantity.
        rows[1]["wykonano_polprodukty"]["POL-17"] = 6
        button(win, "Zapisz").invoke()
        assert not saved and "36" in warnings[-1]
        rows[1]["wykonano_polprodukty"]["POL-17"] = 5
        button(win, "Zapisz").invoke()
        payload, = saved
        assert payload["obiekt_id"] == "ogolne:polprodukt:0083:POL-17"
        assert payload["meta"]["id_zlecenia"] == "0083"
        assert payload["meta"]["polprodukt_kod"] == "POL-17"
        assert payload["meta"]["ilosc_do_wykonania"] == 37
    finally:
        root.destroy()
