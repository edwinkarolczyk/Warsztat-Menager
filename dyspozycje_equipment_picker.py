"""Jawny wybór całego sprzętu albo jednego aktywnego wpisu źródłowego."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
import json
import logging
import tkinter as tk
from tkinter import font, ttk
import unicodedata

from dyspozycje_exact_source import (
    SourceEntry, _object_key, entry_choices, machine_entries, tool_entries,
)

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class EquipmentChoice:
    id: str
    label: str
    entries: tuple[SourceEntry, ...] = ()
    source_text_color: str = ""


@dataclass(frozen=True)
class _ToolEntries:
    entries: tuple[SourceEntry, ...]
    color: str


def _tool_dashboard_color(doc):
    from narzedzia_ui.list_panel import TOOL_PROGRESS_ROW_COLORS, _progress_tag, _tool_progress_pct

    return TOOL_PROGRESS_ROW_COLORS[_progress_tag(_tool_progress_pct(doc))]


def _entry_date(value):
    text = str(value or "").strip()
    try:
        date = datetime.fromisoformat(text)
    except ValueError:
        return text
    mask = "%d.%m.%Y %H:%M" if len(text) > 10 else "%d.%m.%Y"
    return date.strftime(mask)


def _search_key(value):
    clean = unicodedata.normalize("NFKD", str(value).casefold().replace("ł", "l"))
    return "".join(char for char in clean if not unicodedata.combining(char))


def _catalog(typ):
    if typ == "maszyna":
        from _maszyny_dyspozycje_core import _machine_id
        from gui_maszyny import load_machines_rows

        return load_machines_rows(), _machine_id, machine_entries

    from gui_narzedzia import (
        _as_tool_dict, _external_find_tool_path, _external_get_tool_id,
        _external_load_tools_rows, _norm_tasks,
    )

    def read_tool(row):
        path = _external_find_tool_path(row)
        doc = row
        if path:
            with open(path, encoding="utf-8-sig") as handle:
                raw = json.load(handle)
            if isinstance(raw, dict):
                raw = next((raw[key] for key in ("narzedzie", "tool")
                            if isinstance(raw.get(key), dict)), raw)
            doc = _as_tool_dict(raw)
        if isinstance(doc.get("zadania"), str):
            doc = {**doc, "zadania": _norm_tasks(doc["zadania"])}
        return _ToolEntries(tuple(tool_entries(doc)), _tool_dashboard_color(doc))

    return _external_load_tools_rows(), _external_get_tool_id, read_tool


def build_equipment_choices(typ, choices):
    """Wczytaj katalog raz; nie zgaduj źródła, gdy identyfikator jest niejednoznaczny."""
    if typ not in {"maszyna", "narzedzie"}:
        return [], False
    wanted = {str(object_id).strip(): str(label) for object_id, label in choices
              if object_id is not None and str(object_id).strip()}
    result = []
    index = defaultdict(list)
    read = None
    limited = False
    try:
        if wanted:
            rows, identify, read = _catalog(typ)
            for row in rows:
                if isinstance(row, Mapping):
                    index[_object_key(identify(row))].append(row)
    except Exception:
        _LOG.exception("Nie można wczytać katalogu sprzętu")
        limited = True
        read = None

    for object_id, label in wanted.items():
        matches = index.get(_object_key(object_id), ())
        entries = ()
        source_text_color = ""
        if len(matches) == 1 and read is not None:
            try:
                source = read(matches[0])
                if isinstance(source, _ToolEntries):
                    source_text_color, source = source.color, source.entries
                entries = tuple(entry for entry in source if entry.active)
            except Exception:
                _LOG.exception("Nie można wczytać wpisów sprzętu %s", object_id)
                limited = True
        else:
            limited = True
        result.append(EquipmentChoice(object_id, label, entries, source_text_color))
    result.sort(key=lambda choice: not choice.entries)
    return result, limited


def filter_equipment_choices(choices, query):
    """Zachowaj pozycję nadrzędną przy dopasowaniu wpisu i wymagaj wszystkich słów."""
    terms = _search_key(query).split()

    def matches(text):
        value = _search_key(text)
        return all(term in value for term in terms)

    for choice in choices:
        heading = f"{choice.id} {_object_key(choice.id)} {choice.label}"
        if matches(heading):
            yield choice, choice.entries
            continue
        hits = tuple(entry for entry in choice.entries if matches(
            f"{heading} {entry.title} {entry.when} {entry.status} {entry.details} {entry.id}"))
        if hits:
            yield choice, hits


def _entry_colors(typ):
    try:
        if typ == "maszyna":
            from gui_maszyny_legacy import MACHINE_STATUS_COLORS
            return {"machine_review": MACHINE_STATUS_COLORS.get("alert"),
                    "machine_cycle": MACHINE_STATUS_COLORS.get("alert"),
                    "machine_failure": MACHINE_STATUS_COLORS.get("warn")}
        from narzedzia_ui.editor_variant_runtime import _palette, _status_color
        return {"tool_task": _status_color("w toku", _palette())}
    except Exception:
        _LOG.debug("Nie można odczytać kolorów modułu sprzętu", exc_info=True)
        return {}


def open_equipment_picker(parent, *, typ, choices, query, selected_id, callback):
    """Callback(object_id, SourceEntry lub None) tylko po świadomym zatwierdzeniu."""
    win = tk.Toplevel(parent)
    win.title("Wybierz maszynę" if typ == "maszyna" else "Wybierz narzędzie")
    win.transient(parent)
    win.geometry("780x470")
    win.minsize(480, 330)
    previous_grab = parent.grab_current()
    win.grab_set()

    def close():
        win.destroy()
        if previous_grab is not None and previous_grab.winfo_exists():
            previous_grab.grab_set()

    _build_equipment_picker(win, typ=typ, choices=choices, query=query,
                            selected_id=selected_id, callback=callback, close=close)
    return win


def embed_equipment_picker(parent, *, typ, choices, query, selected_id, callback, selection_callback=None):
    """To samo drzewko i kolory, bez dodatkowego okna oraz potwierdzania wyboru w nim."""
    return _build_equipment_picker(parent, typ=typ, choices=choices, query=query,
                                   selected_id=selected_id, callback=callback, selection_callback=selection_callback)


def _build_equipment_picker(win, *, typ, choices, query, selected_id, callback, close=None, selection_callback=None):
    multi = selection_callback is not None
    choices, limited = build_equipment_choices(typ, choices)
    win.columnconfigure(0, weight=1)
    win.rowconfigure(2, weight=1)
    ttk.Label(win, text="Szukaj po nazwie, numerze lub opisie wpisu.").grid(
        row=0, column=0, padx=12, pady=(10, 4), sticky="w")
    value = tk.StringVar(win, value=query or "")
    search = ttk.Entry(win, textvariable=value)
    search.grid(row=1, column=0, padx=12, pady=(0, 8), sticky="ew")
    panel = ttk.Frame(win)
    panel.grid(row=2, column=0, padx=12, sticky="nsew")
    panel.columnconfigure(0, weight=1)
    panel.rowconfigure(0, weight=1)
    tree = ttk.Treeview(panel, columns=("data", "stan"), style="WM.Treeview",
                        selectmode="extended" if multi else "browse")
    tree.grid(row=0, column=0, sticky="nsew")
    for col, label, width, minimum, stretch in (
        ("#0", "Sprzęt / konkretny wpis", 480, 240, True),
        ("data", "Data", 145, 90, False), ("stan", "Status", 148, 100, False),
    ):
        tree.heading(col, text=label)
        tree.column(col, width=width, minwidth=minimum, stretch=stretch)
    scroll = ttk.Scrollbar(panel, orient="vertical", command=tree.yview)
    scroll.grid(row=0, column=1, sticky="ns")
    horizontal = ttk.Scrollbar(panel, orient="horizontal", command=tree.xview)
    horizontal.grid(row=1, column=0, sticky="ew")
    tree.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
    bold = font.nametofont("TkDefaultFont", root=win).copy()
    bold.configure(weight="bold")
    tree._equipment_bold_font = bold  # Tk stores the font name, not a Python reference.
    tree.tag_configure("active", font=bold)
    for kind, color in _entry_colors(typ).items():
        if color:
            tree.tag_configure(kind, foreground=color)

    banner = tk.StringVar(win)
    ttk.Label(win, textvariable=banner).grid(row=3, column=0, padx=12, pady=4, sticky="w")
    if limited:
        ttk.Label(win, text="Nie udało się potwierdzić wpisów dla części sprzętu.").grid(
            row=4, column=0, padx=12, pady=4, sticky="w")
    actions = ttk.Frame(win)
    actions.grid(row=5, column=0, padx=12, pady=(0, 10), sticky="ew")
    keys = {}

    def targets():
        chosen = set(tree.selection())
        return tuple(target for iid, target in keys.items() if iid in chosen)

    def selected():
        chosen = tree.selection()
        focus = tree.focus()
        return keys.get(focus if focus in chosen else chosen[0]) if chosen else None

    def identity(target):
        object_id, entry = target
        return object_id, (entry.kind, entry.id) if entry else None

    def advance(_event=None):
        target = selected()
        if target:
            if close is not None:
                close()
            callback(*target)
        return "break"

    def toggle(_event=None):
        target = selected()
        if close is not None:
            button.configure(state="normal" if target else "disabled")
        if not target:
            caption = "Wybierz sprzęt lub jeden z jego aktywnych wpisów."
        elif multi and len(targets()) > 1:
            caption = f"Zaznaczono: {len(targets())}. Każda pozycja to osobna dyspozycja."
        elif target[1] is None:
            caption = "Zakres: cały sprzęt, bez powiązania z wpisem."
        else:
            caption = "Zakres: konkretny wpis źródłowy."
        banner.set(caption)

    if close is not None:
        ttk.Button(actions, text="Anuluj", command=close).pack(side="right", padx=(0, 8))
        button = ttk.Button(actions, text="Wybierz zakres", command=advance, state="disabled")
        button.pack(side="right")
    # Wspiera identyfikator sprzętu oraz opcjonalny klucz dokładnego wpisu przy ponownym otwarciu.
    current = (str(selected_id or ""), None)
    if isinstance(selected_id, tuple) and len(selected_id) == 2:
        current = selected_id

    applied = [current]
    first_draw = True

    def redraw(*_args):
        nonlocal first_draw
        old_targets = targets()
        previous = selected()
        preferred = identity(previous) if previous else current if first_draw or not multi else None
        wanted = {identity(target) for target in old_targets}
        if (first_draw or (not multi and not old_targets)) and current[0]:
            wanted.add(current)
        first_draw = False
        tree.delete(*tree.get_children())
        keys.clear()
        hits = []
        hit = None
        for choice, entries in filter_equipment_choices(choices, value.get()):
            count = len(choice.entries)
            kinds = {entry.kind for entry in choice.entries}
            lead = next((kind for kind in ("machine_failure", "machine_review", "machine_cycle", "tool_task")
                         if kind in kinds), None)
            if choice.source_text_color:
                lead = "source_" + choice.source_text_color
                tree.tag_configure(lead, foreground=choice.source_text_color)
            node = tree.insert("", "end", text=choice.label, open=bool(entries),
                               values=("", f"Aktywne: {count}" if count else ""),
                               tags=("active", lead) if lead else ("active",) if count else ())
            keys[node] = (choice.id, None)
            if (choice.id, None) in wanted:
                hits.append(node)
            if preferred == (choice.id, None):
                hit = node
            for label, entry in entry_choices(entries).items():
                distinction = label[len(entry.label):] if label.startswith(entry.label) else ""
                leaf = tree.insert(node, "end", text=entry.title + distinction,
                                   values=(_entry_date(entry.when), entry.status),
                                   tags=("active", lead if choice.source_text_color else entry.kind))
                keys[leaf] = (choice.id, entry)
                if (choice.id, (entry.kind, entry.id)) in wanted:
                    hits.append(leaf)
                if preferred == (choice.id, (entry.kind, entry.id)):
                    hit = leaf
        if hits:
            tree.selection_set(hits)
            hit = hit or hits[0]
            tree.focus(hit)
            tree.see(hit)
        if multi:
            selection_changed()
        else:
            toggle()
        if not keys:
            banner.set("Brak wyników. Spróbuj podać fragment nazwy lub numeru.")

    def selection_changed(_event=None):
        toggle()
        if multi:
            selection_callback(targets())
        if close is None:
            target = selected()
            ref = identity(target) if target else None
            if ref != applied[0]:
                applied[0] = ref
                if target:
                    callback(*target)
                elif multi:
                    callback("", None)

    value.trace_add("write", redraw)
    tree.bind("<<TreeviewSelect>>", selection_changed)
    if multi:
        # Zmiana fokusu wśród zaznaczonych wierszy powinna przełączać podgląd zdjęcia.
        tree.bind("<ButtonRelease-1>", selection_changed, add="+")
        tree.bind("<KeyRelease>", selection_changed, add="+")
    if close is not None:
        tree.bind("<Return>", advance)
        win.bind("<Escape>", lambda _event: close())
        win.protocol("WM_DELETE_WINDOW", close)
    redraw()
    search.focus_set()
    return search
