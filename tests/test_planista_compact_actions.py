import os
from types import SimpleNamespace
import tkinter as tk
from tkinter import ttk

import pytest

from gui_planista_panel import PlanistaPanel, _next_order_action


@pytest.mark.parametrize(("order", "function"), [
    (None, None),
    ({"archiwum": True, "status": "do akceptacji"}, None),
    ({"status": "do akceptacji"}, "approve_selected"),
    ({"status": "nowe", "braki": [{"brakuje": 1}]}, "show_requirements"),
    ({"status": "w trakcie", "ilosc": 80, "wykonano": 20}, "settle_material"),
    ({"status": "nowe", "ilosc": 80, "wykonano": 20, "materialy_rozliczono_do": 20}, "report_done"),
    ({"status": "zakończone", "ilosc": 80, "wykonano": 80, "materialy_rozliczono_do": 80}, None),
])
def test_suggested_step_is_contextual(order, function):
    assert _next_order_action(order)[1] == function


def test_compact_toolbar_keeps_explicit_actions_and_combines_print_menu(monkeypatch, tmp_path):
    import gui_planowanie  # rejestruje edytor, dodawanie zlecenia i Plan Excel
    from config_manager import ConfigManager

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    try:
        monkeypatch.setattr(ConfigManager, "path_data", lambda self: str(tmp_path))
        monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)
        monkeypatch.setattr(PlanistaPanel, "refresh", lambda self: None)
        calls = []
        monkeypatch.setattr(PlanistaPanel, "approve_selected", lambda self: calls.append("approve"))
        monkeypatch.setattr(PlanistaPanel, "settle_material", lambda self: calls.append("settle"))
        panel = PlanistaPanel(root)
        panel.pack(fill="both", expand=True)
        for key in ("1", "2"):
            panel.tree.insert("", "end", iid=key)
        panel._orders.update({"1": {"status": "do akceptacji"}, "2": {"wykonano": 2, "ilosc": 4}})
        root.update()
        assert panel._next_order_button.instate(["disabled"])
        panel.tree.selection_set("1")
        root.update()
        assert panel._edit_order_button.cget("text") == "Edytuj"
        assert panel._next_order_button.cget("text") == "Akceptuj zlecenie"
        assert not calls
        panel._next_order_button.invoke()
        panel.tree.selection_set("2")
        root.update()
        assert panel._next_order_button.cget("text") == "Rozlicz materiał"
        panel._next_order_button.invoke()
        panel.tree.selection_set(("1", "2"))
        root.update()
        assert panel._next_order_button.instate(["disabled"])
        assert panel._edit_order_button.instate(["disabled"])
        assert calls == ["approve", "settle"]
        menus = {w.cget("text"): w for w in panel._orders_menu_bar.winfo_children() if isinstance(w, ttk.Menubutton)}
        assert {"Podgląd i druk", "Więcej"} <= set(menus)
        labels = lambda menu: [menu.entrycget(i, "label") for i in range(menu.index("end") + 1)
                               if menu.type(i) not in ("separator", "tearoff")]
        printing = menus["Podgląd i druk"].nametowidget(menus["Podgląd i druk"].cget("menu"))
        assert {"Drukuj bieżące A4", "Drukuj zaznaczone", "Historia wydruków", "Etykiety A5"} <= set(labels(printing))
        more = menus["Więcej"].nametowidget(menus["Więcej"].cget("menu"))
        assert {"Archiwum", "Zapotrzebowanie i rezerwacje"} <= set(labels(more))
    finally:
        root.destroy()


def test_raw_without_selection_explains_and_delete_defaults_no(monkeypatch):
    import gui_magazyn_bom as catalog

    calls = []
    code = [""]
    monkeypatch.setattr(catalog.messagebox, "showinfo", lambda title, message, **k: calls.append(message))
    monkeypatch.setattr(catalog.messagebox, "askyesno", lambda title, message, **k: calls.append((message, k["default"])) or False)
    fake = SimpleNamespace(
        model=SimpleNamespace(surowce={"RAW": {"nazwa": "Profil"}}, delete_surowiec=lambda code: calls.append("usunięto")),
        s_vars={"kod": SimpleNamespace(get=lambda: code[0])},
    )
    catalog.MagazynBOM._delete_surowiec(fake)
    assert "Wybierz zapisany surowiec" in calls[-1]
    code[0] = "RAW"
    catalog.MagazynBOM._delete_surowiec(fake)
    assert calls[-1] == ("Usunąć „Profil” [RAW]?", catalog.messagebox.NO)
    assert "usunięto" not in calls
