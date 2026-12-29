# Plik: gui_magazyn_add.py
# version: 1.0
# Zmiany 1.2.0:
# - "Typ" i "J.m." na comboboxach:
#   * Typ -> LM.get_item_types() (case-preserving, kanoniczne nazwy)
#   * Jednostka -> data/magazyn/slowniki.json["jednostki"] lub fallback ["szt", "mb"]
# - Fallback działa, jeśli plik słowników nie istnieje lub jest niepoprawny
# - Tooltips PL, minimalne zmiany UI; brak zmian w strukturze magazynu
#
# Zmiany 1.1.0:
# - Przepisano okno na klasę MagazynAddDialog z re-autoryzacją i on_saved
#
# Zmiany 1.0.0:
# - Dodano okno dodawania pozycji magazynowej.

import json
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

from ui_theme import attach_theme
from services.profile_service import authenticate

import magazyn_io
import logika_magazyn as LM
from logika_magazyn import (
    normalize_type,
    peek_next_material_id,
    bump_material_seq_if_matches,
)

SLOWNIKI_PATH = "data/magazyn/slowniki.json"
FALLBACK_JM = ["szt", "mb"]


def _load_jednostki():
    """Czyta jednostki z pliku słowników; fallback do FALLBACK_JM."""
    try:
        with open(SLOWNIKI_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        arr = data.get("jednostki")
        if isinstance(arr, list) and all(isinstance(x, str) for x in arr) and arr:
            # porządek bez duplikatów (case-insensitive)
            seen = set()
            out = []
            for x in arr:
                k = x.strip().lower()
                if k and k not in seen:
                    seen.add(k)
                    out.append(x.strip())
            return out
    except FileNotFoundError:
        pass
    except Exception:
        # Nie blokujemy użytkownika błędem słowników
        pass
    return list(FALLBACK_JM)


class MagazynAddDialog:
    """Dialog umożliwiający dodanie nowej pozycji magazynowej."""

    def __init__(self, master, config, profiles=None, on_saved=None):
        self.master = master
        self.config = config
        self.profiles = profiles
        self.on_saved = on_saved

        self.win = tk.Toplevel(master)
        attach_theme(self.win)
        self.win.title("Dodaj pozycję")
        self.win.resizable(False, False)

        # Dane do comboboxów
        self._types = LM.get_item_types() or []
        self._jm_list = _load_jednostki()

        # Zmienne formularza
        self.vars = {
            "id": tk.StringVar(),
            "nazwa": tk.StringVar(),
            "typ": tk.StringVar(),
            "jednostka": tk.StringVar(),
            "stan": tk.StringVar(),
            "min_poziom": tk.StringVar(),
        }

        # Domyślne: typ – pierwszy z listy (jeśli jest), jm – pierwszy z listy (jeśli jest)
        if self._types:
            self.vars["typ"].set(self._types[0])
        else:
            # jeżeli brak typów, zachowujemy dotychczasowe zachowanie (normalize)
            self.vars["typ"].set(normalize_type(self.vars["typ"].get() or "materiał"))
        if self._jm_list:
            self.vars["jednostka"].set(self._jm_list[0])

        # Aktualizacja ID po zmianie typu (kanonizacja nazwy typu)
        self.vars["typ"].trace_add("write", self._on_type_change)

        self.var_autoid = tk.BooleanVar(value=True)
        self._last_suggest = ""

        frm = ttk.Frame(self.win, padding=12, style="WM.TFrame")
        frm.grid(row=0, column=0, sticky="nsew")
        self.win.columnconfigure(0, weight=1)

        # Wiersz 0: ID
        ttk.Label(frm, text="ID:", style="WM.TLabel").grid(row=0, column=0, sticky="w", pady=2)
        ttk.Entry(frm, textvariable=self.vars["id"]).grid(row=0, column=1, sticky="ew", pady=2)

        ttk.Checkbutton(
            frm,
            text="Auto ID",
            variable=self.var_autoid,
            command=self._refresh_suggest_id,
        ).grid(row=0, column=2, sticky="w", padx=(8, 0))

        self.lbl_suggest = ttk.Label(frm, text="", style="WM.Muted.TLabel")
        self.lbl_suggest.grid(row=0, column=3, sticky="w", padx=(8, 0))

        # Wiersz 1: Nazwa
        ttk.Label(frm, text="Nazwa:", style="WM.TLabel").grid(row=1, column=0, sticky="w", pady=2)
        e_nazwa = ttk.Entry(frm, textvariable=self.vars["nazwa"])
        e_nazwa.grid(row=1, column=1, sticky="ew", pady=2)
        e_nazwa.tooltip = "Czytelna nazwa pozycji (dla ludzi)."

        # Wiersz 2: Typ (COMBO)
        ttk.Label(frm, text="Typ:", style="WM.TLabel").grid(row=2, column=0, sticky="w", pady=2)
        self.cbo_typ = ttk.Combobox(
            frm,
            textvariable=self.vars["typ"],
            values=self._types,
            state="readonly" if self._types else "normal",
        )
        self.cbo_typ.grid(row=2, column=1, sticky="ew", pady=2)
        self.cbo_typ.tooltip = "Typ pozycji (np. komponent / półprodukt / materiał)."

        if self._types:
            self.cbo_typ.current(0)

        # Wiersz 3: Jednostka (COMBO)
        ttk.Label(frm, text="J.m.:", style="WM.TLabel").grid(row=3, column=0, sticky="w", pady=2)
        self.cbo_jm = ttk.Combobox(
            frm,
            textvariable=self.vars["jednostka"],
            values=self._jm_list,
            state="readonly" if self._jm_list else "normal",
        )
        self.cbo_jm.grid(row=3, column=1, sticky="ew", pady=2)
        self.cbo_jm.tooltip = "Jednostka miary (np. szt, mb). Edytowane w Słownikach Magazynu."

        # Wiersz 4: Stan początkowy
        ttk.Label(frm, text="Stan pocz.:", style="WM.TLabel").grid(row=4, column=0, sticky="w", pady=2)
        ttk.Entry(frm, textvariable=self.vars["stan"]).grid(row=4, column=1, sticky="ew", pady=2)

        # Wiersz 5: Minimum (próg alertu)
        ttk.Label(frm, text="Minimum:", style="WM.TLabel").grid(row=5, column=0, sticky="w", pady=2)
        ttk.Entry(frm, textvariable=self.vars["min_poziom"]).grid(row=5, column=1, sticky="ew", pady=2)

        frm.columnconfigure(1, weight=1)
        frm.columnconfigure(3, weight=1)

        # Przyciski
        btns = ttk.Frame(self.win, style="WM.TFrame")
        btns.grid(row=1, column=0, padx=12, pady=(4, 8), sticky="e")

        ttk.Button(btns, text="Zapisz", command=self.on_save, style="WM.Side.TButton").pack(
            side="right", padx=(8, 0)
        )
        ttk.Button(btns, text="Anuluj", command=self.on_cancel, style="WM.Side.TButton").pack(
            side="right"
        )

        self.win.transient(master)
        self.win.grab_set()
        self.win.protocol("WM_DELETE_WINDOW", self.on_cancel)

        self._refresh_suggest_id()
        self.win.wait_window(self.win)

    # ------------------------------------------------------------------
    def on_cancel(self):
        self.win.destroy()

    # ------------------------------------------------------------------
    def _on_type_change(self, *_):
        # Kanonizuj nazwę typu (zachowujemy wcześniejsze zachowanie normalize_type)
        typ = normalize_type(self.vars["typ"].get())
        if self.vars["typ"].get() != typ:
            self.vars["typ"].set(typ)
            return
        self._refresh_suggest_id()

    # ------------------------------------------------------------------
    def _refresh_suggest_id(self):
        suggest = peek_next_material_id(self.vars["typ"].get())
        self._last_suggest = suggest
        self.lbl_suggest.config(text=f"Propozycja: {suggest}" if suggest else "")
        if self.var_autoid.get() and suggest:
            self.vars["id"].set(suggest)

    # ------------------------------------------------------------------
    def on_save(self):
        user_login = getattr(self.master.winfo_toplevel(), "login", "")

        if self.config.get("magazyn.require_reauth", True):
            login = simpledialog.askstring("Re-autoryzacja", "Login:", parent=self.win)
            if login is None:
                return
            pin = simpledialog.askstring("Re-autoryzacja", "PIN:", show="*", parent=self.win)
            if pin is None:
                return
            user = authenticate(login, pin)
            if not user:
                messagebox.showerror("Błąd", "Nieprawidłowy login lub PIN", parent=self.win)
                return
            user_login = user.get("login", login)

        try:
            stan = float(self.vars["stan"].get() or 0)
            minimum = float(self.vars["min_poziom"].get() or 0)
        except ValueError:
            messagebox.showerror("Błąd", "Stan i minimum muszą być liczbami", parent=self.win)
            return

        item_id = self.vars["id"].get().strip()
        name = self.vars["nazwa"].get().strip()
        typ = self.vars["typ"].get().strip()
        jm = self.vars["jednostka"].get().strip()

        if not all([item_id, name, typ, jm]):
            messagebox.showerror("Błąd", "Wszystkie pola są wymagane", parent=self.win)
            return

        load = getattr(magazyn_io, "load", LM.load_magazyn)
        save = getattr(magazyn_io, "save", LM.save_magazyn)

        data = load()
        if item_id in data.get("items", {}):
            messagebox.showerror("Błąd", "ID już istnieje w magazynie", parent=self.win)
            return

        data.setdefault("items", {})[item_id] = {
            "id": item_id,
            "nazwa": name,
            "typ": typ,
            "jednostka": jm,
            "stan": stan,
            "min_poziom": minimum,
            "rezerwacje": 0,
            "historia": [],
            "komentarz": "",
            "progi_alertow_pct": [100.0],
        }
        data.setdefault("meta", {}).setdefault("order", []).append(item_id)

        LM.append_history(
            data["items"],
            item_id,
            user=user_login or "",
            op="CREATE",
            qty=stan,
            comment="",
        )

        print("[WM-DBG][MAGAZYN-ADD] saving")
        save(data)
        print("[WM-DBG][MAGAZYN-ADD] saved")

        try:
            from magazyn_stock_adjustment import synchronize_stock_snapshot

            synchronize_stock_snapshot(item_id, stan, data["items"][item_id])
        except Exception as exc:
            messagebox.showwarning(
                "Pozycja zapisana",
                f"Kartoteka została dodana, ale nie udało się odświeżyć stanu: {exc}",
                parent=self.win,
            )
        else:
            try:
                from dyspozycje_magazyn import warn_material_dispatch_conflicts

                warn_material_dispatch_conflicts(item_id, parent=self.win)
            except Exception as exc:
                messagebox.showwarning(
                    "Pozycja zapisana",
                    f"Nie udało się sprawdzić dyspozycji braków: {exc}",
                    parent=self.win,
                )

        bump_material_seq_if_matches(item_id)

        if self.on_saved:
            try:
                self.on_saved(item_id)
            except TypeError:
                self.on_saved()

        self.win.destroy()


def open_window(parent, config, profiles=None, on_saved=None):
    """Zachowana dla kompatybilności funkcja otwierająca dialog."""
    MagazynAddDialog(parent, config, profiles, on_saved=on_saved)

# ⏹ KONIEC KODU

