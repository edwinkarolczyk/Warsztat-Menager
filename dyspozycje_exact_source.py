"""Tożsamość i odczyt konkretnego wpisu, niezależnie od tytułu Dyspozycji."""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
import json

_TYPE_FOR_KIND = {
    "tool_task": "narzedzie",
    "machine_review": "maszyna",
    "machine_cycle": "maszyna",
    "machine_failure": "maszyna",
}


def _text(value):
    return str(value or "").strip()


def _object_key(value):
    value = _text(value).casefold()
    if value.isascii() and value.isdigit():
        return value.lstrip("0") or "0"
    return value


def _fingerprint(*parts):
    return "legacy-" + sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:24]


def source_link(record):
    typ = _text(record.get("typ_dyspozycji"))
    meta = record.get("meta")
    if not isinstance(meta, dict):
        return None
    ref = meta.get("source_entry")
    if isinstance(ref, dict):
        kind = ref.get("kind")
        if isinstance(kind, str) and _text(ref.get("id")) and _TYPE_FOR_KIND.get(kind) == typ:
            return {**ref, "id": _text(ref["id"])}
    # Starsze automatyczne dyspozycje już reprezentują dany miesiąc cyklu.
    if typ == "maszyna" and meta.get("auto_source") == "machine_cycle_review":
        try:
            month = date(int(meta["cycle_year"]), int(meta["cycle_month"]), 1)
        except (ValueError, KeyError, TypeError):
            return None
        return {"kind": "machine_cycle", "id": month.strftime("%Y-%m"), "label": "Przegląd cykliczny"}
    return None


def source_key(record):
    ref = source_link(record)
    object_id = _object_key(record.get("obiekt_id"))
    if ref and object_id:
        return ref["kind"], object_id, _text(ref["id"])
    return None


@dataclass(frozen=True)
class SourceEntry:
    kind: str
    id: str
    title: str
    when: str = ""
    status: str = ""
    details: str = ""
    active: bool = True
    cycle_meta: dict | None = None

    @property
    def label(self):
        return " · ".join(part for part in (self.title, self.when) if part)

    def metadata(self):
        return {"kind": self.kind, "id": self.id, "label": self.label}


def tool_entries(doc):
    from wm_tools_helpers import is_pending_task

    tasks = doc.get("zadania") or doc.get("tasks") or []
    if not isinstance(tasks, list):
        return []
    entries = []
    for task in tasks:
        if not isinstance(task, dict):
            continue
        title = _text(task.get("tytul") or task.get("title") or task.get("text"))
        if not title:
            continue
        added = _text(task.get("date_added") or task.get("created_at") or task.get("ts_added"))
        key = _text(task.get("id") or task.get("task_id")) or _fingerprint("tool", added, title)
        status = _text(task.get("state") or task.get("status")).casefold()
        active = is_pending_task(task) and not task.get("archived") and status not in {
            "done", "zrobione", "completed", "zamknieta", "archived", "anulowane",
        }
        entries.append(SourceEntry(
            "tool_task", key, f"Zadanie: {title}", added,
            "Do wykonania" if active else "Zakończone / archiwalne",
            _text(task.get("opis") or task.get("description") or task.get("uwagi")),
            active,
        ))
    return _unambiguous(entries)


def machine_entries(machine):
    import gui_maszyny_legacy as gui
    from _maszyny_dyspozycje_core import _build_cycle_spec

    entries = []
    for row in gui._combined_machine_review_entries(deepcopy(machine)):
        day = _text(row.get("date"))
        typ = _text(row.get("type")) or "Przegląd / serwis"
        status = gui._review_status_key(row.get("status"))
        active = status not in {gui.REVIEW_STATUS_DONE, gui.REVIEW_STATUS_CANCELLED}
        state_label = {
            gui.REVIEW_STATUS_PLANNED: "Planowany",
            gui.REVIEW_STATUS_DONE: "Wykonany",
            gui.REVIEW_STATUS_CANCELLED: "Anulowany",
        }.get(status, "W trakcie")
        details = _text(row.get("description") or row.get("result_note"))
        if _text(row.get("source")).casefold() == gui.REVIEW_SOURCE_CYCLE:
            due = gui._review_date(day)
            if due is None:
                continue
            key = due.strftime("%Y-%m")
            cycle_meta = _build_cycle_spec(machine, planned=due, review_type=typ)["meta"]
            entries.append(SourceEntry("machine_cycle", key, f"Przegląd cykliczny: {typ}",
                                       day, state_label, details, active, cycle_meta))
        else:
            key = _text(row.get("id")) or _fingerprint("review", day, typ)
            entries.append(SourceEntry("machine_review", key, f"Przegląd / serwis: {typ}",
                                       day, state_label, details, active))

    history = machine.get("status_history")
    for row in [machine.get("status_current"), *(history if isinstance(history, list) else [])]:
        if not isinstance(row, dict) or gui._normalize_machine_status(row.get("status")) != "warn":
            continue
        when = _text(row.get("started_at"))
        if not when:
            continue  # bez daty wpisu nie można powiązać jednoznacznie
        note = _text(row.get("note"))
        heading = note.splitlines()[0][:95] if note else "bez opisu"
        active = not _text(row.get("ended_at"))
        details = note
        if row.get("close_note") and row["close_note"] != note:
            details += f"\nZakończenie: {row['close_note']}"
        entries.append(SourceEntry("machine_failure", when, f"Awaria: {heading}", when,
                                   "Aktualna" if active else "Historyczna", details.strip(), active))
    return _unambiguous(entries)


