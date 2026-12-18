"""Podgląd zapisanych odwołań do konkretnego oznaczenia produktu WM."""
from datetime import datetime
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from planista_excel_match import STATUS_FOUND, excel_mapping_key


def _text(value):
    return "" if value is None else str(value).strip()


def _same_symbol(left, right):
    return bool(_text(left)) and _text(left).casefold() == _text(right).casefold()


def collect_usage(symbol, orders, mappings, excel_rows):
    """Oddziel aktywne powiązania ręczne od pozycji ostatniego zapisanego odczytu."""
    linked_orders = [
        order for order in orders
        if isinstance(order, dict) and _same_symbol(order.get("produkt"), symbol)
    ]
    linked_orders.sort(key=lambda order: (
        bool(order.get("archiwum")), _text(order.get("termin")) or "9999",
        _text(order.get("id")),
    ))
    manual = []
    observed = []
    for key, record in mappings.items():
        if isinstance(record, dict):
            if record.get("blocked") is True or not _same_symbol(record.get("wm_symbol"), symbol):
                continue
            manual.append((_text(record.get("excel_opis")) or key, _text(record.get("saved_at"))))
        elif _same_symbol(record, symbol):
            manual.append((key, ""))
    manual.sort(key=lambda entry: entry[0].casefold())

    for row in excel_rows:
        if not isinstance(row, dict) or row.get("match_status") != STATUS_FOUND:
            continue
        description = _text(row.get("produkt"))
        if not _same_symbol(row.get("wm_symbol"), symbol):
            continue
        manual_record = mappings.get(excel_mapping_key(description))
        if isinstance(manual_record, dict):
            if manual_record.get("blocked") is True or not _same_symbol(
                manual_record.get("wm_symbol"), symbol,
            ):
                continue
        elif manual_record is not None and not _same_symbol(manual_record, symbol):
            continue
        observed.append(row)
    observed.sort(key=lambda row: (
        _text(row.get("nr_zlec")), _text(row.get("produkt")).casefold(),
        _text(row.get("source_row_original") or row.get("source_row")),
    ))
    return linked_orders, manual, observed


def _saved_excel_analysis():
    from planista_excel_auto_runtime import load_auto_state
    from planista_excel_changes import load_plan_snapshot
    from planista_excel_dual_runtime import load_dual_state

    settings = load_auto_state()
    if settings.get("source_path_b"):
        state = load_dual_state()
        sources = state.get("sources") or {}
        for label, key in (("A", "source_path"), ("B", "source_path_b")):
            saved = sources.get(label) or {}
            configured = _text(settings.get(key))
            if not configured or _text(saved.get("path")) != str(Path(configured).expanduser().resolve()):
                return [], "Brak zapisanego odczytu dla aktualnie ustawionych źródeł A+B."
            if saved.get("status") != "OK":
                return [], "Ostatni odczyt A+B jest niepełny."
        checks = [entry for entry in state.get("history") or []
                  if isinstance(entry, dict) and entry.get("event") == "Kontrola źródeł"]
        last = _text(checks[-1].get("at")) if checks else ""
        return state.get("merged_rows") or [], "Ostatni zapisany odczyt Excel A+B" + _when(last)
    snapshot = load_plan_snapshot()
    if snapshot is None:
        return [], "Brak zapisanego odczytu Excela."
    source_name = _text(snapshot.get("source_name")) or "Excel"
    return snapshot["rows"], f"Ostatni zapisany odczyt: {source_name}" + _when(snapshot.get("analyzed_at"))


def _when(value):
    raw = _text(value)
    try:
        stamp = datetime.fromisoformat(raw)
    except ValueError:
        return ""
    if stamp.tzinfo is not None:
        stamp = stamp.astimezone()
    return f" • {stamp:%d.%m.%Y %H:%M}"


def _read_orders(data_dir):
    """Czytaj ten sam katalog co lista WM, lecz nie zakładaj katalogów przy podglądzie."""
    records = []
    skipped = 0
    for path in sorted((Path(data_dir) / "zlecenia").glob("*.json")):
        if path.name.startswith("_"):
            continue
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            skipped += 1
            continue
        if not isinstance(row, dict):
            skipped += 1
            continue
        records.append(row)
    return records, skipped


