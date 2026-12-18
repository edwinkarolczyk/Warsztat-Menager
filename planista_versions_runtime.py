# WM-VERSION: 0.1
# Plik: planista_versions_runtime.py
# version: 1.2
"""Wersja i rewizja produktu bez utraty wcześniejszej definicji BOM."""
from __future__ import annotations

import re
from datetime import datetime
import tkinter as tk
from tkinter import simpledialog, ttk


def _archive_name(symbol: str, version: str) -> str:
    safe_symbol = re.sub(r"[^0-9A-Za-z._-]+", "_", str(symbol or "produkt")).strip("_") or "produkt"
    safe_version = re.sub(r"[^0-9A-Za-z._-]+", "_", str(version or "1.0")).strip("_") or "1.0"
    return f"{safe_symbol}__v{safe_version}.json"


def _suggest_next_version(value: str) -> str:
    raw = str(value or "1.0").strip()
    match = re.match(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?$", raw)
    if not match:
        return raw
    major = int(match.group(1))
    minor = int(match.group(2) or 0)
    return f"{major}.{minor + 1}"


def _bom_signature(record: dict) -> tuple:
    """Kanoniczny podpis składu; kolejność wierszy nie wpływa na porównanie."""
    import gui_magazyn_bom as GMB

    rows = []
    for item in GMB._product_bom(record or {}):
        code = str(item.get("kod") or "").strip()
        try:
            qty = round(float(item.get("ilosc_na_sztuke", 0) or 0), 9)
        except Exception:
            qty = 0.0
        if code:
            rows.append((code, qty))
    return tuple(sorted(rows))


def _orders_using_version(symbol: str, version: str) -> list[str]:
    """Zwraca zlecenia, które wymagają niezmiennego BOM wskazanej wersji."""
    import zlecenia_logika as ZL

    refs = []
    for order in ZL.list_zlecenia():
        if str(order.get("produkt") or "") != str(symbol):
            continue
        order_version = str(order.get("version") or "").strip()
        # Stare zlecenia bez pola version traktujemy zachowawczo jako zależne
        # od wersji, która była aktywna w chwili migracji.
        if order_version and order_version != str(version):
            continue
        refs.append(str(order.get("id") or "?"))
    return refs


def install_planista_versions_runtime() -> None:
    import gui_magazyn_bom as GMB

    Model = GMB.WarehouseModel
    current_add = Model.add_or_update_produkt
    if not getattr(current_add, "_wm_versions", False):
        def versioned_add(self, record):
            rec = dict(record)
            symbol = str(rec.get("symbol") or "").strip()
            current = self.produkty.get(symbol)
            new_version = str(rec.get("version") or "1.0").strip() or "1.0"
            rec["version"] = new_version
            rec.setdefault("revision", 1)
            rec["is_default"] = True
            if isinstance(current, dict):
                old_version = str(current.get("version") or "1.0").strip() or "1.0"
                if old_version == new_version and _bom_signature(current) != _bom_signature(rec):
                    refs = _orders_using_version(symbol, old_version)
                    if refs:
                        raise ValueError(
                            f"Nie można zmienić BOM wersji {old_version}, ponieważ używają jej zlecenia: "
                            + ", ".join(refs[:8])
                            + ". Użyj przycisku „Nowa wersja”."
                        )
                if old_version != new_version:
                    existing_archive = self.prd_dir / _archive_name(symbol, new_version)
                    if existing_archive.exists():
                        raise ValueError(
                            f"Wersja {new_version} produktu {symbol} już istnieje w archiwum. "
                            "Podaj inny numer wersji."
                        )
                    archived = dict(current)
                    archived["version"] = old_version
                    archived["is_default"] = False
                    GMB._save_json(self.prd_dir / _archive_name(symbol, old_version), archived)
            if not isinstance(current, dict) or old_version != new_version or _bom_signature(current) != _bom_signature(rec):
                rec["bom_updated_at"] = datetime.now().isoformat(timespec="seconds")
            elif current.get("bom_updated_at"):
                rec["bom_updated_at"] = current["bom_updated_at"]
            else:
                rec.pop("bom_updated_at", None)
            result = current_add(self, rec)
            self.produkty[symbol] = rec
            return result
        versioned_add._wm_versions = True
        versioned_add._wm_original = current_add
        Model.add_or_update_produkt = versioned_add

    UI = GMB.MagazynBOM
    if getattr(UI, "_wm_versions", False):
        return

    old_build = UI._build_produkty
    old_new = UI._new_produkt
    old_select = UI._on_pr_select

    def _selected_stats(self, symbol, version):
        from planista_production_timing_ui import load_samples
        from planista_production_timing import product_statistics
        if not hasattr(self, "pr_timing_text"):
            return
        self._timing_selection = (symbol, version) if symbol and version else None
        self.pr_timing_button.configure(state="normal" if self._timing_selection else "disabled")
        if not self._timing_selection:
            self.pr_timing_text.set("")
            return
        groups = product_statistics(load_samples(symbol, version))
        group = max(groups, key=lambda row: (row[1], row[2]), default=None)
        if group is None:
            self.pr_timing_text.set("Brak historii dla tej wersji")
        else:
            qty, reliable, count, days, _wait = group
            qualifier = "" if reliable else "szac. "
            self.pr_timing_text.set(f"{qty:g} szt. · {qualifier}{days:g} dni · próba: {count}")

    def open_timing_stats(self):
        from planista_production_timing_ui import product_statistics_dialog
        if self._timing_selection:
            product_statistics_dialog(self, *self._timing_selection)

    def new_product(self):
        old_new(self)
        if hasattr(self, "pr_vars"):
            if "version" in self.pr_vars:
                self.pr_vars["version"].set("1.0")
            if "revision" in self.pr_vars:
                self.pr_vars["revision"].set("1")
            self.pr_draft.mark_clean()
        if hasattr(self, "pr_usage_button"):
            self.pr_usage_button.state(["disabled"])
        _selected_stats(self, "", "")

    def select_product(self, event=None):
        old_select(self, event)
        sel = self.tree_pr.selection()
        if not sel or not hasattr(self, "pr_vars") or "version" not in self.pr_vars:
            return
        symbol = str(self.tree_pr.item(sel[0], "values")[0])
        rec = self.model.produkty.get(symbol, {})
        self.pr_vars["version"].set(str(rec.get("version") or "1.0"))
        self.pr_vars["revision"].set(str(rec.get("revision", rec.get("rewizja", 1)) or 1))
        self.pr_draft.mark_clean(symbol)
        if hasattr(self, "pr_usage_button"):
            self.pr_usage_button.state(["!disabled"])
        _selected_stats(self, symbol, str(rec.get("version") or ""))

    def save_product(self):
        symbol = self.pr_vars["symbol"].get().strip()
        name = self.pr_vars["nazwa"].get().strip()
        version = self.pr_vars["version"].get().strip()
        revision = self.pr_vars["revision"].get().strip()
        if not symbol or not name:
            GMB._msg_error(self, "Produkty", "Wymagane pola: oznaczenie produktu i nazwa.")
            return
        if not self._product_save_identity_ok(symbol):
            return
        if not version:
            GMB._msg_error(self, "Produkty", "Wersja produktu nie może być pusta.")
            return
        if not revision:
            GMB._msg_error(self, "Produkty", "Rewizja składu nie może być pusta.")
            return
        rec = {
            "symbol": symbol,
            "nazwa": name,
            "version": version,
            "revision": revision,
            "is_default": True,
            "BOM": [dict(row) for row in self._product_bom_rows],
        }
        if not self.pr_photo.save_with(
            rec, symbol, self.model.add_or_update_produkt, self.model.produkty.get(symbol, {}),
        ):
            return
        self._load_produkty()
        new_product(self)

    def prepare_new_version(self):
        symbol = self.pr_vars["symbol"].get().strip() if hasattr(self, "pr_vars") else ""
        if not symbol:
            GMB._msg_error(self, "Produkty", "Najpierw wybierz zapisany produkt.")
            return
        current = self.pr_vars["version"].get().strip() or "1.0"
        value = simpledialog.askstring(
            "Nowa wersja produktu",
            "Podaj numer nowej wersji. Obecna wersja zostanie zachowana jako archiwalna.",
            initialvalue=_suggest_next_version(current),
            parent=self,
        )
        if value is None:
            return
        value = value.strip()
        if not value or value == current:
            GMB._msg_error(self, "Produkty", "Nowa wersja musi różnić się od obecnej.")
            return
        archive = self.model.prd_dir / _archive_name(symbol, value)
        if archive.exists():
            GMB._msg_error(self, "Produkty", f"Wersja {value} już istnieje. Podaj inny numer.")
            return
        self.pr_vars["version"].set(value)
        self.pr_vars["revision"].set("1")

    def open_product_usage(self):
        from planista_product_usage import show_product_usage

        symbol = self.pr_draft.identity
        record = self.model.produkty.get(symbol)
        if record:
            show_product_usage(self, symbol, record.get("nazwa") or "", self.model.data_dir)

    def build_products(self, parent):
        old_build(self, parent)
        form = None
        for child in parent.winfo_children():
            try:
                if isinstance(child, ttk.LabelFrame) and str(child.cget("text")) == "Karta produktu":
                    form = child
                    break
            except Exception:
                continue
        if form is None:
            return
        self.pr_vars.setdefault("version", tk.StringVar(master=self, value="1.0"))
        self.pr_vars.setdefault("revision", tk.StringVar(master=self, value="1"))
        self.pr_draft.watch(self.pr_vars["version"], self.pr_vars["revision"])
        self.pr_version_fields = versions = ttk.Frame(form)
        versions.grid(row=2, column=0, columnspan=3, sticky="w", pady=1)
        ttk.Label(versions, text="Wersja").grid(row=0, column=0, sticky="w", padx=4, pady=1)
        ttk.Entry(versions, textvariable=self.pr_vars["version"], width=9).grid(
            row=0, column=1, sticky="w", padx=4, pady=1,
        )
        self._help(versions, 0, "Numer wersji produktu, np. 1.0 lub 2.0. Zmiana wersji zachowuje poprzednią definicję BOM dla istniejących zleceń.")
        ttk.Label(versions, text="Rewizja składu").grid(row=0, column=3, sticky="w", padx=(12, 4), pady=1)
        ttk.Entry(versions, textvariable=self.pr_vars["revision"], width=9).grid(
            row=0, column=4, sticky="w", padx=4, pady=1,
        )
        self._help(versions, 0, "Rewizja opisuje kolejną korektę składu w obrębie wersji. Gdy wersja została już użyta w zleceniu, zmiana jej BOM wymaga użycia „Nowa wersja”, aby nie zmienić historycznego zlecenia.", column=5)
        timing_bar = ttk.Frame(versions)
        timing_bar.grid(row=1, column=0, columnspan=6, sticky="w", pady=(2, 0))
        self.pr_timing_text = tk.StringVar(master=self)
        self.pr_timing_button = ttk.Button(timing_bar, text="Statystyki realizacji…",
                                          command=lambda: open_timing_stats(self), state="disabled")
        self.pr_timing_button.pack(side="left", padx=4)
        ttk.Label(timing_bar, textvariable=self.pr_timing_text, wraplength=240).pack(side="left", padx=4)
        bar = next((child for child in parent.winfo_children() if isinstance(child, ttk.Frame)), None)
        if bar is not None:
            ttk.Button(bar, text="Nowa wersja", command=prepare_new_version.__get__(self, UI)).pack(side="left", padx=(6, 0))
            from ui_context_help import add_help_button
            add_help_button(bar, "Tworzy nową wersję na bazie aktualnego produktu. Po zapisie poprzednia wersja pozostaje dostępna dla zleceń, które ją wskazują.", command_only=False).pack(side="left", padx=(2, 0))
            self.pr_usage_button = ttk.Button(bar, text="Gdzie użyto?…",
                                              command=lambda: open_product_usage(self), state="disabled")
            self.pr_usage_button.pack(side="left", padx=(8, 0))
        new_product(self)
        self.pr_layout_header(form.winfo_width())

    UI._new_produkt = new_product
    UI._on_pr_select = select_product
    UI._save_produkt = save_product
    UI._build_produkty = build_products
    UI._wm_versions = True


__all__ = [
    "install_planista_versions_runtime",
    "_archive_name",
    "_suggest_next_version",
    "_bom_signature",
    "_orders_using_version",
]
