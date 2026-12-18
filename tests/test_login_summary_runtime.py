# WM-VERSION: 0.1

from datetime import datetime, timezone

import login_summary_runtime as LSR


def _snapshot(**overrides):
    base = {
        "previous": datetime(2026, 9, 25, 6, 0, tzinfo=timezone.utc),
        "new_pm": [],
        "changed_dysp": [],
        "activity": [],
        "tool_tasks_changed": False,
    }
    base.update(overrides)
    return base


def test_first_login_summary_is_allowed():
    assert LSR._should_show_summary(_snapshot(previous=None)) is True


def test_unchanged_summary_is_not_shown_again():
    assert LSR._should_show_summary(_snapshot()) is False


def test_new_pm_or_dysp_or_activity_triggers_summary():
    assert LSR._should_show_summary(_snapshot(new_pm=[{"id": "m1"}])) is True
    assert LSR._should_show_summary(_snapshot(changed_dysp=[{"id": "d1"}])) is True
    assert LSR._should_show_summary(_snapshot(activity=[{"event": "x"}])) is True


def test_changed_tool_tasks_trigger_summary():
    assert LSR._should_show_summary(_snapshot(tool_tasks_changed=True)) is True


def test_tool_task_keys_are_stable_and_order_independent():
    rows = [
        {"tool": "002", "tool_name": "Wiertarka", "task": "Sprawdź uchwyt"},
        {"tool": "001", "tool_name": "Tokarka", "task": "Wymień osłonę"},
    ]
    reversed_rows = list(reversed(rows))

    assert LSR._tool_task_keys(rows) == LSR._tool_task_keys(reversed_rows)


def test_login_marker_persists_last_login_and_task_state(monkeypatch, tmp_path):
    state_path = tmp_path / "login_summary_state.json"
    monkeypatch.setattr(LSR, "_state_path", lambda: state_path)

    when = datetime(2026, 9, 25, 6, 30, tzinfo=timezone.utc)
    tasks = [{"tool": "001", "tool_name": "Tokarka", "task": "Wymień osłonę"}]
    LSR._save_login_marker("Edwin", when, tool_tasks=tasks)

    state = LSR._read_state()
    assert "edwin" in state
    assert state["edwin"]["last_login"] == "2026-09-25T06:30:00Z"
    assert state["edwin"]["tool_tasks"] == [
        "001|Tokarka|Wymień osłonę"
    ]


def _linked_snapshot():
    return _snapshot(
        now=datetime(2026, 12, 14, 8, 0, tzinfo=timezone.utc),
        unread_pm=[{"id": "p1", "from": "Test", "subject": "Powitanie", "body": "Treść"}],
        active_dysp=[{"id": "D-1", "status": "nowa", "tytul": "Przegląd", "termin": "2026-12-01"}],
        tool_tasks=[{"tool": "055", "tool_name": "Wiertarka", "task": "Sprawdź"}],
        planista_reminders=[
            {"id": "0052", "severity": "warning", "text": "0052 · Nie wysłano"},
            {"id": "0072", "severity": "urgent", "text": "0072 · Po terminie"},
        ],
    )


def test_summary_links_use_exact_ids_and_keep_urgency():
    sections = LSR.summary_sections(_linked_snapshot())
    rows = {item["target"]: item for _, items in sections for item in items}
    assert rows[("planowanie", "0072")]["severity"] == "urgent"
    assert rows[("planowanie", "0052")]["severity"] == "warning"
    assert rows[("zlecenia", "D-1")]["severity"] == "urgent"
    assert rows[("narzedzia", "055")]["severity"] == "tool"
    assert rows[("pm", "p1")]["severity"] == "message"


def test_summary_clicks_specific_row_and_only_reads_clicked_pm(monkeypatch):
    import tkinter as tk

    import pytest
    from services import messages_service

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))
    root.active_login = "Edwin"
    calls = []
    root._wm_open_module = lambda key, oid, **kwargs: calls.append((key, oid, kwargs)) or True
    inbox = _linked_snapshot()["unread_pm"]
    monkeypatch.setattr(LSR, "build_login_summary", lambda _who: _linked_snapshot())
    monkeypatch.setattr(messages_service, "list_inbox", lambda _who: inbox)
    monkeypatch.setattr(messages_service, "mark_read", lambda who, oid: calls.append((who, oid)))

    def all_widgets(widget):
        yield widget
        for child in widget.winfo_children():
            yield from all_widgets(child)

    try:
        assert LSR.show_login_summary(root, "Edwin")
        root.update_idletasks()
        assert calls == []
        buttons = {w.cget("text"): w for w in all_widgets(root) if isinstance(w, tk.Button)}
        first = next(w for caption, w in buttons.items() if "0052" in caption)
        second = next(w for caption, w in buttons.items() if "0072" in caption)
        assert first.cget("background") == second.cget("background")
        assert first.cget("foreground") != second.cget("foreground")
        assert first.cget("activebackground") == first.cget("background")
        assert second.cget("highlightbackground") == second.cget("background")
        message = next(w for caption, w in buttons.items() if "Powitanie" in caption)
        message.invoke()
        assert calls == [("Edwin", "p1")]
        second.invoke()
        assert calls[-1] == ("planowanie", "0072", {"exact": True})
        assert not first.winfo_exists()
    finally:
        root.destroy()