def _table(parent, columns, rows, empty):
    if not rows:
        ttk.Label(parent, text=empty, wraplength=660).pack(anchor="w", pady=6)
        return
    frame = ttk.Frame(parent)
    frame.pack(fill="both", expand=True)
    tree = ttk.Treeview(frame, columns=tuple(c[0] for c in columns), show="headings", height=5)
    ybar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    xbar = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
    frame.rowconfigure(0, weight=1)
    frame.columnconfigure(0, weight=1)
    tree.grid(row=0, column=0, sticky="nsew")
    ybar.grid(row=0, column=1, sticky="ns")
    xbar.grid(row=1, column=0, sticky="ew")
    for title, width, stretch in columns:
        tree.heading(title, text=title)
        tree.column(title, width=width, minwidth=width, anchor="w", stretch=stretch)
    for row in rows:
        tree.insert("", "end", values=row)


def show_product_usage(parent, symbol, name, data_dir):
    """Otwórz okno tylko do odczytu, bez ponownego importowania arkuszy."""
    from planista_excel_mappings import load_manual_mappings
    from ui_theme import ensure_theme_applied

    old = getattr(parent, "_wm_product_usage", None)
    if old is not None and old.winfo_exists():
        old.destroy()
    order_rows, unread = _read_orders(data_dir)
    try:
        mappings = load_manual_mappings()
        mapping_error = ""
    except RuntimeError:
        mappings = {}
        mapping_error = "Nie udało się odczytać ręcznych powiązań."
    try:
        excel_rows, analysis_label = _saved_excel_analysis()
    except Exception:
        excel_rows, analysis_label = [], "Nie udało się odczytać zapisanej analizy Excela."
    if mapping_error:
        excel_rows = []
        analysis_label = "Bez ręcznych powiązań nie można potwierdzić zapisanych dopasowań."
    orders, manual, observed = collect_usage(symbol, order_rows, mappings, excel_rows)

    win = tk.Toplevel(parent)
    parent._wm_product_usage = win
    win.title("Gdzie użyto? • " + symbol)
    win.transient(parent.winfo_toplevel())
    win.geometry("860x520")
    ensure_theme_applied(win)
    body = ttk.Frame(win, padding=12)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text=f"{symbol}  |  {name}", wraplength=800, font=("Arial", 11, "bold")).pack(anchor="w")
    ttk.Label(body, text="Tylko podgląd. Nie zmienia kart, zleceń ani pliku Excel.").pack(anchor="w", pady=(2, 8))
    ttk.Button(body, text="Zamknij", command=win.destroy).pack(side="bottom", anchor="e", pady=(8, 0))
    notebook = ttk.Notebook(body)
    notebook.pack(fill="both", expand=True)
    work = ttk.Frame(notebook, padding=8)
    excel = ttk.Frame(notebook, padding=8)
    notebook.add(work, text=f"Zlecenia ({len(orders)})")
    notebook.add(excel, text="Excel")
    if unread:
        ttk.Label(work, text=f"Nie odczytano {unread} plików zleceń. Lista może być niepełna.").pack(anchor="w")
    _table(work, (("Nr wew.", 125, True), ("Nr WM", 80, False), ("Wersja", 75, False),
                  ("Ilość", 62, False), ("Termin", 100, False), ("Status", 145, True), ("Archiwum", 82, False)),
           [(_text(row.get("zlec_wew")), _text(row.get("id")), _text(row.get("version")) or "—",
             _text(row.get("ilosc")), _text(row.get("termin")), _text(row.get("status")),
             "Tak" if row.get("archiwum") else "") for row in orders],
           "Nie znaleziono zapisanych zleceń dla tego oznaczenia.")

    ttk.Label(excel, text=f"Zapamiętane ręczne powiązania ({len(manual)})", wraplength=720).pack(anchor="w")
    _table(excel, (("Pełny opis w Excelu", 470, True), ("Zapisano", 150, False)),
           [(desc, _when(saved_at).removeprefix(" • ")) for desc, saved_at in manual],
           mapping_error or "Brak zapisanych ręcznych powiązań.")
    ttk.Label(excel, text=f"{analysis_label} ({len(observed)})", wraplength=720).pack(anchor="w", pady=(10, 0))
    _table(excel, (("Nr zlecenia", 100, False), ("Opis w Excelu", 330, True),
                   ("Ilość", 55, False), ("Źródło", 62, False), ("Wiersz", 62, False)),
           [(_text(row.get("nr_zlec")), _text(row.get("produkt")), _text(row.get("ilosc")),
             _text(row.get("source_tag")) or "Excel",
             _text(row.get("source_row_original") or row.get("source_row"))) for row in observed],
           "W zapisanym odczycie nie ma dopasowanych pozycji dla tego oznaczenia.")
    win.bind("<Escape>", lambda _event: win.destroy())
    return win
