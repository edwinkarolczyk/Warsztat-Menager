"""Widoki dat zlecenia i statystyk produktu, bez zmian danych wejściowych."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

import planista_production_timing as timing


def _time(dt):
    return dt.strftime("%d.%m.%Y %H:%M") if dt else "Brak zapisu"


def _table(parent, columns, records, *, height=8):
    frame = ttk.Frame(parent)
    frame.pack(fill="both", expand=True, pady=(4, 8))
    tree = ttk.Treeview(frame, columns=tuple(range(len(columns))), show="headings", height=height)
    vertical = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=vertical.set)
    vertical.pack(side="right", fill="y")
    tree.pack(side="left", fill="both", expand=True)
    for i, (name, width) in enumerate(columns):
        tree.heading(i, text=name)
        tree.column(i, width=width, minwidth=60, stretch=i == len(columns) - 1)
    for record in records:
        tree.insert("", "end", values=record)
    return tree


def load_samples(code, version):
    import zlecenia_logika as ZL
    return timing.samples(ZL.list_zlecenia(), code, version)


def product_statistics_dialog(parent, code, version):
    stats = timing.product_statistics(load_samples(code, version))
    dialog = tk.Toplevel(parent)
    dialog.title(f"Statystyki realizacji · {code} · wersja {version}")
    dialog.transient(parent.winfo_toplevel())
    dialog.geometry("800x350")
    body = ttk.Frame(dialog, padding=12)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text="Mediana dla zakończonych zleceń tej wersji, bez lokalnych zmian składu.").pack(anchor="w")
    ttk.Label(body, text=("Dni pon.–pt. z pominięciem świąt, z przerwami w realizacji; nie są to roboczogodziny. "
                          "Szacunki nie wpływają na podpowiedź terminu startu."),
              wraplength=750, justify="left").pack(anchor="w", pady=4)
    if stats:
        _table(body, (("Ilość [szt.]", 87), ("Zleceń", 66), ("Realizacja [dni]", 120),
                      ("Czekanie [dni]", 136), ("Jak mierzono start", 250)), (
            (f"{qty:g}", count, f"{days:g}", f"{wait:g}" if wait is not None else "—",
             "Zapisany start" if exact else "Szacunek od pierwszego postępu")
            for qty, exact, count, days, wait in stats
        ))
    else:
        ttk.Label(body, text="Na razie brak zakończonych zleceń z kompletem dat.").pack(anchor="w", pady=16)
    ttk.Button(body, text="Zamknij", command=dialog.destroy).pack(anchor="e")


def confirm_order_start(panel, order, parent):
    """Jawny start, używany w Ogólnych i w Historii realizacji."""
    late = timing.first_progress(order) or timing.has_operation_progress(order) or timing.number(order.get("wykonano"))
    prompt = ("Zapisano już wykonanie. Zapisać teraz ręczny znacznik startu? "
              "Nie zastąpi on daty pierwszej operacji w statystykach." if late else
              "Zapisać aktualną godzinę jako start i zmienić status na „W trakcie”?")
    if not messagebox.askyesno("Rozpocznij produkcję", prompt, parent=parent, default="no"):
        return False
    try:
        timing.mark_start(order["id"], who=panel.login or "system")
    except (OSError, ValueError, RuntimeError) as exc:
        messagebox.showerror("Rozpocznij produkcję", str(exc), parent=parent)
        return False
    return True


def show_order_history(panel, *, order_id=None, parent=None, on_start=None):
    import zlecenia_logika as ZL
    from planista_print_history import print_events

    parent = parent or panel.root
    selected = panel._selected() if order_id is None and len(panel.tree.selection()) == 1 else None
    oid = str(order_id or (selected or {}).get("id") or "")
    if not oid:
        messagebox.showinfo("Historia realizacji", "Wybierz jedno zlecenie.", parent=panel)
        return
    try:
        order = ZL._read_json(ZL._order_path(oid))
    except (OSError, ValueError) as exc:
        messagebox.showerror("Historia realizacji", str(exc), parent=panel)
        return
    dialog = tk.Toplevel(parent)
    dialog.title(f"Historia realizacji · zlecenie {oid}")
    dialog.transient(parent)
    dialog.geometry("760x530")
    body = ttk.Frame(dialog, padding=12)
    body.pack(fill="both", expand=True)
    other_grab = dialog.grab_current()
    if other_grab and other_grab != dialog:
        dialog.grab_set()

    def close():
        dialog.destroy()
        if other_grab and other_grab.winfo_exists():
            other_grab.grab_set()

    dialog.protocol("WM_DELETE_WINDOW", close)
    try:
        prints = print_events(oid)
        message = "Wysłanie do druku nie potwierdza wydruku na papierze."
    except (RuntimeError, ValueError, OSError):
        prints = []
        message = "Nie udało się odczytać rejestru wysłania do druku."
    grid = ttk.Frame(body)
    grid.pack(fill="x")
    for idx, (caption, dt) in enumerate(timing.milestones(order, prints)):
        ttk.Label(grid, text=caption).grid(row=idx, column=0, sticky="w", padx=(0, 20), pady=1)
        ttk.Label(grid, text=_time(dt)).grid(row=idx, column=1, sticky="w", pady=1)
    ttk.Label(body, text=message, wraplength=650).pack(anchor="w", pady=(6, 6))
    def interval(a, b):
        if not a or not b or b < a:
            return None
        minutes = int((b - a).total_seconds() // 60)
        days, left = divmod(minutes, 24 * 60)
        hours, mins = divmod(left, 60)
        return f"{days} d {hours} h" if days else f"{hours} h {mins} min"

    created, sent = (dt for _, dt in timing.milestones(order, prints)[:2])
    start = timing.timestamp(order.get("production_started_at"))
    end = timing.finished_time(order)
    elapsed = (
        ("do wysłania", interval(created, sent)),
        ("do startu od wysłania", interval(sent, start)),
        ("od startu do końca", interval(start, end)),
    )
    summary = " · ".join(f"{title}: {time}" for title, time in elapsed if time)
    if summary:
        ttk.Label(body, text=summary, justify="left", wraplength=650).pack(anchor="w", pady=(0, 7))
    if timing.can_start(order):
        def start():
            if not confirm_order_start(panel, order, dialog):
                return
            close()
            panel.refresh()
            if on_start:
                on_start()
            show_order_history(panel, order_id=oid, parent=parent, on_start=on_start)
        ttk.Button(body, text="Rozpocznij produkcję", command=start).pack(anchor="w", pady=(0, 7))
    ttk.Label(body, text="Zarejestrowany postęp i zmiany statusu").pack(anchor="w")
    entries = [event for event in (order.get("historia") or ())
               if isinstance(event, dict) and timing.history_is_relevant(event)]
    _table(body, (("Data i godzina", 143), ("Kto", 110), ("Zdarzenie", 420)), (
        (_time(timing.timestamp(ev.get("kiedy"))), ev.get("kto", ""), ev.get("co", ""))
        for ev in reversed(entries)
    ))
    ttk.Button(body, text="Zamknij", command=close).pack(anchor="e")
