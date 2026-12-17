"""Podgląd zapisanych etapów zlecenia. Nie wykonuje żadnej akcji produkcyjnej."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from planista_production_timing import deadline, finished_time, first_progress, history_is_relevant, number, timestamp

_EPS = 1e-9


def _n(value):
    return number(value) or 0.0


def _operation_row(part, component, step, *, later=False, paused=False):
    qty, done = _n(step.get("do_wykonania")), _n(step.get("wykonano"))
    if qty <= _EPS:
        return None
    if done + _EPS >= qty:
        status = "Wykonana"
    elif later:
        status = "Czeka na wcześniejszą partię"
    elif paused:
        status = "Wstrzymana"
    elif _n(step.get("mozna_dodac")) > _EPS:
        status = "Częściowo wykonana" if done else "Do wykonania"
    else:
        status = "Czeka na poprzednią operację"
    return (part, component, str(step.get("nazwa") or "—"), f"{done:g} / {qty:g}", status)


def order_stage(order):
    """Etap wynika z zapisanych ilości i tej samej kolejności partii co w WM/WMM."""
    from planista_batch_progress import batch_progress_rows, first_incomplete_part
    from planista_order_parts import order_parts_for_mobile
    from planista_semi_progress_runtime import proposed_product_completion, semi_progress_rows
    from planista_unit_progress import _whole_rows

    state = str(order.get("status") or "").strip().casefold()
    paused = state in {"wstrzymane", "do akceptacji", "anulowane", "anulowany"}
    qty, finished = _n(order.get("ilosc")), _n(order.get("wykonano"))
    actual_done = qty > 0 and finished + _EPS >= qty
    parts, rows = [], []
    first = None
    has_conflict = False
    model_error = False
    sets = None
    need_make = False
    try:
        parts = order_parts_for_mobile(order)
        semis = semi_progress_rows(order)
        labels = {row["kod"]: row["nazwa"] for row in semis}
        need_make = any(_n(row.get("pozostalo")) > _EPS for row in semis)
        proposal = proposed_product_completion(order)
        if proposal.get("available"):
            sets = _n(proposal.get("complete_sets"))
        if parts:
            progress = batch_progress_rows(order, parts=parts)
            first = first_incomplete_part(order, rows=progress)
            for part in parts:
                n = part["numer"]
                later = first is not None and n > first
                for code, detail in progress.get(n, {}).items():
                    name = labels.get(code, code)
                    if problem := detail.get("blokada_operacji"):
                        has_conflict = True
                        rows.append((str(n), name, str(problem), "—", "Sprawdź dane"))
                    for operation in detail["operacje"]:
                        if row := _operation_row(str(n), name, operation, later=later, paused=paused):
                            rows.append(row)
        elif order.get("partie") or order.get("postep_operacji_partii"):
            has_conflict = True
            rows.append(("—", "—", "Brak poprawnego planu partii", "—", "Sprawdź dane"))
        else:
            for code, name in labels.items():
                for step in _whole_rows(order, code):
                    if row := _operation_row("—", name, step, paused=paused):
                        rows.append(row)
    except (OSError, ValueError, TypeError, RuntimeError, KeyError, IndexError, AttributeError):
        model_error = True

    if state in {"anulowane", "anulowany"}:
        stage = "Anulowane"
    elif state == "do akceptacji":
        stage = "Czeka na akceptację"
    elif state == "wstrzymane":
        stage = "Produkcja wstrzymana"
    elif actual_done:
        stage = "Zgłoszono wykonanie całości"
    elif state in {"zakończone", "zakończony", "zakonczone", "zamknięte"}:
        stage = "Zamknięte w WM · sprawdź zgłoszoną ilość"
    elif model_error:
        stage = "Nie udało się odczytać szczegółów operacji"
    elif has_conflict:
        stage = "Plan partii wymaga sprawdzenia"
    elif first is not None:
        stage = f"Operacje półproduktów · pierwsza nieukończona partia {first}/{len(parts)}"
    elif any(row[4] != "Wykonana" for row in rows) or need_make:
        stage = "Do wykonania półprodukty"
    elif sets is not None and qty > 0 and sets >= qty:
        stage = "Komplety gotowe · brakuje zgłoszenia wyrobów"
    elif finished > 0:
        stage = "Część wyrobów zgłoszona jako wykonana"
    elif order.get("production_started_at") or first_progress(order):
        stage = "Zapisano start lub postęp · czeka na zgłoszenie wyrobów"
    elif state in {"w trakcie", "w przygotowaniu"}:
        stage = "W trakcie / przygotowaniu · bez zapisanego startu"
    else:
        stage = "Brak zapisanego startu produkcji"

    # Niewykonana operacja nie znaczy, że ktoś właśnie przy niej pracuje.
    upcoming = []
    if not (paused or actual_done or has_conflict or model_error
            or state in {"zakończone", "zakończony", "zakonczone", "zamknięte"}):
        for part, component, operation, progress, status in rows:
            if status in {"Do wykonania", "Częściowo wykonana"}:
                context = f"Partia {part} · " if part != "—" else ""
                upcoming.append(f"{context}{operation} · {component} ({progress})")
    shortages = sum(isinstance(row, dict) and _n(row.get("brakuje")) > _EPS for row in order.get("braki") or ())
    last = max((dt for ev in (order.get("historia") or ())
                if isinstance(ev, dict) and history_is_relevant(ev)
                and (dt := timestamp(ev.get("kiedy"))) is not None), default=None)
    return {
        "stage": stage, "qty": qty, "finished": finished, "sets": sets,
        "parts": len(parts), "first": first, "operations": rows, "upcoming": upcoming,
        "shortages": shortages, "last": last, "model_error": model_error,
        "start": timestamp(order.get("production_started_at")), "end": finished_time(order),
        "due": deadline(order.get("termin")),
    }


def _dt(value):
    return f"{value:%d.%m.%Y %H:%M}" if value else "brak zapisu"


def show_order_stage(parent, order, *, product_name, edit):
    data = order_stage(order)
    dialog = tk.Toplevel(parent)
    oid = str(order.get("id") or "")
    internal = str(order.get("zlec_wew") or "").strip()
    dialog.title(f"Postęp zlecenia {oid}")
    reference = parent.winfo_toplevel()
    dialog.transient(reference)
    w = min(800, max(500, dialog.winfo_screenwidth() - 90))
    h = min(545, max(390, dialog.winfo_screenheight() - 120))
    dialog.geometry(f"{w}x{h}")
    dialog.minsize(min(550, w), min(390, h))

    body = ttk.Frame(dialog, padding=14)
    body.pack(fill="both", expand=True)
    label = f"WEW {internal}  ·  WM {oid}" if internal else f"Zlecenie WM {oid}"
    ttk.Label(body, text=label, font=("Segoe UI", 13, "bold")).pack(anchor="w")
    ttk.Label(body, text=product_name or str(order.get("produkt") or "—")).pack(anchor="w", pady=(1, 7))
    ttk.Label(body, text=data["stage"], font=("Segoe UI", 11, "bold"),
              wraplength=w - 48, justify="left").pack(anchor="w", pady=(0, 4))
    qty, done = data["qty"], data["finished"]
    progress = min(100, 100 * done / qty) if qty else 0
    line = f"Gotowe wyroby: {done:g} / {qty:g} szt. ({progress:.0f}%)" if qty else f"Gotowe wyroby: {done:g} szt. · brak ilości planu"
    if data["sets"] is not None:
        line += f"  ·  Komplety półproduktów: {data['sets']:g}"
    ttk.Label(body, text=line, wraplength=w - 48).pack(anchor="w")
    if qty:
        ttk.Progressbar(body, orient="horizontal", mode="determinate", value=progress).pack(fill="x", pady=(3, 5))
    due = f"{data['due']:%d.%m.%Y}" if data["due"] else "brak terminu"
    label = f"Termin: {due}  ·  Start: {_dt(data['start'])}  ·  Ostatni zapis: {_dt(data['last'])}"
    ttk.Label(body, text=label, wraplength=w - 48, justify="left").pack(anchor="w")
    notes = []
    if data["end"]:
        notes.append(f"Zgłoszono koniec: {_dt(data['end'])}")
    if data["shortages"]:
        notes.append(f"Pozycje z zapisanym brakiem materiału: {data['shortages']}")
    if data["upcoming"]:
        notes.append("Następne do wykonania: " + data["upcoming"][0])
    if notes:
        ttk.Label(body, text="\n".join(notes), wraplength=w - 48, justify="left").pack(anchor="w", pady=(3, 2))

    buttons = ttk.Frame(body)
    buttons.pack(side="bottom", fill="x", pady=(8, 0))

    def open_editor():
        dialog.destroy()
        edit()

    ttk.Button(buttons, text="Edytuj zlecenie", command=open_editor).pack(side="right", padx=(6, 0))
    ttk.Button(buttons, text="Zamknij", command=dialog.destroy).pack(side="right")
    if data["operations"]:
        table_area = ttk.Frame(body)
        table_area.pack(fill="both", expand=True, pady=(7, 0))
        tree = ttk.Treeview(table_area, columns=("part", "component", "op", "count", "state"),
                            show="headings", height=5, selectmode="none")
        scroll = ttk.Scrollbar(table_area, orient="vertical", command=tree.yview)
        scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        tree.configure(yscrollcommand=scroll.set)
        for key, title, size in (("part", "Partia", 53), ("component", "Półprodukt", 130),
                                 ("op", "Operacja", 220), ("count", "Szt.", 90), ("state", "Postęp", 190)):
            tree.heading(key, text=title)
            tree.column(key, width=size, minwidth=44, stretch=key in {"component", "op", "state"})
        for row in data["operations"]:
            tree.insert("", "end", values=row)
    elif not data["model_error"]:
        ttk.Label(body, text="Brak szczegółów operacji w zapisanym planie.").pack(anchor="w", pady=8)
    dialog.bind("<Escape>", lambda _event: dialog.destroy())
    dialog.grab_set()
    return dialog
