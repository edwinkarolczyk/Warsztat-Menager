# WM-VERSION: 0.5
# Plik: planista_excel_runtime.py
# version: 1.12
# 1.12: podgląd importu pozwala ręcznie skorygować datę i odświeża licznik ostrzeżeń.
# 1.11: podgląd importu pozwala ręcznie skorygować datę z automatycznie dobranym rokiem.
# 1.10: podgląd importu opisuje daty, dla których rok został dobrany automatycznie.
# 1.9: walidacja wymiarów także z oznaczenia Produktu WM.
# 1.8: ręczny wybór Produktu WM, zapamiętywanie powiązań, bez zmiany Excela.
# 1.7: dodano ustawiany interwał, automatyczną akceptację bezpiecznych pozycji i wydruk nowych zleceń.
# 1.6: dodano automatyczną pracę na wybranym Excelu z analizą wyłącznie odłączonej kopii i kolejką Do akceptacji.
# 1.5: dodano wyszukiwarkę w podglądzie analizy Excel → Produkty WM.
# 1.4: dodano wejście do kontrolowanego podglądu i zatwierdzania synchronizacji zleceń WM.
# 1.3: znalezione Produkty WM są wyróżniane na zielono i pokazywane na górze podglądu.
# 1.2: zapisuje snapshot pod WM_ROOT i wykrywa zmiany między kolejnymi analizami planu.
# 1.1: po imporcie porównuje każdą pozycję Excel z aktualną kartoteką Produktów WM.
"""UI importu, dopasowania i bezpiecznej analizy zmian planu Excel."""

from __future__ import annotations

from datetime import date, datetime, timezone
from functools import wraps
from pathlib import Path
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from planista_excel_changes import (
    CHANGE_BASELINE,
    CHANGE_CHANGED,
    CHANGE_NEW_ORDER,
    CHANGE_NEW_ROW,
    CHANGE_NONE,
    CHANGE_REMOVED,
    PlanChangeError,
    analyze_and_store_plan_changes,
    last_plan_source_path,
)
from planista_excel_import import DEFAULT_PLAN_SHEET, PlanExcelError, load_production_plan
from planista_excel_dual_runtime import inspect_dual_plans
from planista_excel_mappings import (
    forget_excel_mapping, load_manual_mappings, remember_manual_mapping,
)
from planista_excel_auto_runtime import (
    load_auto_state,
    parse_from_detached_copy,
    save_auto_state,
)
from planista_excel_match import (
    MATCH_CATEGORY_MISSING,
    MATCH_CATEGORY_POSSIBLE,
    MATCH_CATEGORY_DIMENSIONS,
    MATCH_CATEGORY_UNDONE,
    STATUS_AMBIGUOUS,
    STATUS_FOUND,
    STATUS_MISSING,
    excel_mapping_key,
    match_production_plan,
    match_summary_for_rows,
    unmatched_after_undo,
    product_dimensions,
    catalog_product_dimensions,
    normalize_designation,
)
from planista_excel_orders import (
    ACTION_CREATE,
    ACTION_UPDATE,
    build_order_sync_plan,
)
from planista_excel_sync_runtime import show_excel_sync_preview
from ui_context_help import add_help_button
from config_manager import ConfigManager


_IMPORT_HELP = (
    "Wczytuje plan, dopasowuje oznaczenia do Produktów WM i porównuje go z poprzednim snapshotem. "
    "Nie zmienia pliku Excel ani zleceń WM."
)
_CHECK_HELP = (
    "Ponownie odczytuje ostatnio analizowany plik i pokazuje, co zmieniło się od poprzedniego sprawdzenia. "
    "Po analizie zapisuje nowy snapshot pod aktywnym WM_ROOT, ale nie zmienia zleceń."
)
_SYNC_HELP = (
    "Pokazuje, które pozycje mogą utworzyć lub zaktualizować zlecenia WM, a które wymagają wyjaśnienia. "
    "Samo otwarcie podglądu niczego nie zapisuje; zapis wymaga jawnego zaznaczenia i potwierdzenia."
)


def _match_with_current_catalog(payload: dict) -> dict:
    """Porównaj plan z Produktami z aktywnego WM data root."""
    from gui_magazyn_bom import WarehouseModel

    products = WarehouseModel().produkty
    return match_production_plan(payload, products, manual_mappings=load_manual_mappings())


def _load_match_and_compare(path: str, sheet_name: str = DEFAULT_PLAN_SHEET) -> dict:
    """Czytaj zawsze z odłączonej kopii; snapshot zachowuje ścieżkę oryginału."""
    original = Path(path).expanduser().resolve()

    def _parse(copy_path: Path) -> dict:
        payload = load_production_plan(str(copy_path), sheet_name=sheet_name)
        # Parser widzi kopię tymczasową, ale biznesowo źródłem pozostaje oryginał.
        payload["source_name"] = original.name
        payload["source_path"] = str(original)
        return payload

    payload = parse_from_detached_copy(original, _parse)
    payload = _match_with_current_catalog(payload)
    return analyze_and_store_plan_changes(payload)


def _change_summary_text(payload: dict) -> str:
    summary = payload.get("change_summary") if isinstance(payload.get("change_summary"), dict) else {}
    if payload.get("baseline_created"):
        return (
            f"{CHANGE_BASELINE}: {summary.get(CHANGE_BASELINE, 0)} — zapisano pierwszy punkt odniesienia."
        )
    return (
        f"{CHANGE_CHANGED}: {summary.get(CHANGE_CHANGED, 0)}   |   "
        f"{CHANGE_NEW_ORDER}: {summary.get(CHANGE_NEW_ORDER, 0)}   |   "
        f"{CHANGE_NEW_ROW}: {summary.get(CHANGE_NEW_ROW, 0)}   |   "
        f"{CHANGE_REMOVED}: {summary.get(CHANGE_REMOVED, 0)}   |   "
        f"{CHANGE_NONE}: {summary.get(CHANGE_NONE, 0)}"
    )


def _preview_row_sort_key(row: dict) -> int:
    """Znalezione Produkty WM pokazuj pierwsze, zachowując kolejność w obrębie grup."""
    return 0 if str(row.get("match_status") or "").strip() == STATUS_FOUND else 1


