# WM-VERSION: 0.1
# Plik: gui_planista_panel.py
# version: 1.25
# 1.25: dwa kompaktowe rzędy akcji, menu wydruków i archiwum.
# 1.24: kompaktowy pasek podsumowania zleceń z filtrami i stanem Excel.
# 1.23: status gotowości zlecenia z kompletności półproduktów i automatyczna propozycja ilości wykonanej.
# 1.22: hotfix kontenera tabeli Planisty — poprawne osadzenie Treeview i pasków przewijania.
# 1.21: poprawny pomiar czcionek i autoszerokość kolumn; paski przewijania tabeli; oznaczenie błędnych dat 1900.
# 1.16: pastelowe kolory wierszy według stanu zlecenia i terminów.
# 1.14: kolumna Nazwa produktu w tabeli Zleceń, pobierana z kartoteki produktów.
# 1.13: osobne etykiety A5 poziomo, jedna strona i QR na pozycję WM.
# 1.12: podgląd jednego PDF A4 i wspólny druk zbiorczy jednym poleceniem.
# 1.11: kolumna wydruku A4, zbiorcze drukowanie i historia poleceń.
# Planista osadzony w glownym obszarze WM.
# 1.10: kosmetyka kolumny Termin w Zleceniach: DD miesiąca RR zamiast DD-MM-RR.
# 1.9: w tabeli Zleceń Wersja BOM -> Półprodukty z ilością kompletnych zestawów i sygnalizacją kolorem.
# 1.8: wydruk karty korzysta ze wspólnego generatora i zapisuje kopię w aktywnym ROOT WM.
# 1.7: uporządkowano finalny układ tabeli Zleceń; Zamówienie = ilość, przywrócono Wersję BOM.
# 1.6: doprecyzowano Zlecenie warsztatowe, zachowano źródło ID i zwężono kolumnę.
# 1.5: dodano kolumnę Zlecenie wew z istniejącego pola zlec_wew przed numerem zlecenia.
# 1.3: przywrócono dostęp do Produktów, Półproduktów i Surowców bez osobnego dużego okna.

from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
import tkinter.font as tkfont
from datetime import date, datetime
from pathlib import Path
from tkinter import messagebox, ttk

import zlecenia_logika as ZL
import zlecenia_progress as ZP
from planista_production_timing import production_status
from config_manager import ConfigManager
from planista_auto_print_runtime import dispatch_work_order_print
from planista_batch_print_runtime import dispatch_batch_print, prepare_batch_pdf
from planista_labels_a5_runtime import dispatch_labels_a5_print, prepare_labels_a5_pdf
import planista_modern_ui as modern_ui
from planista_print_history import (
    PRINT_CHANGED, PRINT_ERROR, PRINT_NEW, PRINT_PENDING, PRINT_SENT,
    PRINT_STATES, PRINT_UNCONFIRMED, PRINT_UNKNOWN, ensure_print_registry, load_print_history,
    print_events, print_status,
)
from gui_planista import (
    _display_date,
    _iso_date,
    _open_date_calendar,
    _work_order_html,
    _work_order_output_path,
)


def _fmt_qty(value):
    try:
        n = float(value or 0)
    except Exception:
        return str(value or "")
    return str(int(n)) if n.is_integer() else f"{n:.3f}".rstrip("0").rstrip(".")


def _fmt_amount(value, unit=""):
    txt = _fmt_qty(value)
    u = str(unit or "").strip()
    if u.lower() == "mm":
        try:
            return f"{txt} mm ({float(value or 0) / 1000:g} m)"
        except Exception:
            pass
    return f"{txt} {u}".strip()


_MONTHS_PL_GENITIVE = (
    "stycznia",
    "lutego",
    "marca",
    "kwietnia",
    "maja",
    "czerwca",
    "lipca",
    "sierpnia",
    "września",
    "października",
    "listopada",
    "grudnia",
)


