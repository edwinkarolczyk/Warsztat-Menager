"""Desktop diagnostics: read-only report, background scan and local export."""

import json
from queue import Empty, Queue
from threading import Thread
from tkinter import filedialog, messagebox, ttk

from wm_diagnostics import AREAS, VERSION, permitted, scan_runtime

STATUS = {
    "ok": "OK", "error": "Błąd", "warning": "Ostrzeżenie",
    "unchecked": "Nie sprawdzono",
}


def ordered_issues(report):
    ranks = {"error": 0, "warning": 1, "unchecked": 2}
    return sorted(report["issues"], key=lambda issue: ranks.get(issue["severity"], 3))


def comparison_text(comparison):
    history = comparison["history"]
    historical = (
        f"Zarezerwowano: {history['reserved']}  |  Zwolniono: {history['released']}\n"
        f"Saldo: {history['balance']} ({history['events']} wpisów; bez ustalonej jednostki)"
    )
    current = comparison["current"]
    if current is None:
        warehouse = "Brak pełnego zapisu stanu i rezerwacji na karcie Magazynu."
    else:
        unit = current["unit"]
        warehouse = (
            f"Stan: {current['physical']} {unit}  |  Dostępne: {current['available']} {unit}\n"
            f"Zarezerwowane łącznie: {current['reserved_all']} {unit}"
        )
    return historical, warehouse


def report_text(report):
    counts = report["summary"]
    lines = [
        f"Diagnostyka WM/WMM {report['version']} · {report['scanned_at']}",
        f"Błędy: {counts['errors']} · Ostrzeżenia: {counts['warnings']} · "
        f"Niepełne obszary: {counts['unchecked']}",
    ]
    for issue in ordered_issues(report):
        name = f" [{issue['object_id']}]" if issue["object_id"] else ""
        lines.append(
            f"{STATUS[issue['severity']]} · {AREAS[issue['area']]}{name}: {issue['message']}"
        )
        comparison = issue.get("reservation_comparison")
        if comparison:
            historical, warehouse = comparison_text(comparison)
            lines.extend(("  Historia zlecenia: " + historical.replace("\n", "; "),
                          "  Karta Magazynu w chwili skanu: " + warehouse.replace("\n", "; ")))
        if issue.get("next_step"):
            lines.append("  Co zrobić: " + issue["next_step"])
    if not report["issues"]:
        lines.append("Brak uwag w wykonanych kontrolach.")
    return "\n".join(lines)


def issue_key(issue):
    return issue["area"], issue["code"], issue["object_id"]


def check_again_result(report, key):
    area, _code, object_id = key
    label = object_id or AREAS[area]
    if any(issue_key(issue) == key for issue in report["issues"]):
        return f"{label}: ten problem nadal występuje."
    if not any(row["id"] == area and row["complete"] for row in report["sections"]):
        return f"{label}: kontrola niepełna. Nie potwierdzono poprawy."
    return f"{label}: ten problem nie pojawił się w nowym skanie."


def repair_destination(issue):
    if issue.get("order_id") and issue["code"] in {"UNIT_CONFLICT", "DISPATCH_UNIT"}:
        return "planowanie", issue["order_id"], "materials", "Otwórz materiały zlecenia"
    if issue.get("warehouse_item_id") and issue["code"] == "POSSIBLE_ORPHAN":
        return "magazyn", issue["warehouse_item_id"], "reservations", "Otwórz historię rezerwacji"
    return None


