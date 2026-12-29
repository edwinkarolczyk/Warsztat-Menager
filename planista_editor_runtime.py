# WM-VERSION: 0.1
# Plik: planista_editor_runtime.py
# version: 1.6
# 1.6: edycja rodzaju bez wymiaru zachowuje dotychczasowe dane surowców.
# 1.5: stała lista wszystkich operacji technologicznych i postępu dla wybranego półproduktu.
# 1.4: zachowaj osobny pasek wydruków A4 i dwuklik historii.
# 1.3: edytor rodzajów surowców obsługuje tryb „Ilość oczek”.
# 1.2: opcja kontrolowanej nadprodukcji przy dodawaniu i edycji zlecenia.
# 1.1: jeden edytor zlecenia po dwukliku: dane, realizacja, półprodukty, zapotrzebowanie, druk i usuwanie.
"""Dodawanie/edycja zleceń oraz edycja słowników Planisty."""
from __future__ import annotations

import tkinter as tk
from datetime import date
from tkinter import messagebox, ttk


def _fmt(value) -> str:
    try:
        number = float(value or 0)
    except Exception:
        return str(value or "")
    return str(int(number)) if number.is_integer() else f"{number:g}"


def _install_order_editor() -> None:
    import gui_planista_panel as GPP
    import zlecenia_logika as ZL
    import zlecenia_progress as ZP
    from planista_order_parts import parse_parts, saved_parts, split_evenly
    from ui_context_help import SearchableCombobox, add_help_button
    from planista_catalog_draft import CatalogDraft
    from planista_production_timing import (
        can_start, first_progress, production_status, recommendation, samples, timestamp, uses_catalog_timing,
    )
    from planista_production_timing_ui import confirm_order_start, show_order_history

    Panel = GPP.PlanistaPanel
    old_build = Panel._build_orders
    if getattr(old_build, "_wm_order_editor", False):
        return

    def product_values():
        rows = []
        for rec in ZL.list_produkty():
            code = str(rec.get("kod") or "").strip()
            if not code:
                continue
            name = str(rec.get("nazwa") or code).strip()
            display = f"{name}  [{code}]"
            rows.append((display, rec))
        return rows

    def parts_fields(parent, row, qty):
        values = tk.StringVar(master=parent)
        count = tk.StringVar(master=parent, value="2")
        group = ttk.LabelFrame(parent, text="Partie produkcyjne (opcjonalnie)", padding=6)
        group.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(8, 2))
        controls = ttk.Frame(group)
        controls.pack(fill="x")
        ttk.Label(controls, text="Liczba partii:").pack(side="left")
        ttk.Spinbox(controls, from_=2, to=100, textvariable=count, width=5).pack(side="left", padx=5)

        def divide():
            try:
                parts = split_evenly(qty.get().replace(",", "."), count.get())
            except ValueError as exc:
                messagebox.showerror("Partie", str(exc), parent=parent)
                return
            values.set("; ".join(str(part) for part in parts))

        ttk.Button(controls, text="Rozdziel równo", command=divide).pack(side="left")
        ttk.Button(controls, text="Usuń podział", command=lambda: values.set("")).pack(side="left", padx=6)
        ttk.Label(group, text="Ilości kolejnych partii, np. 120; 130; 120; 130").pack(anchor="w", pady=(4, 0))
        ttk.Entry(group, textvariable=values).pack(fill="x")
        return values, count

    def add_order(self):
        rows = product_values()
        if not rows:
            messagebox.showinfo("Planista", "Najpierw dodaj produkt w zakładce Produkty.", parent=self)
            return
        by_display = {display: rec for display, rec in rows}

        dlg = tk.Toplevel(self.root)
        dlg.title("Dodaj zlecenie")
        dlg.transient(self.root)
        dlg.grab_set()
        frm = ttk.Frame(dlg, padding=12)
        frm.pack(fill="both", expand=True)

        product = tk.StringVar()
        qty = tk.StringVar(value="1")
        term = tk.StringVar(value=date.today().strftime("%d-%m-%y"))
        cut = tk.StringVar(value=_fmt(ZL.DEFAULT_CUT_MM))
        internal = tk.StringVar()
        notes = tk.StringVar()
        reserve = tk.BooleanVar(value=True)
        allow_overproduction = tk.BooleanVar(value=False)

        labels = (
            ("Produkt", 0),
            ("Ilość", 1),
            ("Termin", 2),
            ("Rzaz [mm]", 3),
            ("Zlecenie wewnętrzne", 4),
            ("Uwagi", 5),
        )
        for text, row in labels:
            ttk.Label(frm, text=text).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=3)

        combo = SearchableCombobox(frm, textvariable=product, state="normal")
        combo.set_values([display for display, _ in rows])
        combo.grid(row=0, column=1, sticky="ew", pady=3)
        add_help_button(frm, "Wybierz produkt z kartoteki Produkty. Zlecenie zapisze aktualną wersję produktu i na jej podstawie policzy półprodukty oraz surowce.", row=0, column=2, padx=(4, 0))
        ttk.Entry(frm, textvariable=qty).grid(row=1, column=1, sticky="ew", pady=3)
        add_help_button(frm, "Podaj liczbę sztuk produktu do wykonania. Planista automatycznie wyliczy zapotrzebowanie wynikające z BOM.", row=1, column=2, padx=(4, 0))
        tk.Entry(frm, textvariable=term, state="readonly", readonlybackground="#2e7d32", fg="white", justify="center").grid(row=2, column=1, sticky="ew", pady=3)
        ttk.Button(frm, text="📅", command=lambda: GPP._open_date_calendar(dlg, term), width=3).grid(row=2, column=2, sticky="w", padx=(4, 0))
        ttk.Entry(frm, textvariable=cut).grid(row=3, column=1, sticky="ew", pady=3)
        add_help_button(frm, "Rzaz jest doliczany do materiału dla każdej wykonywanej sztuki półproduktu liniowego.", row=3, column=2, padx=(4, 0))
        ttk.Entry(frm, textvariable=internal).grid(row=4, column=1, sticky="ew", pady=3)
        ttk.Entry(frm, textvariable=notes).grid(row=5, column=1, sticky="ew", pady=3)
        ttk.Checkbutton(frm, text="Rezerwuj dostępny materiał", variable=reserve).grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 3))
        add_help_button(frm, "Po zapisaniu WM zarezerwuje dostępne półprodukty i surowce dla tego zlecenia. Braki pozostaną widoczne jako zapotrzebowanie.", row=6, column=2, padx=(4, 0))
        ttk.Checkbutton(
            frm,
            text="Zezwól na nadprodukcję (Magazyn po potwierdzeniu)",
            variable=allow_overproduction,
        ).grid(row=7, column=0, columnspan=2, sticky="w", pady=3)
        add_help_button(
            frm,
            "Pozwala zgłosić dodatkowe sztuki. Nadwyżka półproduktu czeka na osobne potwierdzenie przekazania do Magazynu.",
            row=7,
            column=2,
            padx=(4, 0),
        )

        part_values, _part_count = parts_fields(frm, 8, qty)

        suggestion = tk.StringVar(master=dlg)
        ttk.Label(frm, textvariable=suggestion, justify="left", wraplength=470).grid(
            row=9, column=0, columnspan=3, sticky="w", pady=(6, 0))
        timing_rows = None
        timing_cache = {}

        def update_start_hint(*_args):
            nonlocal timing_rows
            rec = by_display.get(product.get().strip())
            if not rec:
                suggestion.set("")
                return
            code = str(rec.get("kod") or "")
            if code not in timing_cache:
                if timing_rows is None:
                    timing_rows = ZL.list_zlecenia()
                try:
                    import bom
                    version = bom.get_produkt(code).get("version")
                except (OSError, KeyError, TypeError, ValueError):
                    version = None
                timing_cache[code] = samples(timing_rows, code, version)
            suggestion.set(recommendation(timing_cache[code], qty.get(), term.get()))

        for field in (product, qty, term):
            field.trace_add("write", update_start_hint)


        def save():
            rec = by_display.get(product.get().strip())
            if not rec:
                messagebox.showerror("Dodaj zlecenie", "Wybierz produkt z listy.", parent=dlg)
                return
            try:
                qty_value = float(qty.get().replace(",", "."))
                cut_value = float(cut.get().replace(",", "."))
                if qty_value <= 0:
                    raise ValueError("Ilość musi być większa od zera.")
                if cut_value < 0:
                    raise ValueError("Rzaz nie może być ujemny.")
                ZL.create_zlecenie(
                    str(rec.get("kod")),
                    qty_value,
                    uwagi=notes.get().strip(),
                    autor=self.login or "system",
                    zlec_wew=internal.get().strip() or None,
                    reserve=bool(reserve.get()),
                    version=rec.get("version"),
                    termin=GPP._iso_date(term.get()),
                    rzaz_mm=cut_value,
                    allow_overproduction=bool(allow_overproduction.get()),
                    partie=parse_parts(qty_value, part_values.get()),
                )
            except Exception as exc:
                messagebox.showerror("Dodaj zlecenie", str(exc), parent=dlg)
                return
            dlg.destroy()
            self.refresh()

        buttons = ttk.Frame(frm)
        buttons.grid(row=10, column=0, columnspan=3, sticky="e", pady=(10, 0))
        def close_new_order():
            if draft.confirm_discard():
                dlg.destroy()

        ttk.Button(buttons, text="Anuluj", command=close_new_order).pack(side="right")
        submit = ttk.Button(buttons, text="Dodaj zlecenie", command=save)
        submit.pack(side="right", padx=(0, 6))
        editable = (product, qty, term, cut, internal, notes, reserve, allow_overproduction, part_values)
        draft = CatalogDraft(submit, lambda: tuple(var.get() for var in editable))
        draft.watch(*editable)
        dlg._wm_confirm_order_draft = draft.confirm_discard
        dlg.protocol("WM_DELETE_WINDOW", close_new_order)
        frm.columnconfigure(1, weight=1)

    def edit_order(self, *, order=None, open_materials=False):
        order = self._selected() if order is None else order
        if not order:
            messagebox.showinfo("Planista", "Wybierz zlecenie do edycji.", parent=self)
            return

        dlg = tk.Toplevel(self.root)
        dlg.title(f"Edycja zlecenia {order.get('id')}")
        dlg.transient(self.root)
        dlg.geometry("1120x720")
        dlg.minsize(900, 600)
        dlg.grab_set()

        modern = bool(getattr(self.root, "_wm_planista_modern", True))
        dlg._wm_planista_modern = modern
        modern_style = ttk.Style(dlg) if modern else None
        if modern:
            # Named styles are local to the Planista editor's widgets and do
            # not switch the application's ttk theme.
            surface, stripe = "#17191c", "#212427"
            ink, muted, accent = "#f4f4f5", "#c2c6cd", "#ff9ca6"
            modern_style.configure("WM.PlanEdit.TFrame", background=surface)
            modern_style.configure("WM.PlanEdit.Band.TFrame", background=stripe)
            modern_style.configure("WM.PlanEdit.Title.TLabel", background=surface,
                                   foreground=ink, font=("Segoe UI", 17, "bold"))
            modern_style.configure("WM.PlanEdit.Subtitle.TLabel", background=surface,
                                   foreground=muted)
            modern_style.configure("WM.PlanEdit.Band.TLabel", background=stripe,
                                   foreground=muted)
            modern_style.configure("WM.PlanEdit.Metric.TLabel", background=stripe,
                                   foreground=ink, font=("Segoe UI", 16, "bold"))
            modern_style.configure("WM.PlanEdit.AccentMetric.TLabel", background=stripe,
                                   foreground=accent, font=("Segoe UI", 16, "bold"))
            modern_style.configure("WM.PlanEdit.TNotebook", borderwidth=0, padding=0,
                                   background=surface, tabmargins=(0, 0, 0, 0))
            modern_style.configure("WM.PlanEdit.TNotebook.Tab", padding=(16, 7),
                                   borderwidth=0, background=stripe, foreground=muted)
            modern_style.map("WM.PlanEdit.TNotebook.Tab",
                             background=[("selected", surface), ("active", "#30343a")],
                             foreground=[("selected", "#ff9ca6"), ("active", ink)])
            modern_style.configure("WM.PlanEdit.Sub.TNotebook", borderwidth=0, padding=0,
                                   background=surface, tabmargins=(0, 0, 0, 0))
            modern_style.configure("WM.PlanEdit.Sub.TNotebook.Tab", padding=(12, 4),
                                   borderwidth=0, background=stripe, foreground=muted)
            modern_style.map("WM.PlanEdit.Sub.TNotebook.Tab",
                             background=[("selected", surface), ("active", "#30343a")],
                             foreground=[("selected", "#ff9ca6"), ("active", ink)])
            card = ttk.Frame(dlg, padding=(18, 12, 18, 10), style="WM.PlanEdit.TFrame")
            card.pack(fill="both", expand=True)
        else:
            # Wizualna karta z zaokrąglonym obrysem. Zewnętrzna ramka okna pozostaje
            # systemowa; zaokrąglenie dotyczy właściwego edytora WM.
            canvas = tk.Canvas(dlg, bg="#111418", highlightthickness=0, bd=0)
            canvas.pack(fill="both", expand=True)
            card = tk.Frame(canvas, bg="#1b1f24", bd=0, highlightthickness=0)
            card_window = canvas.create_window(28, 28, anchor="nw", window=card)
            card_shape = {"id": None}

            def redraw_card(_event=None):
                width = max(160, canvas.winfo_width())
                height = max(160, canvas.winfo_height())
                x1, y1, x2, y2 = 16, 16, width - 16, height - 16
                radius = 18
                points = (
                    x1 + radius, y1, x2 - radius, y1, x2, y1,
                    x2, y1 + radius, x2, y2 - radius, x2, y2,
                    x2 - radius, y2, x1 + radius, y2, x1, y2,
                    x1, y2 - radius, x1, y1 + radius, x1, y1,
                )
                if card_shape["id"] is None:
                    card_shape["id"] = canvas.create_polygon(
                        points,
                        smooth=True,
                        splinesteps=24,
                        fill="#1b1f24",
                        outline="#3a414b",
                        width=1,
                    )
                    canvas.tag_lower(card_shape["id"])
                else:
                    canvas.coords(card_shape["id"], *points)
                canvas.coords(card_window, 28, 28)
                canvas.itemconfigure(
                    card_window,
                    width=max(80, width - 56),
                    height=max(80, height - 56),
                )

            canvas.bind("<Configure>", redraw_card)
        card.grid_rowconfigure(1, weight=1)
        card.grid_columnconfigure(0, weight=1)

        header = ttk.Frame(card, **({"style": "WM.PlanEdit.TFrame"} if modern else {}))
        header.grid(row=0, column=0, sticky="ew", padx=0 if modern else 10,
                    pady=(0, 8) if modern else (8, 10))
        title_var = tk.StringVar()
        subtitle_var = tk.StringVar()
        title_style = {"style": "WM.PlanEdit.Title.TLabel"} if modern else {"font": ("Arial", 14, "bold")}
        subtitle_style = {"style": "WM.PlanEdit.Subtitle.TLabel"} if modern else {}
        ttk.Label(header, textvariable=title_var, **title_style).pack(anchor="w")
        ttk.Label(header, textvariable=subtitle_var, **subtitle_style).pack(anchor="w", pady=(3, 0))

        notebook = ttk.Notebook(card, **({"style": "WM.PlanEdit.TNotebook"} if modern else {}))
        notebook.grid(row=1, column=0, sticky="nsew", padx=0 if modern else 10)

        basic_tab = ttk.Frame(notebook, padding=16)
        details_tab = ttk.Frame(notebook, padding=0 if modern else 4,
                                **({"style": "WM.PlanEdit.TFrame"} if modern else {}))
        notebook.add(basic_tab, text="Ogólne")
        notebook.add(details_tab, text="Szczegóły")
        details = ttk.Notebook(details_tab, **({"style": "WM.PlanEdit.Sub.TNotebook"} if modern else {}))
        details.pack(fill="both", expand=True)

        realization_tab = ttk.Frame(details, padding=16)
        semis_tab = ttk.Frame(details, padding=6)
        parts_tab = ttk.Frame(details, padding=16)
        parts_tab.columnconfigure(1, weight=1)
        requirements_tab = ttk.Frame(details, padding=16)
        details.add(semis_tab, text="Półprodukty")
        details.add(realization_tab, text="Gotowy produkt")
        details.add(parts_tab, text="Plan i partie")
        details.add(requirements_tab, text="Materiały")

        def open_detail(page):
            notebook.select(details_tab)
            details.select(page)

        qty = tk.StringVar()
        term = tk.StringVar()
        cut = tk.StringVar()
        internal = tk.StringVar()
        notes = tk.StringVar()
        status_var = tk.StringVar()
        ordered_var = tk.StringVar()
        done_total_var = tk.StringVar()
        remaining_var = tk.StringVar()
        done_input = tk.StringVar()
        done_base = ""
        allow_overproduction = tk.BooleanVar(value=False)

        summary = ttk.Frame(header, **({"style": "WM.PlanEdit.Band.TFrame"} if modern else {}))
        summary.pack(fill="x", pady=(9, 0) if modern else (10, 0))
        for index, (caption, variable) in enumerate((
            ("PLAN PRODUKTU • SZT.", ordered_var),
            ("GOTOWE PRODUKTY • SZT.", done_total_var),
            ("POZOSTAŁO • SZT.", remaining_var),
        )):
            if modern:
                cell = ttk.Frame(summary, padding=(12, 5), style="WM.PlanEdit.Band.TFrame")
                cell.grid(row=0, column=index, sticky="ew")
                ttk.Label(cell, text=caption, style="WM.PlanEdit.Band.TLabel").pack(anchor="w")
                number_style = "WM.PlanEdit.AccentMetric.TLabel" if index == 2 else "WM.PlanEdit.Metric.TLabel"
                ttk.Label(cell, textvariable=variable, style=number_style,
                          **({"font": ("Arial", 28, "bold")} if index == 1 else {})).pack(anchor="w")
            else:
                cell = ttk.Frame(summary, padding=(12, 8))
                cell.grid(row=0, column=index, sticky="ew", padx=(0, 8))
                ttk.Label(cell, text=caption, font=("Arial", 9, "bold")).pack(anchor="w")
                ttk.Label(cell, textvariable=variable, font=("Arial", 28 if index == 1 else 18, "bold")).pack(anchor="w")
            summary.columnconfigure(index, weight=1)

        basic_tab.columnconfigure(1, weight=1)
        ttk.Label(basic_tab, text="Zlecenie warsztatowe").grid(row=0, column=0, sticky="w", pady=4)
        order_id_label = ttk.Label(basic_tab)
        order_id_label.grid(row=0, column=1, sticky="w", pady=4)
        add_help_button(
            basic_tab,
            "Stały numer warsztatowy zlecenia. Nie jest tym samym co numer zlecenia wewnętrznego.",
            row=0,
            column=2,
            padx=(6, 0),
        )

        ttk.Label(basic_tab, text="Produkt").grid(row=1, column=0, sticky="w", pady=4)
        product_row = ttk.Frame(basic_tab)
        product_row.grid(row=1, column=1, sticky="w", pady=4)
        product_label = ttk.Label(product_row)
        product_label.pack(side="left")
        preview_state = {"identity": None, "record": {}}

        def open_product_preview():
            from PIL import ImageTk
            from planista_product_media_runtime import order_product_preview

            size = (
                max(200, min(1050, dlg.winfo_screenwidth() - 150)),
                max(150, min(760, dlg.winfo_screenheight() - 180)),
            )
            image = order_product_preview(
                ZL._data_dir(), preview_state["record"], size, original=True,
            )
            if image is None:
                messagebox.showinfo("Zdjęcie produktu", "Nie można otworzyć zdjęcia.", parent=dlg)
                return
            viewer = tk.Toplevel(dlg)
            viewer.title(f"Zdjęcie produktu · {product_label.cget('text')}")
            viewer.transient(dlg)
            picture = ImageTk.PhotoImage(image, master=viewer)
            preview = ttk.Label(viewer, image=picture, padding=8)
            preview.image = picture
            preview.pack()
            ttk.Button(viewer, text="Zamknij", command=viewer.destroy).pack(pady=(0, 8))
            viewer.bind("<Escape>", lambda _event: viewer.destroy())

        product_photo = ttk.Button(product_row, command=open_product_preview, takefocus=True)
        product_missing = ttk.Label(product_row, text="Brak zdjęcia")

        def refresh_product_photo(order):
            from PIL import ImageTk
            import bom
            from planista_product_media_runtime import order_product_preview

            code = str(order.get("produkt") or "").strip()
            version = order.get("version") or None
            identity = (code, version)
            if identity == preview_state["identity"]:
                return
            preview_state["identity"] = identity
            try:
                product = bom.get_produkt(code, version=version) if code else {}
            except (OSError, ValueError, KeyError, TypeError, RuntimeError):
                product = {}
            preview_state["record"] = product
            name = str(product.get("nazwa") or "").strip()
            product_label.configure(text=f"{name} [{code}]" if name and name != code else code)
            image = order_product_preview(ZL._data_dir(), product, (68, 46))
            product_photo.pack_forget()
            product_missing.pack_forget()
            if image is not None:
                product_photo.image = ImageTk.PhotoImage(image, master=dlg)
                product_photo.configure(image=product_photo.image)
                product_photo.pack(side="left", padx=(10, 0))
            else:
                product_photo.configure(image="")
                product_photo.image = None
                product_missing.pack(side="left", padx=(10, 0))

        ttk.Label(basic_tab, text="Wersja BOM").grid(row=2, column=0, sticky="w", pady=4)
        version_row = ttk.Frame(basic_tab)
        version_row.grid(row=2, column=1, columnspan=2, sticky="w", pady=4)
        version_label = ttk.Label(version_row)
        version_label.pack(side="left")
        version_button = ttk.Button(version_row, text="Porównaj i zmień wersję",
                                    command=lambda: compare_version())

        ttk.Label(basic_tab, text="Zlecenie wewnętrzne").grid(row=3, column=0, sticky="w", pady=4)
        ttk.Entry(basic_tab, textvariable=internal).grid(row=3, column=1, sticky="ew", pady=4)

        from planista_stock_view import order_material_cell_values, order_material_rows

        material_box = ttk.LabelFrame(basic_tab, text="Surowce dla tego zlecenia", padding=(6, 3))
        material_box.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(2, 6))
        material_box.columnconfigure(0, weight=1)
        material_tree = ttk.Treeview(material_box, columns=("surowiec", "rezerwacja", "dostepnosc"),
                                     show="headings", height=3, selectmode="none")
        for column, heading, width in (
            ("surowiec", "Surowiec", 300),
            ("rezerwacja", "Zarezerwowane", 120),
            ("dostepnosc", "Dostępność", 190),
        ):
            material_tree.heading(column, text=heading)
            material_tree.column(column, width=width, minwidth=width // 2, stretch=column == "surowiec")
        material_tree.grid(row=0, column=0, sticky="ew")
        material_scroll = ttk.Scrollbar(material_box, orient="vertical", command=material_tree.yview)
        material_scroll.grid(row=0, column=1, sticky="ns")
        material_tree.configure(yscrollcommand=material_scroll.set)
        material_note = ttk.Label(material_box)
        material_note.grid(row=1, column=0, sticky="w")
        ttk.Button(material_box, text="Szczegóły materiałów…",
                   command=lambda: open_detail(requirements_tab)).grid(row=1, column=0, sticky="e")

        material_hint = ttk.Frame(material_box)
        ttk.Label(material_hint, text="Plan ma inną jednostkę niż kartoteka lub magazyn.").pack(side="left")
        ttk.Button(material_hint, text="Podejrzyj przeliczenie…",
                   command=lambda: replan_current_bom()).pack(side="left", padx=8)

        ttk.Label(basic_tab, text="Termin").grid(row=5, column=0, sticky="w", pady=4)
        tk.Entry(
            basic_tab,
            textvariable=term,
            background="#2e7d32",
            fg="white",
            justify="center",
        ).grid(row=5, column=1, sticky="ew", pady=4)
        ttk.Button(
            basic_tab,
            text="📅",
            width=3,
            command=lambda: GPP._open_date_calendar(dlg, term),
        ).grid(row=5, column=2, sticky="w", padx=(6, 0))

        ttk.Label(basic_tab, text="Uwagi").grid(row=7, column=0, sticky="w", pady=4)
        ttk.Entry(basic_tab, textvariable=notes).grid(row=7, column=1, sticky="ew", pady=4)

        ttk.Label(basic_tab, text="Status").grid(row=8, column=0, sticky="w", pady=4)
        ttk.Label(basic_tab, textvariable=status_var).grid(row=8, column=1, sticky="w", pady=4)
        timing_actions = ttk.Frame(basic_tab)
        timing_actions.grid(row=9, column=0, columnspan=3, sticky="w", pady=(6, 0))

        def start_production():
            if confirm_order_start(self, order, dlg):
                refresh_editor()
                self.refresh()

        start_button = ttk.Button(timing_actions, text="Rozpocznij produkcję…", command=start_production)
        start_button.grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Button(timing_actions, text="Historia realizacji…",
                   command=lambda: show_order_history(
                       self, order_id=order["id"], parent=dlg,
                       on_start=lambda: refresh_editor())).grid(row=0, column=1, sticky="w")
        timing_note = tk.StringVar(master=dlg)
        ttk.Label(basic_tab, textvariable=timing_note, justify="left", wraplength=520).grid(
            row=10, column=0, columnspan=3, sticky="w", pady=(4, 0))
        timing_snapshot = None

        def update_existing_start_hint(*_args):
            nonlocal timing_snapshot
            if can_start(order) and production_status(order) != "w trakcie":
                start_button.grid()
            else:
                start_button.grid_remove()  # Historia nadal dostępna dla trwającej produkcji.
            started = timestamp(order.get("production_started_at"))
            if started:
                timing_note.set(f"Zapisany start: {started:%d.%m.%Y %H:%M}")
                return
            if production_status(order) == "w trakcie":
                first = first_progress(order)
                timing_note.set(
                    f"Pierwszy zapis postępu: {first:%d.%m.%Y %H:%M}" if first else
                    "Produkcja w toku. Brak zapisanej godziny startu."
                )
                return
            state = str(order.get("status") or "").casefold()
            if state not in {"nowe", "w przygotowaniu", "w trakcie", "w_trakcie"} or order.get("archiwum"):
                timing_note.set("")
                return
            if not uses_catalog_timing(order):
                timing_note.set("Brak sugestii startu dla lokalnie zmienionego składu.")
                return
            key = (order.get("produkt"), order.get("version"))
            if timing_snapshot is None or timing_snapshot[0] != key:
                timing_snapshot = (key, samples(ZL.list_zlecenia(), *key))
            timing_note.set(recommendation(timing_snapshot[1], qty.get(), term.get()))


        ttk.Label(parts_tab, text="Ilość").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(parts_tab, textvariable=qty).grid(row=0, column=1, sticky="ew", pady=4)
        add_help_button(
            parts_tab,
            "Zmiana ilości przelicza pozostałą część zlecenia, BOM i rezerwacje. Już rozliczone wykonanie nie jest cofane.",
            row=0,
            column=2,
            padx=(6, 0),
        )

        ttk.Label(parts_tab, text="Rzaz [mm]").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(parts_tab, textvariable=cut).grid(row=1, column=1, sticky="ew", pady=4)
        add_help_button(
            parts_tab,
            "Rzaz wpływa na zapotrzebowanie materiałowe półproduktów liniowych. Zapis przeliczy plan i rezerwacje.",
            row=1,
            column=2,
            padx=(6, 0),
        )

        ttk.Checkbutton(
            parts_tab,
            text="Zezwól na nadprodukcję (Magazyn po potwierdzeniu)",
            variable=allow_overproduction,
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 4))
        add_help_button(
            parts_tab,
            "Pozwala zgłosić dodatkowe półprodukty. O ich przekazaniu do Magazynu decydujesz osobno.",
            row=2,
            column=2,
            padx=(6, 0),
        )

        part_values, part_count = parts_fields(parts_tab, 3, qty)
        part_edit_hint = tk.StringVar()
        ttk.Label(parts_tab, textvariable=part_edit_hint, wraplength=800,
                  justify="left").grid(row=4, column=0, columnspan=3, sticky="w", pady=6)
        if modern:
            shortcuts = ttk.Frame(basic_tab, padding=(0, 6))
            ttk.Label(basic_tab, text="Przejdź do szczegółów", font=("Segoe UI", 10, "bold")).grid(
                row=11, column=0, columnspan=3, sticky="w", pady=(10, 0),
            )
        else:
            shortcuts = ttk.LabelFrame(basic_tab, text="Przejdź do szczegółów", padding=8)
        shortcuts.grid(row=12, column=0, columnspan=3, sticky="ew",
                       pady=(0, 0) if modern else (12, 0))
        for index, (caption, page) in enumerate((
            ("Półprodukty", semis_tab), ("Gotowy produkt", realization_tab),
            ("Plan i partie", parts_tab), ("Materiały", requirements_tab),
        )):
            ttk.Button(shortcuts, text=f"{caption} →", command=lambda dest=page: open_detail(dest)).grid(
                row=0 if modern else index // 2, column=index if modern else index % 2,
                sticky="w", padx=(0, 8), pady=2,
            )

        ttk.Label(realization_tab, text="Zamówiono", font=("Arial", 10, "bold")).grid(
            row=0, column=0, sticky="w", padx=(0, 40)
        )
        ttk.Label(realization_tab, text="Wykonano", font=("Arial", 10, "bold")).grid(
            row=0, column=1, sticky="w", padx=(0, 40)
        )
        ttk.Label(realization_tab, text="Pozostało", font=("Arial", 10, "bold")).grid(
            row=0, column=2, sticky="w"
        )
        ttk.Label(realization_tab, textvariable=ordered_var, font=("Arial", 16, "bold")).grid(
            row=1, column=0, sticky="w", pady=(4, 18)
        )
        ttk.Label(realization_tab, textvariable=done_total_var, font=("Arial", 24, "bold")).grid(
            row=1, column=1, sticky="w", pady=(4, 18)
        )
        ttk.Label(realization_tab, textvariable=remaining_var, font=("Arial", 16, "bold")).grid(
            row=1, column=2, sticky="w", pady=(4, 18)
        )
        ttk.Separator(realization_tab).grid(row=2, column=0, columnspan=4, sticky="ew", pady=(0, 14))
        ttk.Label(realization_tab, text="Nowa łączna ilość wykonana").grid(row=3, column=0, sticky="w")
        ttk.Entry(realization_tab, textvariable=done_input, width=16).grid(
            row=3, column=1, sticky="w", padx=(8, 4)
        )
        add_help_button(
            realization_tab,
            "Wpisz łączną liczbę wykonanych sztuk. Przy częściowym wykonaniu stan się nie zmieni. "
            "Po skompletowaniu wyrobów użyj przycisku «Zamknij zlecenie…».",
            row=3,
            column=2,
            padx=(4, 0),
        )

        # WM 1.0: proposal only; never accept a BOM set without a user action.
        from planista_semi_progress_runtime import prepared_product_closure, proposed_product_completion

        proposal_var = tk.StringVar(value="")
        readiness_var = tk.StringVar(value="")
        ttk.Label(realization_tab, textvariable=proposal_var).grid(
            row=4, column=0, columnspan=3, sticky="w", pady=(4, 0)
        )

        def apply_proposal():
            proposal = proposed_product_completion(load_order())
            if not proposal["available"] or proposal["additional"] <= 0:
                messagebox.showinfo(
                    "Komplety półproduktów",
                    proposal["reason"] or "Brak nowych kompletnych zestawów.",
                    parent=dlg,
                )
                return
            done_input.set(_fmt(proposal["complete_sets"]))
            messagebox.showinfo(
                "Potwierdź produkt",
                "Uzupełniono proponowaną ilość. Użyj «Potwierdź wykonanie produktu», "
                "aby potwierdzić faktycznie gotowe produkty.",
                parent=dlg,
            )

        ttk.Button(
            realization_tab, text="Wstaw liczbę kompletów z BOM", command=apply_proposal
        ).grid(row=4, column=3, sticky="w", padx=(10, 0))

        realization_parts = ttk.LabelFrame(realization_tab, text="Zapisane partie", padding=6)
        realization_parts.grid(row=6, column=0, columnspan=4, sticky="ew", pady=(12, 0))
        part_list = ttk.Treeview(realization_parts, columns=("part", "qty"), show="headings", height=4)
        part_list.heading("part", text="Partia")
        part_list.heading("qty", text="Plan wyrobu [szt.]")
        part_list.column("part", width=120, anchor="w")
        part_list.column("qty", width=120, anchor="e")
        part_scroll = ttk.Scrollbar(realization_parts, command=part_list.yview)
        part_list.configure(yscrollcommand=part_scroll.set)
        part_scroll.pack(side="right", fill="y")
        part_list.pack(fill="x")
        part_state_label = ttk.Label(realization_tab)
        part_state_label.grid(row=7, column=0, columnspan=3, sticky="w", pady=(5, 0))
        ttk.Button(realization_tab, text="Edytuj partie →", command=lambda: open_detail(parts_tab)).grid(
            row=7, column=3, sticky="e", pady=(5, 0),
        )

        # Kompaktowy styl ograniczony wyłącznie do zakładki Półprodukty.
        compact_style = ttk.Style(dlg)
        compact_style.configure("WMCompact.Treeview", font=("Arial", 8), rowheight=18)
        compact_style.configure("WMCompact.Treeview.Heading", font=("Arial", 8, "bold"), padding=(3, 2))
        compact_style.configure("WMCompact.TLabel", font=("Arial", 8))
        compact_style.configure("WMCompact.TButton", font=("Arial", 8), padding=(5, 2))
        compact_style.configure("WMCompact.TEntry", padding=2)
        compact_style.configure("WMCompact.TCombobox", padding=2)
        compact_style.configure("WM.ProgressAction.TButton", font=("Segoe UI", 10, "bold"),
                                padding=(14, 6), background="#176440", foreground="#ffffff")
        compact_style.map(
            "WM.ProgressAction.TButton",
            background=[("disabled", "#2a2d33"), ("active", "#20754e")],
            foreground=[("disabled", "#8a9099"), ("!disabled", "#ffffff")],
        )

        part_switch = ttk.Frame(semis_tab, **(
            {"padding": (9, 6), "style": "WM.PlanEdit.Band.TFrame"} if modern else {}
        ))
        part_switch.pack(fill="x", pady=(1, 7))
        ttk.Label(part_switch, text="Zakres pracy:",
                  **({"style": "WM.PlanEdit.Band.TLabel"} if modern else {})).pack(side="left", padx=(0, 6))
        part_mode = ttk.Combobox(part_switch, state="readonly", width=27)
        part_mode.pack(side="left", padx=(0, 10))
        part_hint = ttk.Label(part_switch, wraplength=500, justify="left",
                              **({"style": "WM.PlanEdit.Band.TLabel"} if modern else {}))
        part_hint.pack(side="left", fill="x", expand=True)

        semi_cols = ("nazwa", "potrzeba", "magazyn", "do_wyk", "wykonano", "pozostalo", "id")
        semi_title = ttk.Label(semis_tab, text="Półprodukty", font=("Arial", 10, "bold"))
        semi_title.pack(anchor="w", pady=(0, 3))
        semi_frame = ttk.Frame(semis_tab)
        semi_frame.pack(fill="x")
        semi_tree = ttk.Treeview(
            semi_frame, columns=semi_cols, displaycolumns=("nazwa", "do_wyk", "wykonano", "pozostalo"),
            show="headings", height=5, style="WMCompact.Treeview", selectmode="browse",
        )
        for col, label, width in (
            ("nazwa", "Półprodukt", 340), ("do_wyk", "Do wykonania", 105),
            ("wykonano", "Wykonano", 105), ("pozostalo", "Zostało", 105),
        ):
            semi_tree.heading(col, text=label)
            semi_tree.column(col, width=width, minwidth=75, stretch=col == "nazwa",
                             anchor="w" if col == "nazwa" else "center")
        semi_scroll = ttk.Scrollbar(semi_frame, orient="vertical", command=semi_tree.yview)
        semi_tree.configure(yscrollcommand=semi_scroll.set)
        semi_scroll.pack(side="right", fill="y")
        semi_tree.pack(side="left", fill="x", expand=True)
        operation_caption = ttk.Label(semis_tab)
        operation_caption.pack(anchor="w", pady=(4, 1))
        operation_note = ttk.Label(semis_tab, wraplength=820, justify="left")
        operation_frame = ttk.Frame(semis_tab)
        operation_frame.pack(fill="x", pady=(0, 3))
        operation_progress_tree = ttk.Treeview(
            operation_frame, columns=("operacja", "plan", "wykonano", "pozostalo"),
            show="headings", height=1, style="WMCompact.Treeview",
        )
        for col, label, width, anchor in (
            ("operacja", "Operacja", 330, "w"),
            ("plan", "Do wykonania", 120, "center"),
            ("wykonano", "Wykonano", 120, "center"),
            ("pozostalo", "Pozostało", 120, "center"),
        ):
            operation_progress_tree.heading(col, text=label)
            operation_progress_tree.column(col, width=width, anchor=anchor)
        operation_scroll = ttk.Scrollbar(operation_frame, orient="vertical", command=operation_progress_tree.yview)
        operation_progress_tree.configure(yscrollcommand=operation_scroll.set)
        operation_scroll.pack(side="right", fill="y")
        operation_progress_tree.pack(side="left", fill="x", expand=True)
        operation_actions = ttk.Frame(semis_tab)
        operation_actions.pack(fill="x", pady=(2, 4))
        unit_button = ttk.Button(
            operation_actions, text="Dopisz sztuki…", style="WM.ProgressAction.TButton",
            command=lambda: open_unit_progress(),
        )
        unit_button.pack(side="left", padx=(0, 6))
        semi_complete_button = ttk.Button(
            operation_actions, text="Odhacz półprodukt…",
            command=lambda: complete_selected_semiproduct(), state="disabled",
        )
        semi_complete_button.pack(side="left", padx=(0, 6))
        undo_button = ttk.Button(
            operation_actions, text="Cofnij wykonanie operacji…", style="WMCompact.TButton",
            command=lambda: undo_selected_operation(), state="disabled",
        )
        undo_button.pack(side="right")
        ttk.Label(operation_actions, text="lub dwuklik w „Wykonano”").pack(side="left", padx=(0, 12))
        operation_progress_tree.bind("<<TreeviewSelect>>", lambda _event: update_undo_button())
        semi_tree.bind("<Double-1>", lambda event: open_semi_completed_cell(event))
        scope_cache = {}
        semi_edit = ttk.Frame(semis_tab)
        semi_target = tk.StringVar()
        semi_done = tk.StringVar()
        semi_form = {"code": "", "loading": False, "base": {}}
        semi_edits = {}
        semi_expected = {}
        semi_fields = {"target": semi_target, "done": semi_done}

        def capture_semi_edits(*_args):
            if semi_form["loading"]:
                return
            code = semi_form["code"]
            if code:
                changes = {key: var.get() for key, var in semi_fields.items()
                           if var.get() != semi_form["base"].get(key, "")}
                if "target" in changes:
                    semi_expected.setdefault(code, semi_form["expected"])
                else:
                    semi_expected.pop(code, None)
                if changes:
                    semi_edits[code] = changes
                else:
                    semi_edits.pop(code, None)
            refresh_save_states()

        def target_edits():
            return {code: fields["target"] for code, fields in semi_edits.items() if "target" in fields}

        def auxiliary_dirty():
            return any("done" in fields for fields in semi_edits.values()) or done_input.get() != done_base

        def clear_semi_edit(code, key):
            changes = semi_edits.get(code, {})
            changes.pop(key, None)
            if not changes:
                semi_edits.pop(code, None)
        ttk.Label(semi_edit, text="Plan półproduktu (całe zlecenie):").pack(side="left")
        ttk.Entry(semi_edit, textvariable=semi_target, width=10).pack(side="left", padx=(6, 14))
        ttk.Label(semi_edit, text="Wykonano łącznie:").pack(side="left")
        semi_done_entry = ttk.Entry(semi_edit, textvariable=semi_done, width=10)
        semi_done_entry.pack(side="left", padx=(6, 6))

        # Postęp operacji zgłaszany bezpośrednio w tabeli.

        details_hint = ttk.Frame(requirements_tab)
        ttk.Label(details_hint, text="Niezgodna jednostka w zapisanym planie.").pack(side="left")
        ttk.Button(details_hint, text="Podejrzyj przeliczenie…",
                   command=lambda: replan_current_bom()).pack(side="left", padx=8)

        req_text = tk.Text(
            requirements_tab,
            wrap="word",
            relief="flat",
            bg="#171a1f",
            fg="#e9eef3",
            insertbackground="#e9eef3",
            padx=10,
            pady=10,
        )
        req_text.pack(fill="both", expand=True)
        req_text.configure(state="disabled")

        def load_order():
            return ZL._read_json(ZL._order_path(order["id"]))

        def requirements_text(current, *, material_rows=None):
            lines = []
            for code, rec in (current.get("plan_polprodukty") or {}).items():
                if not isinstance(rec, dict):
                    continue
                lines.append(
                    f"{rec.get('nazwa') or code}: potrzeba {_fmt(rec.get('potrzeba', 0))} | "
                    f"z magazynu {_fmt(rec.get('z_magazynu', 0))} | "
                    f"do wykonania {_fmt(rec.get('do_wykonania', 0))}"
                )
            raw = current.get("zapotrzebowanie_surowce") or {}
            if raw:
                lines += ["", "SUROWIEC:"]
                for code, rec in raw.items():
                    if isinstance(rec, dict):
                        lines.append(
                            f"{code}: {GPP._fmt_amount(rec.get('ilosc', 0), rec.get('jednostka', ''))}"
                        )
            from planista_stock_view import order_availability

            availability = order_availability(current, material_rows=material_rows)
            if availability:
                lines += ["", "DOSTĘPNOŚĆ SUROWCÓW (według zapisanego planu):"]
                lines.extend(
                    f"{label}: {GPP._fmt_amount(amount, unit)}" if amount is not None else label
                    for label, unit, amount in availability
                )
            # Old snapshots remain intact, but a conflicting saved shortage is
            # not a usable quantity for today's stock or a purchase.
            conflicts = {row.get("code") for row in (material_rows or ()) if row.get("unit_conflict")}
            shortages = [rec for rec in (current.get("braki") or [])
                         if isinstance(rec, dict) and str(rec.get("kod") or rec.get("id") or "") not in conflicts]
            if shortages:
                lines += ["", "BRAKI SUROWCA:"]
                for rec in shortages:
                    lines.append(
                        f"{rec.get('nazwa') or rec.get('kod')}: brakuje "
                        f"{GPP._fmt_amount(rec.get('brakuje', 0), rec.get('jednostka', ''))}"
                    )
            return "\n".join(lines) if lines else "Brak danych."

        def semi_rows(current):
            try:
                import planista_semi_progress_runtime as PS

                return PS.semi_progress_rows(current)
            except Exception:
                rows = []
                progress = current.get("wykonano_polprodukty") or {}
                for code, rec in (current.get("plan_polprodukty") or {}).items():
                    if not isinstance(rec, dict):
                        continue
                    need = float(rec.get("potrzeba", 0) or 0)
                    from_stock = float(rec.get("z_magazynu", 0) or 0)
                    to_make = float(rec.get("do_wykonania", max(0.0, need - from_stock)) or 0)
                    done = float(progress.get(code, 0) or 0)
                    rows.append(
                        {
                            "kod": str(code),
                            "nazwa": str(rec.get("nazwa") or code),
                            "potrzeba": need,
                            "z_magazynu": from_stock,
                            "do_wykonania": to_make,
                            "wykonano": done,
                            "pozostalo": max(0.0, to_make - done),
                        }
                    )
                return rows

        def refresh_main_selection():
            self.refresh()
            oid = str(order.get("id") or "")
            if oid and self.tree.exists(oid):
                self.tree.selection_set(oid)
                self.tree.focus(oid)
                self.tree.see(oid)

        meta_fields = {"termin": term, "zlec_wew": internal, "uwagi": notes}
        plan_fields = {"ilosc": qty, "partie": part_values, "rzaz_mm": cut,
                       "zezwol_nadprodukcja": allow_overproduction}
        form_base = {}
        disk_base = {}

        def reset_fields(fields):
            for key, var in fields.items():
                form_base[key] = var.get()
                disk_base[key] = order.get(key)
            refresh_save_states()

        def edited(fields):
            return {key: var.get() for key, var in fields.items() if form_base.get(key) != var.get()}

        def refresh_editor(*, reset_inputs=False, reset_group=None, reset_done=False):
            nonlocal order, done_base
            try:
                order = load_order()
            except Exception:
                dlg.destroy()
                self.refresh()
                return

            qty_value = float(order.get("ilosc", 0) or 0)
            done_value = float(order.get("wykonano", 0) or 0)
            title_var.set(f"Edycja zlecenia {order.get('id')}")
            visible_parts = saved_parts(order)
            part_caption = f"   |   Partie: {len(visible_parts)}" if visible_parts else ""
            refresh_product_photo(order)
            product_name = str(preview_state["record"].get("nazwa") or order.get("produkt") or "—")
            subtitle_var.set(f"{product_name}   |   {production_status(order)}{part_caption}")
            order_id_label.configure(text=str(order.get("id") or ""))
            from planista_order_version import newer_version
            next_version = newer_version(order)
            current_version = str(order.get("version") or "—")
            if next_version:
                version_label.configure(text=f"Na zleceniu: {current_version}   ·   Dostępna: {next_version}")
                version_button.pack(side="left", padx=(10, 0))
            else:
                version_label.configure(text=current_version)
                version_button.pack_forget()
            status_var.set(production_status(order))
            update_existing_start_hint()

            if reset_inputs or reset_group == "metadata":
                term.set(GPP._display_date(order.get("termin")) or date.today().strftime("%d-%m-%y"))
                internal.set(str(order.get("zlec_wew") or ""))
                notes.set(str(order.get("uwagi") or ""))
                reset_fields(meta_fields)
            if reset_inputs or reset_group == "plan":
                qty.set(_fmt(qty_value))
                parts = order.get("partie") or []
                part_values.set("; ".join(str(part) for part in parts))
                part_count.set(str(len(parts) or 2))
                cut.set(_fmt(order.get("rzaz_mm", ZL.DEFAULT_CUT_MM)))
                allow_overproduction.set(bool(order.get("zezwol_nadprodukcja")))
                reset_fields(plan_fields)

            from planista_batch_progress import protected_part_prefix
            prefix = protected_part_prefix(order)
            part_edit_hint.set(
                ("Partia 1 jest rozpoczęta. Zachowaj jej ilość. " if prefix == 1 else
                 f"Partie 1–{prefix} są rozpoczęte. Zachowaj ich kolejność i ilości. ")
                + "Kolejne partie możesz zmienić, o ile plan rozpoczętych partii pozostanie taki sam."
                if prefix else "Możesz zmienić podział na partie. To nie zmienia zgłoszonego wykonania."
            )

            ordered_var.set(_fmt(qty_value))
            if reset_done or done_input.get() == done_base:
                done_base = _fmt(done_value)
                done_input.set(done_base)
            from planista_batch_progress import batch_progress_rows, first_incomplete_part
            from planista_order_parts import order_parts_for_mobile

            parts = visible_parts
            part_list.delete(*part_list.get_children())
            for index, value in enumerate(parts, 1):
                part_list.insert("", "end", values=(f"Partia {index}/{len(parts)}", value))
            previous_scope = part_mode.current()
            detail_parts = order_parts_for_mobile(order)
            progress = batch_progress_rows(order, parts=detail_parts)
            first = first_incomplete_part(order, parts=detail_parts, rows=progress)
            scope_cache.update(parts=detail_parts, progress=progress, first=first, semis=list(semi_rows(order)))
            if parts:
                realization_parts.grid()
                part_state_label.configure(text="Tutaj potwierdzasz gotowe produkty, nie operacje półproduktów.")
                options = ("Całe zlecenie", *(
                    f"Partia {index}/{len(parts)} · {value} szt."
                    for index, value in enumerate(parts, 1)
                ))
                part_mode.configure(values=options, state="readonly")
                part_mode.current(previous_scope if 0 <= previous_scope < len(options) else (first or len(parts)))
            else:
                realization_parts.grid_remove()
                part_state_label.configure(text=("Partie wymagają korekty." if order.get("partie")
                                                 else "Brak zapisanego podziału na partie."))
                part_mode.configure(values=("Całe zlecenie",), state="disabled")
                part_mode.current(0)

            proposal = prepared_product_closure(order)
            # Gotowy komplet jest widoczny natychmiast, ale pozostaje odwracalny
            # do zatwierdzenia zamknięcia. Nie zapisujemy automatycznie wykonania.
            shown = max(done_value, proposal.get("from_semis", 0))
            done_total_var.set(_fmt(shown))
            remaining_var.set(_fmt(max(0.0, qty_value - shown)))
            if proposal["available"]:
                proposal_var.set(
                    f"Z kompletów: {_fmt(proposal['from_semis'])}/{_fmt(qty_value)} szt. · "
                    f"Potwierdzone: {_fmt(done_value)} szt."
                )
            else:
                proposal_var.set(proposal["reason"])
            readiness_var.set("Gotowe do zamknięcia" if proposal["can_close"] else "")
            if proposal["can_close"]:
                close_order_button.pack(side="right", padx=(0, 6), before=close_window_button)
            else:
                close_order_button.pack_forget()

            refresh_semiproduct_table()

            material_rows = order_material_rows(order)
            material_tree.delete(*material_tree.get_children())
            visible_material = [row for row in material_rows if row.get("code")]
            material_message = next((row["status"] for row in material_rows if not row.get("code")),
                                    "Brak surowców w zapisanym planie")
            if str(order.get("status") or "").strip().casefold() in {"anulowane", "anulowany"}:
                visible_material = []
                material_message = "Zlecenie anulowane"
            elif qty_value > 0 and done_value >= qty_value and float(
                    order.get("materialy_rozliczono_do") or 0) >= done_value:
                visible_material = []
                material_message = "Materiał rozliczony"
            for row in visible_material:
                material_tree.insert("", "end", values=order_material_cell_values(row))
            material_tree.configure(height=max(1, min(3, len(visible_material))))
            material_note.configure(text=(
                "Według zapisanego planu i stanu magazynu" if visible_material else material_message
            ))
            from planista_bom_preview import can_suggest
            try:
                suggest_replan = any(row.get("unit_conflict") for row in visible_material) and can_suggest(order)
            except (TypeError, ValueError):
                suggest_replan = False
            if suggest_replan:
                material_hint.grid(row=2, column=0, sticky="w", pady=(4, 0))
                details_hint.pack(side="top", fill="x", pady=(0, 6), before=req_text)
            else:
                material_hint.grid_remove()
                details_hint.pack_forget()
            req_text.configure(state="normal")
            req_text.delete("1.0", "end")
            req_text.insert("1.0", requirements_text(order, material_rows=material_rows))
            req_text.configure(state="disabled")

        def plan_save_payload(fields):
            from math import isfinite

            payload = {}
            guarded = set(fields)
            if "ilosc" in fields or "partie" in fields:
                try:
                    qty_value = float(qty.get().replace(",", "."))
                except ValueError:
                    raise ValueError("Wpisz poprawną ilość zlecenia.") from None
                if not isfinite(qty_value) or qty_value < 0:
                    raise ValueError("Ilość musi być skończona i nieujemna.")
                payload["partie"] = parse_parts(qty_value, part_values.get())
                guarded.update(("ilosc", "partie"))
                if "ilosc" in fields:
                    payload["ilosc"] = qty_value
            if "rzaz_mm" in fields:
                try:
                    cut_value = float(cut.get().replace(",", "."))
                except ValueError:
                    raise ValueError("Wpisz poprawny rzaz.") from None
                if not isfinite(cut_value) or cut_value < 0:
                    raise ValueError("Rzaz musi być skończony i nieujemny.")
                payload["rzaz_mm"] = cut_value
            if "zezwol_nadprodukcja" in fields:
                payload["allow_overproduction"] = bool(fields["zezwol_nadprodukcja"])
            return payload, guarded

        def save_all(*, offer_metadata_only=True):
            nonlocal order
            metadata = edited(meta_fields)
            plan = edited(plan_fields)
            targets = target_edits()
            if not (metadata or plan or targets):
                return True
            try:
                descriptive = {key: value.strip() for key, value in metadata.items()}
                if "termin" in descriptive:
                    descriptive["termin"] = GPP._iso_date(descriptive["termin"])
            except ValueError as exc:
                messagebox.showerror("Nie zapisano zmian", str(exc), parent=dlg)
                return False

            def write(payload, guarded):
                return ZP.update_zlecenie(
                    order["id"], **payload, expected_fields={key: disk_base[key] for key in guarded},
                    kto=self.login or "system",
                )

            try:
                production, guarded_plan = plan_save_payload(plan)
                if targets:
                    try:
                        production["semi_target_patch"] = {
                            code: (semi_expected[code], float(value.replace(",", ".")))
                            for code, value in targets.items()
                        }
                    except ValueError:
                        raise ValueError("Wpisz poprawną ilość półproduktu.") from None
                order = write({**descriptive, **production}, {*metadata, *guarded_plan})
            except ValueError as exc:
                if not (offer_metadata_only and metadata and (plan or targets)):
                    messagebox.showerror("Nie zapisano zmian", str(exc), parent=dlg)
                    return False
                if not messagebox.askyesno(
                    "Nie zapisano wszystkich zmian",
                    f"{exc}\n\nZapisać tylko zmieniony termin, numer wewnętrzny lub uwagi? "
                    "Plan i partie pozostaną niezapisane.",
                    default=messagebox.NO,
                    parent=dlg,
                ):
                    return False
                try:
                    order = write(descriptive, metadata)
                except Exception as meta_exc:
                    messagebox.showerror("Nie zapisano danych zlecenia", str(meta_exc), parent=dlg)
                    return False
                refresh_main_selection()
                refresh_editor(reset_group="metadata")
                save_feedback.set("Dane zapisane. Plan nadal niezapisany.")
                return False
            except Exception as exc:
                messagebox.showerror("Nie udało się potwierdzić zapisu", str(exc), parent=dlg)
                return False

            for code in targets:
                clear_semi_edit(code, "target")
                semi_expected.pop(code, None)
            refresh_main_selection()
            refresh_editor(reset_inputs=True)
            if not auxiliary_dirty():
                save_feedback.set("Zapisano zmiany.")
            return True

        def save_done():
            nonlocal order
            from planista_stock_view import automatic_settlement_message

            before = order
            try:
                new_value = float(done_input.get().replace(",", "."))
                allow = False
                try:
                    import planista_semi_progress_runtime as PS

                    shortages = PS.semi_shortages_for_completion(order, new_value)
                except Exception:
                    shortages = []
                if shortages:
                    details = "\n".join(
                        f"• {row['nazwa']}: brakuje zgłosić {_fmt(row['brakuje'])} szt."
                        for row in shortages
                    )
                    allow = messagebox.askyesno(
                        "Brak postępu półproduktów",
                        "Zgłoszony postęp półproduktów jest za mały dla tej liczby gotowych produktów:\n\n"
                        + details
                        + "\n\nZatwierdzić wykonanie produktu mimo to?",
                        parent=dlg,
                    )
                    if not allow:
                        return
                try:
                    order = ZP.report_wykonano(
                        order["id"],
                        new_value,
                        kto=self.login or "system",
                        allow_incomplete_semis=allow,
                    )
                except TypeError as exc:
                    # Retry only legacy signature mismatch, never an internal
                    # TypeError after a partial write or warehouse side effect.
                    if "allow_incomplete_semis" not in str(exc):
                        raise
                    order = ZP.report_wykonano(
                        order["id"],
                        new_value,
                        kto=self.login or "system",
                    )
            except Exception as exc:
                messagebox.showerror("Rozliczenie", str(exc), parent=dlg)
                return
            info = automatic_settlement_message(before, order)
            refresh_main_selection()
            refresh_editor(reset_inputs=False, reset_done=True)
            if info:
                messagebox.showinfo("Rozliczenie materiału", info, parent=dlg)

        save_done_button = ttk.Button(realization_tab, text="Potwierdź wykonanie produktu", command=save_done)
        save_done_button.grid(row=3, column=3, sticky="w", padx=(10, 0))
        ttk.Label(
            realization_tab, text="Gotowe komplety liczą się same. Zamknięcie zlecenia rozliczy materiał.",
            wraplength=500,
        ).grid(row=5, column=0, columnspan=4, sticky="w", pady=(6, 0))

        def close_prepared_order():
            nonlocal order
            from planista_stock_view import automatic_settlement_message

            if edited(meta_fields) or edited(plan_fields) or target_edits() or auxiliary_dirty():
                messagebox.showwarning(
                    "Niezapisane zmiany",
                    "Najpierw zapisz zmiany lub anuluj edycję, a potem zamknij zlecenie.",
                    parent=dlg,
                )
                return
            try:
                fresh = load_order()
                ready = prepared_product_closure(fresh)
                if not ready["can_close"]:
                    raise ValueError(ready["close_reason"])
                number = fresh.get("zlec_wew") or fresh.get("id")
                if not messagebox.askyesno(
                    "Zamknij zlecenie",
                    f"Potwierdzasz {_fmt(ready['planned'])} gotowych wyrobów na zleceniu {number}?\n"
                    "WM zamknie zlecenie i rozliczy materiał.",
                    default=messagebox.NO, parent=dlg,
                ):
                    return
                order = ZP.report_wykonano(
                    fresh["id"], ready["planned"], kto=self.login or "system",
                    from_prepared_sets=True,
                )
                info = automatic_settlement_message(fresh, order)
            except Exception as exc:
                messagebox.showerror("Nie zamknięto zlecenia", str(exc), parent=dlg)
                refresh_editor()
                return
            refresh_main_selection()
            refresh_editor(reset_inputs=False, reset_done=True)
            if info:
                messagebox.showinfo("Rozliczenie materiału", info, parent=dlg)

        def settle_material():
            nonlocal order
            # Ponownie odczytaj dane: inne okno mogło zapisać wykonanie.
            try:
                fresh = load_order()
                done = float(fresh.get("wykonano", 0) or 0)
                settled = float(fresh.get("materialy_rozliczono_do", 0) or 0)
                if done <= settled:
                    messagebox.showinfo(
                        "Rozliczenie materiału",
                        "Nie ma nowego wykonania do rozliczenia.",
                        parent=dlg,
                    )
                    refresh_editor(reset_inputs=False)
                    return
                if not messagebox.askyesno(
                    "Rozliczenie materiału",
                    f"Rozliczyć materiał dla wykonania od {_fmt(settled)} do {_fmt(done)} szt.?\n"
                    "Ta operacja zmieni stan i rezerwacje magazynu.",
                    parent=dlg,
                ):
                    return
                order = ZP.rozlicz_material(fresh["id"], kto=self.login or "system")
            except Exception as exc:
                messagebox.showerror("Rozliczenie materiału", str(exc), parent=dlg)
                return
            refresh_main_selection()
            refresh_editor(reset_inputs=False)

        ttk.Button(realization_tab, text="Rozlicz materiał", command=settle_material).grid(
            row=5, column=3, sticky="w", padx=(10, 0), pady=(8, 0)
        )
        add_help_button(
            realization_tab,
            "Rozlicza wyłącznie wykonane, jeszcze nierozliczone sztuki. Zmienia stan i rezerwacje magazynu.",
            row=5,
            column=2,
            padx=(4, 0),
        )

        def refresh_semiproduct_table(_event=None):
            from planista_batch_progress import batch_order_message
            from planista_operation_undo import is_closed

            parts = scope_cache.get("parts", [])
            number = part_mode.current()
            part = parts[number - 1] if 1 <= number <= len(parts) else None
            first = scope_cache.get("first")
            block = batch_order_message(first, number)
            if is_closed(order):
                heading = "Zlecenie zamknięte · tylko podgląd"
            elif part is None:
                heading = "Podsumowanie wszystkich partii" if parts else "Postęp całego zlecenia"
            elif block:
                heading = f"Tylko podgląd. Najpierw ukończ partię {first}."
            elif first is None or number < first:
                heading = "Operacje tej partii ukończone."
            else:
                heading = "Bieżąca partia · możesz dopisywać sztuki."
            part_hint.configure(text=heading)
            semi_title.configure(text=f"Półprodukty · partia {number}/{len(parts)}" if part else "Półprodukty · całe zlecenie")
            old_selection = semi_tree.selection()
            preferred = old_selection[0] if old_selection else ""
            for item in semi_tree.get_children():
                semi_tree.delete(item)
            rows = {row["kod"]: row for row in scope_cache.get("semis", [])}
            for code in (order.get("postep_operacji_partii") or {}):
                rows.setdefault(code, {"kod": code, "nazwa": "Zapisany półprodukt",
                                       "potrzeba": 0, "z_magazynu": 0, "do_wykonania": 0,
                                       "wykonano": (order.get("wykonano_polprodukty") or {}).get(code, 0)})
            steps_by_semi = scope_cache.get("progress", {}).get(number, {})
            for code, row in rows.items():
                target, done = row["do_wykonania"], row["wykonano"]
                need, stock = row["potrzeba"], row["z_magazynu"]
                if part is not None:
                    plan_row = part["polprodukty"].get(code, {})
                    progress = steps_by_semi.get(code, {})
                    steps = progress.get("operacje", [])
                    if steps:
                        target = steps[-1]["do_wykonania"]
                        done = steps[-1]["wykonano"]
                    elif progress.get("blokada_operacji"):
                        target, done = plan_row.get("do_wykonania", 0), None
                    else:
                        target, done = plan_row.get("do_wykonania", 0), 0
                    need, stock = plan_row.get("potrzeba", 0), plan_row.get("z_magazynu", 0)
                    if not progress and not need and not target:
                        continue
                remaining = "—" if done is None else _fmt(max(0, target - done))
                semi_tree.insert("", "end", iid=code, values=(
                    f"{row['nazwa']} [{code}]", _fmt(need), _fmt(stock),
                    _fmt(target), "—" if done is None else _fmt(done), remaining, code,
                ))
            available_codes = semi_tree.get_children()
            if available_codes:
                picked = preferred if preferred in available_codes else available_codes[0]
                semi_tree.selection_set(picked)
                semi_tree.focus(picked)
                semi_tree.see(picked)
            on_semi_select()

        def refresh_operation_rows(code):
            index = part_mode.current() - 1
            parts = saved_parts(order)
            by_part = 0 <= index < len(parts)
            chosen = semi_tree.item(code, "values")[0] if code and semi_tree.exists(code) else ""
            operation_caption.configure(text=f"Operacje: {chosen}" if chosen else "Wybierz półprodukt")
            operation_note.pack_forget()
            operation_progress_tree.delete(*operation_progress_tree.get_children())
            undo_button.configure(state="disabled")
            if not code:
                return
            import planista_semi_progress_runtime as PS
            targets = PS._full_semi_targets(order)
            from planista_batch_progress import operation_steps

            target = targets.get(code) or {}
            operations = operation_steps(order, code, target, allow_manual=bool(target) and not parts)
            operation_progress_tree.configure(height=max(1, min(5, len(operations))))
            progress = (order.get("postep_operacji_polproduktow") or {}).get(code) or {}
            legacy_done = float((order.get("wykonano_polprodukty") or {}).get(code, 0) or 0)
            row = next((item for item in semi_rows(order) if item["kod"] == code), None)
            planned = float((row or {}).get("do_wykonania", 0) or 0)
            if by_part:
                data = scope_cache.get("progress", {}).get(index + 1, {}).get(code, {})
                problem = data.get("blokada_operacji")
                if problem:
                    operation_note.configure(text=problem)
                    operation_note.pack(before=operation_frame, anchor="w", pady=(0, 3))
                from planista_operation_undo import recorded_batch_operations
                rows = data.get("operacje") or recorded_batch_operations(order, code, index + 1)
                operation_progress_tree.configure(height=max(1, min(5, len(rows))))
                for row_i, operation in enumerate(rows):
                    done_value = operation["wykonano"]
                    goal = operation["do_wykonania"]
                    operation_progress_tree.insert(
                        "", "end", iid=str(row_i),
                        values=(operation["nazwa"], _fmt(goal), _fmt(done_value),
                                _fmt(max(0.0, goal - done_value))),
                    )
                return
            for row_i, operation in enumerate(operations):
                done_value = max(legacy_done, float(progress.get(operation, 0) or 0))
                operation_progress_tree.insert(
                    "", "end", iid=str(row_i),
                    values=(operation, _fmt(planned), _fmt(done_value),
                            _fmt(max(0.0, planned - done_value))),
                )

        def selected_undo():
            from planista_operation_undo import can_correct_whole, is_closed

            selected_semi = semi_tree.selection()
            selected_op = operation_progress_tree.selection()
            if not selected_semi or not selected_op or is_closed(order):
                return None
            values = operation_progress_tree.item(selected_op[0], "values")
            if not values or float(str(values[2]).replace(",", ".") or 0) <= 0:
                return None
            number = part_mode.current()
            code = selected_semi[0]
            if number <= 0 and not can_correct_whole(order, code):
                return None
            return code, str(values[0]), number if number > 0 else None

        def update_undo_button():
            undo_button.configure(state="normal" if selected_undo() else "disabled")

        def undo_selected_operation():
            nonlocal order
            from planista_operation_undo import prepare_undo, undo_operation

            selection = selected_undo()
            if selection is None:
                return
            code, operation, number = selection
            try:
                fresh = ZL._read_json(ZL._order_path(order["id"]))
                _, removed = prepare_undo(fresh, code, operation, number=number)
                scope = f"Partia {number}" if number is not None else "Całe zlecenie (wpis bez partii)"
                later = "\nCofną się też późniejsze operacje tego półproduktu: " + ", ".join(removed[1:]) if len(removed) > 1 else ""
                if not messagebox.askyesno(
                    "Cofnij wykonanie operacji",
                    f"{scope} · {code}\nCofnąć „{operation}”?{later}\n\n"
                    "Pozostałe partie i rozliczenia magazynu nie zostaną zmienione.",
                    default=messagebox.NO,
                    parent=dlg,
                ):
                    return
                order = undo_operation(
                    order["id"], code, operation, number=number, expected=fresh,
                    who=self.login or "system",
                )
            except Exception as exc:
                messagebox.showerror("Cofnij wykonanie operacji", str(exc), parent=dlg)
                refresh_editor(reset_inputs=False)
                return
            refresh_main_selection()
            refresh_editor(reset_inputs=False)

        def open_semi_completed_cell(event):
            if semi_tree.identify_region(event.x, event.y) != "cell":
                return None
            column = semi_tree.identify_column(event.x)
            if not column or semi_tree.column(column, "id") != "wykonano":
                return None
            code = semi_tree.identify_row(event.y)
            if not code:
                return None
            semi_tree.selection_set(code)
            on_semi_select()
            open_unit_progress()
            return "break"

        def complete_selected_semiproduct():
            nonlocal order
            from planista_unit_progress import complete_semiproduct, remaining_semiproduct_operations

            selected = semi_tree.selection()
            if not selected:
                return
            code = selected[0]
            picked = part_mode.current()
            number = picked if picked > 0 else None
            try:
                fresh = load_order()
                remaining = remaining_semiproduct_operations(fresh, code, number)
                if not remaining:
                    messagebox.showinfo("Odhacz półprodukt", "W tej pozycji nie ma już operacji do odhaczenia.", parent=dlg)
                    return
                scope = f"Partia {number}" if number is not None else "Całe zlecenie"
                steps = "\n".join(f"• {op}: +{_fmt(count)} szt." for op, count in remaining)
                if not messagebox.askyesno(
                    "Odhacz półprodukt",
                    f"{scope} · {code}\n\nOznaczyć wszystkie pozostałe operacje jako wykonane?\n{steps}"
                    "\n\nTo nie potwierdzi gotowych produktów ani nie rozliczy magazynu.",
                    default=messagebox.NO,
                    parent=dlg,
                ):
                    return
                order = complete_semiproduct(order["id"], code, number=number, who=self.login or "system",
                                             expected=fresh)
            except (OSError, ValueError, RuntimeError) as exc:
                messagebox.showerror("Odhacz półprodukt", str(exc), parent=dlg)
                refresh_editor(reset_inputs=False)
                return
            refresh_main_selection()
            refresh_editor(reset_inputs=False)

        def open_unit_progress(preferred=""):
            nonlocal order
            from planista_batch_progress import first_incomplete_part
            from planista_unit_progress import add_units, unit_options

            selection = semi_tree.selection()
            if not selection:
                messagebox.showinfo("Dopisz sztuki", "Wybierz półprodukt.", parent=dlg)
                return
            code = selection[0]
            picked = part_mode.current()
            number = picked if picked > 0 else None
            try:
                fresh = load_order()
                if number is None and saved_parts(fresh):
                    number = first_incomplete_part(fresh) or 1
                choices = {row["nazwa"]: row for row in unit_options(fresh, code, number)
                           if row["mozna_dodac"] + 1e-9 >= 1}
            except (OSError, ValueError, RuntimeError) as exc:
                messagebox.showerror("Dopisz sztuki", str(exc), parent=dlg)
                return
            if not choices:
                messagebox.showinfo(
                    "Dopisz sztuki",
                    "Brak dostępnych sztuk. Sprawdź plan albo wykonaj poprzednią operację.",
                    parent=dlg,
                )
                return
            if preferred and preferred not in choices:
                messagebox.showinfo(
                    "Dopisz sztuki",
                    f"Nie można dopisać sztuk do „{preferred}”. Sprawdź poprzednią operację i jej wykonanie.",
                    parent=dlg,
                )
                return

            report = tk.Toplevel(dlg)
            report.title("Dopisz sztuki półproduktu")
            report.transient(dlg)
            report.resizable(False, False)
            report.grab_set()
            form = ttk.Frame(report, padding=14)
            form.pack(fill="both", expand=True)
            scope = f"Partia {number}" if number is not None else "Całe zlecenie"
            ttk.Label(form, text=f"{code} · {scope}", font=("Arial", 11, "bold")).pack(anchor="w", pady=(0, 6))
            op = tk.StringVar(master=report, value=preferred or next(iter(choices)))
            cb_op = ttk.Combobox(form, textvariable=op, values=tuple(choices), state="readonly", width=39)
            cb_op.pack(fill="x")
            explanation = tk.StringVar(master=report)
            ttk.Label(form, textvariable=explanation).pack(anchor="w", pady=(5, 6))
            value = tk.StringVar(master=report, value="1")
            ttk.Label(form, text="Dopisz teraz [szt.]:").pack(anchor="w")
            entry = ttk.Entry(form, textvariable=value, width=14)
            entry.pack(anchor="w", pady=(2, 9))

            def update_explanation(*_args):
                choice = choices[op.get()]
                explanation.set(
                    f"Wykonano {_fmt(choice['wykonano'])} / {_fmt(choice['do_wykonania'])} · "
                    f"Możesz dopisać do {int(choice['mozna_dodac'] + 1e-9)} szt."
                )

            def cancel(_event=None):
                report.destroy()
                dlg.grab_set()
                return "break"

            def commit(_event=None):
                nonlocal order
                raw = value.get().strip()
                if not raw.isascii() or not raw.isdigit() or len(raw) > 9 or int(raw) <= 0:
                    messagebox.showwarning("Dopisz sztuki", "Wpisz dodatnią, całkowitą liczbę sztuk.", parent=report)
                    return "break"
                choice = choices[op.get()]
                if int(raw) > choice["mozna_dodac"] + 1e-9:
                    messagebox.showwarning("Dopisz sztuki", "Ta liczba przekracza dostępne sztuki.", parent=report)
                    return "break"
                try:
                    order = add_units(order["id"], code, op.get(), raw, number=number,
                                      who=self.login or "system", expected=fresh)
                except (OSError, ValueError, RuntimeError) as exc:
                    messagebox.showerror("Dopisz sztuki", str(exc), parent=report)
                    entry.focus_set()
                    return "break"
                cancel()
                if number is not None and number < len(part_mode.cget("values")):
                    part_mode.current(number)
                refresh_main_selection()
                refresh_editor(reset_inputs=False)
                return "break"

            cb_op.bind("<<ComboboxSelected>>", update_explanation)
            update_explanation()
            buttons = ttk.Frame(form)
            buttons.pack(fill="x")
            def close_progress(_event=None):
                if draft.confirm_discard():
                    return cancel()
                return "break"

            ttk.Button(buttons, text="Anuluj", command=close_progress).pack(side="right")
            submit = ttk.Button(buttons, text="Zapisz sztuki", command=commit)
            submit.pack(side="right", padx=(0, 6))
            draft = CatalogDraft(submit, lambda: (op.get(), value.get()))
            draft.watch(op, value)
            report._wm_confirm_order_draft = draft.confirm_discard
            entry.bind("<Return>", commit)
            report.bind("<Escape>", close_progress)
            report.protocol("WM_DELETE_WINDOW", close_progress)
            entry.focus_set()
            entry.selection_range(0, "end")

        def edit_operation_progress(event):
            if part_mode.current() > 0 or saved_parts(order):
                if (operation_progress_tree.identify_region(event.x, event.y) == "cell"
                        and operation_progress_tree.identify_column(event.x) == "#3"):
                    row = operation_progress_tree.identify_row(event.y)
                    if row:
                        values = operation_progress_tree.item(row, "values")
                        if values:
                            open_unit_progress(str(values[0]))
                return "break"
            if operation_progress_tree.identify_region(event.x, event.y) != "cell":
                return
            item_id = operation_progress_tree.identify_row(event.y)
            if not item_id:
                return
            values = operation_progress_tree.item(item_id, "values")
            if not values:
                return
            operation = str(values[0])
            current_done = str(values[2])
            selection = semi_tree.selection()
            if not selection:
                return

            # Osobne okno zgłaszania wykonania operacji.
            report_dlg = tk.Toplevel(dlg)
            report_dlg.title("Zgłoś wykonanie operacji")
            report_dlg.transient(dlg)
            report_dlg.resizable(False, False)
            report_dlg.grab_set()

            body = ttk.Frame(report_dlg, padding=14)
            body.pack(fill="both", expand=True)
            ttk.Label(
                body, text=operation, font=("Arial", 11, "bold"),
            ).pack(anchor="w", pady=(0, 8))
            ttk.Label(body, text="Łącznie wykonano:").pack(anchor="w")
            value_var = tk.StringVar(value=current_done)
            value_entry = ttk.Entry(body, textvariable=value_var, width=18, justify="center")
            value_entry.pack(anchor="w", pady=(4, 12))
            value_entry.focus_set()
            value_entry.selection_range(0, "end")

            actions = ttk.Frame(body)
            actions.pack(fill="x")

            def cancel_report(_event=None):
                try:
                    report_dlg.grab_release()
                except Exception:
                    pass
                report_dlg.destroy()
                return "break"

            def save_report(_event=None):
                nonlocal order
                try:
                    new_value = float(value_var.get().strip().replace(",", "."))
                    if new_value < 0:
                        raise ValueError("Wykonana ilość nie może być ujemna.")
                    import planista_semi_progress_runtime as PS
                    order = PS.report_polprodukt_operation(
                        order["id"], selection[0], operation, new_value,
                        kto=self.login or "system",
                    )
                    pending = PS.pending_semi_surplus(order, selection[0])
                    if pending > 1e-9 and messagebox.askyesno(
                        "Nadwyżka półproduktu",
                        f"Zgłoszono {_fmt(pending)} szt. nadwyżki po ostatniej operacji.\\n"
                        "Przekazać ją teraz do Magazynu?",
                        parent=report_dlg,
                    ):
                        order = PS.transfer_polprodukt_surplus(
                            order["id"], selection[0], kto=self.login or "system",
                        )
                except Exception as exc:
                    messagebox.showerror("Postęp operacji", str(exc), parent=report_dlg)
                    value_entry.focus_set()
                    value_entry.selection_range(0, "end")
                    return "break"
                cancel_report()
                refresh_main_selection()
                refresh_editor(reset_inputs=False)
                return "break"

            def close_progress(_event=None):
                if draft.confirm_discard():
                    return cancel_report()
                return "break"

            ttk.Button(actions, text="Anuluj", command=close_progress).pack(side="right")
            submit = ttk.Button(actions, text="Zapisz", command=save_report)
            submit.pack(side="right", padx=(0, 6))
            draft = CatalogDraft(submit, lambda: value_var.get())
            draft.watch(value_var)
            report_dlg._wm_confirm_order_draft = draft.confirm_discard
            value_entry.bind("<Return>", save_report)
            value_entry.bind("<Escape>", close_progress)
            report_dlg.protocol("WM_DELETE_WINDOW", close_progress)
            report_dlg.update_idletasks()
            width = report_dlg.winfo_reqwidth()
            height = report_dlg.winfo_reqheight()
            x = dlg.winfo_rootx() + max(0, (dlg.winfo_width() - width) // 2)
            y = dlg.winfo_rooty() + max(0, (dlg.winfo_height() - height) // 2)
            report_dlg.geometry(f"+{x}+{y}")

        operation_progress_tree.bind("<Double-1>", edit_operation_progress)

        def on_semi_select(_event=None):
            selection = semi_tree.selection()
            code = selection[0] if selection else ""
            row = next((item for item in semi_rows(order) if item["kod"] == code), None)
            baseline = {"target": _fmt(row["potrzeba"]), "done": _fmt(row["wykonano"])} if row else {}
            expected = ZP.semi_target_save_state(order, code, target=row["potrzeba"]) if row else None
            semi_form.update(code=code, loading=True, base=baseline, expected=expected)
            for key, var in semi_fields.items():
                var.set(semi_edits.get(code, {}).get(key, baseline.get(key, "")))
            semi_form["loading"] = False
            refresh_operation_rows(code)
            update_semi_controls()
            refresh_save_states()

        def save_semi_done():
            nonlocal order
            selection = semi_tree.selection()
            if not selection:
                messagebox.showinfo("Półprodukty", "Wybierz półprodukt.", parent=dlg)
                return
            try:
                import planista_semi_progress_runtime as PS
                operations = (PS._full_semi_targets(order).get(selection[0]) or {}).get("czynnosci") or []
                requested = float(semi_done.get().replace(",", "."))
                current = float((order.get("wykonano_polprodukty") or {}).get(selection[0], 0) or 0)
                if operations and requested > current + 1e-9:
                    raise ValueError(
                        "Ten półprodukt wymaga zakończenia ostatniej operacji. "
                        "Zgłoś postęp przez «Zapisz wykonanie operacji»."
                    )
                order = PS.report_polprodukt_wykonano(
                    order["id"],
                    selection[0],
                    float(semi_done.get().replace(",", ".")),
                    kto=self.login or "system",
                )
                pending = PS.pending_semi_surplus(order, selection[0])
                if pending > 1e-9 and messagebox.askyesno(
                    "Nadwyżka półproduktu",
                    f"Zgłoszono {_fmt(pending)} szt. nadwyżki. "
                    "Przekazać ją teraz do Magazynu?\n"
                    "Wybranie Nie pozostawi nadwyżkę przy zleceniu.",
                    parent=dlg,
                ):
                    order = PS.transfer_polprodukt_surplus(
                        order["id"], selection[0], kto=self.login or "system"
                    )
            except Exception as exc:
                messagebox.showerror("Postęp półproduktów", str(exc), parent=dlg)
                return
            clear_semi_edit(selection[0], "done")
            refresh_main_selection()
            refresh_editor(reset_inputs=False)

        def transfer_pending_semi():
            nonlocal order
            selection = semi_tree.selection()
            if not selection:
                messagebox.showinfo("Nadwyżka", "Wybierz półprodukt.", parent=dlg)
                return
            import planista_semi_progress_runtime as PS
            current = load_order()
            pending = PS.pending_semi_surplus(current, selection[0])
            if pending <= 1e-9:
                messagebox.showinfo("Nadwyżka", "Brak nadwyżki oczekującej na przekazanie.", parent=dlg)
                return
            if not messagebox.askyesno(
                "Przekaż nadwyżkę",
                f"Przekazać {_fmt(pending)} szt. półproduktu do Magazynu?",
                parent=dlg,
            ):
                return
            try:
                order = PS.transfer_polprodukt_surplus(
                    current["id"], selection[0], kto=self.login or "system"
                )
            except Exception as exc:
                messagebox.showerror("Przekazanie nadwyżki", str(exc), parent=dlg)
                return
            refresh_main_selection()
            refresh_editor(reset_inputs=False)

        semi_tree.bind("<<TreeviewSelect>>", on_semi_select)
        part_mode.bind("<<ComboboxSelected>>", refresh_semiproduct_table)
        add_help_button(
            semi_edit,
            "Zmiana docelowej ilości zostanie przeliczona po kliknięciu wspólnego „Zapisz zmiany”.",
            command_only=False,
        ).pack(side="left", padx=(0, 14))
        manual_save_button = ttk.Button(semi_edit, text="Zapisz wykonanie półproduktu", command=save_semi_done)
        manual_save_button.pack(side="left", padx=(6, 4))
        surplus_button = ttk.Button(semi_edit, text="Przekaż nadwyżkę", command=transfer_pending_semi)
        surplus_button.pack(side="left", padx=(6, 4))
        add_help_button(
            semi_edit,
            "Zapisuje łączny postęp. Przy nadwyżce pyta osobno o jej przekazanie; odmowa zachowuje ją przy zleceniu.",
            command_only=False,
        ).pack(side="left")

        # UI only: plan correction and manual fallback are secondary actions.
        advanced_open = tk.BooleanVar(value=False)
        advanced_toggle = ttk.Button(semis_tab)
        advanced_toggle.pack(anchor="w", pady=(12, 0))

        def update_semi_controls():
            selection = semi_tree.selection()
            code = selection[0] if selection else ""
            import planista_semi_progress_runtime as PS

            targets = PS._full_semi_targets(order) if code else {}
            operations = [
                str(value) for value in (targets.get(code) or {}).get("czynnosci") or []
            ]
            pending = PS.pending_semi_surplus(order, code) if code else 0
            from planista_batch_progress import batch_order_message
            from planista_operation_undo import is_closed

            number = part_mode.current()
            blocked = batch_order_message(scope_cache.get("first"), number)
            can_report = bool(code and not blocked and not is_closed(order))
            unit_button.configure(state="normal" if can_report else "disabled")
            semi_complete_button.configure(state="normal" if can_report and (number > 0 or not saved_parts(order))
                                           else "disabled")
            if pending > 1e-9:
                surplus_button.pack(side="left", padx=(6, 4))
            else:
                surplus_button.pack_forget()
            can_edit_done = bool(code and not operations and not saved_parts(order))
            manual_save_button.configure(state="normal" if can_edit_done else "disabled")
            semi_done_entry.configure(state="normal" if can_edit_done else "disabled")
            if advanced_open.get():
                semi_edit.pack(fill="x", pady=(6, 0), after=advanced_toggle)
            else:
                semi_edit.pack_forget()
            advanced_toggle.configure(
                text=(
                    "Ukryj korekty ▴" if advanced_open.get() else "Korekty półproduktu ▾"
                )
            )

        def toggle_advanced():
            advanced_open.set(not advanced_open.get())
            update_semi_controls()

        advanced_toggle.configure(command=toggle_advanced)

        production_link = ttk.Frame(semis_tab)
        production_link.pack(fill="x", pady=(7, 0))
        ttk.Label(production_link, textvariable=proposal_var).pack(side="left")
        ttk.Button(production_link, text="Gotowy produkt →",
                   command=lambda: open_detail(realization_tab)).pack(side="right")

        # Nadaj mniejsze fonty i odstępy wszystkim kontrolkom ttk tej zakładki.
        def apply_compact_style(widget):
            if isinstance(widget, ttk.Treeview):
                widget.configure(style="WMCompact.Treeview")
            elif isinstance(widget, ttk.Label):
                if not (modern and widget.cget("style") == "WM.PlanEdit.Band.TLabel"):
                    widget.configure(style="WMCompact.TLabel")
            elif isinstance(widget, ttk.Button) and widget is not unit_button:
                widget.configure(style="WMCompact.TButton")
            elif isinstance(widget, ttk.Entry):
                widget.configure(style="WMCompact.TEntry")
            elif isinstance(widget, ttk.Combobox):
                widget.configure(style="WMCompact.TCombobox")
            for child in widget.winfo_children():
                apply_compact_style(child)

        apply_compact_style(semis_tab)

        footer = ttk.Frame(card, **({"style": "WM.PlanEdit.TFrame"} if modern else {}))
        footer.grid(row=2, column=0, sticky="ew", padx=0 if modern else 10,
                    pady=(9, 0) if modern else (12, 8))

        def delete_order():
            nonlocal order
            oid = str(order.get("id") or "")
            if not messagebox.askyesno(
                "Usuń zlecenie",
                f"Czy na pewno usunąć zlecenie {oid}?\n\n"
                "Zostaną zwolnione jego rezerwacje i usunięte powiązane dyspozycje.",
                parent=dlg,
            ):
                return
            try:
                if not ZL.delete_zlecenie(oid, kto=self.login or "system"):
                    raise RuntimeError("Zlecenie już nie istnieje.")
            except Exception as exc:
                messagebox.showerror("Usuń zlecenie", str(exc), parent=dlg)
                return
            dlg.destroy()
            self.refresh()

        def compare_version():
            nonlocal order
            from planista_order_version import comparison_lines, newer_version, preview_change

            if edited(meta_fields) or edited(plan_fields) or target_edits() or auxiliary_dirty():
                messagebox.showwarning(
                    "Wersja produktu", "Najpierw zapisz rozpoczętą edycję zlecenia.",
                    parent=dlg,
                )
                return
            try:
                fresh = load_order()
                target = newer_version(fresh)
                if not target:
                    refresh_editor()
                    return
                preview = preview_change(fresh, target)
                lines = comparison_lines(fresh, preview)
            except Exception as exc:
                messagebox.showerror("Nie można porównać wersji", str(exc), parent=dlg)
                return

            window = tk.Toplevel(dlg)
            window.title("Porównaj wersje produktu")
            window.transient(dlg)
            window.geometry("760x580")
            window.minsize(630, 400)
            window.grab_set()
            container = ttk.Frame(window, padding=12)
            container.pack(fill="both", expand=True)
            ttk.Label(
                container, text=f"Zlecenie {fresh['id']}  ·  wersja {preview['previous']} → {target}",
                font=("Arial", 13, "bold"),
            ).pack(anchor="w", pady=(0, 6))
            guidance = preview["blocked"] or (
                "Podział na partie zostaje. WM przeliczy zapotrzebowanie i rezerwacje. "
                "Karty wydrukowane wcześniej trzeba wydrukować ponownie."
            )
            if not preview["blocked"] and fresh.get("korekty_polproduktow"):
                guidance += " Ręczne korekty półproduktów zostaną wyzerowane."
            ttk.Label(container, text=guidance, wraplength=600).pack(anchor="w", pady=(0, 8))
            content = ttk.Frame(container)
            content.pack(fill="both", expand=True)
            text = tk.Text(content, height=12, wrap="word", padx=8, pady=6,
                           bg="#171a1f", fg="#e9eef3")
            scroll = ttk.Scrollbar(content, orient="vertical", command=text.yview)
            text.configure(yscrollcommand=scroll.set)
            scroll.pack(side="right", fill="y")
            text.pack(side="left", fill="both", expand=True)
            text.insert("1.0", "\n".join(lines))
            text.configure(state="disabled")

            def close_compare():
                window.destroy()
                if dlg.winfo_exists():
                    dlg.grab_set()

            def apply_change():
                nonlocal order
                try:
                    order = ZP.update_zlecenie(
                        fresh["id"], version_change=(target, preview["token"]),
                        kto=self.login or "system",
                    )
                except Exception as exc:
                    messagebox.showerror("Nie zmieniono wersji", str(exc), parent=window)
                    close_compare()
                    refresh_editor()
                    return
                close_compare()
                refresh_main_selection()
                refresh_editor(reset_inputs=True)
                save_feedback.set(f"Zapisano wersję {target}. Wygeneruj aktualną kartę zlecenia.")

            actions = ttk.Frame(container)
            actions.pack(fill="x", pady=(10, 0))
            ttk.Button(actions, text="Zamknij", command=close_compare).pack(side="right")
            if not preview["blocked"]:
                ttk.Button(actions, text=f"Zapisz wersję {target}", command=apply_change).pack(
                    side="right", padx=(0, 8),
                )
            window.protocol("WM_DELETE_WINDOW", close_compare)
            window.bind("<Escape>", lambda _event: close_compare())

        def open_work_revision():
            from planista_work_revision import preview_revision, revision_label, row_locked
            from planista_order_version import comparison_lines

            nonlocal order
            if edited(meta_fields) or edited(plan_fields) or target_edits() or auxiliary_dirty():
                messagebox.showwarning("Rewizja planu", "Najpierw zapisz zmiany lub potwierdź wpisane wykonanie.", parent=dlg)
                return
            current = load_order()
            current_plan = current.get("plan_polprodukty") or {}
            import bom
            from config_manager import ConfigManager
            from pathlib import Path
            folder = Path(ConfigManager().path_data()) / "polprodukty"
            catalog = {}
            for file in sorted(folder.glob("*.json")):
                try:
                    row = bom.get_polprodukt(file.stem)
                    catalog[file.stem] = str(row.get("nazwa") or file.stem)
                except (OSError, ValueError, TypeError):
                    continue

            window = tk.Toplevel(dlg)
            window.title("Zmień plan niewykonanych prac")
            window.transient(dlg)
            window.grab_set()
            window.geometry("760x590")
            window.rowconfigure(2, weight=1)
            window.columnconfigure(0, weight=1)
            ttk.Label(window, text="Zmiana dotyczy tylko tego zlecenia. Rozpoczęte pozycje są zablokowane.",
                      wraplength=670).grid(row=0, column=0, padx=12, pady=10, sticky="w")
            form = ttk.Frame(window)
            form.grid(row=1, column=0, padx=12, sticky="ew")
            form.columnconfigure(1, weight=1)
            mode = tk.BooleanVar(window)
            choice = tk.StringVar(window)
            quantity = tk.StringVar(window)
            instruction = tk.StringVar(window, value="Nowa długość odcinka [mm]")
            ttk.Checkbutton(form, text="Dodaj półprodukt z kartoteki", variable=mode,
                            command=lambda: fill_choices()).grid(row=0, column=0, columnspan=2, sticky="w")
            ttk.Label(form, text="Półprodukt").grid(row=1, column=0, sticky="w", padx=(0, 10))
            picker = ttk.Combobox(form, state="readonly", textvariable=choice)
            picker.grid(row=1, column=1, sticky="ew")
            ttk.Label(form, textvariable=instruction).grid(row=2, column=0, sticky="w", padx=(0, 10))
            ttk.Entry(form, textvariable=quantity).grid(row=2, column=1, sticky="ew")
            view = tk.Text(window, wrap="word", height=12, state="disabled")
            view.grid(row=2, column=0, padx=12, pady=10, sticky="nsew")
            options = {}
            approved = []

            def show(text):
                view.configure(state="normal")
                view.delete("1.0", "end")
                view.insert("1.0", text)
                view.configure(state="disabled")

            def invalidate(*_args):
                approved.clear()
                save.configure(state="disabled")

            def fill_choices():
                options.clear()
                if mode.get():
                    names = {code: name for code, name in catalog.items() if code not in current_plan}
                    instruction.set("Sztuk półproduktu na wyrób")
                else:
                    from planista_work_revision import LINEAR
                    names = {code: str(row.get("nazwa") or code)
                             for code, row in current_plan.items()
                             if not row_locked(current, code)
                             and str((row.get("surowiec") or {}).get("jednostka") or "").lower() in LINEAR}
                    instruction.set("Nowa długość odcinka [mm]")
                options.update({f"{name} [{code}]": code for code, name in names.items()})
                picker.configure(values=sorted(options))
                choice.set(next(iter(sorted(options)), ""))
                prefill()
                show("Najpierw wybierz pozycję i kliknij „Pokaż różnice”." if options
                     else "Brak pasujących pozycji. Rozpoczętych pozycji nie można zmienić.")

            def prefill(_event=None):
                sr = (current_plan.get(options.get(choice.get()), {}).get("surowiec") or {})
                quantity.set("1" if mode.get() else str(sr.get("ilosc_na_szt") or ""))

            def prepare():
                invalidate()
                code = options.get(choice.get())
                try:
                    if not code:
                        raise ValueError("Wybierz półprodukt.")
                    revision = preview_revision(current, code=code, value=quantity.get(), add=mode.get())
                    lines = comparison_lines(current, revision)
                    previous_ops = ", ".join(current_plan.get(code, {}).get("czynnosci") or []) or "—"
                    next_ops = ", ".join(revision["plan_polprodukty"][code].get("czynnosci") or []) or "—"
                    lines.extend(["", f"Operacje {code}: {previous_ops} → {next_ops}", "", "REZERWACJE SUROWCÓW"])
                    for raw, row in sorted(revision["zapotrzebowanie_surowce"].items()):
                        demand = float(row["ilosc"])
                        available = revision["raw_available"][raw]
                        old = float((current.get("rezerwacje_surowce") or {}).get(raw) or 0)
                        lines.append(f"{raw}: {old:g} → {min(demand, available):g} {row.get('jednostka', '')}; brak {max(0, demand - available):g}")
                    show("\n".join(lines))
                    approved.append((code, quantity.get(), mode.get(), revision["token"]))
                    save.configure(state="normal")
                except Exception as exc:
                    show(str(exc))

            def commit():
                nonlocal order
                if not approved or not messagebox.askyesno(
                    "Wydaj rewizję planu", "Zapisać nowy plan i przeliczyć rezerwacje? Wcześniejszy wydruk trzeba wymienić.",
                    default=messagebox.NO, parent=window,
                ):
                    return
                try:
                    order = ZP.update_zlecenie(current["id"], work_revision=approved[0], kto=self.login or "system")
                except Exception as exc:
                    invalidate()
                    messagebox.showerror("Rewizja planu", str(exc), parent=window)
                    return
                window.destroy()
                refresh_main_selection()
                refresh_editor(reset_inputs=False)
                if messagebox.askyesno(
                    "Rewizja planu", f"Zapisano {revision_label(order)}. Otworzyć podgląd nowej karty PDF?",
                    default=messagebox.YES, parent=dlg,
                ):
                    self._print_orders([str(order["id"])], preview=True, single=True)

            actions = ttk.Frame(window)
            actions.grid(row=3, column=0, padx=12, pady=(0, 12), sticky="ew")
            ttk.Button(actions, text="Pokaż różnice", command=prepare).pack(side="left")
            save = ttk.Button(actions, text="Zatwierdź rewizję", state="disabled", command=commit)
            save.pack(side="right")
            ttk.Button(actions, text="Anuluj", command=window.destroy).pack(side="right", padx=8)
            choice.trace_add("write", invalidate)
            quantity.trace_add("write", invalidate)
            picker.bind("<<ComboboxSelected>>", prefill)
            fill_choices()

        def replan_current_bom():
            from planista_bom_preview import preview_bom

            nonlocal order
            title = "Podgląd przeliczenia wg BOM"
            if edited(meta_fields) or edited(plan_fields) or target_edits() or auxiliary_dirty():
                messagebox.showwarning(title, "Najpierw zapisz zmiany lub potwierdź wpisane wykonanie.", parent=dlg)
                return
            try:
                current = load_order()
                proposal = preview_bom(current)
            except (ValueError, KeyError, TypeError, OSError) as exc:
                messagebox.showwarning(title, str(exc), parent=dlg)
                return

            window = tk.Toplevel(dlg)
            window.title(title)
            window.transient(dlg)
            window.grab_set()
            window.geometry("760x510")
            window.columnconfigure(0, weight=1)
            window.rowconfigure(1, weight=1)
            ttk.Label(
                window,
                text=f"Zlecenie {current['id']} • Pozostało {proposal['remaining']:g} szt. wyrobu\n"
                     "To tylko podgląd. Zastosowanie zmieni zapisany plan i rezerwacje. "
                     "Nie zmieni rozliczonego wykonania ani fizycznego stanu magazynu.",
                wraplength=680,
            ).grid(row=0, column=0, padx=12, pady=10, sticky="w")
            preview_frame = ttk.Frame(window)
            preview_frame.grid(row=1, column=0, padx=12, sticky="nsew")
            preview_frame.rowconfigure(0, weight=1)
            preview_frame.columnconfigure(0, weight=1)
            output = tk.Text(preview_frame, wrap="word", padx=10, pady=10,
                             bg="#171a1f", fg="#e9eef3", relief="flat")
            output.grid(row=0, column=0, sticky="nsew")
            scrollbar = ttk.Scrollbar(preview_frame, orient="vertical", command=output.yview)
            scrollbar.grid(row=0, column=1, sticky="ns")
            output.configure(yscrollcommand=scrollbar.set)

            def fmt(amount, unit):
                return f"{amount:.12g} {unit}".rstrip() if amount else "0"

            lines = ["SUROWCE • BYŁO → BĘDZIE"]
            for code, name, old, old_unit, new, unit, reserved_before, reserved, shortage in proposal["rows"]:
                lines += [
                    f"{name} [{code}]" if name != code else code,
                    f"  Zapotrzebowanie: {fmt(old, old_unit)} → {fmt(new, unit)}",
                    f"  Rezerwacja zlecenia: {fmt(reserved_before, old_unit)} → {fmt(reserved, unit)}",
                ]
                if shortage:
                    lines.append(f"  Niezarezerwowane z zapotrzebowania: {fmt(shortage, unit)}")
                raw_plan = proposal["zapotrzebowanie_surowce"].get(code, {})
                if raw_plan.get("blad_ciecia"):
                    lines.append(f"  Sprawdź rozkrój: {raw_plan['blad_ciecia']}")
                lines.append("")
            lines += ["PÓŁPRODUKTY • REZERWACJA ZLECENIA, BYŁO → BĘDZIE"]
            old_pp, new_pp = proposal["old_pp"], proposal["rezerwacje_polprodukty"]
            lines += [f"{code}: {old_pp.get(code, 0):g} → {new_pp.get(code, 0):g} szt."
                      for code in sorted(old_pp.keys() | new_pp.keys()) if old_pp.get(code) or new_pp.get(code)]
            if lines[-1].startswith("PÓŁPRODUKTY"):
                lines.append("Brak rezerwowanych półproduktów.")
            output.insert("1.0", "\n".join(lines))
            output.configure(state="disabled")

            def close_preview():
                window.destroy()
                if dlg.winfo_exists():
                    dlg.grab_set()

            def apply_preview():
                nonlocal order
                try:
                    order = ZP.update_zlecenie(
                        current["id"], przelicz_bom=True, bom_preview_token=proposal["token"],
                        kto=self.login or "system",
                    )
                except Exception as exc:
                    apply_button.state(["disabled"])
                    messagebox.showerror(title, str(exc), parent=window)
                    return
                close_preview()
                refresh_main_selection()
                refresh_editor(reset_inputs=False)

            actions = ttk.Frame(window)
            actions.grid(row=2, column=0, padx=12, pady=12, sticky="ew")
            ttk.Button(actions, text="Anuluj", command=close_preview).pack(side="right")
            apply_button = ttk.Button(actions, text="Zastosuj przeliczenie", command=apply_preview)
            apply_button.pack(side="right", padx=(0, 8))
            window.protocol("WM_DELETE_WINDOW", close_preview)
            window.bind("<Escape>", lambda _event: close_preview())

        def print_current():
            if auxiliary_dirty():
                messagebox.showwarning("Drukuj zlecenie", "Najpierw potwierdź wpisane wykonanie.", parent=dlg)
                return
            if edited(meta_fields) or edited(plan_fields) or target_edits():
                if not messagebox.askyesno(
                    "Drukuj zlecenie",
                    "W edycji są niezapisane zmiany. Zapisać je i drukować?",
                    default=messagebox.NO, parent=dlg,
                ) or not save_all(offer_metadata_only=False):
                    return
            oid = str(order.get("id") or "")
            if oid and self.tree.exists(oid):
                self.tree.selection_set(oid)
                self.tree.focus(oid)
            self.print_work_order()

        def print_semi_labels():
            if edited(meta_fields) or edited(plan_fields) or target_edits() or auxiliary_dirty():
                messagebox.showwarning(
                    "Etykiety półproduktów A4",
                    "Najpierw zapisz zmiany i potwierdź wpisane wykonanie. Etykiety korzystają z zapisanego planu.",
                    parent=dlg,
                )
                return
            from planista_semi_labels_ui import open_semi_labels
            open_semi_labels(self, [str(order["id"])], parent=dlg)

        def confirm_order_draft():
            return not (edited(meta_fields) or edited(plan_fields) or target_edits() or auxiliary_dirty()) or messagebox.askyesno(
                "Niezapisane zmiany",
                "Odrzucić niezapisane zmiany zlecenia? Wybierz Nie, aby wrócić i zapisać.",
                default=messagebox.NO, parent=dlg,
            )

        def close_editor():
            if confirm_order_draft():
                dlg.destroy()

        dlg._wm_confirm_order_draft = confirm_order_draft

        more = ttk.Menubutton(footer, text="Więcej")
        more_menu = tk.Menu(more, tearoff=False)
        more_menu.add_command(label="Przelicz wg BOM…", command=replan_current_bom)
        more_menu.add_separator()
        more_menu.add_command(label="Usuń zlecenie…", command=delete_order)
        more_menu.add_separator()
        more_menu.add_command(label="Zmień plan niewykonanych prac…", command=open_work_revision)
        more.configure(menu=more_menu)
        more.pack(side="left")
        close_window_button = ttk.Button(footer, text="Zamknij okno", command=close_editor)
        close_window_button.pack(side="right")
        close_order_button = ttk.Button(footer, text="Zamknij zlecenie…", command=close_prepared_order)
        ttk.Label(footer, textvariable=readiness_var, font=("Arial", 14, "bold")).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(footer, text="Drukuj", command=print_current).pack(side="right", padx=(0, 6))
        ttk.Button(footer, text="Drukuj etykiety…", command=print_semi_labels).pack(side="right", padx=(0, 6))
        dlg.protocol("WM_DELETE_WINDOW", close_editor)
        save_feedback = tk.StringVar()
        ttk.Label(footer, textvariable=save_feedback,
                  **({"style": "WM.PlanEdit.Subtitle.TLabel"} if modern else {})).pack(side="left", padx=(8, 0))
        save_button = ttk.Button(footer, text="Zapisz zmiany", command=save_all)
        save_button.pack(side="right", padx=(0, 6))

        from planista_catalog_draft import DIRTY_STYLE, configure_dirty_style
        dirty_style = ttk.Style(dlg)

        def refresh_save_states(*_args):
            configure_dirty_style(dirty_style)
            dirty = bool(edited(meta_fields) or edited(plan_fields) or target_edits())
            save_button.configure(style=DIRTY_STYLE if dirty else "",
                                  state="normal" if dirty else "disabled")
            current = semi_edits.get(semi_form["code"], {})
            manual_save_button.configure(style=DIRTY_STYLE if "done" in current else "")
            save_done_button.configure(style=DIRTY_STYLE if done_input.get() != done_base else "")
            save_feedback.set("Niezapisane zmiany" if dirty else
                              "Niepotwierdzone wykonanie w Szczegółach" if auxiliary_dirty() else "")

        def save_shortcut(_event=None):
            save_all()
            return "break"

        dlg.bind("<Control-s>", save_shortcut, add="+")

        refresh_editor(reset_inputs=True)
        if dlg.winfo_exists():
            if not scope_cache.get("semis") and not order.get("postep_operacji_partii"):
                notebook.select(basic_tab)
            traces = [(var, var.trace_add("write", refresh_save_states))
                      for var in (*meta_fields.values(), *plan_fields.values(), done_input)]
            traces.extend((var, var.trace_add("write", capture_semi_edits)) for var in semi_fields.values())
            traces.extend((var, var.trace_add("write", update_existing_start_hint)) for var in (qty, term))
            update_existing_start_hint()

            def cleanup_save_traces(event):
                if event.widget is dlg:
                    for var, key in traces:
                        try:
                            var.trace_remove("write", key)
                        except tk.TclError:
                            pass

            pending_refresh = None

            def refresh_mobile_progress():
                nonlocal pending_refresh
                pending_refresh = None
                if not dlg.winfo_exists():
                    return
                try:
                    latest = load_order()
                except (OSError, ValueError):
                    latest = order
                if latest != order:
                    refresh_editor()
                if dlg.winfo_exists():
                    pending_refresh = dlg.after(2000, refresh_mobile_progress)

            def cancel_mobile_refresh(event):
                if event.widget is dlg and pending_refresh is not None:
                    dlg.after_cancel(pending_refresh)

            pending_refresh = dlg.after(2000, refresh_mobile_progress)
            dlg.bind("<Destroy>", cleanup_save_traces, add="+")
            dlg.bind("<Destroy>", cancel_mobile_refresh, add="+")
            if modern:
                from planista_modern_ui import apply_styles
                apply_styles(dlg, True)
            refresh_save_states()
            if open_materials:
                open_detail(requirements_tab)
            return dlg


    def build_orders(self, parent):
        old_build(self, parent)
        self.tree.bind(
            "<Double-1>",
            lambda event: None
            if self._open_print_history_on_double_click(event)
            else self.edit_order(),
        )

    Panel.add_order = add_order
    Panel.edit_order = edit_order
    build_orders._wm_order_editor = True
    build_orders._wm_original = old_build
    Panel._build_orders = build_orders


def _install_operations_editor() -> None:
    import gui_magazyn_bom as GMB
    import planista_operations_runtime as POR
    from ui_context_help import add_help_button
    from planista_catalog_draft import CatalogDraft

    UI = GMB.MagazynBOM
    old_build = UI._build_operations_dictionary
    if getattr(old_build, "_wm_edit_operation", False):
        return

    def select_operation(self, _event=None):
        selection = self.tree_operations.selection()
        if not selection:
            return
        values = POR._load_operations()
        idx = int(selection[0])
        if 0 <= idx < len(values):
            self._editing_operation_original = values[idx]
            self.operation_name.set(values[idx])
            self.operation_draft.mark_clean(values[idx])

    def edit_operation(self):
        old_name = str(getattr(self, "_editing_operation_original", "") or "").strip()
        new_name = self.operation_name.get().strip()
        if not old_name:
            GMB._msg_error(self, "Operacje technologiczne", "Zaznacz operację do edycji.")
            return
        if not new_name:
            GMB._msg_error(self, "Operacje technologiczne", "Nazwa operacji nie może być pusta.")
            return
        values = POR._load_operations()
        if old_name not in values:
            GMB._msg_error(self, "Operacje technologiczne", "Operacja została zmieniona w innym miejscu. Odśwież listę.")
            return
        if new_name.casefold() != old_name.casefold() and any(x.casefold() == new_name.casefold() for x in values):
            GMB._msg_error(self, "Operacje technologiczne", "Taka operacja już istnieje.")
            return
        values[values.index(old_name)] = new_name
        fresh = GMB.WarehouseModel()
        for code, rec in list(fresh.polprodukty.items()):
            if not isinstance(rec, dict):
                continue
            operations = list(rec.get("czynnosci") or [])
            changed = False
            for idx, value in enumerate(operations):
                if str(value).casefold() == old_name.casefold():
                    operations[idx] = new_name
                    changed = True
            if changed:
                updated = dict(rec)
                updated["czynnosci"] = operations
                fresh.add_or_update_polprodukt(updated)
        POR._save_operations(values)
        self.model.polprodukty = fresh.polprodukty
        self._editing_operation_original = ""
        self.operation_name.set("")
        self.operation_draft.mark_clean()
        self._refresh_operations_tree()
        self._refresh_pp_operations()
        if hasattr(self, "_load_polprodukty"):
            self._load_polprodukty()

    def build_operations(self, parent):
        old_build(self, parent)
        self._editing_operation_original = ""
        top = next((child for child in parent.winfo_children() if isinstance(child, ttk.Frame)), None)
        if top is None:
            return

        def reset():
            self._editing_operation_original = ""
            self.tree_operations.selection_remove(*self.tree_operations.selection())
            self.operation_name.set("")
            self.operation_draft.mark_clean()

        def apply():
            if not self.operation_draft.pending:
                return
            if self._editing_operation_original:
                self._edit_operation()
            else:
                if self._add_operation():
                    reset()

        save = next(w for w in top.winfo_children() if isinstance(w, ttk.Button) and w.cget("text") == "Dodaj")
        save.configure(text="Zapisz", command=apply)
        self.operation_draft = CatalogDraft(save, lambda: self.operation_name.get().strip())
        self.operation_draft.watch(self.operation_name)
        ttk.Button(top, text="Nowa", command=lambda: self._start_catalog_card(self.operation_draft, reset)).grid(row=1, column=3, padx=(8, 0))
        add_help_button(top, "Nowa zaczyna pusty formularz. Zapisz dodaje nową operację albo zmienia zaznaczoną.", row=1, column=4, padx=(4, 0))
        self.tree_operations.bind("<<TreeviewSelect>>", lambda event: self._select_catalog_card(
            self.tree_operations, self.operation_draft, 0, self._select_operation_for_edit, event,
        ))

    UI._select_operation_for_edit = select_operation
    UI._edit_operation = edit_operation
    build_operations._wm_edit_operation = True
    UI._build_operations_dictionary = build_operations


def _install_raw_kind_editor() -> None:
    import gui_magazyn_bom as GMB
    from ui_context_help import add_help_button
    from planista_catalog_draft import CatalogDraft

    UI = GMB.MagazynBOM
    old_build = UI._build_raw_kinds
    if getattr(old_build, "_wm_edit_raw_kind", False):
        return

    def select_kind(self, _event=None):
        selection = self.tree_raw_kinds.selection()
        if not selection:
            return
        idx = int(selection[0])
        if not (0 <= idx < len(self.model.raw_kinds)):
            return
        rec = self.model.raw_kinds[idx]
        self._editing_raw_kind_original = str(rec.get("nazwa") or "")
        self.raw_kind_name.set(self._editing_raw_kind_original)
        self.raw_kind_dimensions.set(", ".join(str(value) for value in (rec.get("wymiary") or [])))
        raw_mode = str(rec.get("pole") or "").casefold()
        self.raw_kind_mode.set(
            "Ø" if raw_mode == "fi"
            else "Szt." if raw_mode == "szt"
            else "Ilość oczek" if raw_mode == "oczka"
            else "Brak" if raw_mode == "brak"
            else "Wymiar"
        )
        self.raw_kind_draft.mark_clean(self._editing_raw_kind_original)

    def edit_kind(self):
        old_name = str(getattr(self, "_editing_raw_kind_original", "") or "").strip()
        new_name = self.raw_kind_name.get().strip()
        selected_mode = self.raw_kind_mode.get()
        dimensions = GMB._raw_kind_dimensions({"wymiary": self.raw_kind_dimensions.get()})
        mode = (
            "fi" if selected_mode == "Ø"
            else "szt" if selected_mode == "Szt."
            else "oczka" if selected_mode == "Ilość oczek"
            else "brak" if selected_mode == "Brak"
            else "wymiar"
        )
        if mode == "brak":
            dimensions = []
        if not old_name:
            GMB._msg_error(self, "Rodzaje surowców", "Zaznacz rodzaj surowca do edycji.")
            return
        if not new_name:
            GMB._msg_error(self, "Rodzaje surowców", "Nazwa rodzaju nie może być pusta.")
            return

        from planista_audit_runtime import warehouse_full_operation
        from planista_stock_runtime import _physical_items, require_raw_unit_change_allowed

        try:
            with warehouse_full_operation():
                fresh = GMB.WarehouseModel()
                target = next((item for item in fresh.raw_kinds
                               if str(item.get("nazwa") or "").casefold() == old_name.casefold()), None)
                if target is None:
                    raise ValueError("Rodzaj został zmieniony w innym miejscu. Odśwież listę.")
                if new_name.casefold() != old_name.casefold() and any(
                    str(item.get("nazwa") or "").casefold() == new_name.casefold()
                    for item in fresh.raw_kinds
                ):
                    raise ValueError("Taki rodzaj surowca już istnieje.")
                records = [
                    {"nazwa": new_name, "pole": mode, "wymiary": dimensions} if item is target else dict(item)
                    for item in fresh.raw_kinds
                ]

                # Validate every affected card before writing either the kind or any card.
                _lm, _warehouse, physical = _physical_items()
                updates = []
                for code, rec in fresh.surowce.items():
                    if not isinstance(rec, dict) or str(rec.get("rodzaj") or "").casefold() != old_name.casefold():
                        continue
                    updated = dict(rec, rodzaj=new_name)
                    if mode == "brak":
                        # Only hide the field. Keep the existing size and stock unit.
                        if new_name != old_name:
                            item = physical.get(code)
                            if isinstance(item, dict) and item.get("jednostka"):
                                updated["jednostka"] = item["jednostka"]
                            updates.append(updated)
                        continue
                    size = str(rec.get("rozmiar") or rec.get("wymiar") or rec.get("fi") or "").strip()
                    updated.pop("fi", None)
                    updated.pop("wymiar", None)
                    updated.update(GMB._raw_dimension_fields(new_name, size, mode))
                    unit = GMB._raw_mode_unit(mode)
                    require_raw_unit_change_allowed(code, unit, rec, physical.get(code))
                    updated["jednostka"] = unit
                    if unit in {"szt", "oczek"}:
                        updated["dlugosc_sztangi_mm"] = 0
                        updated["dlugosc"] = 0
                    updates.append(updated)

                fresh.save_raw_kinds(records)
                for updated in updates:
                    fresh.add_or_update_surowiec(updated)
        except ValueError as exc:
            GMB._msg_error(self, "Rodzaje surowców", str(exc))
            return

        self.model.raw_kinds = fresh.raw_kinds
        self.model.surowce = fresh.surowce
        self._refresh_raw_dimension_catalog()
        self._editing_raw_kind_original = ""
        self.raw_kind_name.set("")
        self.raw_kind_dimensions.set("")
        self.raw_kind_mode.set("Wymiar")
        self.raw_kind_draft.mark_clean()
        self._update_raw_dimension_label()
        self._refresh_raw_kinds_tree()
        self._load_surowce()
        self._refresh_raw_selector()

    def build_raw_kinds(self, parent):
        old_build(self, parent)
        self._editing_raw_kind_original = ""
        top = next((child for child in parent.winfo_children() if isinstance(child, ttk.Frame)), None)
        if top is None:
            return

        def reset():
            self._editing_raw_kind_original = ""
            self.tree_raw_kinds.selection_remove(*self.tree_raw_kinds.selection())
            self.raw_kind_name.set("")
            self.raw_kind_dimensions.set("")
            self.raw_kind_mode.set("Wymiar")
            self.raw_kind_draft.mark_clean()

        def apply():
            if not self.raw_kind_draft.pending:
                return
            if self._editing_raw_kind_original:
                self._edit_raw_kind()
            else:
                if self._add_raw_kind():
                    reset()

        save = next(w for w in top.winfo_children() if isinstance(w, ttk.Button) and w.cget("text") == "Dodaj")
        save.configure(text="Zapisz", command=apply)
        fields = (self.raw_kind_name, self.raw_kind_mode, self.raw_kind_dimensions)
        self.raw_kind_draft = CatalogDraft(save, lambda: tuple(var.get().strip() for var in fields))
        self.raw_kind_draft.watch(*fields)
        ttk.Button(top, text="Nowy", command=lambda: self._start_catalog_card(self.raw_kind_draft, reset)).grid(row=1, column=5, padx=(8, 0))
        add_help_button(top, "Nowy zaczyna pusty formularz. Zapisz dodaje rodzaj albo zmienia zaznaczony.", row=1, column=6, padx=(4, 0))
        self.tree_raw_kinds.bind("<<TreeviewSelect>>", lambda event: self._select_catalog_card(
            self.tree_raw_kinds, self.raw_kind_draft, 0, self._select_raw_kind_for_edit, event,
        ))

    UI._select_raw_kind_for_edit = select_kind
    UI._edit_raw_kind = edit_kind
    build_raw_kinds._wm_edit_raw_kind = True
    UI._build_raw_kinds = build_raw_kinds


def install_planista_editor_runtime() -> None:
    _install_order_editor()
    _install_operations_editor()
    _install_raw_kind_editor()


__all__ = ["install_planista_editor_runtime"]
