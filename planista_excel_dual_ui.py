# WM-VERSION: 0.1
# Plik: planista_excel_dual_ui.py
"""Jedno okno zarządzania zewnętrznym planem Excel; bez zmiany silnika zleceń."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from planista_excel_auto_runtime import load_auto_state, parse_from_detached_copy, save_auto_state
from planista_excel_import import DEFAULT_PLAN_SHEET, list_workbook_sheets
from planista_excel_dual_runtime import (
    compact_conflict_fields, conflict_side_details, load_dual_state, resolve_dual_conflict, saved_dual_conflicts,
)


def show_excel_sources_window(owner, *, conflict_key: str = "", show_work: bool = False) -> None:
    import planista_excel_runtime as runtime

    existing = getattr(owner.root, "_wm_excel_sources_window", None)
    try:
        if existing is not None and existing.winfo_exists():
            focus = getattr(existing, "_wm_focus_excel", None)
            if callable(focus) and (conflict_key or show_work):
                focus(conflict_key)
            existing.lift()
            existing.focus_force()
            return
    except Exception:
        pass

    state = load_auto_state()
    window = tk.Toplevel(owner.root)
    window.title("Planista — źródła Excel, zmiany i akceptacja")
    window.geometry(f"{min(1080, window.winfo_screenwidth() - 70)}x{min(660, window.winfo_screenheight() - 95)}")
    window.minsize(680, 460)
    window.transient(owner.root)
    owner.root._wm_excel_sources_window = window

    notebook = ttk.Notebook(window)
    notebook.pack(fill="both", expand=True, padx=10, pady=(10, 3))
    sources_tab = ttk.Frame(notebook, padding=12)
    changes_tab = ttk.Frame(notebook, padding=12)
    conflicts_tab = ttk.Frame(notebook, padding=12)
    history_tab = ttk.Frame(notebook, padding=12)
    notebook.add(sources_tab, text="Źródła")
    notebook.add(changes_tab, text="Zmiany / zlecenia")
    notebook.add(conflicts_tab, text="Konflikty A ↔ B")
    notebook.add(history_tab, text="Historia i wydruk")

    source_a = tk.StringVar(window, value=str(state.get("source_path") or ""))
    source_b = tk.StringVar(window, value=str(state.get("source_path_b") or ""))
    sheet_a = tk.StringVar(window, value=state.get("source_sheet") or DEFAULT_PLAN_SHEET)
    sheet_b = tk.StringVar(window, value=state.get("source_sheet_b") or DEFAULT_PLAN_SHEET)
    feedback = tk.StringVar(window, value="Sprawdzanie nie zatwierdza ani nie drukuje zleceń.")
    source_status: dict[str, tk.StringVar] = {}
    latest = {"payload": getattr(owner, "_excel_plan_import", None), "manual": None, "scope": None}

    def saved_source_scope():
        options = load_auto_state()
        return (
            options.get("source_path") or "", options.get("source_path_b") or "",
            options.get("source_sheet") or DEFAULT_PLAN_SHEET,
            options.get("source_sheet_b") or DEFAULT_PLAN_SHEET,
        )

    def draft_source_scope():
        a, b, sa, sb = (var.get().strip() for var in (source_a, source_b, sheet_a, sheet_b))
        return a, b, sa or (DEFAULT_PLAN_SHEET if not a else ""), sb or (DEFAULT_PLAN_SHEET if not b else "")

    def save_options() -> bool:
        if scanning["active"]:
            messagebox.showwarning("Plan Excel", "Poczekaj na zakończenie odczytu.", parent=window)
            return False
        a, b, sa, sb = draft_source_scope()
        if (a and not sa) or (b and not sb):
            messagebox.showwarning("Plan Excel", "Wybierz arkusz dla każdego podłączonego pliku.", parent=window)
            return False
        if not a and b:
            messagebox.showwarning("Plan Excel", "Wskaż Excel A albo odłącz też Excel B.", parent=window)
            return False
        if (a and not Path(a).is_file()) or (b and not Path(b).is_file()):
            messagebox.showwarning("Plan Excel", "Wskazany plik jest niedostępny.", parent=window)
            return False
        try:
            save_auto_state(source_path=a, source_path_b=b, source_sheet=sa, source_sheet_b=sb)
        except Exception as exc:
            messagebox.showerror("Nie zapisano źródeł", str(exc), parent=window)
            return False
        owner._excel_auto_source_path = a
        settings_draft.mark_clean()
        latest.update(payload=None, manual=None, scope=None)
        owner._excel_plan_import = None
        render()
        feedback.set("Źródła zapisane. Odczyt możesz uruchomić przyciskiem „Sprawdź teraz”.")
        return True

    def choose_file(variable: tk.StringVar) -> None:
        candidate = filedialog.askopenfilename(
            parent=window, title="Wybierz plik planu produkcji",
            filetypes=(("Excel", "*.xlsx"), ("Wszystkie pliki", "*.*")),
        )
        if candidate:
            variable.set(str(Path(candidate).resolve()))

    ttk.Label(
        sources_tab,
        text="Oba źródła są równorzędne. WM czyta tylko chwilowe kopie plików.",
    ).pack(anchor="w", pady=(0, 12))
    def load_sheet_names(variable, combo):
        path = variable.get().strip()
        if not path:
            messagebox.showinfo("Arkusze Excel", "Najpierw wybierz plik.", parent=window)
            return
        try:
            values = parse_from_detached_copy(path, list_workbook_sheets)
        except Exception as exc:
            messagebox.showerror("Arkusze Excel", str(exc), parent=window)
            return
        # Sam odczyt nazw niczego nie wybiera ani nie zapisuje.
        combo.configure(values=values)

    for label, variable, sheet_var in (("A — Oryginał", source_a, sheet_a), ("B — Kopia", source_b, sheet_b)):
        outer = ttk.LabelFrame(sources_tab, text=label, padding=9)
        outer.pack(fill="x", pady=(0, 8))
        line = ttk.Frame(outer)
        line.pack(fill="x")
        entry = ttk.Entry(line, textvariable=variable, state="readonly")
        entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        sheet_line = ttk.Frame(outer)
        sheet_line.pack(fill="x", pady=(5, 0))
        ttk.Label(sheet_line, text="Arkusz:").pack(side="left")
        sheets = ttk.Combobox(sheet_line, textvariable=sheet_var, width=25)
        sheets.pack(side="left", padx=6)
        variable.trace_add("write", lambda *_args, combo=sheets: combo.configure(values=()))
        ttk.Button(line, text="Wybierz plik…", command=lambda var=variable: choose_file(var)).pack(side="left")
        ttk.Button(sheet_line, text="Pobierz listę arkuszy",
                   command=lambda var=variable, combo=sheets: load_sheet_names(var, combo)).pack(side="left")
        if label.startswith("B"):
            ttk.Button(line, text="Odłącz B", command=lambda: source_b.set("")).pack(side="left", padx=(7, 0))
        source_status[label[0]] = tk.StringVar(window, value="Jeszcze nie odczytano")
        ttk.Label(outer, textvariable=source_status[label[0]]).pack(anchor="w", pady=(5, 0))
    options = ttk.Frame(sources_tab, padding=(0, 7))
    options.pack(fill="x")
    save_settings = ttk.Button(options, text="Zapisz źródła", command=save_options)
    save_settings.pack(side="left")
    ttk.Label(options, text="Odczyt, zatwierdzanie i drukowanie tylko na żądanie.").pack(
        side="left", padx=(12, 0)
    )

    changes_tab.rowconfigure(1, weight=1)
    changes_tab.columnconfigure(0, weight=1)
    change_actions = ttk.Frame(changes_tab)
    change_actions.grid(row=0, column=0, sticky="ew", pady=(0, 7))
    change_summary = tk.StringVar(window, value="Brak bieżącej analizy.")
    columns = ("source", "order", "product", "qty", "date", "status", "note")
    labels = ("Excel", "Nr zlec.", "Produkt", "Ilość", "Termin", "Dopasowanie", "Uwagi")
    widths = (75, 92, 325, 75, 115, 155, 380)
    body = ttk.Frame(changes_tab)
    body.grid(row=1, column=0, sticky="nsew")
    body.rowconfigure(0, weight=1)
    body.columnconfigure(0, weight=1)
    tree = ttk.Treeview(body, columns=columns, show="headings")
    for col, label, width in zip(columns, labels, widths):
        tree.heading(col, text=label)
        tree.column(col, width=width, anchor="w", stretch=col in {"product", "note"})
    tree.grid(row=0, column=0, sticky="nsew")
    yscroll = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
    xscroll = ttk.Scrollbar(body, orient="horizontal", command=tree.xview)
    yscroll.grid(row=0, column=1, sticky="ns")
    xscroll.grid(row=1, column=0, sticky="ew")
    tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
    ttk.Label(changes_tab, textvariable=change_summary).grid(row=2, column=0, sticky="w", pady=(8, 0))

    conflicts_tab.rowconfigure(0, weight=1)
    conflicts_tab.columnconfigure(0, weight=1)
    conflict_list = ttk.Frame(conflicts_tab)
    conflict_list.grid(row=0, column=0, sticky="nsew", pady=(0, 7))
    conflict_list.rowconfigure(0, weight=1)
    conflict_list.columnconfigure(0, weight=1)
    conflict_tree = ttk.Treeview(
        conflict_list, columns=("order", "product", "change", "a", "b"),
        show="headings", height=5, selectmode="browse",
    )
    for col, label, width, minimum in (
        ("order", "Nr zlec.", 78, 64),
        ("product", "Produkt", 260, 100),
        ("change", "Co się różni", 160, 105),
        ("a", "Excel A", 93, 73),
        ("b", "Excel B", 93, 73),
    ):
        conflict_tree.heading(col, text=label)
        conflict_tree.column(col, width=width, minwidth=minimum, stretch=col in {"product", "change"},
                             anchor="center" if col in {"order", "a", "b"} else "w")
    conflict_tree.grid(row=0, column=0, sticky="nsew")
    conflict_scroll = ttk.Scrollbar(conflict_list, orient="vertical", command=conflict_tree.yview)
    conflict_scroll.grid(row=0, column=1, sticky="ns")
    conflict_tree.configure(yscrollcommand=conflict_scroll.set)
    conflict_records = {}
    decision_buttons = []

    detail = ttk.LabelFrame(conflicts_tab, text="Porównanie zaznaczonej pozycji", padding=(7, 5))
    detail.grid(row=1, column=0, sticky="ew", pady=(0, 6))
    detail.grid_remove()  # Pełne dane nie zajmują miejsca, dopóki użytkownik ich nie otworzy.
    detail.columnconfigure(0, weight=1, uniform="excel-side")
    detail.columnconfigure(1, weight=1, uniform="excel-side")
    conflict_detail = tk.StringVar(window)
    detail_label = ttk.Label(detail, textvariable=conflict_detail, justify="left")
    detail_label.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 5))
    detail.bind("<Configure>", lambda event: detail_label.configure(wraplength=max(200, event.width - 22)))
    from ui_theme import get_theme_color

    details_by_source = {}
    for index, key in enumerate(("A", "B")):
        card = ttk.LabelFrame(detail, text=f"Excel {key}", padding=3)
        card.grid(row=1, column=index, sticky="nsew", padx=(0, 5) if index == 0 else (5, 0))
        data_box = tk.Text(
            card, height=5, width=12, wrap="word", padx=5, pady=4,
            state="disabled", bg=get_theme_color("bg", fallback="#171a1f"),
            fg=get_theme_color("fg", fallback="#e9eef3"),
        )
        bar = ttk.Scrollbar(card, orient="vertical", command=data_box.yview)
        bar.pack(side="right", fill="y")
        data_box.configure(yscrollcommand=bar.set)
        data_box.pack(side="left", fill="both", expand=True)
        details_by_source[key] = data_box

    def show_conflict_details(_event=None):
        iid = next(iter(conflict_tree.selection()), "")
        conflict = conflict_records.get(iid)
        for button in decision_buttons:
            button.configure(state="normal" if conflict and conflict.get("signature") else "disabled")
        details_toggle.configure(state="normal" if conflict else "disabled")
        if not conflict:
            hide_details()
            conflict_detail.set("Wybierz pozycję z listy albo uruchom „Sprawdź teraz”.")
        else:
            change, _, _ = compact_conflict_fields(conflict)
            ident = str(conflict.get("key") or "").partition("|")[0]
            text = f"Zlecenie {ident} · {change}"
            if not conflict.get("signature"):
                text += " · Rozróżnij powtarzające się partie w źródle."
            hint = conflict.get("hint")
            if hint:
                text += f" · Wcześniej wybierano Excel {hint['source']} ({hint['count']} podobne decyzje)."
            conflict_detail.set(text)
        for key, box in details_by_source.items():
            box.configure(state="normal")
            box.delete("1.0", "end")
            if conflict:
                box.insert("1.0", conflict_side_details(conflict.get(key)))
            box.configure(state="disabled")

    conflict_tree.bind("<<TreeviewSelect>>", show_conflict_details)

    history_tab.rowconfigure(0, weight=1)
    history_tab.columnconfigure(0, weight=1)
    history_text = tk.Text(history_tab, wrap="word", state="disabled")
    history_text.grid(row=0, column=0, sticky="nsew")
    history_scroll = ttk.Scrollbar(history_tab, orient="vertical", command=history_text.yview)
    history_scroll.grid(row=0, column=1, sticky="ns")
    history_text.configure(yscrollcommand=history_scroll.set)

    def render(payload: dict | None = None) -> None:
        if isinstance(payload, dict):
            latest["payload"] = payload
            owner._excel_plan_import = payload
            runtime._refresh_auto_pending(owner)
        data = latest["payload"] if isinstance(latest["payload"], dict) else {}
        tree.delete(*tree.get_children())
        for row in data.get("rows") or []:
            if not isinstance(row, dict):
                continue
            tree.insert("", "end", values=(
                row.get("source_tag", "A"), row.get("nr_zlec", ""),
                row.get("produkt", ""), row.get("ilosc", ""),
                row.get("data_wysylki", ""),
                row.get("match_category") or row.get("match_status", ""),
                row.get("match_note", ""),
            ))
        selected_conflict = conflict_records.get(next(iter(conflict_tree.selection()), ""), {}).get("key")
        conflicts = saved_dual_conflicts(*saved_source_scope())
        conflict_tree.delete(*conflict_tree.get_children())
        conflict_records.clear()
        for idx, conflict in enumerate(conflicts):
            iid = str(idx)
            conflict_records[iid] = conflict
            key = str(conflict.get("key") or "")
            order, separator, product_key = key.partition("|")
            if not separator:
                order, product_key = "", key
            source, separator, product = product_key.partition(":")
            if not separator or source not in {"WM", "EXCEL"}:
                product = product_key
            change, a_value, b_value = compact_conflict_fields(conflict)
            original = next(iter((conflict.get("A") or []) + (conflict.get("B") or [])), {})
            heading = str(original.get("produkt") or product)
            conflict_tree.insert("", "end", iid=iid, values=(order, heading, change, a_value, b_value))
            if key == selected_conflict:
                conflict_tree.selection_set(iid)
                conflict_tree.see(iid)
        show_conflict_details()
        counts = data.get("match_summary") or {}
        change_summary.set(
            f"Pozycje: {len(data.get('rows') or [])}   |   "
            f"Znalezione: {counts.get('Znaleziony w WM', 0)}   |   "
            f"Konflikty A/B: {len(conflicts)}   |   "
            f"Odczyt niepełny: {len(data.get('dual_source_errors') or [])}"
        )
        state_now = load_dual_state()
        from login_summary_runtime import _saved_excel_scan_status
        options_now = load_auto_state()
        scan_labels = dict(_saved_excel_scan_status(options_now, state_now))
        for label in ("A", "B"):
            source_status[label].set(scan_labels.get(label, ("Nie podłączono pliku", ""))[0])
        history_text.configure(state="normal")
        history_text.delete("1.0", "end")
        for event in reversed((state_now.get("history") or [])[-100:]):
            history_text.insert(
                "end", f"{event.get('at', '')}  |  {event.get('event', '')}"
                f"  {event.get('key', '')}  {event.get('decision', '')}"
                f"  {event.get('changes', '')}  {event.get('errors', '')}\n"
            )
        history_text.configure(state="disabled")

    scanning = {"active": False}

    def scan_now() -> None:
        if scanning["active"]:
            return
        scope = saved_source_scope()
        source = scope[0]
        if draft_source_scope() != scope:
            messagebox.showwarning("Plan Excel", "Najpierw zapisz zmienione źródła na zakładce „Źródła”.", parent=window)
            notebook.select(sources_tab)
            return
        if not source:
            messagebox.showwarning("Plan Excel", "Najpierw wskaż Excel A.", parent=window)
            return
        scanning["active"] = True
        latest.update(manual=None, scope=None)
        feedback.set("Odczytuję zapisane źródła z odłączonych kopii…")
        def worker():
            try:
                payload = runtime._load_auto_payload(owner, source)
                error = ""
            except Exception as exc:
                payload, error = None, str(exc)
            def finish():
                scanning["active"] = False
                if error:
                    render()
                    feedback.set("Błąd odczytu: " + error)
                elif saved_source_scope() != scope:
                    feedback.set("Źródła zmieniły się podczas odczytu. Kliknij „Sprawdź teraz” ponownie.")
                else:
                    latest.update(manual=payload, scope=scope)
                    render(payload)
                    feedback.set("Zakończono porównanie. Zmiany są gotowe do przeglądu.")
            try:
                window.after(0, finish)
            except Exception:
                pass
        threading.Thread(target=worker, name="WM-Excel-Dwa-Zrodla", daemon=True).start()

    ttk.Button(change_actions, text="1. Sprawdź teraz", command=scan_now).pack(side="left")
    def approve_selected():
        payload = latest["manual"]
        if settings_draft.pending:
            messagebox.showwarning("Zatwierdź wybrane", "Najpierw zapisz albo cofnij zmiany źródeł.", parent=window)
            notebook.select(sources_tab)
            return
        if (not isinstance(payload, dict) or payload.get("dual_source_errors")
                or latest["scope"] != saved_source_scope()):
            messagebox.showinfo("Zatwierdź wybrane", "Najpierw wykonaj pełne „Sprawdź teraz”.", parent=window)
            return
        runtime.show_excel_sync_preview(owner, payload)

    ttk.Button(
        change_actions, text="2. Zatwierdź wybrane…", command=approve_selected,
    ).pack(side="left", padx=(10, 0))
    ttk.Button(
        change_actions, text="3. Drukuj zapisane…",
        command=lambda: runtime.show_excel_print_picker(owner, parent=window),
    ).pack(side="left", padx=(10, 0))
    ttk.Button(
        change_actions, text="Przypisz Produkt WM…",
        command=lambda: runtime._show_excel_import_preview(
            owner, latest["payload"]
        ) if isinstance(latest["payload"], dict) else messagebox.showinfo(
            "Dopasowanie", "Najpierw wykonaj analizę.", parent=window
        ),
    ).pack(side="left", padx=(10, 0))


    def choose_conflict(decision: str) -> None:
        if settings_draft.pending:
            messagebox.showwarning("Konflikty", "Najpierw zapisz albo cofnij zmiany źródeł.", parent=window)
            return
        chosen = conflict_tree.selection()
        record = conflict_records.get(chosen[0]) if chosen else None
        if not record:
            messagebox.showinfo("Konflikty", "Najpierw zaznacz konflikt.", parent=window)
            return
        if not record.get("signature"):
            messagebox.showwarning(
                "Konflikty",
                "Zduplikowane partie wymagają osobnych stabilnych identyfikatorów.",
                parent=window,
            )
            return
        values = {}
        if decision == "Własne":
            qty = simpledialog.askfloat(
                "Własne wartości", "Ilość sztuk:", minvalue=0.001, parent=window
            )
            if qty is None:
                return
            date = simpledialog.askstring(
                "Własne wartości", "Termin (RRRR-MM-DD):", parent=window
            )
            if date is None:
                return
            try:
                datetime.strptime(date, "%Y-%m-%d")
            except ValueError:
                messagebox.showerror("Termin", "Podaj termin RRRR-MM-DD.", parent=window)
                return
            process = simpledialog.askstring(
                "Własne wartości", "Proces:", parent=window
            )
            if process is None:
                return
            values = {"ilosc": qty, "data_wysylki": date, "proces": process}
        try:
            resolve_dual_conflict(
                record["key"], record["signature"], decision, values,
                user=str(getattr(owner, "login", "") or "operator WM"),
                source_scope=saved_source_scope()[:2], sheet_scope=saved_source_scope()[2:],
            )
        except ValueError as exc:
            render()
            messagebox.showwarning("Konflikty", str(exc), parent=window)
            return
        latest["manual"] = None
        render()
        feedback.set("Zapisano decyzję. Ponawiam analizę; zlecenia nie zostały zapisane.")
        scan_now()

    decision_bar = ttk.Frame(conflicts_tab)
    decision_bar.grid(row=2, column=0, sticky="ew")

    def hide_details():
        detail.grid_remove()
        details_toggle.configure(text="Szczegóły A/B ▸")

    def toggle_details():
        if detail.winfo_manager():
            hide_details()
        else:
            detail.grid()
            details_toggle.configure(text="Ukryj szczegóły ▾")

    details_toggle = ttk.Button(decision_bar, text="Szczegóły A/B ▸", state="disabled", command=toggle_details)
    details_toggle.pack(side="right")
    for label, action in (
        ("Przyjmij Excel A", "A"), ("Przyjmij Excel B", "B"),
        ("Własne wartości…", "Własne"),
    ):
        button = ttk.Button(
            decision_bar, text=label, state="disabled",
            command=lambda decision=action: choose_conflict(decision)
        )
        button.pack(side="left", padx=(0, 8))
        decision_buttons.append(button)
    ttk.Button(
        decision_bar, text="Odłóż", command=lambda: feedback.set(
            "Konflikt pozostaje do wyjaśnienia — niczego nie zapisano."
        )
    ).pack(side="left")

    ttk.Label(
        history_tab,
        text="Drukowanie jest możliwe tylko dla zapisanych zleceń WM, nie po samym odczycie Excela.",
    ).grid(row=1, column=0, sticky="w", pady=(9, 0))
    ttk.Label(window, textvariable=feedback).pack(fill="x", padx=13, pady=(0, 10))

    from planista_catalog_draft import CatalogDraft
    settings_vars = (source_a, source_b, sheet_a, sheet_b)
    settings_draft = CatalogDraft(save_settings, lambda: tuple(var.get() for var in settings_vars))
    settings_draft.watch(*settings_vars)

    def close_window():
        if settings_draft.confirm_discard():
            window.destroy()

    def focus_conflict(key: str = ""):
        notebook.select(conflicts_tab if key else changes_tab)
        if key:
            render()
            iid = next((iid for iid, row in conflict_records.items() if row.get("key") == key), None)
            if iid is not None:
                conflict_tree.selection_set(iid)
                conflict_tree.focus(iid)
                conflict_tree.see(iid)
                conflict_tree.focus_set()
                show_conflict_details()
            else:
                feedback.set("Ten konflikt już nie figuruje w kolejce.")
        elif not source_a.get().strip():
            notebook.select(sources_tab)

    window._wm_dual_refresh = render
    window._wm_focus_excel = focus_conflict
    window._wm_confirm_order_draft = settings_draft.confirm_discard
    window.protocol("WM_DELETE_WINDOW", close_window)
    render()
    if conflict_key or show_work:
        focus_conflict(conflict_key)
    from planista_modern_ui import apply_row_colors, apply_styles
    modern = bool(getattr(owner.root, "_wm_planista_modern", False))
    if modern:
        apply_styles(window, True)
    apply_row_colors(tree, {}, modern=modern)
    apply_row_colors(conflict_tree, {}, modern=modern)