def open_diagnostics(root, parent, login=None, rola=None):
    if not login or not permitted(rola):
        ttk.Label(parent, text="Diagnostyka: brak uprawnień.").pack(pady=20)
        return None

    panel = ttk.Frame(parent, padding=12)
    panel.pack(fill="both", expand=True)
    ttk.Label(panel, text=f"Diagnostyka WM/WMM — {VERSION}",
              font=("Segoe UI", 17, "bold")).pack(anchor="w")
    ttk.Label(panel, text="Tryb odczytu • dane na dysku • bez zmian produkcyjnych"
              ).pack(anchor="w", pady=(2, 10))
    controls = ttk.Frame(panel)
    controls.pack(fill="x")
    status = ttk.Label(panel, text="Oczekiwanie na kontrolę…")
    status.pack(anchor="w", pady=6)
    summary = ttk.Treeview(panel, columns=("area", "state", "checked", "issues"),
                           show="headings", height=6)
    for col, title, width in (
        ("area", "Obszar", 280), ("state", "Wynik", 145),
        ("checked", "Kontrole", 75), ("issues", "Uwagi", 65),
    ):
        summary.heading(col, text=title)
        summary.column(col, width=width, stretch=col == "area")
    summary.pack(fill="x", pady=(2, 10))
    filters = ttk.Frame(panel)
    filters.pack(fill="x")
    ttk.Label(filters, text="Wyniki:").pack(side="left")
    filter_box = ttk.Combobox(
        filters, state="readonly",
        values=("Wszystkie", "Błędy", "Ostrzeżenia", "Nie sprawdzono"),
        width=19,
    )
    filter_box.current(0)
    filter_box.pack(side="left", padx=6)
    frame = ttk.Frame(panel)
    frame.pack(fill="both", expand=True, pady=(6, 0))
    tree = ttk.Treeview(frame, columns=("severity", "area", "object", "message"),
                        show="headings", selectmode="browse")
    scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    horizontal = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
    frame.rowconfigure(0, weight=1)
    frame.columnconfigure(0, weight=1)
    tree.grid(row=0, column=0, sticky="nsew")
    scroll.grid(row=0, column=1, sticky="ns")
    horizontal.grid(row=1, column=0, sticky="ew")
    for col, title, width in (
        ("severity", "Waga", 125), ("area", "Obszar", 180),
        ("object", "ID / plik", 145), ("message", "Opis", 540),
    ):
        tree.heading(col, text=title)
        tree.column(col, width=width, stretch=col == "message")
    detail = ttk.Label(panel, text="", wraplength=800, justify="left")
    detail.pack(fill="x", pady=6)

    comparison_panel = ttk.Frame(panel)
    comparison_labels = []
    for column, title in enumerate(("Historia zlecenia", "Karta Magazynu w chwili skanu")):
        comparison_panel.columnconfigure(column, weight=1, uniform="comparison")
        box = ttk.LabelFrame(comparison_panel, text=title, padding=6)
        box.grid(row=0, column=column, padx=(0, 6), sticky="nsew")
        box.columnconfigure(0, weight=1)
        label = ttk.Label(box, text="", justify="left", wraplength=280)
        label.grid(row=0, column=0, sticky="new")
        box.bind("<Configure>", lambda event, target=label:
                 target.configure(wraplength=max(80, event.width - 18)))
        comparison_labels.append(label)

    def open_material():
        issue = selected_issue()
        item_id = issue.get("warehouse_item_id") if issue else None
        navigate = getattr(root, "_wm_open_module", None)
        if item_id and callable(navigate):
            if not navigate("magazyn", item_id, exact=True, open_card=True):
                messagebox.showinfo("Diagnostyka", f"Nie można otworzyć karty {item_id}. "
                                    "Sprawdź, czy karta nadal istnieje i masz dostęp do Magazynu.",
                                    parent=root)

    material_button = ttk.Button(comparison_panel, text="Otwórz kartę surowca",
                                 command=open_material)
    material_button.grid(row=1, column=0, columnspan=2, sticky="w", pady=4)
    actions = ttk.Frame(panel)
    actions.pack(fill="x", pady=(0, 3))
    target_button = ttk.Button(actions)
    why_button = ttk.Button(actions, text="Dlaczego nie mogę zapisać?")
    recheck_button = ttk.Button(actions, text="Sprawdź ponownie")
    recheck_status = ttk.Label(panel, text="")
    recheck_status.pack(fill="x")

    resume = getattr(root, "_wm_diagnostics_return", None)
    if resume is not None:
        delattr(root, "_wm_diagnostics_return")
    resume_key = resume[1] if resume and resume[0] == login else None
    state = {"report": None, "running": False, "recheck": None}
    results = Queue()
    issue_rows = {}

    def render_issues(_event=None):
        tree.delete(*tree.get_children())
        issue_rows.clear()
        detail.configure(text="")
        comparison_panel.pack_forget()
        sync_actions(None)
        report = state["report"]
        if report is None:
            return
        wanted = ("", "error", "warning", "unchecked")[filter_box.current()]
        for issue in ordered_issues(report):
            if wanted and issue["severity"] != wanted:
                continue
            row_id = tree.insert("", "end", values=(
                STATUS[issue["severity"]], AREAS[issue["area"]],
                issue["object_id"], issue["message"],
            ))
            issue_rows[row_id] = issue

    def selected_issue():
        selected = tree.selection()
        return issue_rows.get(selected[0]) if selected else None

    def open_repair_destination():
        issue = selected_issue()
        destination = repair_destination(issue) if issue else None
        navigate = getattr(root, "_wm_open_module", None)
        if destination and callable(navigate):
            module, code, page, _label = destination
            root._wm_diagnostics_return = (login, issue_key(issue))
            if not navigate(module, code, exact=True, detail=page):
                if panel.winfo_exists():
                    delattr(root, "_wm_diagnostics_return")
                messagebox.showinfo(
                    "Diagnostyka",
                    f"Nie można otworzyć {code}. Sprawdź dostęp do modułu i czy pozycja nadal istnieje.",
                    parent=root,
                )

    def explain_edit():
        issue = selected_issue()
        if issue and issue.get("edit_help"):
            messagebox.showinfo("Dlaczego nie mogę zapisać?", issue["edit_help"], parent=panel)

    def recheck_selected():
        issue = selected_issue()
        if issue:
            start_scan(issue_key(issue))

    target_button.configure(command=open_repair_destination)
    why_button.configure(command=explain_edit)
    recheck_button.configure(command=recheck_selected)

    def sync_actions(issue):
        for button in (target_button, why_button, recheck_button):
            button.pack_forget()
        if issue:
            destination = repair_destination(issue)
            if destination and callable(getattr(root, "_wm_open_module", None)):
                target_button.configure(text=destination[3])
                target_button.pack(side="left", padx=(0, 6))
            if issue.get("edit_help"):
                why_button.pack(side="left", padx=(0, 6))
            recheck_button.pack(side="left")

    def show_detail(_event=None):
        issue = selected_issue()
        sync_actions(issue)
        if not issue:
            detail.configure(text="")
            comparison_panel.pack_forget()
            return
        step = issue.get("next_step")
        detail.configure(text=issue["message"] + (f"\nCo zrobić: {step}" if step else ""))
        comparison = issue.get("reservation_comparison")
        if comparison:
            for label, value in zip(comparison_labels, comparison_text(comparison)):
                label.configure(text=value)
            comparison_panel.pack(fill="x")
            active = issue.get("warehouse_item_id") and callable(getattr(root, "_wm_open_module", None))
            material_button.configure(state="normal" if active else "disabled")
        else:
            comparison_panel.pack_forget()

    tree.bind("<<TreeviewSelect>>", show_detail)
    filter_box.bind("<<ComboboxSelected>>", render_issues)

    def format_report():
        return json.dumps(state["report"], ensure_ascii=False, indent=2)

    def copy_report():
        if state["report"] is not None:
            root.clipboard_clear()
            root.clipboard_append(format_report())
            status.configure(text="Raport skopiowany do schowka.")

    def copy_summary():
        if state["report"] is not None:
            root.clipboard_clear()
            root.clipboard_append(report_text(state["report"]))
            status.configure(text="Czytelny skrót raportu skopiowany do schowka.")

    def save_report():
        if state["report"] is None:
            return
        filename = filedialog.asksaveasfilename(
            parent=panel, title="Eksport raportu diagnostyki",
            defaultextension=".json", filetypes=[("Raport JSON", "*.json")],
            initialfile="wm_diagnostics.json",
        )
        if filename:
            try:
                # The only write here is an explicitly selected report file.
                from pathlib import Path
                with Path(filename).open("x", encoding="utf-8") as handle:
                    handle.write(format_report())
                status.configure(text="Raport zapisany.")
            except FileExistsError:
                messagebox.showerror("Diagnostyka",
                                     "Wybierz nową nazwę pliku raportu.",
                                     parent=panel)
            except OSError as exc:
                messagebox.showerror("Diagnostyka", str(exc), parent=panel)

    def worker():
        try:
            results.put((scan_runtime(), None))
        except Exception as exc:
            # Never mistake an unexpected scan exception for a clean result.
            results.put((None, str(exc)))

    def poll():
        if not panel.winfo_exists():
            return
        try:
            report, error = results.get_nowait()
        except Empty:
            panel.after(100, poll)
            return
        recheck = state["recheck"]
        state.update(report=report, running=False, recheck=None)
        scan_button.configure(state="normal")
        summary.delete(*summary.get_children())
        render_issues()
        if error is not None:
            status.configure(text=f"Skan nieukończony: {error}")
            if recheck:
                recheck_status.configure(text="Nie potwierdzono poprawy. Skan nie został ukończony.")
            return
        counts = report["summary"]
        status.configure(text=(
            f"{report['scanned_at']} | OK: {counts['ok']} | "
            f"Błędy: {counts['errors']} | Ostrzeżenia: {counts['warnings']} | "
            f"Niepełne obszary: {counts['unchecked']}"
        ))
        for section in report["sections"]:
            label = STATUS[section["status"]]
            if not section["complete"] and section["status"] != "unchecked":
                label += " (niepełne)"
            summary.insert("", "end", values=(
                section["name"], label, section["checked"], section["issues"],
            ))
        if recheck:
            recheck_status.configure(text=check_again_result(report, recheck))
            for row, issue in issue_rows.items():
                if issue_key(issue) == recheck:
                    tree.selection_set(row)
                    tree.focus(row)
                    tree.see(row)
                    show_detail()
                    break
        copy_button.configure(state="normal")
        summary_button.configure(state="normal")
        export_button.configure(state="normal")

    def start_scan(recheck=None):
        if state["running"]:
            return
        state.update(running=True, report=None, recheck=recheck)
        recheck_status.configure(text="Sprawdzam zaznaczony problem…" if recheck else "")
        scan_button.configure(state="disabled")
        copy_button.configure(state="disabled")
        summary_button.configure(state="disabled")
        export_button.configure(state="disabled")
        summary.delete(*summary.get_children())
        render_issues()
        status.configure(text="Trwa skanowanie zapisanych danych…")
        Thread(target=worker, daemon=True).start()
        panel.after(100, poll)

    scan_button = ttk.Button(controls, text="Skanuj ponownie", command=start_scan)
    scan_button.pack(side="left")
    copy_button = ttk.Button(controls, text="Kopiuj JSON", command=copy_report,
                             state="disabled")
    copy_button.pack(side="left", padx=6)
    summary_button = ttk.Button(controls, text="Kopiuj skrót", command=copy_summary,
                                state="disabled")
    summary_button.pack(side="left", padx=(0, 6))
    export_button = ttk.Button(controls, text="Eksport JSON", command=save_report,
                               state="disabled")
    export_button.pack(side="left")
    panel.after_idle(start_scan, resume_key)
    return panel