def _unambiguous(entries):
    counts = Counter((entry.kind, entry.id) for entry in entries)
    return [entry for entry in entries if counts[entry.kind, entry.id] == 1]


def load_exact_entries(typ, object_id, *, active_only=True):
    if not _text(object_id):
        return []
    if typ == "narzedzie":
        from gui_narzedzia import _as_tool_dict, _external_find_tool_by_id, _external_find_tool_path, _norm_tasks

        row = _external_find_tool_by_id(object_id)
        if not row:
            return []
        path = _external_find_tool_path(row)
        doc = row
        if path:
            with open(path, encoding="utf-8-sig") as handle:
                raw = json.load(handle)
            if isinstance(raw, dict):
                raw = next((raw[key] for key in ("narzedzie", "tool") if isinstance(raw.get(key), dict)), raw)
            doc = _as_tool_dict(raw)
        if isinstance(doc.get("zadania"), str):
            doc = {**doc, "zadania": _norm_tasks(doc["zadania"])}
        entries = tool_entries(doc)
    elif typ == "maszyna":
        from _maszyny_dyspozycje_core import _machine_id
        from gui_maszyny import load_machines_rows

        rows = [row for row in load_machines_rows() if isinstance(row, dict)]
        matches = [row for row in rows if _object_key(_machine_id(row)) == _object_key(object_id)]
        entries = machine_entries(matches[0]) if len(matches) == 1 else []
    else:
        return []
    return [entry for entry in entries if not active_only or entry.active]


def entry_choices(entries):
    counts = Counter(entry.label for entry in entries)
    out = {}
    for entry in entries:
        label = entry.label
        if counts[label] > 1:
            label += f" [{entry.kind}:{entry.id}]"
        out[label] = entry
    return out


def resolve_entry(record):
    ref = source_link(record)
    if ref is None:
        return None
    for entry in load_exact_entries(record["typ_dyspozycji"], record.get("obiekt_id"), active_only=False):
        if entry.kind == ref["kind"] and entry.id == ref["id"]:
            return entry
    return None


def show_exact_entry(root, record, entry):
    from tkinter import ttk
    import tkinter as tk

    window = tk.Toplevel(root)
    window.title("Powiązany wpis dyspozycji")
    window.transient(root)
    content = ttk.Frame(window, padding=16)
    content.pack(fill="both", expand=True)
    label = "Narzędzie" if entry.kind == "tool_task" else "Maszyna"
    header = f"{label} {record['obiekt_id']} · Dyspozycja {record['id']}"
    ttk.Label(content, text=header, wraplength=560).pack(anchor="w", pady=(0, 6))
    ttk.Label(content, text=entry.title, font=("Segoe UI", 13, "bold"), wraplength=560).pack(anchor="w")
    ttk.Label(content, text=" · ".join(filter(None, (entry.when, entry.status)))).pack(anchor="w", pady=(4, 8))
    if entry.details:
        details = tk.Text(content, height=8, width=65, wrap="word")
        details.insert("1.0", entry.details)
        details.configure(state="disabled")
        details.pack(fill="both", expand=True, pady=(0, 10))
    ttk.Button(content, text="Zamknij", command=window.destroy).pack(anchor="e")
    window.bind("<Escape>", lambda _event: window.destroy())
    window.focus_set()
    return window