def _preview_row_search_text(row: dict) -> str:
    """Tekst przeszukiwany w oknie analizy planu Excel."""
    wm_symbol = str(row.get("wm_symbol") or "").strip()
    wm_name = str(row.get("wm_nazwa") or "").strip()
    notes = " ".join(
        part
        for part in (
            str(row.get("excel_change_note") or "").strip(),
            str(row.get("match_note") or "").strip(),
        )
        if part
    )
    parts = (
        row.get("source_row", ""),
        row.get("nr_zlec", ""),
        row.get("excel_oznaczenie", ""),
        row.get("produkt", ""),
        row.get("ilosc", ""),
        row.get("data_wysylki", ""),
        row.get("proces", ""),
        row.get("excel_change_status", ""),
        row.get("match_status", ""),
        row.get("match_category", ""),
        wm_symbol,
        wm_name,
        notes,
    )
    return " ".join(str(value or "") for value in parts).casefold()


def _preview_row_matches_search(row: dict, query: str) -> bool:
    needle = str(query or "").strip().casefold()
    return not needle or needle in _preview_row_search_text(row)


def create_excel_catalog_product(symbol: str, name: str) -> dict:
    """Utwórz nową kartę bez BOM, nigdy nie nadpisuj istniejącego produktu."""
    import re
    from gui_magazyn_bom import WarehouseModel
    from machine_file_guard import file_write_lock

    symbol, name = str(symbol or "").strip(), str(name or "").strip()
    if not symbol or not name:
        raise ValueError("Podaj oznaczenie i nazwę produktu.")
    if (re.search(r'[<>:"/\\|?*\x00-\x1f]', symbol) or symbol.endswith(".")
            or symbol in {".", ".."} or "__v" in symbol.casefold()
            or symbol.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)], *[f"LPT{i}" for i in range(1, 10)]}):
        raise ValueError("Oznaczenie produktu zawiera niedozwolone znaki lub nazwę pliku.")
    model = WarehouseModel()
    with file_write_lock(model.prd_dir / "_excel_catalog_create.guard", label="tworzenia produktu Excel"):
        model = WarehouseModel()
        for key, record in model.produkty.items():
            existing = str(record.get("symbol") or record.get("kod") or key).strip()
            if existing.casefold() == symbol.casefold():
                raise ValueError("Produkt o tym oznaczeniu już istnieje. Użyj Przypisz Produkt WM.")
        if any(path.name.casefold() == f"{symbol}.json".casefold() for path in model.prd_dir.glob("*.json")):
            raise ValueError("Plik produktu już istnieje. Nie nadpisano danych.")
        record = {"symbol": symbol, "nazwa": name, "BOM": [], "version": "1.0", "revision": 1, "is_default": True}
        model.add_or_update_produkt(record)
    return record


