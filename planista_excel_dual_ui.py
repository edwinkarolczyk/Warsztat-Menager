# WM-VERSION: 0.1
# Plik: planista_excel_dual_ui.py
"""Jedno okno zarządzania zewnętrznym planem Excel; bez zmiany silnika zleceń."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from planista_excel_auto_runtime import load_auto_state, save_auto_state
from planista_excel_dual_runtime import (
    describe_conflict_side, load_dual_state, resolve_dual_conflict, saved_dual_conflicts,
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
    window.geometry("1210x740")
    window.minsize(920, 560)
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
    feedback = tk.StringVar(window, value="Sprawdzanie nie zatwierdza ani nie drukuje zleceń.")
    source_status: dict[str, tk.StringVar] = {}
    latest = {"payload": getattr(owner, "_excel_plan_import", None), "manual": None, "scope": None}

    def saved_source_scope():
        options = load_auto_state()
        return tuple(str(options.get(key) or "").strip() for key in ("source_path", "source_path_b"))

    def save_options() -> bool:
        a, b = source_a.get().strip(), source_b.get().strip()
        if not a and b:
            messagebox.showwarning("Plan Excel", "Wskaż Excel A albo odłącz też Excel B.", parent=window)
            return False
        if (a and not Path(a).is_file()) or (b and not Path(b).is_file()):
            messagebox.showwarning("Plan Excel", "Wskazany plik jest niedostępny.", parent=window)
            return False
        try:
            save_auto_state(source_path=a, source_path_b=b)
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
    for label, variable in (("A — Oryginał", source_a), ("B — Kopia", source_b)):
        outer = ttk.LabelFrame(sources_tab, text=label, padding=9)
        outer.pack(fill="x", pady=(0, 8))
        line = ttk.Frame(outer)
        line.pack(fill="x")
        entry = ttk.Entry(line, textvariable=variable, state="readonly")
        entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Button(line, text="Wybierz plik…", command=lambda var=variable: choose_file(var)).pack(side="left")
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

    conflicts_tab.rowconfigure(1, weight=1)
    conflicts_tab.columnconfigure(0, weight=1)
    conflict_detail = tk.StringVar(window, value="Wybierz pozycję, aby zobaczyć pełne wartości A/B.")
    ttk.Label(conflicts_tab, textvariable=conflict_detail, wraplength=825, justify="left").grid(
        row=0, column=0, sticky="ew"
    )
    conflict_tree = ttk.Treeview(
        conflicts_tab, columns=("order", "source", "product", "a", "b", "reason"), show="headings", height=11
    )
    for col, label, width in (
        ("order", "Nr zlec.", 65),
        ("source", "Źródło", 60),
        ("product", "Produkt", 150),
        ("a", "Excel A", 270),
        ("b", "Excel B", 270),
        ("reason", "Przyczyna", 350),
    ):
        conflict_tree.heading(col, text=label)
        conflict_tree.column(col, width=width, stretch=col in {"a", "b", "reason"},
                             anchor="center" if col in {"order", "source"} else "w")
    conflict_tree.grid(row=1, column=0, sticky="nsew", pady=(8, 8))
    conflict_records = {}

    def show_conflict_details(_event=None):
        iid = next(iter(conflict_tree.selection()), "")
        conflict = conflict_records.get(iid)
        if not conflict:
            conflict_detail.set("Wybierz pozycję, aby zobaczyć pełne wartości A/B.")
            return
        hint = conflict.get("hint")
        guidance = (f"\nPodpowiedź: wybierano Excel {hint['source']} "
                    f"w {hint['count']} podobnych przypadkach. Decyzja należy do Ciebie.") if hint else ""
        conflict_detail.set(f"A: {describe_conflict_side(conflict.get('A'))}\n"
                            f"B: {describe_conflict_side(conflict.get('B'))}{guidance}")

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
        conflicts = saved_dual_conflicts(source_a.get(), source_b.get())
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
                source, product = "", product_key
            reason = conflict.get("reason", "")
            hint = conflict.get("hint")
            if hint:
                reason += f"  Podpowiedź: {hint['source']} ({hint['count']} wcześniejsze zgodne decyzje)."
            conflict_tree.insert("", "end", iid=iid, values=(
                order, source, product, describe_conflict_side(conflict.get("A")),
                describe_conflict_side(conflict.get("B")), reason,
            ))
            if key == selected_conflict:
                conflict_tree.selection_set(iid)
                conflict_tree.see(iid)
        counts = data.get("match_summary") or {}
        change_summary.set(
            f"Pozycje: {len(data.get('rows') or [])}   |   "
            f"Znalezione: {counts.get('Znaleziony w WM', 0)}   |   "
            f"Konflikty A/B: {len(conflicts)}   |   "
            f"Odczyt niepełny: {len(data.get('dual_source_errors') or [])}"
        )
        state_now = load_dual_state()
        for label in ("A", "B"):
            record = state_now.get("sources", {}).get(label) or {}
            source_status[label].set(
                f"Status: {record.get('status') or 'Nie odczytano'}  |  "
                f"Ostatni odczyt: {record.get('checked_at') or '—'}"
            )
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
        source, second = saved_source_scope()
        if (source_a.get().strip(), source_b.get().strip()) != (source, second):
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
                    feedback.set("Błąd odczytu: " + error)
                elif saved_source_scope() != (source, second):
                    feedback.set("Źródła zmieniły się podczas odczytu. Kliknij „Sprawdź teraz” ponownie.")
                else:
                    latest.update(manual=payload, scope=(source, second))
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
                source_scope=(source_a.get(), source_b.get()),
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
    for label, action in (
        ("Przyjmij Excel A", "A"), ("Przyjmij Excel B", "B"),
        ("Własne wartości…", "Własne"),
    ):
        ttk.Button(
            decision_bar, text=label,
            command=lambda decision=action: choose_conflict(decision)
        ).pack(side="left", padx=(0, 8))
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
    settings_vars = (source_a, source_b)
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