def test_login_summary_automatic_review_click_uses_actual_dispatch_list(monkeypatch):
    import tkinter as tk

    import pytest
    import gui_zlecenia as ui

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))
    root.active_login = "Edwin"
    row = {
        "id": "D-66", "status": "nowa", "tytul": "Przegląd cykliczny", "dla_wszystkich": True,
        "meta": {"auto_source": "maszyny"},
    }
    employee = {"id": "D-67", "status": "nowa", "tytul": "Ręczne polecenie", "dla_wszystkich": True}
    monkeypatch.setattr(ui, "_load_orders_rows", lambda: [row, employee])
    monkeypatch.setattr(ui, "ensure_due_machine_cycle_dyspozycje", lambda **_: None)
    monkeypatch.setattr(LSR, "build_login_summary", lambda _: _linked_snapshot() | {"active_dysp": [row]})
    panels = []
    messages = []
    monkeypatch.setattr("tkinter.messagebox.showinfo", lambda *args, **kw: messages.append(args))

    def open_wm(module, oid, *, exact):
        assert module == "zlecenia" and exact
        panel = ui.panel_zlecenia(root)
        panels.append(panel)
        assert panel._task_group_var.get() == "employee"
        assert not panel.tree.exists(oid)
        return panel.focus_object(oid)

    def tree(widget):
        yield widget
        for child in widget.winfo_children():
            yield from tree(child)

    root._wm_open_module = open_wm
    try:
        assert LSR.show_login_summary(root, "Edwin")
        root.update_idletasks()
        link = next(w for w in tree(root)
                    if isinstance(w, tk.Button) and "Przegląd cykliczny" in w.cget("text"))
        link.invoke()
        assert messages == []
        assert not link.winfo_exists()
        assert panels[0]._task_group_var.get() == "automatic"
        assert panels[0].tree.selection() == ("D-66",)
        assert not panels[0].tree.exists("D-67")
    finally:
        root.destroy()


def test_dispatch_link_does_not_open_another_workers_entry(monkeypatch):
    from types import SimpleNamespace
    import gui_zlecenia as ui

    monkeypatch.setattr(ui, "_load_orders_rows", lambda: [
        {"id": "D-66", "przypisane_do": "inny", "status": "nowa", "dla_wszystkich": False}
    ])
    view = SimpleNamespace(_order_ids={}, _login_user="Edwin", _can_view_all=False)
    assert ui.ZleceniaView.focus_object(view, "D-66") is False
    assert ui.ZleceniaView.focus_object(view, "nie-ma") is False


def test_planista_link_reveals_exact_order_hidden_by_filters(monkeypatch):
    from types import SimpleNamespace
    import gui_planista_panel as ui

    target = {"id": "0072", "ilosc": 50, "wykonano": 50, "status": "zakończone"}
    other = {"id": "0073", "ilosc": 50, "status": "nowe"}
    monkeypatch.setattr(ui.ZL, "list_zlecenia", lambda: [target, other])

    class Var:
        def __init__(self, value):
            self.value = value
        def get(self):
            return self.value
        def set(self, value):
            self.value = value

    selections = []
    shown = set()
    panel = SimpleNamespace(
        _orders={"0072": target},  # an item can be loaded but hidden by the print filter
        _order_filter_var=Var("Aktywne"), _print_filter_var=Var("Do wydrukowania"),
        _order_search_var=Var(""), orders_tab="orders",
        nb=SimpleNamespace(select=lambda _: None),
        tree=SimpleNamespace(exists=lambda oid: oid in shown,
                             selection_set=selections.append,
                             focus=lambda _: None, see=lambda _: None, focus_set=lambda: None),
        _refresh_approval_button=lambda: None,
    )

    def refresh():
        assert panel._print_filter_var.get() == "Wszystkie"
        assert panel._order_filter_var.get() == "Zakończone"
        shown.add("0072")
    panel.refresh = refresh
    assert ui.PlanistaPanel.focus_object(panel, "0072")
    assert selections == ["0072"]
    assert ui.PlanistaPanel.focus_object(panel, "brak") is False