def _show_excel_import_preview(owner, payload: dict) -> None:
    rows = list(payload.get("rows") or [])
    removed_rows = list(payload.get("removed_rows") or [])
    summary = payload.get("match_summary") if isinstance(payload.get("match_summary"), dict) else {}
    dlg = tk.Toplevel(owner.root)
    dlg.title("Planista — analiza Excel ↔ Produkty WM")
    dlg.transient(owner.root)
    dlg.geometry("1600x730")

    top = ttk.Frame(dlg, padding=10)
    top.pack(fill="x")
    ttk.Label(
        top,
        text=(
            f"Plik: {payload.get('source_name', '')}   |   Arkusz: {payload.get('sheet', '')}   |   "
            f"Pozycje: {len(rows)}   |   Produkty WM: {payload.get('product_catalog_size', 0)}"
        ),
        font=("Arial", 10, "bold"),
    ).pack(anchor="w")
    match_summary_var = tk.StringVar()
    category_summary_var = tk.StringVar()
    def update_match_summary() -> None:
        stats = payload.get("match_summary") or {}
        match_summary_var.set(
            f"{STATUS_FOUND}: {stats.get(STATUS_FOUND, 0)}   |   "
            f"{STATUS_MISSING}: {stats.get(STATUS_MISSING, 0)}   |   "
            f"{STATUS_AMBIGUOUS}: {stats.get(STATUS_AMBIGUOUS, 0)}"
        )
        categories = payload.get("match_category_summary") or {}
        category_summary_var.set(
            "Przyczyny: "
            + "   |   ".join(
                f"{category}: {categories.get(category, 0)}"
                for category in (
                    MATCH_CATEGORY_MISSING,
                    MATCH_CATEGORY_POSSIBLE,
                    MATCH_CATEGORY_DIMENSIONS,
                    MATCH_CATEGORY_UNDONE,
                )
            )
        )

    ttk.Label(top, textvariable=match_summary_var).pack(anchor="w", pady=(3, 0))
    ttk.Label(top, textvariable=category_summary_var).pack(anchor="w", pady=(3, 0))
    update_match_summary()
    ttk.Label(top, text=_change_summary_text(payload)).pack(anchor="w", pady=(3, 0))
    ttk.Label(
        top,
        text=(
            "Analiza nie zmieniła zleceń WM ani pliku Excel. "
            f"Snapshot: {payload.get('snapshot_path', '')}"
        ),
    ).pack(anchor="w", pady=(3, 0))

    diagnostics = payload.get("import_diagnostics") or {}
    skipped = list(diagnostics.get("skipped_rows") or [])
    warnings = list(diagnostics.get("row_warnings") or [])
    diagnostic_summary_var = tk.StringVar()

    def update_diagnostic_summary() -> None:
        skipped[:] = list(diagnostics.get("skipped_rows") or [])
        warnings[:] = list(diagnostics.get("row_warnings") or [])
        diagnostic_summary_var.set(
            f"Odczyt Excela: wiersze z danymi {diagnostics.get('source_rows', len(rows))}, "
            f"zaimportowane {len(rows)}, pominięte {len(skipped)}, "
            f"ostrzeżenia {len(warnings)}"
        )

    diagnostic_row = ttk.Frame(top)
    diagnostic_row.pack(fill="x", pady=(3, 0))
    ttk.Label(diagnostic_row, textvariable=diagnostic_summary_var).pack(side="left")
    update_diagnostic_summary()

    def show_import_diagnostics() -> None:
        win = tk.Toplevel(dlg)
        win.title("Planista — raport odczytu wierszy Excela")
        win.geometry("800x420")
        win.transient(dlg)
        box = ttk.Frame(win, padding=10)
        box.pack(fill="both", expand=True)
        output = tk.Text(box, wrap="word", state="normal")
        scroll = ttk.Scrollbar(box, orient="vertical", command=output.yview)
        output.configure(yscrollcommand=scroll.set)
        output.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        details = [
            f"Pominięty wiersz {item.get('source_row', '?')}: {item.get('reason', '')}"
            for item in skipped
        ]
        details.extend(
            f"Wiersz {item.get('source_row', '?')}: {'; '.join(item.get('reasons') or [])}"
            for item in warnings
        )
        output.insert("1.0", "\n".join(details) if details else "Brak pominiętych lub błędnych wierszy.")
        output.configure(state="disabled")

    ttk.Button(
        diagnostic_row, text="Szczegóły odczytu", command=show_import_diagnostics
    ).pack(side="left", padx=(12, 0))

    search_bar = ttk.Frame(dlg, padding=(10, 0, 10, 6))
    search_bar.pack(fill="x")
    search_var = tk.StringVar()
    visible_var = tk.StringVar()
    ttk.Label(search_bar, text="Szukaj:").pack(side="left")
    search_entry = ttk.Entry(search_bar, textvariable=search_var, width=44)
    search_entry.pack(side="left", padx=(6, 8))
    ttk.Button(
        search_bar,
        text="Wyczyść",
        command=lambda: search_var.set(""),
    ).pack(side="left")
    ttk.Label(
        search_bar,
        text="Nr zlecenia, oznaczenie, produkt, status, Produkt WM…",
    ).pack(side="left", padx=(10, 0))
    ttk.Label(search_bar, textvariable=visible_var).pack(side="right")

    body = ttk.Frame(dlg, padding=(10, 0, 10, 10))
    body.pack(fill="both", expand=True)
    cols = (
        "row",
        "order",
        "excel_code",
        "product",
        "qty",
        "date",
        "process",
        "change",
        "status",
        "wm_product",
        "note",
    )
    labels = {
        "row": "Wiersz Excel",
        "order": "Nr zlec.",
        "excel_code": "Oznaczenie Excel",
        "product": "Produkt / opis z Excel",
        "qty": "Ilość",
        "date": "Data wysyłki",
        "process": "Proces",
        "change": "Zmiana Excel",
        "status": "Status dopasowania",
        "wm_product": "Produkt WM",
        "note": "Uwagi",
    }
    widths = {
        "row": 85,
        "order": 90,
        "excel_code": 130,
        "product": 310,
        "qty": 70,
        "date": 105,
        "process": 95,
        "change": 145,
        "status": 145,
        "wm_product": 230,
        "note": 470,
    }
    tree = ttk.Treeview(body, columns=cols, show="headings")
    for col in cols:
        tree.heading(col, text=labels[col])
        tree.column(col, width=widths[col], anchor="w", stretch=col in {"product", "note"})

    from planista_modern_ui import apply_row_colors
    apply_row_colors(tree, {"wm_found": "success", "missing_bom": "warning"},
                     modern=bool(getattr(owner.root, "_wm_planista_modern", False)))

    yscroll = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
    xscroll = ttk.Scrollbar(body, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
    tree.grid(row=0, column=0, sticky="nsew")
    yscroll.grid(row=0, column=1, sticky="ns")
    xscroll.grid(row=1, column=0, sticky="ew")
    body.rowconfigure(0, weight=1)
    body.columnconfigure(0, weight=1)

    display_rows = sorted(rows, key=_preview_row_sort_key) + removed_rows
    row_by_iid: dict[str, dict] = {}

    def render_rows(*_args) -> None:
        tree.delete(*tree.get_children())
        row_by_iid.clear()
        query = search_var.get()
        filtered = [
            row
            for row in display_rows
            if _preview_row_matches_search(row, query)
        ]
        for idx, row in enumerate(filtered):
            row_by_iid[str(idx)] = row
            qty = row.get("ilosc")
            if isinstance(qty, float) and qty.is_integer():
                qty = int(qty)
            wm_symbol = str(row.get("wm_symbol") or "").strip()
            wm_name = str(row.get("wm_nazwa") or "").strip()
            wm_product = " | ".join(part for part in (wm_symbol, wm_name) if part)
            if row.get("wm_brak_bom") and wm_symbol:
                wm_product = "⚠ Brak BOM | " + wm_product
            note_parts = [
                str(row.get("excel_change_note") or "").strip(),
                str(row.get("match_note") or "").strip(),
            ]
            if row.get("data_wysylki_rok_do_potwierdzenia"):
                note_parts.append(
                    f"Excel ukrywa rok. Zapisano {row['data_wysylki_rok_do_potwierdzenia']}; "
                    f"potwierdź propozycję {row.get('data_wysylki')} przed zapisem."
                )
            elif row.get("data_wysylki_rok_domyslny"):
                note_parts.append(
                    f"Data Excel bez roku: „{row.get('data_wysylki_raw', '')}”; "
                    f"zaproponowano rok {str(row.get('data_wysylki') or '')[:4]} na podstawie dzisiejszej daty."
                )
            notes = "; ".join(part for part in note_parts if part)
            if row.get("wm_brak_bom") and wm_symbol:
                notes = "Brak półproduktów — zapotrzebowanie nieznane. " + notes
            found_in_wm = (
                str(row.get("match_status") or "").strip() == STATUS_FOUND
                and str(row.get("excel_change_status") or "").strip() != CHANGE_REMOVED
            )
            tree.insert(
                "",
                "end",
                iid=str(idx),
                values=(
                    row.get("source_row", ""),
                    row.get("nr_zlec", ""),
                    row.get("excel_oznaczenie", ""),
                    row.get("produkt", ""),
                    "" if qty is None else qty,
                    row.get("data_wysylki", ""),
                    row.get("proces", ""),
                    row.get("excel_change_status", ""),
                    row.get("match_category") or row.get("match_status", ""),
                    wm_product,
                    notes,
                ),
                tags=("missing_bom",) if found_in_wm and row.get("wm_brak_bom") else (("wm_found",) if found_in_wm else ()),
            )
        visible_var.set(f"Widoczne: {len(filtered)} / {len(display_rows)}")

    def create_wm_product() -> None:
        chosen = tree.selection()
        row = row_by_iid.get(chosen[0]) if chosen else None
        if row is None or all(row is not active_row for active_row in rows):
            messagebox.showinfo("Nowy produkt", "Wybierz aktualny wiersz Excela.", parent=dlg)
            return
        if row.get("match_status") == STATUS_FOUND:
            messagebox.showinfo("Nowy produkt", "Ta pozycja jest już dopasowana do produktu WM.", parent=dlg)
            return
        excel_text = str(row.get("produkt") or "").strip()
        win = tk.Toplevel(dlg)
        win.title("Utwórz produkt WM — bez półproduktów")
        win.transient(dlg)
        win.grab_set()
        form = ttk.Frame(win, padding=14)
        form.pack(fill="both", expand=True)
        symbol_var = tk.StringVar(value=str(row.get("excel_oznaczenie") or ""))
        name_var = tk.StringVar(value=excel_text)
        ttk.Label(form, text="Oznaczenie").pack(anchor="w")
        ttk.Entry(form, textvariable=symbol_var, width=65).pack(fill="x", pady=(3, 8))
        ttk.Label(form, text="Nazwa produktu").pack(anchor="w")
        ttk.Entry(form, textvariable=name_var, width=65).pack(fill="x", pady=(3, 8))
        ttk.Label(form, text="UWAGA: brak półproduktów (BOM). Zapotrzebowanie nie jest znane.",
                  foreground="#e59b32", wraplength=480).pack(anchor="w", pady=6)

        def save_new():
            nonlocal display_rows
            symbol, name = symbol_var.get().strip(), name_var.get().strip()
            dims_excel = product_dimensions(excel_text)
            dims_name, dims_symbol = product_dimensions(name), product_dimensions(symbol)
            dims_wm = catalog_product_dimensions(name, symbol)
            if (dims_name and dims_symbol and dims_name != dims_symbol) or (dims_excel and dims_wm and dims_excel != dims_wm):
                messagebox.showerror("Nowy produkt", "Niezgodne wymiary produktu.", parent=win)
                return
            try:
                create_excel_catalog_product(symbol, name)
            except Exception as exc:
                messagebox.showerror("Nowy produkt", str(exc), parent=win)
                return
            try:
                remember_manual_mapping(excel_text, symbol)
                matched = (_load_auto_payload(owner, _auto_source_from_owner(owner))
                           if payload.get("dual_mode") else _match_with_current_catalog(payload))
                rows[:] = matched["rows"]
                payload.update(matched)
                payload["rows"] = rows
                owner._excel_plan_import = payload
                _refresh_auto_pending(owner)
                update_match_summary()
                display_rows = sorted(rows, key=_preview_row_sort_key) + removed_rows
                render_rows()
                if hasattr(owner, "refresh"):
                    owner.refresh()
            except Exception as exc:
                messagebox.showwarning("Nowy produkt", f"Produkt zapisano. Nie udało się odświeżyć dopasowania: {exc}. Użyj Przypisz Produkt WM.", parent=win)
            win.destroy()

        ttk.Button(form, text="Utwórz i przypisz", command=save_new).pack(side="left", pady=8)
        ttk.Button(form, text="Anuluj", command=win.destroy).pack(side="right", pady=8)

    def choose_wm_product() -> None:
        chosen = tree.selection()
        row = row_by_iid.get(chosen[0]) if chosen else None
        if row is None:
            messagebox.showinfo("Dopasowanie produktu", "Wybierz wiersz Excela.", parent=dlg)
            return
        if all(row is not active_row for active_row in rows):
            messagebox.showinfo(
                "Dopasowanie produktu",
                "Usunięte wiersze Excela są tylko informacją historyczną.",
                parent=dlg,
            )
            return

        from gui_magazyn_bom import WarehouseModel

        products = WarehouseModel().produkty
        choices: dict[str, tuple[str, dict]] = {}
        candidate_symbols = set(str(x) for x in row.get("candidate_symbols") or [])
        for key, record in products.items():
            if not isinstance(record, dict):
                continue
            symbol = str(record.get("symbol") or record.get("kod") or key).strip()
            name = str(record.get("nazwa") or record.get("name") or "").strip()
            if symbol:
                label = f"{symbol} — {name or 'Bez nazwy'}"
                choices[label] = (symbol, record)
        if not choices:
            messagebox.showwarning("Dopasowanie produktu", "Brak Produktów WM.", parent=dlg)
            return

        options = sorted(
            choices, key=lambda label: (
                0 if choices[label][0] in candidate_symbols else 1,
                label.casefold(),
            )
        )
        win = tk.Toplevel(dlg)
        win.title("Przypisz Produkt WM do opisu Excel")
        win.geometry("760x270")
        win.transient(dlg)
        win.grab_set()
        form = ttk.Frame(win, padding=14)
        form.pack(fill="both", expand=True)
        ttk.Label(form, text="Opis w Excelu:").pack(anchor="w")
        ttk.Label(
            form,
            text=str(row.get("produkt") or ""),
            font=("Arial", 10, "bold"),
            wraplength=715,
        ).pack(anchor="w", pady=(2, 12))
        ttk.Label(form, text="Wybierz właściwy Produkt WM (kandydaci są na górze):").pack(anchor="w")
        selected = tk.StringVar(value=options[0] if len(candidate_symbols) == 1 else "")
        picker = ttk.Combobox(form, textvariable=selected, values=options, state="readonly")
        picker.pack(fill="x", pady=(5, 9))
        ttk.Label(
            form,
            text="Powiązanie będzie zapamiętane dla tego pełnego opisu, razem z RAL.",
            wraplength=715,
        ).pack(anchor="w")

        def save_choice() -> None:
            choice = choices.get(selected.get())
            if choice is None:
                messagebox.showwarning("Dopasowanie produktu", "Wybierz produkt z listy.", parent=win)
                return
            symbol, record = choice
            excel_text = str(row.get("produkt") or "")
            wm_name = str(record.get("nazwa") or record.get("name") or "")
            dims_excel = product_dimensions(excel_text)
            dims_name = product_dimensions(wm_name)
            dims_symbol = product_dimensions(symbol)
            dims_wm = catalog_product_dimensions(wm_name, symbol)
            if dims_name and dims_symbol and dims_name != dims_symbol:
                messagebox.showerror(
                    "Niezgodne dane produktu",
                    "Wymiary w nazwie i oznaczeniu Produktu WM różnią się. "
                    "Popraw kartotekę przed przypisaniem.",
                    parent=win,
                )
                return
            if dims_excel and dims_wm and dims_excel != dims_wm:
                messagebox.showerror(
                    "Niezgodne wymiary",
                    "Wymiary w opisie Excel różnią się od wymiarów Produktu WM. "
                    "Wybierz właściwy wariant — przypisanie zostało zablokowane.",
                    parent=win,
                )
                return
            code = str(row.get("excel_oznaczenie") or "").strip()
            code_note = (
                "\n\nUwaga: oznaczenie Excel jest inne niż kod WM. "
                "Czy mimo to potwierdzasz ręczne powiązanie?"
                if any(character.isdigit() for character in code)
                and normalize_designation(code) != normalize_designation(symbol)
                else ""
            )
            if not messagebox.askyesno(
                "Potwierdź powiązanie",
                f"Excel: {excel_text}\nProdukt WM: {symbol} — {wm_name}"
                f"\n\nZapamiętać ten wybór na kolejne importy?{code_note}",
                parent=win,
            ):
                return
            try:
                remember_manual_mapping(excel_text, symbol)
                if payload.get("dual_mode"):
                    # Ponowne scalenie A+B jest obowiązkowe: samo dopasowanie
                    # produktu nie może ominąć nierozstrzygniętego konfliktu plików.
                    matched = _load_auto_payload(owner, _auto_source_from_owner(owner))
                else:
                    matched = match_production_plan(
                        payload, products, manual_mappings=load_manual_mappings()
                    )
            except Exception as exc:
                messagebox.showerror("Dopasowanie produktu", str(exc), parent=win)
                return

            rows[:] = matched["rows"]
            payload["rows"] = rows
            payload["match_summary"] = matched["match_summary"]
            payload["match_category_summary"] = matched["match_category_summary"]
            if matched.get("dual_mode"):
                payload["dual_conflicts"] = matched.get("dual_conflicts", [])
                payload["dual_source_errors"] = matched.get("dual_source_errors", [])
            owner._excel_plan_import = payload
            _refresh_auto_pending(owner)
            update_match_summary()
            nonlocal display_rows
            display_rows = sorted(rows, key=_preview_row_sort_key) + removed_rows
            render_rows()
            win.destroy()

        buttons = ttk.Frame(form)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text="Zapisz powiązanie", command=save_choice).pack(side="left")
        ttk.Button(buttons, text="Anuluj", command=win.destroy).pack(side="right")
        picker.focus_set()

    def undo_wm_match() -> None:
        nonlocal display_rows
        chosen = tree.selection()
        row = row_by_iid.get(chosen[0]) if len(chosen) == 1 else None
        if not row or row.get("match_status") != STATUS_FOUND or not row.get("wm_symbol"):
            return
        if all(row is not active_row for active_row in rows):
            return
        description = str(row.get("produkt") or "").strip()
        key = excel_mapping_key(description)
        if not key:
            return
        product = f'{row["wm_symbol"]} — {row.get("wm_nazwa") or ""}'
        try:
            expected = load_manual_mappings().get(key)
        except Exception as exc:
            messagebox.showerror("Cofnij dopasowanie", str(exc), parent=dlg)
            return
        if not messagebox.askyesno(
            "Cofnij dopasowanie",
            f"Excel: {description}\nProdukt WM: {product}\n\n"
            "Cofnąć dopasowanie tego opisu? Inne opisy pozostaną bez zmian.",
            default=messagebox.NO, parent=dlg,
        ):
            return
        if not messagebox.askyesno(
            "Ostateczne potwierdzenie",
            "WM nie dopasuje ponownie tego opisu, dopóki nie przypiszesz produktu ręcznie. "
            "Zapisane zlecenia, kartoteka i plik Excel nie zmienią się.\n\n"
            "Na pewno cofnąć dopasowanie?",
            default=messagebox.NO, parent=dlg,
        ):
            return
        try:
            forget_excel_mapping(description, expected=expected)
        except Exception as exc:
            messagebox.showerror("Cofnij dopasowanie", str(exc), parent=dlg)
            return
        # Odśwież także bieżącą kolejkę, zachowując ewentualne korekty dat.
        current = getattr(owner, "_excel_plan_import", None)
        for analysis in (payload, current) if isinstance(current, dict) and current is not payload else (payload,):
            for entry in analysis.get("rows") or []:
                if excel_mapping_key(entry.get("produkt")) == key:
                    entry.update(unmatched_after_undo(entry.get("produkt"), entry.get("candidate_symbols") or ()))
            analysis["match_summary"], analysis["match_category_summary"] = match_summary_for_rows(
                analysis.get("rows") or []
            )
        update_match_summary()
        display_rows = sorted(rows, key=_preview_row_sort_key) + removed_rows
        render_rows()
        update_undo_button()
        _refresh_auto_pending(owner)

    def choose_delivery_date() -> None:
        chosen = tree.selection()
        row = row_by_iid.get(chosen[0]) if chosen else None
        if row is None:
            messagebox.showinfo("Data wysyłki", "Wybierz wiersz Excela.", parent=dlg)
            return
        if all(row is not active_row for active_row in rows):
            messagebox.showinfo(
                "Data wysyłki",
                "Usunięte wiersze Excela są tylko informacją historyczną.",
                parent=dlg,
            )
            return

        win = tk.Toplevel(dlg)
        win.title("Zmień datę wysyłki")
        win.geometry("540x230")
        win.transient(dlg)
        win.grab_set()
        form = ttk.Frame(win, padding=14)
        form.pack(fill="both", expand=True)
        ttk.Label(
            form,
            text=(
                f"Wiersz Excel {row.get('source_row', '')} | "
                f"Zlecenie {row.get('nr_zlec', '')} | {row.get('produkt', '')}"
            ),
            wraplength=500,
            justify="left",
        ).pack(anchor="w", pady=(0, 8))
        ttk.Label(
            form,
            text=(
                f"Zapis źródłowy: {row.get('data_wysylki_raw')}"
                if row.get("data_wysylki_raw")
                else f"Bieżąca data: {row.get('data_wysylki') or 'brak'}"
            ),
        ).pack(anchor="w")
        ttk.Label(form, text="Ustaw prawidłową datę (RRRR-MM-DD):").pack(anchor="w", pady=(8, 0))
        date_var = tk.StringVar(value=str(row.get("data_wysylki") or ""))
        ttk.Entry(form, textvariable=date_var, width=18).pack(anchor="w", pady=(4, 8))
        ttk.Label(
            form,
            text="Zmiana dotyczy bieżącego importu. Plik Excel pozostaje bez zmian.",
            wraplength=500,
        ).pack(anchor="w")

        def save_date() -> None:
            try:
                parsed = date.fromisoformat(date_var.get().strip())
                if parsed.year <= 1900:
                    raise ValueError("Rok musi być późniejszy niż 1900.")
            except ValueError as exc:
                messagebox.showwarning(
                    "Nieprawidłowa data",
                    f"Wpisz datę w formacie RRRR-MM-DD.\n{exc}",
                    parent=win,
                )
                return

            source_row = str(row.get("source_row", ""))
            row["data_wysylki"] = parsed.isoformat()
            row.pop("data_wysylki_raw", None)
            row.pop("data_wysylki_rok_domyslny", None)
            row.pop("data_wysylki_rok_do_potwierdzenia", None)
            row["data_wysylki_skorygowana"] = True

            diagnostics = payload.get("import_diagnostics")
            if isinstance(diagnostics, dict):
                remaining_warnings = []
                date_tokens = (
                    "data wysyłki",
                    "brak daty wysyłki",
                    "nierozpoznana data wysyłki",
                    "rok 1900 lub wcześniejszy",
                )
                for warning in list(diagnostics.get("row_warnings") or []):
                    if not isinstance(warning, dict) or str(warning.get("source_row", "")) != source_row:
                        remaining_warnings.append(warning)
                        continue
                    reasons = [
                        reason for reason in list(warning.get("reasons") or [])
                        if not any(token in str(reason).casefold() for token in date_tokens)
                    ]
                    if reasons:
                        updated_warning = dict(warning)
                        updated_warning["reasons"] = reasons
                        remaining_warnings.append(updated_warning)
                diagnostics["row_warnings"] = remaining_warnings
            update_diagnostic_summary()

            owner._excel_plan_import = payload
            win.destroy()
            render_rows()

        buttons = ttk.Frame(form)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text="Zapisz datę", command=save_date).pack(side="left")
        ttk.Button(buttons, text="Anuluj", command=win.destroy).pack(side="right")

    search_var.trace_add("write", render_rows)
    render_rows()
    search_entry.focus_set()

    actions = ttk.Frame(dlg, padding=(10, 0, 10, 10))
    actions.pack(fill="x")
    ttk.Button(
        actions, text="Przypisz Produkt WM…", command=choose_wm_product,
    ).pack(side="left")
    ttk.Button(actions, text="Utwórz produkt WM…", command=create_wm_product).pack(side="left", padx=(8, 0))
    ttk.Button(
        actions, text="Zmień datę wysyłki…", command=choose_delivery_date,
    ).pack(side="left", padx=(8, 0))
    undo_button = ttk.Button(actions, text="Cofnij dopasowanie…", command=undo_wm_match, state="disabled")
    undo_button.pack(side="left", padx=(8, 0))

    def update_undo_button(_event=None) -> None:
        chosen = tree.selection()
        row = row_by_iid.get(chosen[0]) if len(chosen) == 1 else None
        eligible = (
            row and row.get("match_status") == STATUS_FOUND and row.get("wm_symbol")
            and any(row is active_row for active_row in rows)
        )
        undo_button.configure(state="normal" if eligible else "disabled")

    tree.bind("<<TreeviewSelect>>", update_undo_button)
    ttk.Button(actions, text="Zamknij", command=dlg.destroy).pack(side="right")