def _display_order_date(value) -> str:
    """Tylko prezentacja w tabeli Zleceń: DD miesiąca RR."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        parsed = date.fromisoformat(raw[:10])
    except Exception:
        return _display_date(raw)
    if parsed.year <= 1900:
        return "⚠ Błędna data (1900)"
    return f"{parsed.day:02d} {_MONTHS_PL_GENITIVE[parsed.month - 1]} {parsed.year % 100:02d}"


_ORDER_SUMMARY_FILTERS = (
    ("Aktywne", "Aktywne"),
    ("W produkcji", "W produkcji"),
    ("Zaległe", "Po terminie"),
    ("Brak materiału", "Brak materiału"),
    ("Do rozliczenia", "Do rozliczenia"),
    ("Zakończone", "Zakończone"),
)


def _summary_number(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _planista_order_visible(order: dict, mode: str, search: str = "", today: date | None = None) -> bool:
    """Filtr wyłącznie widoku; nie zmienia stanu zlecenia."""
    archived = bool(order.get("archiwum"))
    status = production_status(order).casefold()
    try:
        qty = float(order.get("ilosc") or 0)
        done = float(order.get("wykonano") or 0)
    except (TypeError, ValueError):
        qty, done = 0.0, 0.0
    finished = status == "zakończone" or (qty > 0 and done >= qty)
    active = not archived and not finished and status != "anulowane"
    if mode == "Aktywne" and not active:
        return False
    if mode == "Zaległe":
        try:
            deadline = date.fromisoformat(str(order.get("termin") or "")[:10])
        except ValueError:
            return False
        if not active or deadline >= (today or date.today()):
            return False
    if mode == "W produkcji":
        semi_done = order.get("wykonano_polprodukty") or {}
        operation_done = order.get("postep_operacji_polproduktow") or {}
        has_semi_progress = (
            any(_summary_number(value) > 0 for value in semi_done.values())
            if isinstance(semi_done, dict) else False
        )
        has_operation_progress = (
            any(_summary_number(value) > 0
                for operations in operation_done.values() if isinstance(operations, dict)
                for value in operations.values())
            if isinstance(operation_done, dict) else False
        )
        if not active or not (
            done > 0 or status in {"w trakcie", "w_trakcie", "w toku", "w_toku"}
            or has_semi_progress or has_operation_progress
        ):
            return False
    if mode == "Brak materiału":
        if not active or not any(
            isinstance(item, dict) and _summary_number(item.get("brakuje")) > 1e-9
            for item in (order.get("braki") or [])
        ):
            return False
    if mode == "Do rozliczenia":
        if archived or status == "anulowane" or done <= _summary_number(
            order.get("materialy_rozliczono_do")
        ) + 1e-9:
            return False
    if mode == "Do akceptacji" and (archived or status != "do akceptacji"):
        return False
    if mode == "Zakończone" and (archived or not finished):
        return False
    if mode == "Archiwum" and not archived:
        return False
    term = str(search or "").strip().casefold()
    if not term:
        return True
    provenance = order.get("planista_excel")
    external = provenance if isinstance(provenance, dict) else {}
    haystack = " ".join(str(value or "") for value in (
        order.get("id"), order.get("zlec_wew"), order.get("produkt"),
        order.get("termin"), order.get("status"), external.get("nr_zlec"),
    ))
    return term in haystack.casefold()


def _next_order_action(order: dict | None) -> tuple[str, str | None]:
    """Podpowiedz jedno działanie dla pojedynczej zaznaczonej pozycji."""
    if not order or order.get("archiwum"):
        return "Następny krok", None
    status = str(order.get("status") or "").strip().casefold()
    if status in {"anulowane", "anulowany", "zamknięte"}:
        return "Następny krok", None
    if status == "do akceptacji":
        return "Akceptuj zlecenie", "approve_selected"
    done = _summary_number(order.get("wykonano"))
    quantity = _summary_number(order.get("ilosc"))
    if done > _summary_number(order.get("materialy_rozliczono_do")) + 1e-9:
        return "Rozlicz materiał", "settle_material"
    if status in {"zakończone", "zakończony", "zakonczone", "wstrzymane"} or (quantity > 0 and done >= quantity):
        return "Następny krok", None
    if any(isinstance(row, dict) and _summary_number(row.get("brakuje")) > 1e-9
           for row in (order.get("braki") or ())):
        return "Sprawdź braki", "show_requirements"
    return "Zgłoś wykonanie…", "report_done"


def _planista_order_summary(orders, *, today: date | None = None) -> dict[str, int]:
    """Liczby dotyczą wszystkich zapisanych zleceń, nie aktualnej wyszukiwarki."""
    reference = today or date.today()
    counts = dict.fromkeys((mode for mode, _label in _ORDER_SUMMARY_FILTERS), 0)
    for order in orders:
        if not isinstance(order, dict) or not order.get("id"):
            continue
        for mode in counts:
            if _planista_order_visible(order, mode, today=reference):
                counts[mode] += 1
    return counts


def _semi_progress_display(order: dict) -> str:
    """Tylko prezentacja: kompletne zestawy półproduktów / ilość zlecenia."""
    if order.get("brak_bom"):
        return "⚠ Brak półproduktów"
    try:
        from planista_semi_progress_runtime import proposed_product_completion

        progress = proposed_product_completion(order)
    except Exception:
        return "—"

    if not progress.get("available"):
        return "—"

    planned = max(0.0, float(progress.get("planned") or 0))
    complete = max(0.0, float(progress.get("complete_sets") or 0))
    if planned <= 0:
        return "—"

    if complete <= 0:
        marker = "🔴"
    elif complete + 1e-9 >= planned:
        marker = "🟢"
    else:
        marker = "🟡"

    return f"{marker} {_fmt_qty(complete)}/{_fmt_qty(planned)}"


def _order_ready_to_close(order: dict) -> bool:
    """Gotowość do zamknięcia wyliczana z kompletnych zestawów i operacji."""
    try:
        from planista_semi_progress_runtime import (
            proposed_product_completion,
            semi_operations_complete,
        )

        progress = proposed_product_completion(order)
        planned = max(0.0, float(progress.get("planned") or 0))
        complete = max(0.0, float(progress.get("complete_sets") or 0))
        return bool(
            progress.get("available")
            and planned > 0
            and complete + 1e-9 >= planned
            and semi_operations_complete(order)
        )
    except Exception:
        return False



class PlanistaPanel(ttk.Frame):
    """Planista wraz z kartotekami produkcyjnymi w jednym panelu WM."""

    _CATALOG_TABS = {
        "Produkty": 2,
        "Półprodukty": 1,
        "Surowce": 0,
        "Rodzaje surowców": 3,
    }

    def __init__(self, parent, *, root=None, login=None, rola=None):
        super().__init__(parent, padding=10)
        self.root = root or parent.winfo_toplevel()
        self.login = str(login or "")
        self.rola = str(rola or "")
        self._orders = {}
        self._catalog_hosts = {}
        self._modern_layout = modern_ui.load_modern_preference()
        self.root._wm_planista_modern = self._modern_layout
        self._build()
        # Dodatkowe zakładki runtime (słownik operacji) pojawiają się po bazowym _build.
        self._build_modern_navigation()
        self._set_modern_layout(self._modern_layout, remember=False)
        self.refresh()
        self._update_clock()

    def _build(self):
        top = ttk.Frame(self)
        top.pack(fill="x", pady=(0, 8))
        ttk.Label(top, text="PLANISTA", style="WM.H1.TLabel").pack(side="left")
        ttk.Label(
            top,
            text="Zlecenia, kalendarz terminów i kartoteki produkcji.",
        ).pack(side="left", padx=18)
        self._clock_var = tk.StringVar()
        ttk.Label(top, textvariable=self._clock_var, font=("Arial", 10, "bold")).pack(
            side="right", padx=(12, 18)
        )
        ttk.Button(top, text="Odśwież", command=self._refresh_visible_tab).pack(side="right")
        self._layout_menu = ttk.Menubutton(top, text="Układ")
        menu = tk.Menu(self._layout_menu, tearoff=False)
        self._layout_choice = tk.StringVar(master=self)
        for value, label in (("modern", "Nowy"), ("classic", "Klasyczny")):
            menu.add_radiobutton(label=label, value=value, variable=self._layout_choice,
                                 command=lambda m=value: self._set_modern_layout(m == "modern"))
        self._layout_menu.configure(menu=menu)
        self._layout_menu.pack(side="right", padx=(0, 7))

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True)

        self.orders_tab = ttk.Frame(self.nb)
        self.nb.add(self.orders_tab, text="Zlecenia")

        self.calendar_tab = ttk.Frame(self.nb)
        self.nb.add(self.calendar_tab, text="Kalendarz")
        self._order_calendar = None

        for label in ("Produkty", "Półprodukty", "Surowce", "Rodzaje surowców"):
            host = ttk.Frame(self.nb)
            self.nb.add(host, text=label)
            self._catalog_hosts[label] = host
        self._catalog_hosts["Produkty"]._wm_open_semiproduct = self._open_catalog_semiproduct

        self.nb.bind("<<NotebookTabChanged>>", self._on_tab_changed)
        self._build_orders(self.orders_tab)

    def _build_modern_navigation(self):
        self._modern_navigation = ttk.Frame(self)
        group = ttk.Frame(self._modern_navigation)
        group.pack(fill="x")
        self._orders_nav = ttk.Button(group, text="Zlecenia", command=lambda: self.nb.select(self.orders_tab))
        self._orders_nav.pack(side="left", padx=(0, 6))
        self._calendar_nav = ttk.Button(group, text="Kalendarz", command=lambda: self.nb.select(self.calendar_tab))
        self._calendar_nav.pack(side="left", padx=(0, 6))

        self._modern_excel_button = ttk.Button(group, text="Plan Excel", command=self._open_modern_excel)
        self._modern_excel_button.pack(side="left", padx=(0, 6))
        self._catalog_nav = ttk.Button(group, text="Kartoteki", command=self._open_modern_catalog)
        self._catalog_nav.pack(side="left")
        self._catalog_subnav = ttk.Frame(self._modern_navigation)
        self._catalog_buttons = {}
        for label, host in self._catalog_hosts.items():
            button = ttk.Button(self._catalog_subnav, text=label, command=lambda dest=host: self.nb.select(dest))
            button.pack(side="left", padx=(0, 5))
            self._catalog_buttons[label] = button
        self._last_catalog_tab = "Produkty"

    def _open_modern_excel(self):
        manager = getattr(self, "_excel_auto_accept_button", None)
        if manager is not None and manager.winfo_exists():
            manager.invoke()
        else:
            from planista_excel_dual_ui import show_excel_sources_window
            show_excel_sources_window(self)

    def _open_modern_catalog(self):
        host = self._catalog_hosts.get(self._last_catalog_tab) or next(iter(self._catalog_hosts.values()), None)
        if host is not None:
            self.nb.select(host)

    def _sync_modern_navigation(self):
        if not self._modern_layout:
            return
        selected = self.nb.tab(self.nb.select(), "text")
        catalog = selected in self._catalog_hosts
        if catalog:
            self._last_catalog_tab = selected
            self._catalog_subnav.pack(fill="x", pady=(5, 0))
        else:
            self._catalog_subnav.pack_forget()
        normal = modern_ui.PREFIX + "TButton"
        active = modern_ui.PREFIX + "Active.TButton"
        self._orders_nav.configure(style=active if selected == "Zlecenia" else normal)
        self._calendar_nav.configure(style=active if selected == "Kalendarz" else normal)
        self._catalog_nav.configure(style=active if catalog else normal)
        for label, button in self._catalog_buttons.items():
            button.configure(style=active if label == selected else normal)

    def _set_modern_layout(self, enabled, *, remember=True):
        self._modern_layout = bool(enabled)
        self.root._wm_planista_modern = self._modern_layout
        self._layout_choice.set("modern" if enabled else "classic")
        self._layout_menu.configure(text="Układ: Nowy" if enabled else "Układ: Klasyczny")
        modern_ui.apply_styles(self, enabled)
        modern_ui.apply_row_colors(self.tree, modern_ui.ORDER_ROW_COLORS, modern=enabled)
        self.nb.configure(style=modern_ui.HIDDEN_NOTEBOOK if enabled else "")
        if enabled:
            self._modern_navigation.pack(fill="x", before=self.nb, pady=(0, 9))
            self._orders_action_row.pack_configure(before=self._orders_table_host)
            self._columns_button.pack(side="left", padx=(0, 7))
        else:
            self._modern_navigation.pack_forget()
            self._orders_action_row.pack_configure(after=self._orders_table_host)
            self._columns_button.pack_forget()
            for button in (self._orders_nav, self._calendar_nav, self._catalog_nav, *self._catalog_buttons.values()):
                button.configure(style="")
        manager = getattr(self, "_excel_auto_accept_button", None)
        if manager is not None and manager.winfo_exists():
            if enabled:
                manager.pack_forget()
            elif not manager.winfo_manager():
                manager.pack(side="left")
        self._set_order_columns()
        self._place_order_preview()
        self._refresh_order_preview()
        for host in self._catalog_hosts.values():
            self._apply_catalog_presentation(host)
        self._sync_modern_navigation()
        if self._order_calendar is not None:
            self._order_calendar.set_presentation(self._modern_layout)
        if remember:
            try:
                modern_ui.save_modern_preference(enabled)
            except OSError:
                messagebox.showwarning("Układ Planisty", "Układ zmieniono na tę sesję, ale nie udało się zapamiętać wyboru.", parent=self)

    def _apply_catalog_presentation(self, host):
        for editor in host.winfo_children():
            setter = getattr(editor, "set_planista_modern", None)
            if callable(setter):
                setter(self._modern_layout)
            modern_ui.apply_styles(editor, self._modern_layout)
            inner = getattr(editor, "nb", None)
            if isinstance(inner, ttk.Notebook):
                if not hasattr(inner, "_wm_planista_inner_style"):
                    current = str(inner.cget("style") or "")
                    inner._wm_planista_inner_style = (
                        "" if current.startswith(modern_ui.PREFIX) else current
                    )
                inner.configure(style=(modern_ui.HIDDEN_NOTEBOOK if self._modern_layout
                                       else inner._wm_planista_inner_style))

    def _update_clock(self):
        """Pokazuj bieżącą datę i godzinę na górze Planisty."""
        if not self.winfo_exists():
            return
        now = datetime.now()
        self._clock_var.set(now.strftime("%d.%m.%Y  •  %H:%M:%S"))
        self._refresh_summary_excel()
        if self._modern_layout:
            badge = getattr(self, "_excel_auto_pending_count", 0)
            self._modern_excel_button.configure(text=f"Plan Excel  ·  {badge}" if badge else "Plan Excel")
        minute = (now.date(), now.hour, now.minute)
        if getattr(self, "_last_print_status_minute", None) != minute:
            self._last_print_status_minute = minute
            if self._order_calendar is not None and self.nb.select() == str(self.calendar_tab):
                self._order_calendar.tick(now)

            if (getattr(self, "_pending_print_ids", None)
                    and self.nb.select() == str(self.orders_tab)):
                self.refresh()
        self.after(1000, self._update_clock)

    def _build_order_summary(self, parent):
        self._order_filter_var = tk.StringVar(value="Aktywne")
        bar = ttk.Frame(parent)
        bar.pack(fill="x", pady=(0, 4))
        self._summary_buttons = {}
        for index, (mode, label) in enumerate(_ORDER_SUMMARY_FILTERS):
            button = ttk.Radiobutton(
                bar, text=f"{label}: —", value=mode,
                variable=self._order_filter_var, style="Toolbutton",
                command=self._select_summary_filter,
            )
            button.grid(row=0, column=index, sticky="ew", padx=(0, 4))
            bar.columnconfigure(index, weight=1)
            self._summary_buttons[mode] = button
        self._summary_excel_var = tk.StringVar(value="Excel • Brak bieżącej analizy")
        ttk.Label(parent, textvariable=self._summary_excel_var).pack(
            anchor="w", fill="x", pady=(0, 5),
        )
        self._summary_excel_payload = None

    def _select_summary_filter(self):
        # Licznik dotyczy całej listy; kliknięcie pokazuje wszystkie policzone
        # pozycje, niezależnie od poprzedniego wyszukiwania i filtra wydruku.
        self._print_filter_var.set("Wszystkie")
        if self._order_search_var.get():
            self._order_search_var.set("")  # istniejący trace wywoła refresh
        else:
            self.refresh()

    def _refresh_order_summary(self, orders):
        counts = _planista_order_summary(orders)
        for mode, label in _ORDER_SUMMARY_FILTERS:
            button = self._summary_buttons.get(mode)
            if button is not None:
                button.configure(text=f"{label}: {counts[mode]}")

    def _refresh_summary_excel(self):
        if not hasattr(self, "_summary_excel_var"):
            return
        payload = getattr(self, "_excel_plan_import", None)
        if not isinstance(payload, dict):
            watcher = getattr(self.root, "_wm_excel_watch_owner", None)
            payload = getattr(watcher, "_excel_plan_import", None)
        if not isinstance(payload, dict):
            self._summary_excel_payload = None
            self._summary_excel_var.set("Excel • Brak bieżącej analizy")
            return
        if payload is self._summary_excel_payload:
            return
        self._summary_excel_payload = payload
        if payload.get("dual_mode"):
            sources = payload.get("dual_sources") or {}
            stamps = []
            for name in ("A", "B"):
                raw = (sources.get(name) or {}).get("checked_at")
                if raw:
                    try:
                        stamps.append(datetime.fromisoformat(raw).astimezone())
                    except (TypeError, ValueError):
                        pass
            text = "Excel A+B"
            if stamps:
                text += f" • Ostatni udany odczyt: {max(stamps):%d.%m %H:%M}"
            conflicts = len(payload.get("dual_conflicts") or [])
            errors = len(payload.get("dual_source_errors") or [])
            text += f" • Konflikty: {conflicts}"
            if errors:
                text += f" • Błędy źródeł: {errors}"
        else:
            text = f"Excel • {payload.get('source_name') or 'Wczytano plan'}"
        self._summary_excel_var.set(text)

    def _build_orders(self, parent):
        self._build_order_summary(parent)
        cols = (
            "wybor",
            "zlec_wew",
            "id",
            "produkt",
            "nazwa_produktu",
            "ilosc",
            "polprodukty",
            "wykonano",
            "pozostalo",
            "termin",
            "status",
            "proces_excel",
            "wydruk",
        )
        table_host = ttk.Frame(parent)
        self._orders_table_host = table_host
        table_host.pack(fill="both", expand=True)
        table_host.rowconfigure(0, weight=1)
        table_host.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            table_host, columns=cols, show="headings", height=18, selectmode="extended",
        )
        labels = {
            "wybor": "✓",
            "zlec_wew": "Zlecenie wew",
            "id": "Zlecenie warsztatowe",
            "produkt": "Produkt",
            "nazwa_produktu": "Nazwa produktu",
            "ilosc": "Zamówienie",
            "polprodukty": "Półprodukty",
            "wykonano": "Wykonano",
            "pozostalo": "Pozostało",
            "termin": "Termin",
            "status": "Status",
            "proces_excel": "Proces",
            "wydruk": "Wydruk",
        }
        widths = {
            "wybor": 38,
            "zlec_wew": 120,
            "id": 100,
            "produkt": 150,
            "nazwa_produktu": 260,
            "ilosc": 100,
            "polprodukty": 110,
            "wykonano": 90,
            "pozostalo": 90,
            "termin": 150,
            "status": 120,
            "proces_excel": 180,
            "wydruk": 137,
        }
        for col in cols:
            self.tree.heading(col, text=labels[col])
            self.tree.column(
                col,
                width=widths[col],
                anchor="w",
                stretch=col != "id",
            )
        self.tree.grid(row=0, column=0, sticky="nsew")
        y_scroll = ttk.Scrollbar(table_host, orient="vertical", command=self.tree.yview)
        x_scroll = ttk.Scrollbar(table_host, orient="horizontal", command=self.tree.xview)
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)
        self.tree.bind(
            "<Double-1>",
            lambda event: None if self._open_print_history_on_double_click(event) else self.edit_term(),
        )

        self._build_order_preview(table_host)
        action_row = ttk.Frame(parent)
        self._orders_action_row = action_row
        action_row.pack(fill="x", pady=(6, 0))
        buttons = ttk.Frame(action_row)
        self._orders_action_bar = buttons
        buttons.pack(side="left")
        if hasattr(self, "add_order"):
            ttk.Button(buttons, text="Dodaj zlecenie", command=self.add_order).pack(side="left")
        self._edit_order_button = ttk.Button(
            buttons, text="Edytuj", command=getattr(self, "edit_order", self.edit_term), state="disabled",
        )
        self._edit_order_button.pack(side="left", padx=(5, 0))
        self._next_order_button = ttk.Button(buttons, text="Następny krok", state="disabled", width=19)
        self._next_order_button.pack(side="left", padx=(5, 0))
        self.tree.bind("<Button-1>", self._toggle_print_selection, add="+")
        self.tree.bind(
            "<<TreeviewSelect>>",
            lambda _e: (self._refresh_approval_button(), self._update_print_checks()),
        )

        filter_bar = ttk.Frame(action_row)
        filter_bar.pack(side="left", padx=(12, 0), fill="x", expand=True)
        ttk.Label(filter_bar, text="Widok:").pack(side="left")
        order_filter = ttk.Combobox(
            filter_bar, textvariable=self._order_filter_var, state="readonly", width=17,
            values=("Aktywne", "W produkcji", "Zaległe", "Brak materiału",
                    "Do rozliczenia", "Do akceptacji", "Zakończone", "Archiwum", "Wszystkie"),
        )
        order_filter.pack(side="left", padx=(6, 12))
        order_filter.bind("<<ComboboxSelected>>", lambda _e: self.refresh())
        ttk.Label(filter_bar, text="Szukaj:").pack(side="left")
        self._order_search_var = tk.StringVar()
        self._order_search_var.trace_add("write", lambda *_: self.refresh())
        ttk.Entry(filter_bar, textvariable=self._order_search_var, width=23).pack(side="left", padx=(6, 12))
        from ui_context_help import bind_help

        menu_bar = ttk.Frame(parent)
        menu_bar.pack(fill="x", pady=(5, 0))
        self._orders_menu_bar = menu_bar
        self._columns_mode = tk.StringVar(master=self, value="compact")
        self._preview_enabled = tk.BooleanVar(master=self, value=True)
        self._columns_button = ttk.Menubutton(menu_bar, text="Kolumny i podgląd")
        columns_menu = tk.Menu(self._columns_button, tearoff=False)
        self._columns_button.configure(menu=columns_menu)
        columns_menu.add_radiobutton(label="Kompaktowe kolumny", value="compact",
                                     variable=self._columns_mode, command=self._set_order_columns)
        columns_menu.add_radiobutton(label="Wszystkie kolumny", value="all",
                                     variable=self._columns_mode, command=self._set_order_columns)
        columns_menu.add_separator()
        columns_menu.add_checkbutton(label="Podgląd zlecenia", variable=self._preview_enabled,
                                     command=self._place_order_preview)

        def make_menu(label, help_text):
            button = ttk.Menubutton(menu_bar, text=label)
            menu = tk.Menu(button, tearoff=False)
            button.configure(menu=menu)
            button.pack(side="left", padx=(0, 7))
            bind_help(button, help_text)
            return menu

        print_menu = make_menu(
            "Podgląd i druk", "Wysłano ≠ potwierdzenie wydruku na papierze.",
        )
        print_menu.add_command(label="Podgląd bieżącego A4", command=self.preview_current_order)
        print_menu.add_command(label="Drukuj bieżące A4", command=self.print_work_order)
        print_menu.add_separator()
        print_menu.add_command(label="Podgląd zaznaczonych", command=self.preview_selected_orders)
        print_menu.add_command(label="Drukuj zaznaczone", command=self.print_selected_orders)
        print_menu.add_command(label="Drukuj niewydrukowane", command=self.print_unprinted_orders)
        print_menu.add_command(label="Historia wydruków", command=self.show_print_history)
        print_menu.add_separator()
        self._print_filter_var = tk.StringVar(value="Wszystkie")
        print_filter = tk.Menu(print_menu, tearoff=False)
        for state in ("Wszystkie", "Do wydrukowania", *PRINT_STATES):
            print_filter.add_radiobutton(
                label=state, value=state, variable=self._print_filter_var, command=self.refresh,
            )
        print_menu.add_cascade(label="Filtr wydruków", menu=print_filter)

        print_menu.add_command(label="Etykiety półproduktów A4…", command=self.open_semi_labels)
        labels_menu = tk.Menu(print_menu, tearoff=False)
        print_menu.add_cascade(label="Etykiety A5", menu=labels_menu)
        labels_menu.add_command(label="Podgląd etykiet A5", command=self.preview_labels_a5)
        labels_menu.add_command(label="Drukuj etykiety A5", command=self.print_labels_a5)

        more = make_menu(
            "Więcej", "Rzadziej używane akcje. Rozliczenie materiału pozostaje osobną operacją.",
        )
        more.add_command(label="Ustaw / zmień termin", command=self.edit_term)
        more.add_command(label="Ilość / rzaz / półprodukty…", command=self.edit_production)
        more.add_command(label="Zapotrzebowanie i rezerwacje", command=self.show_requirements)
        more.add_command(label="Historia realizacji…", command=self.show_production_history)
        more.add_separator()
        more.add_command(label="Zgłoś wykonanie…", command=self.report_done)
        more.add_command(label="Rozlicz materiał", command=self.settle_material)
        self._archive_menu = tk.Menu(more, tearoff=False)
        more.add_cascade(label="Archiwum", menu=self._archive_menu)
        self._archive_menu.add_command(
            label="Archiwizuj", command=lambda: self._set_selected_archived(True), state="disabled",
        )
        self._archive_menu.add_command(
            label="Przywróć z archiwum", command=lambda: self._set_selected_archived(False), state="disabled",
        )

    def _set_order_columns(self):
        columns = "#all"
        if self._modern_layout and self._columns_mode.get() == "compact":
            columns = ("wybor", "id", "nazwa_produktu", "termin", "wykonano", "status", "wydruk")
        self.tree.configure(displaycolumns=columns)

    def _build_order_preview(self, parent):
        self._order_preview = ttk.Frame(parent, width=286, padding=(13, 12), style=modern_ui.PREFIX + "Surface.TFrame")
        self._order_preview.grid_propagate(False)
        self._order_preview.columnconfigure(0, weight=1)
        self._preview_title = tk.StringVar(master=self)
        self._preview_name = tk.StringVar(master=self)
        self._preview_count = tk.StringVar(master=self)
        self._preview_parts = tk.StringVar(master=self)
        for index, (var, style) in enumerate((
            (self._preview_title, "Title.TLabel"), (self._preview_name, "Surface.TLabel"),
            (self._preview_count, "Muted.TLabel"), (self._preview_parts, "Surface.TLabel"),
        )):
            ttk.Label(self._order_preview, textvariable=var, style=modern_ui.PREFIX + style,
                      wraplength=250, justify="left").grid(row=index, column=0, sticky="ew", pady=(0, 8))
        self._preview_edit = ttk.Button(self._order_preview, text="Otwórz zlecenie",
                                        command=lambda: self._edit_order_button.invoke())
        self._preview_edit.grid(row=4, column=0, sticky="w", pady=(4, 0))
        parent.bind("<Configure>", lambda event: self._place_order_preview(event.width), add="+")

    def _place_order_preview(self, width=None):
        width = self._orders_table_host.winfo_width() if width is None else width
        show = self._modern_layout and width >= 1170 and self._preview_enabled.get()
        if show and not self._order_preview.winfo_manager():
            self._order_preview.grid(row=0, column=2, rowspan=2, sticky="ns", padx=(10, 0))
        elif not show and self._order_preview.winfo_manager():
            self._order_preview.grid_remove()

    def _refresh_order_preview(self):
        if not self._modern_layout:
            return
        order = self._selected() if len(self.tree.selection()) == 1 else None
        self._preview_edit.configure(state="normal" if order else "disabled")
        if not order:
            self._preview_title.set("Podgląd zlecenia")
            self._preview_name.set("Zaznacz jedno zlecenie.")
            self._preview_count.set("")
            self._preview_parts.set("")
            return
        oid = str(order.get("id") or "")
        self._preview_title.set(f"Zlecenie {oid}")
        name = self.tree.set(oid, "nazwa_produktu") if self.tree.exists(oid) else ""
        self._preview_name.set(name or str(order.get("produkt") or "—"))
        self._preview_count.set(f"{_fmt_qty(order.get('wykonano'))} / {_fmt_qty(order.get('ilosc'))} szt.")
        from planista_order_parts import saved_parts

        parts = saved_parts(order)
        lines = [f"Partia {i}  ·  {_fmt_qty(size)} szt." for i, size in enumerate(parts[:6], 1)]
        if len(parts) > 6:
            lines.append(f"+ {len(parts) - 6} partii w edycji")
        self._preview_parts.set("\n".join(lines) if lines else "Bez podziału na partie")

    def _open_calendar_order(self, order_id):
        # Nie dotykaj filtrów ani zaznaczenia na liście; edytor wraca do Kalendarza.
        def current():
            return next((row for row in ZL.list_zlecenia()
                         if isinstance(row, dict) and str(row.get("id") or "") == order_id
                         and not row.get("archiwum")), None)

        def unavailable():
            messagebox.showinfo("Kalendarz zleceń", "Zlecenie nie jest już dostępne.", parent=self)
            self._order_calendar.refresh()

        order = current()
        if order is None:
            unavailable()
            return

        def open_editor():
            fresh = current()
            if fresh is None:
                unavailable()
                return
            edit = getattr(self, "edit_order", None)
            dialog = edit(order=fresh) if edit else None
            if dialog is not None:
                def refresh_on_close(event):
                    if event.widget is dialog and self.winfo_exists():
                        self.after_idle(self._refresh_visible_tab)
                dialog.bind("<Destroy>", refresh_on_close, add="+")

        from planista_order_stage import show_order_stage
        code = str(order.get("produkt") or "")
        show_order_stage(self, order, product_name=self._order_calendar.names.get(code, code), edit=open_editor)

    def _refresh_visible_tab(self):
        if self._order_calendar is not None and self.nb.select() == str(self.calendar_tab):
            self._order_calendar.refresh()
        else:
            self.refresh()

    def _on_tab_changed(self, _event=None):
        try:
            label = self.nb.tab(self.nb.select(), "text")
        except Exception:
            return
        self._sync_modern_navigation()
        if label == "Zlecenia":
            self.refresh()
            return
        if label == "Kalendarz":
            if self._order_calendar is None:
                from planista_order_calendar import OrderCalendar
                self._order_calendar = OrderCalendar(self.calendar_tab, open_order=self._open_calendar_order)
                self._order_calendar.pack(fill="both", expand=True)
                self._order_calendar.set_presentation(self._modern_layout)
            self._order_calendar.refresh()
            return
        if label in self._CATALOG_TABS:
            # A link already loaded and selected the exact card before switching.
            # Do not rebuild its list again on the resulting tab-change event.
            if getattr(self, "_prepared_semiproduct_tab", False) and label == "Półprodukty":
                self._prepared_semiproduct_tab = False
            else:
                self._load_catalog(label)
            self._apply_catalog_presentation(self._catalog_hosts[label])

    def _open_catalog_semiproduct(self, code):
        host = self._catalog_hosts["Półprodukty"]
        editor = next((child for child in host.winfo_children()
                       if callable(getattr(child, "open_semiproduct_card", None))), None)
        if editor is None or not editor.pp_draft.pending:
            self._load_catalog("Półprodukty")
            editor = next((child for child in host.winfo_children()
                           if callable(getattr(child, "open_semiproduct_card", None))), None)
        if editor is None:
            messagebox.showwarning("Półprodukty", "Nie udało się otworzyć kartoteki.", parent=self)
            return
        if editor.open_semiproduct_card(code) and self.nb.select() != str(host):
            self._prepared_semiproduct_tab = True
            self.nb.select(host)

    def confirm_leave_catalog(self):
        for host in self._catalog_hosts.values():
            for child in host.winfo_children():
                confirm = getattr(child, "confirm_leave_catalog", None)
                if callable(confirm) and not confirm():
                    self.nb.select(host)
                    return False
        return True

    def _load_catalog(self, label):
        """Ładuje świeżą kartotekę z aktywnego WM data root przy każdym wejściu w zakładkę."""
        host = self._catalog_hosts[label]
        for child in host.winfo_children():
            pending = getattr(child, "has_pending_catalog_changes", None)
            if callable(pending) and pending():
                return
            child.destroy()
        try:
            import gui_magazyn_bom as GMB

            # Stary edytor BOM używał lokalnego DATA_DIR. Przy osadzeniu w Planiscie
            # wymuszamy dokładnie ten sam katalog danych, którego używa bieżący WM.
            GMB.DATA_DIR = Path(ConfigManager().path_data())
            editor = GMB.MagazynBOM(host)
            editor.pack(fill="both", expand=True)

            inner = next(
                (child for child in editor.winfo_children() if isinstance(child, ttk.Notebook)),
                None,
            )
            if inner is not None:
                wanted = self._CATALOG_TABS[label]
                tabs = list(inner.tabs())
                if 0 <= wanted < len(tabs):
                    wanted_id = tabs[wanted]
                    inner.select(wanted_id)
                    for idx, tab_id in enumerate(tabs):
                        if idx != wanted:
                            inner.hide(tab_id)
        except Exception as exc:
            ttk.Label(
                host,
                text=f"Nie udało się otworzyć kartoteki {label}:\n{exc}",
                justify="left",
            ).pack(anchor="nw", padx=12, pady=12)

    def _selected(self):
        selection = self.tree.selection()
        return self._orders.get(selection[0]) if selection else None

    def _refresh_approval_button(self):
        order = self._selected() if len(self.tree.selection()) == 1 else None
        caption, method = _next_order_action(order)
        self._edit_order_button.configure(state="normal" if order else "disabled")
        self._refresh_order_preview()
        self._next_order_button.configure(
            text=caption, command=getattr(self, method) if method else "",
            state="normal" if method else "disabled",
        )
        archived = bool(order and order.get("archiwum"))
        self._archive_menu.entryconfigure(0, state="normal" if order and not archived else "disabled")
        self._archive_menu.entryconfigure(1, state="normal" if archived else "disabled")

    def _set_selected_archived(self, archived: bool):
        order = self._selected()
        if not order:
            messagebox.showinfo("Archiwum", "Wybierz zlecenie.", parent=self)
            return
        if archived:
            question = (
                f"Zarchiwizować zlecenie {order.get('id')}?\n\n"
                "Zniknie z aktywnej listy. Produkcja, rezerwacje materiałów "
                "i Dyspozycje nie zostaną zmienione.\n"
                "Jeżeli produkcja nie została rozliczona, zrób to oddzielnie."
            )
            if not messagebox.askyesno("Archiwizuj zlecenie", question, parent=self):
                return
        actor = self.login or "system"
        registry_item = None
        registry_before = False
        registry_changed = False
        try:
            provenance = order.get("planista_excel")
            if isinstance(provenance, dict) and provenance.get("nr_zlec") and provenance.get("wm_symbol"):
                from planista_excel_orders import (
                    _order_sync_identity, load_excel_archive, set_excel_archive,
                )
                registry_item = {
                    "identity": _order_sync_identity(order),
                    "nr_zlec": provenance["nr_zlec"],
                    "wm_symbol": provenance["wm_symbol"],
                    "termin": order.get("termin", ""),
                }
                registry_before = registry_item["identity"] in load_excel_archive()
                if registry_before != archived:
                    set_excel_archive(registry_item, archived=archived, kto=actor)
                    registry_changed = True
            ZL.set_zlecenie_archived(str(order["id"]), archived=archived, kto=actor)
        except Exception as exc:
            rollback_error = ""
            if registry_changed:
                try:
                    set_excel_archive(registry_item, archived=registry_before, kto=actor)
                except Exception as restore_exc:
                    rollback_error = f"\nNie udało się cofnąć zmiany rejestru Excel: {restore_exc}"
            messagebox.showerror(
                "Archiwum", f"Nie udało się zmienić archiwum:\n{exc}{rollback_error}", parent=self,
            )
            return
        self.refresh()

    def approve_selected(self):
        order = self._selected()
        if not order:
            messagebox.showinfo("Akceptacja", "Wybierz zlecenie oczekujące na akceptację.", parent=self)
            return
        if str(order.get("status") or "").strip().lower() != "do akceptacji":
            messagebox.showinfo("Akceptacja", "Wybrane zlecenie nie oczekuje na akceptację.", parent=self)
            return
        if not messagebox.askyesno(
            "Akceptacja zlecenia",
            f"Zaakceptować zlecenie {order.get('id')}?",
            parent=self,
        ):
            return
        try:
            ZL.approve_zlecenie(order["id"], kto=self.login or "system")
        except Exception as exc:
            messagebox.showerror("Akceptacja", f"Nie udało się zaakceptować zlecenia:\n{exc}", parent=self)
            return
        self.refresh()

    @staticmethod
    def _accepted_excel_process(order: dict) -> str:
        """Pobierz wartość kolumny Proces z aktualnie zaakceptowanego wiersza Excela."""
        try:
            from planista_excel_dual_runtime import accepted_process_for_order
            return accepted_process_for_order(order)
        except Exception:
            return ""

    def refresh(self):
        if not hasattr(self, "tree"):
            return
        selected = set(self.tree.selection())
        first_y = self.tree.yview()[0] if self.tree.get_children() else 0.0
        orders = list(ZL.list_zlecenia())
        self._refresh_order_summary(orders)
        self._refresh_summary_excel()
        order_mode = self._order_filter_var.get()
        search = self._order_search_var.get()
        print_mode = (
            self._print_filter_var.get()
            if hasattr(self, "_print_filter_var") else "Wszystkie"
        )
        try:
            registry = ensure_print_registry(orders)
        except Exception as exc:
            messagebox.showerror(
                "Historia wydruków",
                f"Nie udało się odczytać rejestru wydruków:\n{exc}",
                parent=self,
            )
            registry = None
        self.tree.delete(*self.tree.get_children())
        self._orders = {}
        try:
            product_names = {
                str(item.get("kod") or "").strip(): str(item.get("nazwa") or "").strip()
                for item in ZL.list_produkty()
                if isinstance(item, dict) and str(item.get("kod") or "").strip()
            }
        except Exception:
            product_names = {}
        self._pending_print_ids = set()
        for order in orders:
            if not _planista_order_visible(order, order_mode, search):
                continue
            oid = str(order.get("id") or "")
            if not oid:
                continue
            qty = float(order.get("ilosc", 0) or 0)
            done = float(order.get("wykonano", 0) or 0)
            self._orders[oid] = order
            state = print_status(order, registry) if registry is not None else PRINT_UNKNOWN
            if state == PRINT_PENDING:
                self._pending_print_ids.add(oid)
            if print_mode == "Do wydrukowania":
                if state not in {PRINT_NEW, PRINT_CHANGED, PRINT_ERROR, PRINT_UNCONFIRMED}:
                    continue
            elif print_mode != "Wszystkie" and state != print_mode:
                continue
            status_text = production_status(order).casefold()
            archived = bool(order.get("archiwum"))
            finished = status_text in {"zakończone", "zakonczone"} or (qty > 0 and done >= qty)
            # Starsze zlecenia mogły mieć pełną ilość wykonaną, ale status nadal „nowe”.
            # W takim przypadku wyświetlamy stan wynikający z rzeczywistego postępu.
            if finished:
                order_status_display = "Zakończone"
            elif _order_ready_to_close(order):
                order_status_display = "Możliwe do zamknięcia"
            elif status_text in {"w trakcie", "w_trakcie"}:
                order_status_display = "W trakcie"
            else:
                order_status_display = production_status(order)
            try:
                deadline = date.fromisoformat(str(order.get("termin") or "")[:10])
                overdue = deadline < date.today()
            except (TypeError, ValueError):
                overdue = False
            if archived:
                row_tag = "archived"
            elif finished:
                row_tag = "done"
            elif order_status_display == "Możliwe do zamknięcia":
                row_tag = "ready"
            elif overdue:
                row_tag = "overdue"
            elif status_text == "do akceptacji":
                row_tag = "approval"
            else:
                row_tag = "active"
            self.tree.insert(
                "",
                "end",
                iid=oid,
                tags=(row_tag,),
                values=(
                    "☑" if oid in selected else "☐",
                    order.get("zlec_wew", ""),
                    oid,
                    order.get("produkt", ""),
                    product_names.get(str(order.get("produkt") or "").strip(), ""),
                    _fmt_qty(qty),
                    _semi_progress_display(order),
                    _fmt_qty(done),
                    _fmt_qty(max(0, qty - done)),
                    _display_order_date(order.get("termin", "")),
                    ("📦 " if order.get("archiwum") else "") + order_status_display,
                    self._accepted_excel_process(order),
                    {
                        PRINT_NEW: "○ Nie drukowano",
                        PRINT_PENDING: "… W kolejce",
                        PRINT_UNCONFIRMED: "! Nie potwierdzono wysłania",
                        PRINT_SENT: "✓ Wysłano",
                        PRINT_CHANGED: "↻ Zmieniono",
                        PRINT_ERROR: "✕ Błąd",
                        PRINT_UNKNOWN: "? Brak informacji",
                    }.get(state, state),
                ),
            )
        self._fit_order_columns()
        chosen = [oid for oid in selected if self.tree.exists(oid)]
        if chosen:
            self.tree.selection_set(chosen)
        if self.tree.get_children():
            self.tree.yview_moveto(first_y)
        self._refresh_approval_button()

    def _fit_order_columns(self):
        """Dopasuj kolumny do nagłówków i najdłuższych wartości w całym widocznym widoku."""
        style = ttk.Style(self)
        tree_style = self.tree.cget("style") or "Treeview"
        body_name = style.lookup(tree_style, "font") or "TkDefaultFont"
        heading_name = style.lookup(tree_style + ".Heading", "font") or body_name
        try:
            body_font = tkfont.Font(self.tree, font=body_name)
            heading_font = tkfont.Font(self.tree, font=heading_name)
        except Exception:
            body_font = tkfont.nametofont("TkDefaultFont")
            heading_font = body_font

        children = self.tree.get_children("")
        for col in self.tree["columns"]:
            heading = str(self.tree.heading(col, "text") or "")
            required = heading_font.measure(heading)
            for item in children:
                value = str(self.tree.set(item, col) or "")
                if value:
                    required = max(required, body_font.measure(value))
            # Stały margines na padding komórki i obramowanie nagłówka.
            width = max(36, required + 32)
            self.tree.column(col, width=width, minwidth=min(width, 36), stretch=False)

    def _toggle_print_selection(self, event):
        if self.tree.identify_column(event.x) != "#1":
            return None
        oid = self.tree.identify_row(event.y)
        if not oid:
            return "break"
        if oid in self.tree.selection():
            self.tree.selection_remove(oid)
        else:
            self.tree.selection_add(oid)
        self._update_print_checks()
        return "break"

    def _update_print_checks(self):
        if not hasattr(self, "tree"):
            return
        selected = set(self.tree.selection())
        for oid in self.tree.get_children():
            mark = "☑" if oid in selected else "☐"
            if self.tree.set(oid, "wybor") != mark:
                self.tree.set(oid, "wybor", mark)

    def focus_object(self, order_id: str) -> bool:
        """Zaznacz wskazane zlecenie po przejściu z Dyspozycji."""
        wanted = str(order_id or "").strip()
        if not wanted:
            return False
        if wanted not in self._orders or not self.tree.exists(wanted):
            order = next((row for row in ZL.list_zlecenia()
                          if isinstance(row, dict) and str(row.get("id") or "") == wanted), None)
            if order is None:
                return False
            self._order_filter_var.set(
                "Archiwum" if order.get("archiwum") else
                "Zakończone" if _planista_order_visible(order, "Zakończone") else
                "Aktywne" if _planista_order_visible(order, "Aktywne") else "Wszystkie"
            )
            if hasattr(self, "_print_filter_var"):
                self._print_filter_var.set("Wszystkie")
            if self._order_search_var.get():
                self._order_search_var.set("")  # its Tk trace refreshes the list
            else:
                self.refresh()
        if wanted not in self._orders or not self.tree.exists(wanted):
            return False
        try:
            self.nb.select(self.orders_tab)
            self.tree.selection_set(wanted)
            self.tree.focus(wanted)
            self.tree.see(wanted)
            self.tree.focus_set()
            self._refresh_approval_button()
            return True
        except Exception:
            return False

    def edit_term(self):
        order = self._selected()
        if not order:
            messagebox.showinfo("Planista", "Wybierz zlecenie.", parent=self)
            return
        dlg = tk.Toplevel(self.root)
        dlg.title("Termin zlecenia")
        dlg.transient(self.root)
        dlg.grab_set()
        frm = ttk.Frame(dlg, padding=12)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text=f"Zlecenie: {order.get('id')} | Produkt: {order.get('produkt')}").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 8)
        )
        ttk.Label(frm, text="Termin:").grid(row=1, column=0, sticky="w")
        var = tk.StringVar(value=_display_date(order.get("termin")) or date.today().strftime("%d-%m-%y"))
        tk.Entry(
            frm,
            textvariable=var,
            width=16,
            state="readonly",
            readonlybackground="#2e7d32",
            fg="white",
            relief="solid",
            bd=1,
            justify="center",
        ).grid(row=1, column=1, sticky="w", padx=(8, 0))
        ttk.Button(frm, text="📅 Kalendarz", command=lambda: _open_date_calendar(dlg, var)).grid(
            row=1, column=2, sticky="w", padx=(8, 0)
        )

        def save():
            try:
                ZP.update_zlecenie(
                    order["id"],
                    termin=_iso_date(var.get()),
                    kto=self.login or "system",
                )
            except Exception as exc:
                messagebox.showerror("Planista", str(exc), parent=dlg)
                return
            dlg.destroy()
            self.refresh()

        ttk.Button(frm, text="Zapisz", command=save).grid(row=2, column=2, sticky="e", pady=(10, 0))

    def edit_production(self):
        order = self._selected()
        if not order:
            messagebox.showinfo("Planista", "Wybierz zlecenie.", parent=self)
            return
        dlg = tk.Toplevel(self.root)
        dlg.title("Parametry zlecenia")
        dlg.transient(self.root)
        dlg.grab_set()
        frm = ttk.Frame(dlg, padding=12)
        frm.pack(fill="both", expand=True)
        ttk.Label(
            frm,
            text=f"Zlecenie {order.get('id')} — {order.get('produkt')}",
            font=("Arial", 11, "bold"),
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
        ttk.Label(frm, text="Ilość produktu:").grid(row=1, column=0, sticky="w")
        qty = tk.StringVar(value=_fmt_qty(order.get("ilosc", 0)))
        ttk.Entry(frm, textvariable=qty, width=10).grid(row=1, column=1, sticky="w")
        ttk.Label(frm, text="Rzaz na sztukę [mm]:").grid(row=2, column=0, sticky="w")
        cut = tk.StringVar(value=_fmt_qty(order.get("rzaz_mm", 2)))
        ttk.Entry(frm, textvariable=cut, width=10).grid(row=2, column=1, sticky="w")
        ttk.Label(frm, text="Półprodukt").grid(row=3, column=0, sticky="w", pady=(10, 2))
        ttk.Label(frm, text="Wyliczono").grid(row=3, column=1, sticky="w")
        ttk.Label(frm, text="Do zlecenia").grid(row=3, column=2, sticky="w")
        variables = {}
        for row, (code, rec) in enumerate((order.get("plan_polprodukty") or {}).items(), start=4):
            if not isinstance(rec, dict):
                continue
            ttk.Label(frm, text=str(rec.get("nazwa") or code)).grid(row=row, column=0, sticky="w", padx=(0, 16))
            ttk.Label(frm, text=_fmt_qty(rec.get("wyliczone", rec.get("potrzeba", 0)))).grid(row=row, column=1, sticky="w")
            var = tk.StringVar(value=_fmt_qty(rec.get("potrzeba", 0)))
            variables[code] = var
            ttk.Entry(frm, textvariable=var, width=12).grid(row=row, column=2, sticky="w", pady=1)

        def save():
            try:
                qty_value = float(qty.get().replace(",", "."))
                cut_value = float(cut.get().replace(",", "."))
                overrides = {key: float(var.get().replace(",", ".")) for key, var in variables.items()}
                if qty_value < 0 or cut_value < 0 or any(value < 0 for value in overrides.values()):
                    raise ValueError("Ilość, rzaz i półprodukty nie mogą być ujemne.")
                ZP.update_zlecenie(
                    order["id"],
                    ilosc=qty_value,
                    rzaz_mm=cut_value,
                    korekty_polproduktow=overrides,
                    kto=self.login or "system",
                )
            except Exception as exc:
                messagebox.showerror("Planista", str(exc), parent=dlg)
                return
            dlg.destroy()
            self.refresh()

        ttk.Button(frm, text="Zapisz i przelicz", command=save).grid(row=999, column=2, sticky="e", pady=(12, 0))

    def report_done(self):
        order = self._selected()
        if not order:
            messagebox.showinfo("Planista", "Wybierz zlecenie.", parent=self)
            return
        dlg = tk.Toplevel(self.root)
        dlg.title("Rozlicz wykonanie")
        dlg.transient(self.root)
        dlg.grab_set()
        frm = ttk.Frame(dlg, padding=12)
        frm.pack(fill="both", expand=True)
        current = float(order.get("wykonano", 0) or 0)
        suggested = current
        proposal_note = ""
        try:
            from planista_semi_progress_runtime import proposed_product_completion

            progress = proposed_product_completion(order)
            if progress.get("available"):
                complete_sets = max(0.0, float(progress.get("complete_sets") or 0))
                planned_sets = max(0.0, float(progress.get("planned") or 0))
                suggested = max(current, complete_sets)
                proposal_note = (
                    f"Kompletne zestawy półproduktów: {_fmt_qty(complete_sets)}/"
                    f"{_fmt_qty(planned_sets)}. Proponowana łączna ilość wykonana: "
                    f"{_fmt_qty(suggested)} szt."
                )
        except Exception:
            pass
        ttk.Label(frm, text=f"Dotychczas wykonano: {_fmt_qty(current)}").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(frm, text="Nowa łączna ilość wykonana:").grid(row=1, column=0, sticky="w", pady=(8, 0))
        var = tk.StringVar(value=_fmt_qty(suggested))
        ttk.Entry(frm, textvariable=var, width=16).grid(row=1, column=1, padx=(8, 0), pady=(8, 0))
        button_row = 2
        if proposal_note:
            ttk.Label(frm, text=proposal_note, wraplength=420).grid(
                row=2, column=0, columnspan=2, sticky="w", pady=(8, 0)
            )
            button_row = 3

        def save():
            try:
                saved = ZP.report_wykonano(
                    order["id"],
                    float(var.get().replace(",", ".")),
                    kto=self.login or "system",
                )
            except Exception as exc:
                messagebox.showerror("Rozliczenie", str(exc), parent=dlg)
                return
            from planista_stock_view import automatic_settlement_message
            info = automatic_settlement_message(order, saved)
            if info:
                messagebox.showinfo("Rozliczenie materiału", info, parent=dlg)
            dlg.destroy()
            self.refresh()

        ttk.Button(frm, text="Zapisz", command=save).grid(row=button_row, column=1, sticky="e", pady=(10, 0))

    def settle_material(self):
        order = self._selected()
        if not order:
            messagebox.showinfo("Planista", "Wybierz zlecenie.", parent=self)
            return
        done = float(order.get("wykonano", 0) or 0)
        settled = float(order.get("materialy_rozliczono_do", 0) or 0)
        if done <= settled:
            messagebox.showinfo(
                "Rozliczenie materiału",
                "Nie ma nowego wykonania do rozliczenia.",
                parent=self,
            )
            return
        if not messagebox.askyesno(
            "Rozliczenie materiału",
            f"Rozliczyć materiał dla wykonania od {_fmt_qty(settled)} do {_fmt_qty(done)} szt.?\n"
            "Ta operacja zmieni stan i rezerwacje magazynu.",
            parent=self,
        ):
            return
        try:
            ZP.rozlicz_material(order["id"], kto=self.login or "system")
        except Exception as exc:
            messagebox.showerror("Rozliczenie materiału", str(exc), parent=self)
            return
        self.refresh()

    def show_requirements(self):
        order = self._selected()
        if not order:
            messagebox.showinfo("Planista", "Wybierz zlecenie.", parent=self)
            return
        lines = []
        for code, rec in (order.get("plan_polprodukty") or {}).items():
            if isinstance(rec, dict):
                lines.append(
                    f"{rec.get('nazwa') or code}: potrzeba {_fmt_qty(rec.get('potrzeba', 0))} | "
                    f"z magazynu {_fmt_qty(rec.get('z_magazynu', 0))} | "
                    f"do wykonania {_fmt_qty(rec.get('do_wykonania', 0))}"
                )
        raw = order.get("zapotrzebowanie_surowce") or {}
        if raw:
            lines += ["", "SUROWIEC:"] + [
                f"{code}: {_fmt_amount(rec.get('ilosc', 0), rec.get('jednostka', ''))}"
                for code, rec in raw.items()
                if isinstance(rec, dict)
            ]
        from planista_stock_view import order_availability

        availability = order_availability(order)
        if availability:
            lines += ["", "DOSTĘPNOŚĆ SUROWCÓW (według zapisanego planu):"]
            lines.extend(
                f"{label}: {_fmt_amount(amount, unit)}" if amount is not None else label
                for label, unit, amount in availability
            )
        reservation_lines = []
        for field in ("rezerwacje_polprodukty", "rezerwacje_surowce"):
            reservation_lines.extend(
                f"{code}: {_fmt_qty(qty)}" for code, qty in (order.get(field) or {}).items()
                if _summary_number(qty) > 0
            )
        if reservation_lines:
            lines += ["", "REZERWACJE:"] + reservation_lines
        if order.get("braki"):
            lines += ["", "BRAKI SUROWCA:"] + [
                f"{rec.get('nazwa') or rec.get('kod')}: brakuje {_fmt_amount(rec.get('brakuje', 0), rec.get('jednostka', ''))}"
                for rec in order["braki"]
            ]
        messagebox.showinfo("Zapotrzebowanie", "\n".join(lines) if lines else "Brak danych.", parent=self)

    def print_work_order(self):
        order = self._selected()
        if not order:
            messagebox.showinfo("Planista", "Wybierz zlecenie.", parent=self)
            return
        try:
            status = print_status(order)
        except Exception as exc:
            messagebox.showerror("Wydruki", str(exc), parent=self)
            return
        oid = str(order["id"])
        if status == PRINT_PENDING:
            messagebox.showinfo("Drukowanie", "Poprzednie polecenie jest jeszcze w kolejce.", parent=self)
            return
        if status == PRINT_UNCONFIRMED:
            if not self._confirm_unconfirmed_prints([oid]):
                return
        elif status == PRINT_SENT and not messagebox.askyesno(
            "Ponowny wydruk", f"Zlecenie {oid} już wysłano do drukarki. Wysłać ponownie?",
            parent=self, default=messagebox.NO,
        ):
            return
        self._print_orders([oid], single=True, confirmed_retry_ids=(oid,) if status == PRINT_UNCONFIRMED else ())

    def _confirm_unconfirmed_prints(self, ids, *, total=None):
        numbers = ", ".join(ids[:8])
        if len(ids) > 8:
            numbers += f" i {len(ids) - 8} więcej"
        extra = (f" Wydruk obejmie łącznie {total} zaznaczone karty."
                 if total and total != len(ids) else "")
        return messagebox.askyesno(
            "Nie potwierdzono wysłania",
            f"Zlecenia: {numbers}. Poprzedni wydruk mógł już trafić na papier. "
            f"Sprawdź drukarkę i kolejkę Windows.{extra}\n\nWysłać ponownie?",
            parent=self, default=messagebox.NO,
        )

    def preview_current_order(self):
        order = self._selected()
        if not order:
            messagebox.showinfo("Podgląd PDF", "Wybierz zlecenie.", parent=self)
            return
        self._print_orders([str(order["id"])], preview=True)

    def preview_selected_orders(self):
        order_ids = self._selected_ids_for_pdf()
        if not order_ids:
            messagebox.showinfo(
                "Podgląd PDF", "Zaznacz zlecenia w kolumnie ✓.", parent=self,
            )
            return
        self._print_orders(order_ids, preview=True)

    def open_semi_labels(self):
        from planista_semi_labels_ui import open_semi_labels

        ids = self._selected_ids_for_pdf()
        if not ids:
            messagebox.showinfo("Etykiety półproduktów A4", "Zaznacz zlecenia na liście.", parent=self)
            return
        open_semi_labels(self, ids)

    def preview_labels_a5(self):
        order_ids = self._selected_ids_for_pdf()
        if not order_ids:
            messagebox.showinfo(
                "Etykiety A5", "Zaznacz pozycje na liście zleceń.", parent=self,
            )
            return
        self._print_orders(order_ids, preview=True, labels=True)

    def print_labels_a5(self):
        order_ids = self._selected_ids_for_pdf()
        if not order_ids:
            messagebox.showinfo(
                "Etykiety A5", "Zaznacz pozycje na liście zleceń.", parent=self,
            )
            return
        if not messagebox.askyesno(
            "Drukuj etykiety A5",
            f"Przygotować jeden PDF z {len(order_ids)} etykietami A5 poziomo "
            "i wysłać go do drukarki?\n\n"
            "Każda pozycja otrzyma własny QR. "
            "Drukowanie etykiet nie zmienia statusów kart A4.",
            parent=self,
        ):
            return
        self._print_orders(order_ids, labels=True)

    def _selected_ids_for_pdf(self):
        # Zachowaj kolejność zleceń z tabeli na stronach PDF.
        selected = set(self.tree.selection())
        return [oid for oid in self.tree.get_children() if oid in selected]

    def print_selected_orders(self):
        order_ids = self._selected_ids_for_pdf()
        if not order_ids:
            messagebox.showinfo(
                "Drukowanie zbiorcze", "Zaznacz zlecenia w kolumnie ✓.",
                parent=self,
            )
            return
        try:
            registry = load_print_history()
            states = {oid: print_status(self._orders[oid], registry) for oid in order_ids}
        except Exception as exc:
            messagebox.showerror("Wydruki", str(exc), parent=self)
            return
        if any(state == PRINT_PENDING for state in states.values()):
            messagebox.showinfo(
                "Drukowanie zbiorcze",
                "Część zaznaczonych kart jest jeszcze w kolejce. Odznacz je albo poczekaj.",
                parent=self,
            )
            return
        retries = [oid for oid in order_ids if states[oid] == PRINT_UNCONFIRMED]
        if retries:
            if not self._confirm_unconfirmed_prints(retries, total=len(order_ids)):
                return
        elif not messagebox.askyesno(
            "Drukowanie zbiorcze A4",
            f"Połączyć {len(order_ids)} kart A4 w jeden PDF i wysłać "
            "jedno polecenie drukowania do Windows?\n\n"
            "Zlecenia już drukowane będą drukowane ponownie.",
            parent=self,
        ):
            return
        self._print_orders(order_ids, confirmed_retry_ids=tuple(retries))

    def print_unprinted_orders(self):
        try:
            registry = load_print_history()
        except Exception as exc:
            messagebox.showerror("Wydruki", str(exc), parent=self)
            return
        order_ids = [
            oid for oid in self.tree.get_children()
            if print_status(self._orders[oid], registry) == PRINT_NEW
        ]
        if not order_ids:
            messagebox.showinfo(
                "Drukowanie zbiorcze",
                "Brak zleceń ze statusem „Nie drukowano” w bieżącym widoku. "
                "Historyczne „Brak informacji” można zaznaczyć i wydrukować ręcznie.",
                parent=self,
            )
            return
        if not messagebox.askyesno(
            "Drukowanie niewydrukowanych A4",
            f"Połączyć {len(order_ids)} niewydrukowanych kart A4 "
            "w jeden PDF i wysłać jedno polecenie drukowania?\n\n"
            "Każde zlecenie zostanie sprawdzone ponownie.",
            parent=self,
        ):
            return
        self._print_orders(order_ids, only_unprinted=True)

    def _print_orders(
        self, order_ids, *, only_unprinted=False, preview=False, single=False,
        labels=False, confirmed_retry_ids=(),
    ):
        """Zbiorczo: najpierw jeden PDF, później jedno polecenie drukowania."""
        if getattr(self, "_print_job_active", False):
            messagebox.showinfo(
                "Drukowanie", "Trwa przygotowanie lub wydruk poprzedniego PDF.",
                parent=self,
            )
            return
        orders = [
            dict(self._orders[oid]) for oid in dict.fromkeys(order_ids)
            if oid in self._orders
        ]
        if not orders:
            return
        self._print_job_active = True
        responses = queue.Queue()
        username = self.login or "brygadzista"

        def worker():
            try:
                filtered = []
                for order in orders:
                    if only_unprinted and print_status(order) != PRINT_NEW:
                        continue
                    filtered.append(order)
                if not filtered:
                    responses.put(("pominięto", [], "", "Nie ma już niewydrukowanych kart."))
                    return
                ids = [str(order["id"]) for order in filtered]
                if labels:
                    if preview:
                        path = prepare_labels_a5_pdf(filtered)
                        responses.put(("podgląd_etykiet", ids, str(path), ""))
                    else:
                        path = dispatch_labels_a5_print(filtered)
                        responses.put(("wysłano_etykiety", ids, str(path), ""))
                elif preview:
                    path = prepare_batch_pdf(filtered)
                    responses.put(("podgląd", ids, str(path), ""))
                elif single:
                    # Pojedyncza karta zachowuje dotychczasową obsługę.
                    responses.put(("kolejka", ids, "", ""))
                    path = dispatch_work_order_print(
                        filtered[0], user=username, source="Planista – pojedyncze A4",
                        confirmed_retry_ids=confirmed_retry_ids,
                    )
                    responses.put(("wysłano_pojedynczo", ids, str(path), ""))
                else:
                    responses.put(("kolejka", ids, "", ""))
                    path = dispatch_batch_print(
                        filtered, user=username, source="Planista – zbiorczy PDF",
                        confirmed_retry_ids=confirmed_retry_ids,
                    )
                    responses.put(("wysłano", ids, str(path), ""))
            except Exception as exc:
                responses.put(("błąd_etykiet" if labels else "błąd", [], "", str(exc)))
            finally:
                responses.put(("koniec", [], "", ""))

        threading.Thread(target=worker, daemon=True).start()
        outcome = {"status": "", "ids": [], "path": "", "error": ""}

        def poll():
            while True:
                try:
                    kind, ids, pdf_path, details = responses.get_nowait()
                except queue.Empty:
                    break
                if kind == "kolejka":
                    for oid in ids:
                        if self.tree.exists(oid):
                            self.tree.set(oid, "wydruk", "… W kolejce")
                elif kind == "koniec":
                    self._print_job_active = False
                    self.refresh()
                    if outcome["status"] in {"podgląd", "podgląd_etykiet"}:
                        try:
                            if os.name == "nt":
                                os.startfile(outcome["path"])
                            else:
                                import webbrowser
                                webbrowser.open(Path(outcome["path"]).as_uri())
                        except Exception as exc:
                            messagebox.showerror(
                                "Podgląd PDF",
                                f"PDF został zapisany, ale nie można go otworzyć:\n"
                                f"{outcome['path']}\n{exc}",
                                parent=self,
                            )
                    elif outcome["status"] == "wysłano_etykiety":
                        messagebox.showinfo(
                            "Etykiety A5",
                            f"Wysłano jeden dokument PDF do drukarki.\n"
                            f"Liczba etykiet A5: {len(outcome['ids'])}\n"
                            f"Plik: {outcome['path']}\n\n"
                            "Statusy wydruków kart A4 pozostały bez zmian.",
                            parent=self,
                        )
                    elif outcome["status"] == "wysłano_pojedynczo":
                        messagebox.showinfo(
                            "Wydruk A4",
                            f"Zlecenie {outcome['ids'][0]} wysłano do drukarki Windows.",
                            parent=self,
                        )
                    elif outcome["status"] == "wysłano":
                        messagebox.showinfo(
                            "Wydruk zbiorczy A4",
                            f"Wysłano jeden PDF do systemowej obsługi drukowania.\n"
                            f"Karty zleceń: {len(outcome['ids'])}\n"
                            f"Plik: {outcome['path']}\n\n"
                            "Status „Wysłano” nie potwierdza wydruku na papierze.",
                            parent=self,
                        )
                    elif outcome["status"] == "pominięto":
                        messagebox.showinfo(
                            "Drukowanie zbiorcze", outcome["error"], parent=self,
                        )
                    elif outcome["status"] == "błąd_etykiet":
                        messagebox.showerror(
                            "Etykiety A5",
                            f"Nie udało się przygotować lub wydrukować etykiet:\n"
                            f"{outcome['error']}",
                            parent=self,
                        )
                    elif outcome["status"] == "błąd":
                        messagebox.showerror(
                            "Wydruk zbiorczy A4",
                            f"Nie udało się przygotować lub wysłać PDF:\n"
                            f"{outcome['error']}\n\n"
                            "Jeżeli PDF został już zapisany, można go "
                            "otworzyć z katalogu zlecenia/karty/zbiorcze.",
                            parent=self,
                        )
                    return
                else:
                    outcome["status"] = kind
                    outcome["ids"] = ids
                    outcome["path"] = pdf_path
                    outcome["error"] = details
            if self.winfo_exists():
                self.after(350, poll)

        self.after(150, poll)

    def _open_print_history_on_double_click(self, event) -> bool:
        column = self.tree.identify_column(event.x)
        if not column or self.tree.column(column, "id") != "wydruk":
            return False
        oid = self.tree.identify_row(event.y)
        if oid and self.tree.exists(oid):
            self.tree.selection_set(oid)
            self.show_print_history()
        return True

    def show_production_history(self):
        from planista_production_timing_ui import show_order_history

        show_order_history(self)

    def show_print_history(self):
        selected = self.tree.selection()
        if not selected:
            messagebox.showinfo(
                "Historia wydruków", "Wybierz zlecenie na liście.", parent=self,
            )
            return
        oid = str(selected[0])
        order = self._orders.get(oid)
        if order is None:
            return
        try:
            registry = load_print_history()
            events = print_events(oid, registry)
            status = print_status(order, registry)
        except Exception as exc:
            messagebox.showerror("Historia wydruków", str(exc), parent=self)
            return

        dlg = tk.Toplevel(self.root)
        dlg.title(f"Historia wydruków — zlecenie {oid}")
        dlg.geometry("860x420")
        dlg.transient(self.root)
        body = ttk.Frame(dlg, padding=12)
        body.pack(fill="both", expand=True)
        sent = sum(1 for event in events if event.get("stan") == PRINT_SENT)
        versions = list(dict.fromkeys(
            str(event.get("wersja_karty_a4") or event.get("wersja"))
            for event in events
            if event.get("stan") == PRINT_SENT and (event.get("wersja_karty_a4") or event.get("wersja"))
        ))
        ttk.Label(
            body,
            text=(
                f"Zlecenie {oid}  |  Status: {status}  |  "
                f"Wysłano: {sent} razy  |  Wersji karty: {len(versions)}"
            ),
        ).pack(anchor="w", pady=(0, 10))
        columns = ("czas", "stan", "uzytkownik", "zrodlo", "szczegoly")
        table = ttk.Treeview(body, columns=columns, show="headings")
        names = {
            "czas": "Data i godzina", "stan": "Status",
            "uzytkownik": "Użytkownik", "zrodlo": "Źródło",
            "szczegoly": "Metoda / komunikat",
        }
        widths = {"czas": 185, "stan": 110, "uzytkownik": 110, "zrodlo": 160, "szczegoly": 290}
        for col in columns:
            table.heading(col, text=names[col])
            table.column(col, width=widths[col])
        for index, event in enumerate(reversed(events)):
            table.insert(
                "", "end", iid=str(index),
                values=tuple(event.get(col, "") for col in columns),
            )
        table.pack(fill="both", expand=True)
        if not events:
            ttk.Label(
                body,
                text="Nie zarejestrowano zdarzeń. Starsze wydruki mogły odbywać "
                "się przed wprowadzeniem historii.",
            ).pack(anchor="w", pady=10)
        ttk.Button(body, text="Zamknij", command=dlg.destroy).pack(
            side="right", pady=(9, 0),
        )


def panel_planista(root, frame, login=None, rola=None):
    panel = PlanistaPanel(frame, root=root, login=login, rola=rola)
    panel.pack(fill="both", expand=True)
    return panel
