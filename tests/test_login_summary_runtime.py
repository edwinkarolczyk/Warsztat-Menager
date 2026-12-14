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
        assert first.cget("background") != second.cget("background")
        message = next(w for caption, w in buttons.items() if "Powitanie" in caption)
        message.invoke()
        assert calls == [("Edwin", "p1")]
        second.invoke()
        assert calls[-1] == ("planowanie", "0072", {"exact": True})
        assert not first.winfo_exists()
    finally:
        root.destroy()