def _auto_source_from_owner(owner) -> str:
    value = str(getattr(owner, "_excel_auto_source_path", "") or "").strip()
    if value:
        return value
    payload = getattr(owner, "_excel_plan_import", None)
    if isinstance(payload, dict):
        value = str(payload.get("source_path") or "").strip()
        if value:
            return value
    try:
        state = load_auto_state()
        value = str(state.get("source_path") or "").strip()
        if value:
            return value
    except Exception:
        pass
    try:
        return str(last_plan_source_path() or "").strip()
    except Exception:
        return ""


def _remember_auto_source(owner, path: str, *, persist: bool = True) -> str:
    source = str(Path(path).expanduser().resolve()) if path else ""
    owner._excel_auto_source_path = source
    label = getattr(owner, "_excel_auto_source_label", None)
    if label is not None:
        try:
            label.configure(
                text=(Path(source).name if source else "brak wybranego pliku")
            )
        except Exception:
            pass
    if persist:
        try:
            save_auto_state(source_path=source)
        except Exception:
            pass
    return source


def _pending_sync_count(payload: dict) -> int:
    try:
        plan = build_order_sync_plan(payload)
    except Exception:
        return 0
    return sum(
        1
        for item in list(plan.get("items") or [])
        if isinstance(item, dict) and item.get("action") in {ACTION_CREATE, ACTION_UPDATE}
    )