def test_summary_refresh_reads_current_state_without_changing_login_baseline(monkeypatch, tmp_path):
    import os
    import tkinter as tk
    from tkinter import ttk

    import pytest
    import planista_excel_auto_runtime as auto
    import planista_excel_dual_runtime as dual
    import planista_excel_runtime as excel
    import planista_reminders

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    root.active_login = "Edwin"
    root._wm_planista_reminders_allowed = lambda: True
    mark_path = tmp_path / "session.json"
    monkeypatch.setattr(LSR, "_state_path", lambda: mark_path)
    marker = LSR._now_utc()
    LSR._save_login_marker("Edwin", marker)
    inbox = [{"id": "p1", "subject": "Powitanie", "ts": marker.isoformat()}]
    current = {"conflicts": [
        {"key": "740", "A": [], "B": [], "reason": "Wymaga decyzji"},
        {"key": "741", "A": [], "B": [], "reason": "Wymaga decyzji"},
    ]}
    monkeypatch.setattr(LSR, "_unread_pm", lambda who: list(inbox))
    monkeypatch.setattr(LSR, "_active_user_dysp", lambda who: ([], []))
    monkeypatch.setattr(LSR, "_active_tool_tasks", lambda who: [])
    monkeypatch.setattr(LSR, "_activity_since", lambda *args: [])
    monkeypatch.setattr(auto, "load_auto_state", lambda: {"source_path": "A.xlsx", "source_path_b": "B.xlsx"})
    def conflicts(*args):
        if current.get("unavailable"):
            raise OSError("błąd rejestru")
        return current["conflicts"]

    monkeypatch.setattr(dual, "saved_dual_conflicts", conflicts)
    monkeypatch.setattr(LSR, "_REFRESH_MS", 15)
    monkeypatch.setattr(planista_reminders, "login_reminders", lambda **kwargs: [])
    monkeypatch.setattr(excel, "_load_auto_payload", lambda *args: pytest.fail("Nie skanuj Exceli"))

    def widgets(widget):
        yield widget
        for child in widget.winfo_children():
            yield from widgets(child)

    def shown(win):
        return [w.getvar(w.cget("textvariable")) if isinstance(w, ttk.Label) and w.cget("textvariable")
                else w.cget("text") for w in widgets(win)
                if isinstance(w, (tk.Button, ttk.Button, ttk.Label))]

    try:
        assert LSR.show_login_summary(root, "Edwin")
        win = root._wm_login_summary_window
        root.update()
        assert "PM nieprzeczytane: 1" in shown(win)
        assert any("Konflikt 740" in text for text in shown(win))
        assert any("Konflikt 741" in text for text in shown(win))
        since = next(text for text in shown(win) if text.startswith("Zmiany od ostatniego logowania"))
        state = mark_path.read_bytes()
        current["conflicts"] = current["conflicts"][1:]
        inbox.clear()
        next(w for w in widgets(win) if isinstance(w, ttk.Button)
             and w.cget("text") == "Odśwież").invoke()
        root.update()
        assert "PM nieprzeczytane: 0" in shown(win)
        assert not any("Konflikt 740" in text for text in shown(win))
        assert any("Konflikt 741" in text for text in shown(win))
        assert since in shown(win)
        current["unavailable"] = True
        win._wm_refresh_summary()
        assert any("Konflikt 741" in text for text in shown(win))
        assert "Nie udało się odczytać części danych Planisty." in shown(win)
        current["unavailable"] = False
        inbox.append({"id": "p2", "subject": "Nowa wiadomość", "ts": marker.isoformat()})
        flag = tk.BooleanVar(master=root)
        root.after(100, lambda: flag.set(True))
        root.wait_variable(flag)
        assert "PM nieprzeczytane: 1" in shown(win)
        current["conflicts"] = []
        assert LSR.show_login_summary(root, "Edwin", from_profile=True)
        assert root._wm_login_summary_window is win
        root.update()
        assert not any("Konflikt 741" in text for text in shown(win))
        assert mark_path.read_bytes() == state
        root.active_login = "Ktoś inny"
        win._wm_refresh_summary()
        assert not win.winfo_exists()
    finally:
        root.destroy()
