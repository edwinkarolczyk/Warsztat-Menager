# version: 1.1
"""Krótkie, spersonalizowane podsumowanie po zalogowaniu do WM.

Warstwa jest tylko do odczytu. W szczególności samo wyświetlenie podsumowania
NIE oznacza prywatnych wiadomości jako przeczytanych i nie zmienia statusów
Dyspozycji ani zadań.

v1.1: nie pokazuj ponownie tego samego podsumowania przy kolejnym logowaniu.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping


_GUESTS = {"", "guest", "gość", "gosc", "niezalogowany"}
_STATE_FILE = "login_summary_state.json"
_REFRESH_MS = 30_000


def _login_key(value: object) -> str:
    return str(value or "").strip().casefold()


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _to_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_dt(value: object) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    if "T" not in raw and " " in raw:
        raw = raw.replace(" ", "T", 1)
    try:
        parsed = datetime.fromisoformat(raw)
    except Exception:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _state_path() -> Path:
    try:
        from config_manager import ConfigManager

        manager = ConfigManager()
        try:
            return Path(manager.path_data(_STATE_FILE))
        except TypeError:
            return Path(manager.path_data()) / _STATE_FILE
    except Exception:
        return Path("data") / _STATE_FILE


def _read_state() -> dict[str, Any]:
    path = _state_path()
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}
    except Exception:
        return {}


def _write_state(payload: Mapping[str, Any]) -> None:
    path = _state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(dict(payload), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp, path)
    except Exception:
        # Podsumowanie nie może blokować logowania z powodu problemu z zapisem markera.
        pass


def _last_login(login: str) -> datetime | None:
    state = _read_state()
    item = state.get(_login_key(login))
    if not isinstance(item, dict):
        return None
    return _parse_dt(item.get("last_login"))


def _tool_task_keys(rows: Iterable[Mapping[str, Any]]) -> list[str]:
    keys = {
        "|".join(
            (
                str(row.get("tool") or "").strip(),
                str(row.get("tool_name") or "").strip(),
                str(row.get("task") or "").strip(),
            )
        )
        for row in rows
        if isinstance(row, Mapping)
    }
    return sorted(key for key in keys if key.strip("|"))


def _save_login_marker(
    login: str,
    when: datetime,
    *,
    tool_tasks: Iterable[Mapping[str, Any]] = (),
) -> None:
    state = _read_state()
    key = _login_key(login)
    previous = state.get(key)
    item = dict(previous) if isinstance(previous, dict) else {}
    item.update(
        {
            "login": str(login or "").strip(),
            "last_login": _to_iso(when),
            "tool_tasks": _tool_task_keys(tool_tasks),
        }
    )
    state[key] = item
    _write_state(state)


def _previous_tool_task_keys(login: str) -> list[str]:
    state = _read_state()
    item = state.get(_login_key(login))
    if not isinstance(item, dict):
        return []
    rows = item.get("tool_tasks")
    if not isinstance(rows, list):
        return []
    return sorted(str(value) for value in rows if str(value).strip())


def _should_show_summary(snapshot: Mapping[str, Any]) -> bool:
    """Pierwszy snapshot pokaż; kolejne tylko gdy faktycznie zaszła nowa zmiana."""
    if snapshot.get("previous") is None:
        return True
    return bool(
        snapshot.get("new_pm")
        or snapshot.get("changed_dysp")
        or snapshot.get("activity")
        or snapshot.get("tool_tasks_changed")
        or snapshot.get("planista_reminders")
        or snapshot.get("planista_excel_conflicts")
    )


def _after(value: object, threshold: datetime | None) -> bool:
    if threshold is None:
        return True
    parsed = _parse_dt(value)
    return parsed is not None and parsed > threshold


def _fmt_dt(value: object) -> str:
    parsed = _parse_dt(value)
    if parsed is None:
        raw = str(value or "").strip()
        return raw[:16].replace("T", " ") if raw else ""
    return parsed.astimezone().strftime("%d-%m-%y %H:%M")


def _saved_excel_scan_status(options, dual_state=None):
    """Metadane z zapisanego skanu, bez ponownego otwierania pliku."""
    from planista_excel_dual_runtime import load_dual_state
    from planista_excel_import import DEFAULT_PLAN_SHEET

    use_dual = bool(options.get("source_path") and options.get("source_path_b"))
    cached = ((dual_state if dual_state is not None else load_dual_state()).get("sources") or {}
              if use_dual else {})
    result = []
    for label, suffix in (("A", ""), ("B", "_b")):
        path = options.get("source_path" + suffix)
        if not path:
            continue
        path = Path(path).expanduser().resolve()
        sheet = options.get("source_sheet" + suffix) or DEFAULT_PLAN_SHEET
        record = cached.get(label) or {} if use_dual else {
            "path": options.get("scan_source_path"),
            "status": options.get("scan_status"),
            "checked_at": options.get("scan_checked_at"),
            "attempted_at": options.get("scan_attempted_at"),
            "sheet": options.get("scan_source_sheet"),
        }
        requested_sheet = record.get("requested_sheet") or record.get("sheet") or DEFAULT_PLAN_SHEET
        if record.get("path") != str(path) or requested_sheet != sheet:
            record = {}
        status = str(record.get("status") or "")
        checked = _fmt_dt(record.get("checked_at")) if (record.get("sheet") or DEFAULT_PLAN_SHEET) == sheet else ""
        if status == "OK" and checked:
            detail, severity = f"Odczyt OK: {checked}", "message"
        elif status.startswith("Błąd"):
            attempt = _fmt_dt(record.get("attempted_at"))
            detail = "Błąd odczytu" + (f" ({attempt})" if attempt else "")
            detail += f" · wynik z {checked}" if checked else " · brak wyniku"
            severity = "warning"
        else:
            detail, severity = "Jeszcze nie sprawdzono", "warning"
        result.append((label, (f"{label} · {path.name} · {sheet} · {detail}", severity)))
    return result


def _unread_pm(login: str) -> list[dict[str, Any]]:
    try:
        from services.messages_service import list_inbox

        rows = list_inbox(login)
    except Exception:
        return []
    return [
        dict(row)
        for row in rows
        if isinstance(row, dict) and not bool(row.get("read"))
    ]


def _dysp_changed_at(row: Mapping[str, Any]) -> datetime | None:
    candidates: list[object] = [
        row.get("zamknieto_at"),
        row.get("rozpoczal_at"),
        row.get("utworzono"),
    ]
    meta = row.get("meta")
    if isinstance(meta, Mapping):
        history = meta.get("historia_statusow")
        if isinstance(history, list):
            for item in history:
                if isinstance(item, Mapping):
                    candidates.extend(
                        [item.get("ts"), item.get("timestamp"), item.get("data")]
                    )
    parsed = [item for item in (_parse_dt(value) for value in candidates) if item]
    return max(parsed) if parsed else None


def _active_user_dysp(login: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    key = _login_key(login)
    try:
        from dyspozycje_store import load_dyspozycje

        rows = load_dyspozycje()
    except Exception:
        return [], []

    active: list[dict[str, Any]] = []
    for raw in rows or []:
        if not isinstance(raw, dict):
            continue
        meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
        if meta.get("ukryta") or meta.get("hidden"):
            continue
        status = str(raw.get("status") or "").strip().casefold()
        if status not in {"nowa", "w_toku"}:
            continue
        assigned = _login_key(raw.get("przypisane_do"))
        executor = _login_key(raw.get("wykonuje"))
        for_all = bool(raw.get("dla_wszystkich"))
        if assigned == key or executor == key or for_all:
            active.append(dict(raw))
    return active, rows


def _activity_since(login: str, previous: datetime | None) -> list[dict[str, Any]]:
    if previous is None:
        return []
    try:
        from services.activity_service import list_activity_filtered

        return list_activity_filtered(login, date_from=previous, limit=50)
    except Exception:
        return []


def _active_tool_tasks(login: str) -> list[dict[str, str]]:
    """Bieżące, niewykonane zadania narzędzi przypisane do użytkownika."""

    key = _login_key(login)
    if not key:
        return []
    try:
        from tool_data_bridge import ToolDataBridge

        bridge = ToolDataBridge()
        rows = bridge.list_index_rows()
    except Exception:
        return []

    out: list[dict[str, str]] = []
    for tool in rows or []:
        if not isinstance(tool, Mapping):
            continue
        tasks = tool.get("zadania") or tool.get("tasks") or []
        if not isinstance(tasks, list):
            continue
        tool_id = str(tool.get("id") or tool.get("nr") or tool.get("numer") or "").strip()
        tool_name = str(tool.get("nazwa") or tool.get("name") or "").strip()
        for task in tasks:
            if not isinstance(task, Mapping) or task.get("done") is True:
                continue
            assigned = _login_key(
                task.get("assigned_to") or task.get("przypisane") or task.get("do_kogo")
            )
            if assigned != key:
                continue
            out.append(
                {
                    "tool": tool_id,
                    "tool_name": tool_name,
                    "task": str(task.get("tytul") or task.get("title") or task.get("nazwa") or "Zadanie").strip(),
                }
            )
    return out


def _short_event(row: Mapping[str, Any]) -> str:
    event = str(row.get("event") or "Zmiana").strip().replace("_", " ")
    payload = row.get("payload")
    if isinstance(payload, Mapping):
        detail = (
            payload.get("title")
            or payload.get("tytul")
            or payload.get("name")
            or payload.get("nazwa")
            or payload.get("object")
            or payload.get("obiekt")
            or ""
        )
        if detail:
            return f"{event}: {detail}"
    return event


def build_login_summary(login: str, *, save_marker: bool = True, baseline=None) -> dict[str, Any]:
    """Zbierz aktualne dane; marker zapisuj tylko po prawdziwym logowaniu."""

    now = _now_utc()
    if baseline is None:
        previous = _last_login(login)
        previous_tool_tasks = _previous_tool_task_keys(login)
    else:
        previous, previous_tool_tasks = baseline
    unread = _unread_pm(login)
    dysp_active, _all_dysp = _active_user_dysp(login)
    tool_tasks = _active_tool_tasks(login)
    current_tool_tasks = _tool_task_keys(tool_tasks)
    tool_tasks_changed = (
        previous is not None and current_tool_tasks != previous_tool_tasks
    )
    activity = _activity_since(login, previous)

    new_pm = [row for row in unread if _after(row.get("ts"), previous)]
    changed_dysp: list[dict[str, Any]] = []
    if previous is not None:
        for row in dysp_active:
            changed = _dysp_changed_at(row)
            if changed is not None and changed > previous:
                changed_dysp.append(row)

    result = {
        "login": login,
        "now": now,
        "previous": previous,
        "_previous_tool_tasks": previous_tool_tasks,
        "unread_pm": unread,
        "new_pm": new_pm,
        "active_dysp": dysp_active,
        "changed_dysp": changed_dysp,
        "tool_tasks": tool_tasks,
        "tool_tasks_changed": tool_tasks_changed,
        "activity": activity,
    }
    if save_marker:
        _save_login_marker(login, now, tool_tasks=tool_tasks)
    return result


def summary_sections(snapshot):
    """Przypisz każdej pozycji własny identyfikator, nie indeks w liście."""
    sections = []

    def row(text, severity, module="", oid="", details=""):
        item = {"text": text, "severity": severity, "details": details}
        if module and oid:
            item["target"] = (module, str(oid))
        return item

    conflicts = snapshot.get("planista_excel_conflicts", [])
    if conflicts:
        from planista_excel_dual_runtime import describe_conflict_side

        entries = [row("Sprawdź teraz / Zatwierdź wybrane / Drukuj zapisane",
                       "warning", "excel_work", "excel")]
        for item in conflicts:
            key = str(item.get("key") or "")
            order, _, product = key.partition("|")
            product = product.partition(":")[2] or product
            entries.append(row(
                f"Konflikt {order} · {product}\n"
                f"A: {describe_conflict_side(item.get('A'))}\n"
                f"B: {describe_conflict_side(item.get('B'))}",
                "urgent", "excel_conflict", key,
            ))
        sections.append((f"Planista · konflikty Excel A/B ({len(conflicts)})", entries))

    scans = snapshot.get("planista_excel_scan_status") or []
    if scans:
        sections.append(("Planista · ostatni odczyt Excel", [
            row(text, severity, "excel_work", "excel") for _label, (text, severity) in scans
        ] + [row("Aby ponownie odczytać pliki, użyj „Sprawdź teraz” w Planiście.", "message")]))

    reminders = snapshot.get("planista_reminders", [])
    if reminders:
        sections.append(("Planista · przypomnienia", [
            row(f"{'Pilne' if item.get('severity') == 'urgent' else 'Uwaga'} · {item['text']}",
                "urgent" if item.get("severity") == "urgent" else "warning",
                "planowanie", item.get("id"))
            for item in reminders
        ]))

    messages = snapshot.get("unread_pm", [])
    if messages:
        sections.append(("Wiadomości prywatne", [
            row(f"{item.get('from') or '?'}: {item.get('subject') or '(bez tematu)'}"
                f" · {_fmt_dt(item.get('ts'))}", "message", "pm", item.get("id"))
            for item in messages
        ]))

    dispatches = snapshot.get("active_dysp", [])
    if dispatches:
        today = (snapshot.get("now") or _now_utc()).astimezone().date()
        entries = []
        for item in dispatches:
            status = str(item.get("status") or "").replace("_", " ").capitalize()
            title = item.get("tytul") or item.get("opis") or item.get("id") or "Dyspozycja"
            due = _parse_dt(item.get("termin") or item.get("deadline"))
            overdue = bool(due and due.astimezone().date() < today)
            entries.append(row(f"{'Po terminie' if overdue else status} · {title}",
                               "urgent" if overdue else "dispatch",
                               "zlecenia", item.get("id") or item.get("nr") or item.get("kod") or item.get("numer")))
        sections.append(("Dyspozycje związane z Tobą", entries))

    tasks = snapshot.get("tool_tasks", [])
    if tasks:
        sections.append(("Zadania narzędzi", [
            row(f"{item.get('tool') or '—'} · {item.get('tool_name') or 'Narzędzie'}"
                f": {item.get('task') or 'Zadanie'}", "tool", "narzedzia", item.get("tool"))
            for item in tasks
        ]))

    activity = snapshot.get("activity", [])
    if activity:
        sections.append(("Zmiany konta", [
            row(f"{_fmt_dt(item.get('ts'))} · {_short_event(item)}",
                "history", "history", str(index),
                details="To wpis historii konta, a nie odnośnik do zlecenia.")
            for index, item in enumerate(activity, 1)
        ]))
    return sections


def _center_window(win, root) -> None:
    try:
        win.update_idletasks()
        width = max(640, win.winfo_reqwidth())
        height = max(420, win.winfo_reqheight())
        root.update_idletasks()
        x = root.winfo_rootx() + max(0, (root.winfo_width() - width) // 2)
        y = root.winfo_rooty() + max(0, (root.winfo_height() - height) // 2)
        win.geometry(f"{width}x{height}+{x}+{y}")
    except Exception:
        pass


def is_own_login_summary(root, login: str) -> bool:
    key = _login_key(login)
    return root is not None and key not in _GUESTS and _login_key(
        getattr(root, "active_login", ""),
    ) == key


def reset_login_summary_session(root) -> None:
    """Nie zostawiaj poprzedniego podsumowania widocznego po zmianie sesji."""
    existing = getattr(root, "_wm_login_summary_window", None)
    if existing is not None:
        try:
            if existing.winfo_exists():
                existing.destroy()
        except Exception:
            pass
    root._wm_login_summary_window = None
    root._wm_login_summary_baseline = None
    root._wm_login_summary_shown = ""


def _read_planista_summary(root, snapshot, *, previous=None):
    """Odczytaj tylko istniejący stan; nie skanuj źródeł ani nie drukuj."""
    can_view = getattr(root, "_wm_planista_reminders_allowed", None)
    try:
        if not (callable(can_view) and can_view()):
            return
    except Exception:
        snapshot["planista_refresh_incomplete"] = True
        return

    try:
        from planista_reminders import login_reminders
        snapshot["planista_reminders"] = (
            login_reminders(read_only=True) if previous is not None else login_reminders()
        )
    except Exception:
        # Awaria rejestru nie blokuje logowania ani pozostałych podsumowań.
        import logging
        logging.getLogger(__name__).exception("Nie można odczytać przypomnień Planisty")
        snapshot["planista_refresh_incomplete"] = True
        snapshot["planista_reminders"] = (previous or {}).get("planista_reminders", [])

    sources = {}
    try:
        from planista_excel_auto_runtime import load_auto_state
        from planista_excel_dual_runtime import saved_dual_conflicts
        sources = load_auto_state()
        snapshot["planista_excel_conflicts"] = saved_dual_conflicts(
            sources.get("source_path"), sources.get("source_path_b"),
            sources.get("source_sheet"), sources.get("source_sheet_b"),
        )
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Nie można odczytać konfliktów Excel Planisty")
        snapshot["planista_refresh_incomplete"] = True
        snapshot["planista_excel_conflicts"] = (previous or {}).get("planista_excel_conflicts", [])

    try:
        snapshot["planista_excel_scan_status"] = _saved_excel_scan_status(sources)
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Nie można odczytać statusów Excel Planisty")
        snapshot["planista_refresh_incomplete"] = True
        snapshot["planista_excel_scan_status"] = (previous or {}).get("planista_excel_scan_status", [])


def show_login_summary(root, login: str, *, from_profile: bool = False) -> bool:
    """Pokaż jednym oknem podsumowanie logowania lub otwórz je ręcznie."""

    login = str(login or "").strip()
    key = _login_key(login)
    if key in _GUESTS or root is None:
        return False

    current = getattr(root, "active_login", None)
    if (from_profile or current is not None) and not is_own_login_summary(root, login):
        return False
    existing = getattr(root, "_wm_login_summary_window", None)
    if existing is not None:
        try:
            if existing.winfo_exists():
                if getattr(existing, "_wm_summary_login", "") != key:
                    reset_login_summary_session(root)
                elif from_profile:
                    refresher = getattr(existing, "_wm_refresh_summary", None)
                    if callable(refresher):
                        refresher()
                    existing.deiconify()
                    existing.lift()
                    existing.focus_set()
                    return True
        except Exception:
            root._wm_login_summary_window = None

    # Automatyczna wersja jest pojedyncza na sesję. Profil nie zmienia znacznika.
    marker = str(getattr(root, "_wm_login_summary_shown", "") or "")
    if not from_profile and marker == key:
        return False
    try:
        if from_profile:
            cached = getattr(root, "_wm_login_summary_baseline", None)
            baseline = cached[1:] if cached and cached[0] == key else None
            snapshot = build_login_summary(login, save_marker=False, baseline=baseline)
        else:
            snapshot = build_login_summary(login)
            root._wm_login_summary_shown = key
            root._wm_login_summary_baseline = (
                key, snapshot.get("previous"), snapshot.get("_previous_tool_tasks", []),
            )
            if existing is not None and existing.winfo_exists():
                return True
    except Exception:
        return False

    _read_planista_summary(root, snapshot)

    if not from_profile and not _should_show_summary(snapshot):
        return False

    try:
        import tkinter as tk
        from tkinter import ttk
        from ui_theme import ensure_theme_applied
    except Exception:
        return False

    try:
        win = tk.Toplevel(root)
        win.title("Co zmieniło się od ostatniego logowania")
        win.transient(root)
        ensure_theme_applied(win)
        win._wm_summary_login = key
        root._wm_login_summary_window = win
    except Exception:
        return False

    outer = ttk.Frame(win, style="WM.TFrame", padding=(20, 16))
    outer.pack(fill="both", expand=True)

    ttk.Label(
        outer,
        text=f"Dzień dobry, {login} — krótkie podsumowanie",
        style="WM.H1.TLabel",
    ).pack(anchor="w")

    previous = snapshot.get("previous")
    if isinstance(previous, datetime):
        since_text = "Zmiany od ostatniego logowania: " + previous.astimezone().strftime("%d-%m-%y %H:%M")
    else:
        since_text = ("Bieżące sprawy związane z Twoim kontem." if from_profile else
                      "Pierwsze podsumowanie — pokazuję bieżące sprawy związane z Twoim kontem.")
    ttk.Label(outer, text=since_text, style="WM.Muted.TLabel").pack(anchor="w", pady=(2, 12))

    stats = ttk.Frame(outer, style="WM.TFrame")
    stats.pack(fill="x", pady=(0, 10))
    stat_vars = [tk.StringVar(master=win) for _ in range(4)]
    for value in stat_vars:
        ttk.Label(stats, textvariable=value, style="WM.Card.TLabel",
                  padding=(10, 6)).pack(side="left", padx=(0, 8))
    checked = tk.StringVar(master=win)
    ttk.Label(outer, textvariable=checked, style="WM.Muted.TLabel").pack(
        anchor="w", pady=(0, 4),
    )

    from ui_theme import get_theme_color

    def color(name, fallback):
        return get_theme_color(name, fallback=fallback)

    background = color("bg", "#181a1d")
    r, g, b = win.winfo_rgb(background)
    dark = (0.2126 * r + 0.7152 * g + 0.0722 * b) < 32768
    # Status is encoded by text colour only. Keep the rest of the row in
    # the current theme, including the keyboard focus and the pressed state.
    colors = {
        "urgent": "#ff9ca2" if dark else "#9a1926",
        "warning": "#ffda79" if dark else "#795300",
        "dispatch": "#a7d5ff" if dark else "#16518a",
        "tool": "#94e4b7" if dark else "#17653e",
        "message": "#dcbaff" if dark else "#60348b",
        "history": "#e1e4e9" if dark else "#3f454e",
    }
    focus_color = "#9ca4af" if dark else "#646d78"
    scroll_area = ttk.Frame(outer, style="WM.TFrame")
    scroll_area.pack(fill="both", expand=True)
    canvas = tk.Canvas(scroll_area, background=background, borderwidth=0,
                       highlightthickness=0, width=740, height=330, takefocus=0)
    scrollbar = ttk.Scrollbar(scroll_area, command=canvas.yview)
    canvas.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right", fill="y")
    canvas.pack(side="left", fill="both", expand=True)
    card_list = ttk.Frame(canvas, style="WM.TFrame")
    content = canvas.create_window((0, 0), window=card_list, anchor="nw")
    wrap_widgets = []

    def resize(event):
        canvas.itemconfigure(content, width=event.width)
        for widget in wrap_widgets:
            widget.configure(wraplength=max(100, event.width - 34))

    def wheel(event):
        number = getattr(event, "num", 0)
        delta = getattr(event, "delta", 0)
        canvas.yview_scroll(-1 if number == 4 or delta > 0 else 1, "units")
        return "break"

    def bind_wheel(widget):
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            widget.bind(event, wheel)

    bind_wheel(canvas)
    bind_wheel(card_list)
    canvas.bind("<Configure>", resize)
    card_list.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))

    def open_entry(entry):
        from tkinter import messagebox

        if _login_key(getattr(root, "active_login", "")) != _login_key(login):
            win.destroy()
            return
        target, object_id = entry.get("target", ("", ""))
        try:
            if target == "pm":
                from services.messages_service import list_inbox, mark_read
                message = next((msg for msg in list_inbox(login)
                                if str(msg.get("id") or "") == object_id), None)
                if message is not None:
                    show_details(win, str(message.get("subject") or "Wiadomość prywatna"),
                                 f"Od: {message.get('from') or '—'} · {_fmt_dt(message.get('ts'))}",
                                 str(message.get("body") or message.get("tresc") or ""))
                    mark_read(login, object_id)
                    refresh_summary()
                    return
            elif target == "history":
                show_details(win, "Zmiana konta", entry["text"], entry.get("details", ""))
                return
            elif target in {"excel_conflict", "excel_work"}:
                can_view = getattr(root, "_wm_planista_reminders_allowed", None)
                opener = getattr(root, "_wm_open_module", None)
                if callable(can_view) and can_view() and callable(opener) and opener("planowanie"):
                    owner = getattr(root, "_wm_planista_excel_panel", None)
                    if owner is not None and owner.winfo_exists():
                        from planista_excel_dual_ui import show_excel_sources_window
                        show_excel_sources_window(
                            owner, conflict_key=object_id if target == "excel_conflict" else "",
                            show_work=target == "excel_work",
                        )
                        win.destroy()
                        return
            elif target:
                opener = getattr(root, "_wm_open_module", None)
                if callable(opener) and opener(target, object_id, exact=True):
                    win.destroy()
                    return
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Nie można otworzyć pozycji podsumowania")
        messagebox.showinfo("Podsumowanie", "Ta pozycja nie jest już dostępna.", parent=win)

    def show_details(parent, title, caption, body):
        detail = tk.Toplevel(parent)
        detail.title(title)
        detail.transient(parent)
        ensure_theme_applied(detail)
        frame = ttk.Frame(detail, padding=12, style="WM.TFrame")
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=caption, wraplength=500, style="WM.CardLabel.TLabel").pack(
            anchor="w", fill="x", pady=(0, 8),
        )
        if body:
            contents = tk.Text(frame, wrap="word", width=60, height=11)
            contents.pack(fill="both", expand=True)
            contents.insert("1.0", body)
            contents.configure(state="disabled")
        ttk.Button(frame, text="Zamknij", command=detail.destroy).pack(anchor="e", pady=(8, 0))
        detail.bind("<Escape>", lambda _e: detail.destroy())

    def keep_focused_visible(widget):
        area = canvas.bbox("all")
        if not area:
            return
        y = widget.winfo_y()
        if y < canvas.canvasy(0):
            canvas.yview_moveto(y / max(1, area[3]))
        elif y + widget.winfo_height() > canvas.canvasy(canvas.winfo_height()):
            canvas.yview_moveto((y + widget.winfo_height() - canvas.winfo_height()) / max(1, area[3]))

    last_sections = None

    def render(current):
        nonlocal last_sections
        for var, name, key_name in zip(
            stat_vars,
            ("PM nieprzeczytane", "Aktywne Dyspozycje", "Zadania narzędzi", "Zmiany konta"),
            ("unread_pm", "active_dysp", "tool_tasks", "activity"),
        ):
            var.set(f"{name}: {len(current.get(key_name) or [])}")
        if current.get("planista_refresh_incomplete"):
            checked.set("Nie udało się odczytać części danych Planisty.")
        else:
            checked.set("Widok z: " + _now_utc().astimezone().strftime("%H:%M:%S"))
        sections = summary_sections(current)
        if sections == last_sections:
            return
        last_sections = sections
        position = canvas.yview()[0]
        for widget in card_list.winfo_children():
            widget.destroy()
        wrap_widgets.clear()
        for title, entries in sections:
            heading = ttk.Label(card_list, text=title, style="WM.H1.TLabel")
            heading.pack(fill="x", pady=(7, 4))
            bind_wheel(heading)
            for entry in entries:
                fg = colors[entry["severity"]]
                options = dict(text=entry["text"], background=background, foreground=fg,
                               anchor="w", justify="left", padx=12, pady=7, wraplength=700)
                if entry.get("target"):
                    row = tk.Button(
                        card_list, **options, activebackground=background, activeforeground=fg,
                        highlightthickness=1, highlightbackground=background, highlightcolor=focus_color,
                        relief="flat", borderwidth=0, cursor="hand2", takefocus=True,
                        command=lambda item=entry: open_entry(item),
                    )
                    row.bind("<Return>", lambda _event, item=row: item.invoke())
                    row.bind("<FocusIn>", lambda _event, item=row: keep_focused_visible(item))
                else:
                    row = tk.Label(card_list, **options)
                row.pack(fill="x", pady=(0, 4))
                wrap_widgets.append(row)
                bind_wheel(row)
        if not sections:
            ttk.Label(card_list, text="Brak spraw wymagających uwagi.", style="WM.Muted.TLabel").pack(anchor="w")

        # Płótno nie zawsze zmienia szerokość przy podmianie wierszy.
        for widget in wrap_widgets:
            widget.configure(wraplength=max(100, canvas.winfo_width() - 34))
        canvas.yview_moveto(position)

    baseline = (snapshot.get("previous"), snapshot.get("_previous_tool_tasks", []))

    def refresh_summary():
        nonlocal snapshot
        if not is_own_login_summary(root, login):
            win.destroy()
            return
        try:
            fresh = build_login_summary(login, save_marker=False, baseline=baseline)
            _read_planista_summary(root, fresh, previous=snapshot)
            render(fresh)
            snapshot = fresh
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Nie można odświeżyć podsumowania")
            checked.set("Nie udało się odświeżyć. Spróbuj ponownie.")

    pending = None

    def tick():
        nonlocal pending
        pending = None
        if win.winfo_viewable():
            refresh_summary()
        if win.winfo_exists():
            pending = win.after(_REFRESH_MS, tick)

    def stop_refresh(event):
        nonlocal pending
        if event.widget is win and pending is not None:
            win.after_cancel(pending)
            pending = None

    win._wm_refresh_summary = refresh_summary
    win.bind("<F5>", lambda _event: refresh_summary(), add="+")
    win.bind("<Destroy>", stop_refresh, add="+")
    render(snapshot)
    pending = win.after(_REFRESH_MS, tick)

    footer = ttk.Frame(outer, style="WM.TFrame")
    footer.pack(fill="x", pady=(12, 0))
    ttk.Label(footer, text="Kliknij pozycję lub wybierz ją klawiszem Tab i naciśnij Enter.",
              style="WM.Muted.TLabel").pack(side="left")
    ttk.Button(footer, text="Zamknij", command=win.destroy, style="WM.Side.TButton").pack(side="right")
    ttk.Button(footer, text="Odśwież", command=refresh_summary, style="WM.Side.TButton").pack(
        side="right", padx=(0, 6),
    )

    try:
        win.bind("<Escape>", lambda _event: win.destroy())
    except Exception:
        pass
    _center_window(win, root)
    return True


__all__ = ["build_login_summary", "show_login_summary"]