def _cancel_blink(owner) -> None:
    job = getattr(owner, "_excel_auto_blink_job", None)
    if job:
        try:
            owner.after_cancel(job)
        except Exception:
            pass
    owner._excel_auto_blink_job = None


def _blink_acceptance(owner) -> None:
    button = getattr(owner, "_excel_auto_accept_button", None)
    count = int(getattr(owner, "_excel_auto_pending_count", 0) or 0)
    if button is None or count <= 0:
        _cancel_blink(owner)
        return
    on = not bool(getattr(owner, "_excel_auto_blink_on", False))
    owner._excel_auto_blink_on = on
    try:
        button.configure(
            bg=("#f59e0b" if on else "#b45309"),
            activebackground=("#f59e0b" if on else "#b45309"),
        )
        owner._excel_auto_blink_job = owner.after(650, lambda: _blink_acceptance(owner))
    except Exception:
        owner._excel_auto_blink_job = None


def _set_pending_count(owner, count: int) -> None:
    count = max(0, int(count or 0))
    owner._excel_auto_pending_count = count
    button = getattr(owner, "_excel_auto_accept_button", None)
    if button is None:
        return
    _cancel_blink(owner)
    try:
        manager = getattr(owner, "_excel_ui_mode", "") == "manager"
        button.configure(
            text=(f"Plan Excel ({count})" if count else "Plan Excel")
            if manager else f"Do akceptacji ({count})",
            state="normal" if manager else ("normal" if count > 0 else "disabled"),
            bg=("#f59e0b" if count > 0 else "#374151"),
            activebackground=("#f59e0b" if count > 0 else "#374151"),
        )
    except Exception:
        return
    if count > 0:
        owner._excel_auto_blink_on = False
        _blink_acceptance(owner)


