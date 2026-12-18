"""Wybór półproduktów, układu A4 i kopii. Druk nie dotyka historii kart."""
from __future__ import annotations

from collections import Counter
import os
from pathlib import Path
from queue import Empty, Queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from planista_semi_labels import LAYOUTS, MAX_LABELS, expand_copies, label_rows, prepare_semi_labels_pdf


def _open_pdf(path):
    if os.name == "nt":
        os.startfile(str(path))
    else:
        import webbrowser
        if not webbrowser.open(Path(path).resolve().as_uri()):
            raise RuntimeError("Nie udało się otworzyć przeglądarki PDF.")


def open_semi_labels(owner, order_ids, *, parent=None):
    import zlecenia_logika as ZL

    def load():
        return label_rows(ZL._read_json(ZL._order_path(oid)) for oid in order_ids)

    title = "Etykiety półproduktów A4"
    try:
        rows = load()
        if not rows:
            raise ValueError("Wybrane zlecenia nie mają półproduktów w zapisanym planie.")
    except (OSError, ValueError, TypeError) as exc:
        messagebox.showwarning(title, str(exc), parent=parent or owner)
        return
    window = tk.Toplevel(parent or owner)
    window.title(title)
    window.transient(parent or owner.winfo_toplevel())
    window.geometry(f"{min(980, window.winfo_screenwidth()-40)}x{min(620, window.winfo_screenheight()-90)}")
    window.rowconfigure(2, weight=1)
    window.columnconfigure(0, weight=1)
    controls = ttk.Frame(window, padding=(12, 12, 12, 4))
    controls.grid(row=0, column=0, sticky="ew")
    mode = tk.StringVar(window, value=next(iter(LAYOUTS)))
    ttk.Label(controls, text="Układ").pack(side="left", padx=(0, 7))
    layout = ttk.Combobox(controls, state="readonly", textvariable=mode, values=tuple(LAYOUTS), width=25)
    layout.pack(side="left")
    search = tk.StringVar(window)
    ttk.Label(controls, text="Szukaj").pack(side="left", padx=(16, 7))
    ttk.Entry(controls, textvariable=search).pack(side="left", fill="x", expand=True)
    ttk.Label(window, text="Kliknij w kolumnę Kopie, żeby włączyć albo pominąć pozycję. Pola poniżej ustawiają kopie dla zaznaczonych.",
              padding=(12, 3), wraplength=740).grid(row=1, column=0, sticky="w")
    body = ttk.Frame(window, padding=(12, 4))
    body.grid(row=2, column=0, sticky="nsew")
    body.rowconfigure(0, weight=1)
    body.columnconfigure(0, weight=1)
    cols = ("copies", "order", "part", "code", "name", "product", "qty")
    tree = ttk.Treeview(body, columns=cols, show="headings", selectmode="extended")
    for col, label, width in zip(cols, ("Kopie", "Zlecenie wew. / WM", "Partia", "Kod", "Półprodukt", "Produkt końcowy", "Szt. w planie"),
                                 (60, 125, 85, 82, 195, 190, 85)):
        tree.heading(col, text=label)
        tree.column(col, width=width, minwidth=115 if col in {"name", "product"} else width,
                    stretch=col in {"name", "product"}, anchor="e" if col in {"copies", "qty"} else "w")
    tree.grid(row=0, column=0, sticky="nsew")
    scrollbar = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
    scrollbar.grid(row=0, column=1, sticky="ns")
    xscroll = ttk.Scrollbar(body, orient="horizontal", command=tree.xview)
    xscroll.grid(row=1, column=0, sticky="ew")
    tree.configure(yscrollcommand=scrollbar.set, xscrollcommand=xscroll.set)

    by_iid = {str(i): row for i, row in enumerate(rows)}
    copies = Counter()
    bottom = ttk.Frame(window, padding=(12, 6, 12, 10))
    bottom.grid(row=3, column=0, sticky="ew")
    values = ttk.Frame(bottom)
    values.pack(fill="x")
    btns = ttk.Frame(bottom)
    btns.pack(fill="x", pady=(8, 0))
    amount = tk.StringVar(window, value="1")
    ttk.Label(values, text="Kopie dla zaznaczonych").pack(side="left")
    ttk.Spinbox(values, textvariable=amount, from_=0, to=MAX_LABELS, width=5).pack(side="left", padx=6)
    count_text = tk.StringVar(window)
    ttk.Label(btns, textvariable=count_text).pack(side="left")
    active = False

    def selected_count():
        return sum(copies.values())

    def update_count(*_args):
        cols_count, row_count, *_ = LAYOUTS[mode.get()]
        size = cols_count * row_count
        n = selected_count()
        count_text.set(f"Etykiety: {n}   |   Arkusze A4: {(n+size-1)//size}")
        for button in (preview, print_btn):
            button.configure(state="normal" if 0 < n <= MAX_LABELS and not active else "disabled")

    def render(*_args):
        selected = set(tree.selection())
        tree.delete(*tree.get_children())
        term = search.get().strip().casefold()
        for iid, row in by_iid.items():
            shown = f"{row.internal} / {row.order_id}" if row.internal else f"WM {row.order_id}"
            if term and term not in " ".join((shown, row.name, row.code, row.part_text, row.product_name, row.product_code)).casefold():
                continue
            product = row.product_caption
            tree.insert("", "end", iid=iid, values=(copies[row.key], shown, row.part_text, row.code, row.name, product,
                                                    f"{row.qty:g}".replace(".", ",")))
            if iid in selected:
                tree.selection_add(iid)
        update_count()

    def change_copy(iid, value):
        row = by_iid[iid]
        copies[row.key] = value
        tree.set(iid, "copies", str(value))

    def click(event):
        iid = tree.identify_row(event.y)
        if tree.identify_column(event.x) == "#1" and iid:
            change_copy(iid, 0 if copies[by_iid[iid].key] else 1)
            update_count()
            return "break"
        return None

    def set_selected():
        ids = tree.selection()
        if not ids:
            messagebox.showinfo(title, "Najpierw zaznacz wiersze z półproduktami.", parent=window)
            return
        try:
            n = int(amount.get())
            if not 0 <= n <= MAX_LABELS:
                raise ValueError
        except ValueError:
            messagebox.showwarning(title, "Wpisz poprawną liczbę kopii. Zero pomija pozycję.", parent=window)
            return
        for iid in ids:
            change_copy(iid, n)
        update_count()

    def set_all(n):
        for row in rows:
            copies[row.key] = n
        render()

    def launch(send):
        nonlocal active
        if active or getattr(owner, "_print_job_active", False):
            messagebox.showwarning(title, "Poczekaj na zakończenie poprzedniego przygotowania PDF lub wydruku.", parent=window)
            return
        try:
            selected = expand_copies(rows, copies)
            if not selected:
                return
            fresh = {row.key: row for row in load()}
            if any(fresh.get(row.key) != row for row in selected):
                raise ValueError("Wybrane pozycje w planie zmieniły się. Zamknij okno i otwórz etykiety ponownie.")
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showwarning(title, str(exc), parent=window)
            return
        if send and not messagebox.askyesno(title, f"Wysłać {len(selected)} etykiet do domyślnej drukarki?",
                                            parent=window, default=messagebox.NO):
            return
        chosen_layout = mode.get()
        active = True
        owner._print_job_active = True
        update_count()
        count_text.set("Przygotowywanie PDF…")
        result = Queue()

        def run():
            path = None
            try:
                path = prepare_semi_labels_pdf(selected, chosen_layout)
                if send:
                    from planista_batch_print_runtime import _print_one_pdf
                    # Keep dimensions of cut frames even when the driver would otherwise fit to page.
                    _print_one_pdf(path, no_scale=True)
                result.put((path, None))
            except Exception as exc:
                result.put((path, exc))

        def poll():
            nonlocal active
            try:
                path, error = result.get_nowait()
            except Empty:
                window.after(70, poll)
                return
            owner._print_job_active = False
            active = False
            update_count()
            if error:
                messagebox.showerror(title, f"{error}" + (f"\nPDF zapisany: {path}" if path else ""), parent=window)
            elif send:
                messagebox.showinfo(title, f"Wysłano {len(selected)} etykiet do drukarki.", parent=window)
            else:
                try:
                    _open_pdf(path)
                except (OSError, RuntimeError) as exc:
                    messagebox.showwarning(title, f"PDF zapisano: {path}\n{exc}", parent=window)

        threading.Thread(target=run, daemon=True).start()
        window.after(70, poll)

    def close():
        if not active:
            window.destroy()

    window.bind("<Destroy>", lambda event: setattr(owner, "_print_job_active", False)
                if event.widget is window and active else None, add="+")
    ttk.Button(values, text="Ustaw", command=set_selected).pack(side="left", padx=(0, 9))
    ttk.Button(values, text="Wszystkie po 1", command=lambda: set_all(1)).pack(side="left", padx=(0, 5))
    ttk.Button(values, text="Wyczyść", command=lambda: set_all(0)).pack(side="left")
    ttk.Button(btns, text="Zamknij", command=close).pack(side="right")
    print_btn = ttk.Button(btns, text="Drukuj etykiety", command=lambda: launch(True))
    print_btn.pack(side="right", padx=(0, 7))
    preview = ttk.Button(btns, text="Podgląd PDF", command=lambda: launch(False))
    preview.pack(side="right", padx=(0, 7))
    tree.bind("<Button-1>", click, add="+")
    mode.trace_add("write", update_count)
    search.trace_add("write", render)
    window.protocol("WM_DELETE_WINDOW", close)
    if len(rows) == 1:
        copies[rows[0].key] = 1
    render()
    if parent is not None:
        previous = parent.grab_current()

        def restore_parent_grab(event):
            if event.widget is window and previous is not None:
                try:
                    if previous.winfo_exists():
                        previous.grab_set()
                except tk.TclError:
                    pass

        window.bind("<Destroy>", restore_parent_grab, add="+")
        window.update_idletasks()
        window.grab_set()
