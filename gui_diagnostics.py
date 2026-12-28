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
        if issue.get("next_step"):
            lines.append("  Co zrobić: " + issue["next_step"])
    if not report["issues"]:
        lines.append("Brak uwag w wykonanych kontrolach.")
    return "\n".join(lines)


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

    state = {"report": None, "running": False}
    results = Queue()
    issue_rows = {}

    def render_issues(_event=None):
        tree.delete(*tree.get_children())
        issue_rows.clear()
        detail.configure(text="")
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

    def show_detail(_event=None):
        selected = tree.selection()
        issue = issue_rows.get(selected[0]) if selected else None
        if not issue:
            return
        step = issue.get("next_step")
        detail.configure(text=issue["message"] + (f"\nCo zrobić: {step}" if step else ""))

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
        state.update(report=report, running=False)
        scan_button.configure(state="normal")
        summary.delete(*summary.get_children())
        render_issues()
        if error is not None:
            status.configure(text=f"Skan nieukończony: {error}")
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
        copy_button.configure(state="normal")
        summary_button.configure(state="normal")
        export_button.configure(state="normal")

    def start_scan():
        if state["running"]:
            return
        state.update(running=True, report=None)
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
    panel.after_idle(start_scan)
    return panel