def _refresh_auto_pending(owner) -> None:
    payload = getattr(owner, "_excel_plan_import", None)
    if not isinstance(payload, dict):
        payload = {}
    from planista_excel_dual_runtime import saved_dual_conflicts
    state = load_auto_state()
    conflicts = saved_dual_conflicts(
        state["source_path"], state["source_path_b"], state.get("source_sheet"), state.get("source_sheet_b"),
    )
    _set_pending_count(owner, _pending_sync_count(payload) + len(conflicts))


def _load_auto_payload(owner, source: str) -> dict:
    """Zachowaj stary przebieg dla jednego Excela; dwa łącz przed synchronizacją."""
    state = load_auto_state()
    second = state.get("source_path_b")
    first_sheet = state.get("source_sheet") or DEFAULT_PLAN_SHEET
    if second:
        return inspect_dual_plans(source, second, first_sheet, state.get("source_sheet_b") or DEFAULT_PLAN_SHEET)
    return _load_single_with_status(source, first_sheet)


def _load_single_with_status(source: str, sheet: str) -> dict:
    path = str(Path(source).expanduser().resolve())
    before = load_auto_state()
    same_source = (before.get("scan_source_path"), before.get("scan_source_sheet")) == (path, sheet)
    status = {
        "scan_source_path": path,
        "scan_source_sheet": sheet,
        "scan_attempted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "scan_checked_at": before.get("scan_checked_at", "") if same_source else "",
    }

    def report(message):
        try:
            save_auto_state(scan_status={**status, "scan_status": message})
        except OSError:
            pass  # Status odczytu nie może zasłonić błędu źródła.

    try:
        payload = _load_match_and_compare(source, sheet)
    except Exception as exc:
        report(f"Błąd: {exc}")
        raise
    status["scan_checked_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    report("OK")
    return payload


def _handle_analysis(owner, path: str) -> None:
    try:
        options = load_auto_state()
        payload = _load_single_with_status(path, options.get("source_sheet") or DEFAULT_PLAN_SHEET)
    except (PlanExcelError, PlanChangeError) as exc:
        messagebox.showerror("Analiza planu Excel", str(exc), parent=owner)
        return
    except Exception as exc:  # pragma: no cover - ochrona UI przed nieoczekiwanym błędem pliku/kartoteki
        messagebox.showerror("Analiza planu Excel", f"Nie udało się przeanalizować planu:\n{exc}", parent=owner)
        return

    owner._excel_plan_import = payload
    _remember_auto_source(owner, path, persist=True)
    _refresh_auto_pending(owner)
    _show_excel_import_preview(owner, payload)


def _import_excel_plan(owner) -> None:
    path = filedialog.askopenfilename(
        parent=owner.root,
        title="Wybierz zewnętrzny plan produkcji Excel",
        filetypes=(("Excel", "*.xlsx"), ("Wszystkie pliki", "*.*")),
    )
    if path:
        _remember_auto_source(owner, path, persist=True)
        _handle_analysis(owner, path)


def _check_excel_changes(owner) -> None:
    if load_auto_state().get("source_path_b"):
        source = _auto_source_from_owner(owner)
        if not source:
            messagebox.showinfo("Sprawdź zmiany", "Najpierw wybierz Excel A.", parent=owner.root)
            return
        try:
            payload = _load_auto_payload(owner, source)
        except Exception as exc:
            messagebox.showerror("Sprawdź zmiany", str(exc), parent=owner.root)
            return
        owner._excel_plan_import = payload
        _refresh_auto_pending(owner)
        _show_excel_import_preview(owner, payload)
        return
    payload = getattr(owner, "_excel_plan_import", None)
    path = str(payload.get("source_path") or "").strip() if isinstance(payload, dict) else ""
    if not path:
        try:
            path = last_plan_source_path()
        except PlanChangeError as exc:
            messagebox.showerror("Sprawdź zmiany", str(exc), parent=owner)
            return
    if not path:
        messagebox.showinfo(
            "Sprawdź zmiany",
            "Najpierw użyj „Wczytaj plan Excel…”, aby utworzyć punkt odniesienia.",
            parent=owner,
        )
        return
    _handle_analysis(owner, path)


def _open_excel_sync(owner, *, preselect_safe: bool = False) -> None:
    payload = getattr(owner, "_excel_plan_import", None)
    if not isinstance(payload, dict) or not (
        list(payload.get("rows") or []) or list(payload.get("removed_rows") or [])
    ):
        messagebox.showinfo(
            "Synchronizuj z WM",
            "Najpierw użyj „Wczytaj plan Excel…” albo „Sprawdź zmiany”, aby przygotować aktualną analizę.",
            parent=owner,
        )
        return
    show_excel_sync_preview(owner, payload, preselect_safe=preselect_safe)


def _approved_excel_order(order: dict) -> bool:
    from planista_excel_orders import PROVENANCE_FIELD
    meta = order.get(PROVENANCE_FIELD)
    return (
        isinstance(meta, dict) and meta.get("typ") == "plan_excel"
        and not order.get("archiwum")
        and str(order.get("status") or "").strip().casefold() not in {
            "do akceptacji", "anulowane", "anulowany",
        }
    )


def show_excel_print_picker(owner, *, parent) -> None:
    """Ręczny wybór kart już zapisanych zleceń; bez drukowania szkiców."""
    import zlecenia_logika as ZL
    from planista_print_history import PRINT_PENDING, load_print_history, print_status

    try:
        registry = load_print_history()
        orders = {
            str(order["id"]): order for order in ZL.list_zlecenia()
            if isinstance(order, dict) and order.get("id") and _approved_excel_order(order)
        }
    except Exception as exc:
        messagebox.showerror("Drukuj zapisane", str(exc), parent=parent)
        return
    if not orders:
        messagebox.showinfo("Drukuj zapisane", "Nie ma zatwierdzonych zleceń pochodzących z Excela.", parent=parent)
        return

    dlg = tk.Toplevel(parent)
    dlg.title("Drukuj zapisane zlecenia z Excela")
    dlg.transient(parent)
    dlg.geometry("660x390")
    dlg.grab_set()
    area = ttk.Frame(dlg, padding=10)
    area.pack(fill="both", expand=True)
    area.rowconfigure(1, weight=1)
    area.columnconfigure(0, weight=1)
    ttk.Label(area, text="Zaznacz zlecenia do druku. Ctrl lub Shift pozwala zaznaczyć więcej.").grid(
        row=0, column=0, sticky="w", pady=(0, 7)
    )
    tree = ttk.Treeview(area, columns=("order", "excel", "product", "status"),
                        show="headings", selectmode="extended")
    for col, heading, width in (
        ("order", "Zlecenie WM", 110), ("excel", "Nr w Excelu", 130),
        ("product", "Produkt", 190), ("status", "Wydruk", 120),
    ):
        tree.heading(col, text=heading)
        tree.column(col, width=width)
    tree.grid(row=1, column=0, sticky="nsew")
    scroll = ttk.Scrollbar(area, command=tree.yview)
    scroll.grid(row=1, column=1, sticky="ns")
    tree.configure(yscrollcommand=scroll.set)
    for oid, order in orders.items():
        tree.insert("", "end", iid=oid, values=(
            oid, order.get("zlec_wew", ""), order.get("produkt", ""), print_status(order, registry),
        ))

    def submit():
        requested = set(tree.selection())
        if not requested:
            messagebox.showinfo("Drukuj zapisane", "Najpierw zaznacz zlecenia.", parent=dlg)
            return
        try:
            registry_now = load_print_history()
            fresh = {str(order.get("id")): order for order in ZL.list_zlecenia()
                     if isinstance(order, dict) and _approved_excel_order(order)}
            if any(oid not in fresh or print_status(fresh[oid], registry_now) == PRINT_PENDING
                   for oid in requested):
                messagebox.showwarning(
                    "Drukuj zapisane", "Zlecenie zniknęło albo wydruk nadal jest w kolejce. Odśwież wybór.",
                    parent=dlg,
                )
                return
            ids = [oid for oid in tree.get_children() if oid in requested]
            if not messagebox.askyesno("Potwierdź wydruk", f"Wysłać do druku {len(ids)} kart A4?",
                                       parent=dlg, default=messagebox.NO):
                return
            dlg.destroy()
            from planista_batch_print_runtime import dispatch_batch_print
            from queue import Empty, Queue

            results = Queue()
            username = str(getattr(owner, "login", "") or "operator WM")

            def send():
                try:
                    path = dispatch_batch_print([fresh[oid] for oid in ids], user=username,
                                                source="Plan Excel – ręczny wybór")
                    results.put((path, None))
                except Exception as exc:
                    results.put((None, str(exc)))

            def poll():
                try:
                    path, error = results.get_nowait()
                except Empty:
                    owner.root.after(150, poll)
                    return
                owner.refresh()
                if error:
                    messagebox.showerror("Drukuj zapisane", error, parent=owner.root)
                else:
                    messagebox.showinfo("Drukuj zapisane",
                                        f"Wysłano {len(ids)} kart do systemu drukowania.\n{path}",
                                        parent=owner.root)

            threading.Thread(target=send, name="WM-Excel-Wydruk", daemon=True).start()
            owner.root.after(150, poll)
        except Exception as exc:
            messagebox.showerror("Drukuj zapisane", str(exc), parent=owner.root)

    buttons = ttk.Frame(area)
    buttons.grid(row=2, column=0, sticky="e", pady=(8, 0))
    ttk.Button(buttons, text="Drukuj zaznaczone", command=submit).pack(side="left", padx=(0, 8))
    ttk.Button(buttons, text="Zamknij", command=dlg.destroy).pack(side="left")



def _open_excel_control(owner) -> None:
    """Jedno okno z zakładkami; istniejący silnik zleceń pozostaje bez zmian."""
    from planista_excel_dual_ui import show_excel_sources_window
    show_excel_sources_window(owner)


def start_global_excel_watcher(_root) -> None:
    """Zgodność ze startem starszego panelu: Excel działa tylko jawnie."""
    return None


def install_planista_excel_runtime() -> None:
    """Dodaj import, analizę oraz jawne wejście do kontrolowanej synchronizacji."""
    import gui_planista_panel as gp

    cls = gp.PlanistaPanel
    if getattr(cls, "_wm_excel_import_runtime", False):
        return

    original_build_orders = cls._build_orders

    @wraps(original_build_orders)
    def build_orders(self, parent):
        result = original_build_orders(self, parent)

        self._excel_auto_source_path = str(load_auto_state().get("source_path") or "").strip()
        self._excel_auto_pending_count = 0
        self._excel_auto_blink_job = None

        excel_bar = getattr(self, "_orders_menu_bar", None)
        if excel_bar is None:
            excel_bar = ttk.Frame(parent)
            excel_bar.pack(fill="x", pady=(6, 0))
        manager_button = tk.Button(
            excel_bar, text="Plan Excel",
            command=lambda: _open_excel_control(self),
            bg="#374151", fg="white", activeforeground="white",
            disabledforeground="#9ca3af", relief="flat", padx=10, pady=4,
            cursor="hand2",
        )
        manager_button.pack(side="left")
        from ui_context_help import bind_help
        bind_help(manager_button, "Dwa źródła, akceptacja, konflikty, historia i druk w jednym oknie.")
        self._excel_auto_source_label = None
        self._excel_ui_mode = "manager"
        self._excel_auto_accept_button = manager_button
        self.root._wm_planista_excel_panel = self
        self._excel_auto_recount = lambda: _refresh_auto_pending(self)
        _refresh_auto_pending(self)
        return result

    cls._build_orders = build_orders
    cls.import_excel_plan = _import_excel_plan
    cls.check_excel_changes = _check_excel_changes
    cls.open_excel_sync = _open_excel_sync
    cls._show_excel_import_preview = _show_excel_import_preview
    cls.excel_auto_recount = _refresh_auto_pending
    cls._wm_excel_import_runtime = True
