"""Read-only history dialog for a warehouse item."""
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from warehouse_item_history import history_display_values, read_item_history

_COLUMNS = {
    "date": ("Data i godzina", 145), "op": ("Operacja", 150), "qty": ("Zmiana", 90),
    "before": ("Stan przed", 90), "after": ("Stan po", 90), "user": ("Kto", 95),
    "order": ("Nr wewn. zlecenia", 140), "note": ("Szczegóły", 220),
}


def open_item_history(parent, item_id, item, *, warehouse_path: Path, orders_dir: Path,
                      show_reservations=False):
    win = tk.Toplevel(parent)
    win.title("Historia surowca")
    win.transient(parent.winfo_toplevel())
    win.geometry(f"{min(1080, win.winfo_screenwidth() - 80)}x500")
    win.minsize(630, 330)
    body = ttk.Frame(win, padding=12)
    body.pack(fill="both", expand=True)
    name = str(item.get("nazwa") or item_id)
    title = name if name == item_id else f"{name} · {item_id}"
    ttk.Label(body, text=title, font=("TkDefaultFont", 13, "bold")).pack(anchor="w", pady=(0, 6))

    notebook = ttk.Notebook(body)
    notebook.pack(fill="both", expand=True)
    trees = []
    statuses = []
    for label, reservation in (("Ruchy magazynowe", False), ("Rezerwacje", True)):
        tab = ttk.Frame(notebook, padding=6)
        notebook.add(tab, text=label)
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=1)
        columns = [key for key in _COLUMNS if not reservation or key not in {"before", "after"}]
        tree = ttk.Treeview(tab, columns=columns, show="headings", selectmode="browse")
        for key in columns:
            heading, width = _COLUMNS[key]
            tree.heading(key, text=heading)
            tree.column(key, width=width, minwidth=width, stretch=(key == "note"),
                        anchor="e" if key in {"qty", "before", "after"} else "w")
        tree.grid(row=0, column=0, sticky="nsew")
        vbar = ttk.Scrollbar(tab, orient="vertical", command=tree.yview)
        hbar = ttk.Scrollbar(tab, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=vbar.set, xscrollcommand=hbar.set)
        vbar.grid(row=0, column=1, sticky="ns")
        hbar.grid(row=1, column=0, sticky="ew")
        status = ttk.Label(tab)
        status.grid(row=2, column=0, sticky="w", pady=(6, 0))
        trees.append(tree)
        statuses.append(status)

    footer = ttk.Frame(body)
    footer.pack(fill="x", pady=(8, 0))
    notice = ttk.Label(footer, wraplength=480)
    notice.pack(side="left")

    def refresh():
        moves, reservations, warnings = read_item_history(
            item_id, warehouse_path=warehouse_path, orders_dir=orders_dir,
            default_unit=str(item.get("jednostka") or ""),
        )
        for index, (tree, data, status) in enumerate(zip(trees, (moves, reservations), statuses)):
            tree.delete(*tree.get_children())
            for row in data:
                tree.insert("", "end", values=history_display_values(row, reservation=bool(index)))
            label = "Rezerwacje nie zmieniają fizycznego stanu." if index else "— oznacza brak danych w zapisanej historii."
            status.configure(text=(f"Wpisy: {len(data)}. {label}" if data else "Brak zapisanych wpisów."))
        notice.configure(text=f"Niepełna historia: {', '.join(warnings)}" if warnings else "")

    ttk.Button(footer, text="Zamknij", command=win.destroy).pack(side="right")
    ttk.Button(footer, text="Odśwież", command=refresh).pack(side="right", padx=(0, 8))
    win.bind("<Escape>", lambda _event: win.destroy())
    refresh()
    if show_reservations:
        notebook.select(1)
    return win
