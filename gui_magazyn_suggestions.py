"""Okno porównania tylko do odczytu."""
import tkinter as tk
from tkinter import ttk

from warehouse_material_suggestions import material_suggestions


def open_material_suggestions(parent, items):
    rows = material_suggestions(items)
    win = tk.Toplevel(parent)
    win.title("Sugestie surowców")
    win.transient(parent.winfo_toplevel())
    win.geometry(f"{min(1080, win.winfo_screenwidth() - 70)}x500")
    win.minsize(630, 350)
    body = ttk.Frame(win, padding=12)
    body.pack(fill="both", expand=True)
    body.columnconfigure(0, weight=1)
    body.rowconfigure(2, weight=1)
    ttk.Label(body, text="Możliwe duplikaty i nazwy do sprawdzenia",
              font=("TkDefaultFont", 13, "bold")).grid(row=0, column=0, sticky="w")
    ttk.Label(body, text=f"Porównano surowce niezależnie od filtrów. Pary do sprawdzenia: {len(rows)}."
              if rows else "Nie znaleziono kart z tą samą nazwą lub z tym samym rodzajem i wymiarem."
              ).grid(row=1, column=0, sticky="w", pady=(5, 8))
    tree = ttk.Treeview(body, columns=("hint", "a", "b", "why"), show="headings", selectmode="browse")
    for col, label, width in (
        ("hint", "Sugestia", 140), ("a", "Karta A", 245), ("b", "Karta B", 245), ("why", "Dlaczego", 365),
    ):
        tree.heading(col, text=label)
        tree.column(col, width=width, minwidth=width, stretch=col == "why")
    def short(card_id, values):
        return " · ".join(filter(None, (card_id, values[0], values[2])))
    for index, (hint, a, values_a, b, values_b, why) in enumerate(rows):
        tree.insert("", "end", iid=str(index), values=(hint, short(a, values_a), short(b, values_b), why))
    tree.grid(row=2, column=0, sticky="nsew")
    vs = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
    hs = ttk.Scrollbar(body, orient="horizontal", command=tree.xview)
    vs.grid(row=2, column=1, sticky="ns")
    hs.grid(row=3, column=0, sticky="ew")
    tree.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
    info = ttk.Label(body, justify="left", text="Zaznacz parę, żeby porównać obie karty.")
    info.grid(row=4, column=0, sticky="ew", pady=(8, 0))

    def show_pair(_event=None):
        selection = tree.selection()
        if not selection:
            return
        _hint, a, values_a, b, values_b, _why = rows[int(selection[0])]
        def detail(material_id, values):
            name, kind, size, unit, length, grade, coating = (v or "—" for v in values)
            return f"{material_id} · {name}\n{kind} | {size} | jedn.: {unit} | sztanga [mm]: {length} | gat.: {grade} | powł.: {coating}"
        info.configure(text=detail(a, values_a) + "\n" + detail(b, values_b))

    tree.bind("<<TreeviewSelect>>", show_pair)
    info.bind("<Configure>", lambda event: info.configure(wraplength=max(280, event.width)))
    footer = ttk.Frame(body)
    footer.grid(row=5, column=0, sticky="ew", pady=(8, 0))
    ttk.Label(footer, text="Tylko podgląd. Nie zmienia nazw, kart ani stanów.").pack(side="left")
    ttk.Button(footer, text="Zamknij", command=win.destroy).pack(side="right")
    win.bind("<Escape>", lambda _event: win.destroy())
    return win
