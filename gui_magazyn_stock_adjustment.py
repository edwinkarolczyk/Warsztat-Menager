"""Dialog ręcznej korekty stanu faktycznego Magazynu."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import tkinter as tk
from tkinter import messagebox, ttk

from magazyn_stock_adjustment import adjust_actual_stock, stock_correction_notice, stocktake_bars_total


def _stock_text(value) -> str:
    try:
        n = Decimal(str(value).strip().replace(",", "."))
        if n.is_finite() and -1e15 < n < 1e15:
            flat = format(n.normalize(), "f")
            return "0" if n == 0 else flat
    except (InvalidOperation, ValueError):
        pass
    return "—"


def _display(value, unit):
    if unit == "mm" and _stock_text(value) != "—":
        return _stock_text(Decimal(_stock_text(value)) / 1000).replace(".", ",") + " m"
    return f"{_stock_text(value).replace('.', ',')} {unit}".rstrip()


def _metres_in_mm(value):
    raw = _stock_text(value)
    if raw == "—":
        raise ValueError("Podaj liczbę w metrach, np. 6 lub 2,5.")
    return Decimal(raw) * 1000


class StockAdjustmentDialog:
    def __init__(self, master, item_id, item, author, on_saved=None):
        self.item_id = str(item_id)
        self.item = dict(item or {})
        self.author = str(author or "")
        self.on_saved = on_saved
        current = self.item.get("stan", 0)
        self.unit = str(self.item.get("jednostka") or "").strip().lower()

        self.win = tk.Toplevel(master)
        self.win.title(f"Korekta stanu faktycznego: {self.item_id}")
        self.win.resizable(False, False)
        raw_length = next((self.item.get(key) for key in ("dlugosc_sztangi_mm", "dlugosc_sztangi", "dlugosc")
                           if self.item.get(key) not in (None, "", 0)), None)
        length = _display(raw_length, "mm").removesuffix(" m") if raw_length is not None else ""
        self.var_stock = tk.StringVar(value=_stock_text(current))
        self.var_metres = tk.StringVar(value=_display(current, "mm").removesuffix(" m"))
        self.var_mode = tk.StringVar(value="m" if self.unit == "mm" else "raw")
        self.var_count = tk.StringVar()
        self.var_length = tk.StringVar(value=length)
        self.var_preview = tk.StringVar()
        self.var_reason = tk.StringVar(value="")

        frm = ttk.Frame(self.win, padding=14)
        frm.grid(sticky="nsew")
        frm.columnconfigure(1, weight=1)
        ttk.Label(frm, text="Pozycja:").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Label(
            frm,
            text=f"{self.item_id} — {self.item.get('nazwa', '')}",
        ).grid(row=0, column=1, sticky="w", pady=4)
        ttk.Label(frm, text="Aktualny stan:").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Label(
            frm,
            text=_display(current, self.unit),
        ).grid(row=1, column=1, sticky="w", pady=4)
        ttk.Label(frm, text="Nowy stan faktyczny:").grid(row=2, column=0, sticky="nw", pady=4)
        inputs = ttk.Frame(frm)
        inputs.grid(row=2, column=1, sticky="ew", pady=4)
        inputs.columnconfigure(0, weight=1)
        if self.unit == "mm":
            modes = ttk.Frame(inputs)
            modes.grid(row=0, column=0, sticky="w")
            for label, mode in (("Metry", "m"), ("Milimetry", "raw"), ("Sztangi", "bars")):
                ttk.Radiobutton(modes, text=label, variable=self.var_mode, value=mode).pack(side="left")
        self.qty_entry = ttk.Entry(inputs, width=34)
        self.qty_entry.grid(row=1, column=0, sticky="ew", pady=4)
        self.bars_fields = ttk.Frame(inputs)
        self.bars_fields.grid(row=2, column=0, sticky="ew")
        ttk.Label(self.bars_fields, text="Liczba sztang").grid(row=0, column=0, sticky="w")
        ttk.Label(self.bars_fields, text="Długość jednej [m]").grid(row=0, column=1, sticky="w")
        ttk.Entry(self.bars_fields, textvariable=self.var_count, width=14).grid(row=1, column=0, padx=(0, 8))
        ttk.Entry(self.bars_fields, textvariable=self.var_length, width=18).grid(row=1, column=1)
        ttk.Label(inputs, textvariable=self.var_preview).grid(row=3, column=0, sticky="w", pady=4)
        for var in (self.var_mode, self.var_stock, self.var_metres, self.var_count, self.var_length):
            var.trace_add("write", self._refresh_preview)
        self._refresh_preview()
        ttk.Label(frm, text="Powód korekty:").grid(row=3, column=0, sticky="w", pady=4)
        ttk.Entry(frm, textvariable=self.var_reason, width=34).grid(
            row=3, column=1, sticky="ew", pady=4
        )
        try:
            notice = stock_correction_notice(self.item_id, str(self.item.get("jednostka") or ""))
        except (RuntimeError, OSError) as exc:
            notice = str(exc)
        ttk.Label(
            frm,
            text=notice or ("Korekta zapisze osobę, czas i powód. "
                            "Zgłoś wykonanie i rozlicz zużycie produkcyjne przed korektą."),
            justify="left",
            wraplength=480,
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 2))

        buttons = ttk.Frame(frm)
        buttons.grid(row=5, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text="Anuluj", command=self.win.destroy).pack(side="right")
        ttk.Button(buttons, text="Zapisz korektę", command=self._save).pack(
            side="right", padx=(0, 8)
        )

        self.win.transient(master)
        self.win.grab_set()
        self.win.wait_window(self.win)

    def _stock_input(self):
        mode = self.var_mode.get()
        if mode == "m":
            return _metres_in_mm(self.var_metres.get()), None
        if mode == "raw":
            return self.var_stock.get(), None
        try:
            count = int(self.var_count.get(), 10)
        except ValueError:
            raise ValueError("Podaj całkowitą liczbę sztang.") from None
        mm = _metres_in_mm(self.var_length.get())
        if mm != mm.to_integral_value():
            raise ValueError("Długość sztangi podaj z dokładnością do 1 mm.")
        bars = [{"count": count, "length_mm": int(mm)}]
        return stocktake_bars_total(bars), bars

    def _refresh_preview(self, *_):
        mode = self.var_mode.get()
        if mode == "bars":
            self.qty_entry.grid_remove()
            self.bars_fields.grid()
        else:
            self.bars_fields.grid_remove()
            self.qty_entry.configure(textvariable=self.var_metres if mode == "m" else self.var_stock)
            self.qty_entry.grid()
        try:
            amount, _ = self._stock_input()
            self.var_preview.set(f"Łączny stan: {_display(amount, self.unit)}")
        except ValueError:
            self.var_preview.set("Podaj liczbę i długość sztang." if mode == "bars" else "Wpisz poprawny metraż.")

    def _save(self):
        try:
            amount, bars = self._stock_input()
            record = adjust_actual_stock(
                self.item_id,
                amount,
                bars=bars,
                current_stock=self.item.get("stan", 0),
                expected_stock=self.item.get("stan", 0),
                user=self.author,
                reason=self.var_reason.get(),
                item=self.item,
            )
        except (ValueError, RuntimeError, OSError) as exc:
            messagebox.showerror("Korekta stanu", str(exc), parent=self.win)
            return
        try:
            from dyspozycje_magazyn import warn_material_dispatch_conflicts

            warn_material_dispatch_conflicts(self.item_id, parent=self.win)
        except Exception as exc:
            messagebox.showwarning(
                "Korekta zapisana",
                "Stan został poprawiony, ale nie udało się sprawdzić "
                f"powiązanych dyspozycji: {exc}",
                parent=self.win,
            )
        if callable(self.on_saved):
            self.on_saved(self.item_id)
        messagebox.showinfo(
            "Korekta stanu",
            f"Stan zmieniono z {_display(record['stan_przed'], self.unit)} na {_display(record['stan_po'], self.unit)}.",
            parent=self.win,
        )
        self.win.destroy()


def open_stock_adjustment_dialog(master, item_id, item, author, on_saved=None):
    StockAdjustmentDialog(master, item_id, item, author, on_saved=on_saved)
