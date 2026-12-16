# WM-VERSION: 0.1
# Plik: planista_operations_runtime.py
# version: 1.0
"""Konfigurowalny słownik operacji technologicznych Planisty."""
from __future__ import annotations

import json
import re
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from config_manager import ConfigManager
from ui_context_help import add_help_button
from ui_utils import _msg_error

DEFAULT_OPERATIONS = ["Cięcie", "Wiercenie", "Szlifowanie", "Gratowanie"]

HOLE_TYPES = {
    "Nie określono": "",
    "Na wylot": "na wylot",
    "Nie na wylot": "nie na wylot",
}


def format_sized_operation(kind: str, size: str, holes: str = "", *, hole_type: str = "") -> str:
    """Format the operation label without changing existing order snapshots."""
    kind = kind.strip().casefold()
    size = size.strip().replace(",", ".")
    number = r"[0-9]{1,6}(?:\.[0-9]{1,4})?"

    def decimal(value):
        if float(value) <= 0:
            raise ValueError("Rozmiar musi być większy od zera.")
        whole, _, fraction = value.partition(".")
        fraction = fraction.rstrip("0")
        return str(int(whole)) + ("," + fraction if fraction else "")

    if kind == "gwintowanie":
        match = re.fullmatch(rf"M?\s*({number})(?:\s*[x×]\s*({number}))?", size, re.I)
        if not match:
            raise ValueError("Wpisz rozmiar gwintu, np. M8 albo M10×1,25.")
        dimension = "M" + decimal(match[1])
        if match[2]:
            dimension += "×" + decimal(match[2])
    elif kind == "wiercenie":
        match = re.fullmatch(rf"(?:[Ø⌀]|fi)?\s*({number})\s*(?:mm)?", size, re.I)
        if not match:
            raise ValueError("Wpisz średnicę w mm, np. 6,5.")
        dimension = "Ø" + decimal(match[1]) + " mm"
    else:
        raise ValueError("Wybierz wiercenie albo gwintowanie.")
    holes = holes.strip()
    if holes:
        if not re.fullmatch(r"[0-9]{1,6}", holes) or int(holes) < 1:
            raise ValueError("Liczba otworów musi być dodatnią liczbą całkowitą.")
        count = int(holes)
        unit = "otwór" if count == 1 else "otwory" if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14) else "otworów"
        dimension += f", {count} {unit}"
    if kind == "wiercenie" and hole_type:
        if hole_type not in HOLE_TYPES:
            raise ValueError("Wybierz typ otworu z listy.")
        drilling = HOLE_TYPES[hole_type]
        if drilling:
            dimension += f", {drilling}"
    return f"{kind.capitalize()} ({dimension})"



def insert_sized_operation(operations, label):
    """Put dimension variants beside their base instead of at the end of the process."""
    base = label.partition(" (")[0].casefold()
    out = list(operations)
    related = [i for i, value in enumerate(out)
               if value.casefold() == base or value.casefold().startswith(base + " (")]
    out.insert(related[-1] + 1 if related else len(out), label)
    return out


def _add_sized_dialog(parent, on_accept, *, kind="Wiercenie", catalogue=False):
    window = tk.Toplevel(parent)
    window.title("Operacja z wymiarem")
    window.transient(parent.winfo_toplevel())
    form = ttk.Frame(window, padding=12)
    form.pack(fill="both", expand=True)
    operation = tk.StringVar(window, value=kind)
    size = tk.StringVar(window)
    holes = tk.StringVar(window)
    size_label = tk.StringVar(window)
    hole_type = tk.StringVar(window, value="Nie określono")
    ttk.Label(form, text="Operacja").grid(row=0, column=0, sticky="w")
    ttk.Combobox(form, textvariable=operation, values=("Wiercenie", "Gwintowanie"), state="readonly").grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=3)
    ttk.Label(form, textvariable=size_label).grid(row=1, column=0, sticky="w")
    size_entry = ttk.Entry(form, textvariable=size)
    size_entry.grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=3)
    ttk.Label(form, text="Otwory na szt. (opcjonalnie)").grid(row=2, column=0, sticky="w")
    ttk.Entry(form, textvariable=holes).grid(row=2, column=1, sticky="ew", padx=(8, 0), pady=3)

    type_label = ttk.Label(form, text="Typ otworu")
    type_entry = ttk.Combobox(form, textvariable=hole_type, values=tuple(HOLE_TYPES), state="readonly")
    type_label.grid(row=3, column=0, sticky="w")
    type_entry.grid(row=3, column=1, sticky="ew", padx=(8, 0), pady=3)

    def update_label(*_args):
        tapping = operation.get() == "Gwintowanie"
        size_label.set("Rozmiar gwintu, np. M8" if tapping else "Średnica w mm, np. 6,5")
        for control in (type_label, type_entry):
            if tapping:
                control.grid_remove()
            else:
                control.grid()

    operation.trace_add("write", update_label)
    update_label()

    def accept(_event=None):
        try:
            label = format_sized_operation(
                operation.get(), size.get(), holes.get(), hole_type=hole_type.get(),
            )
            on_accept(label)
        except (ValueError, OSError) as exc:
            messagebox.showerror("Operacja z wymiarem", str(exc), parent=window)
            return
        window.destroy()

    buttons = ttk.Frame(form)
    buttons.grid(row=4, column=0, columnspan=2, sticky="e", pady=(10, 0))
    ttk.Button(buttons, text="Anuluj", command=window.destroy).pack(side="left", padx=4)
    ttk.Button(buttons, text="Dodaj do słownika" if catalogue else "Dodaj do półproduktu", command=accept).pack(side="left")
    window.bind("<Return>", accept)
    window.bind("<Escape>", lambda _event: window.destroy())
    window.wait_visibility()
    window.grab_set()
    size_entry.focus_set()

def _ops_path() -> Path:
    value = ConfigManager().path_data()
    root = Path(value) if value else Path("data")
    return root / "magazyn" / "operacje_technologiczne.json"


def _load_operations() -> list[str]:
    path = _ops_path()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        payload = DEFAULT_OPERATIONS
    except Exception:
        payload = []
    if isinstance(payload, dict):
        payload = payload.get("operacje") or []
    out = []
    for value in payload if isinstance(payload, list) else []:
        name = str(value.get("nazwa") if isinstance(value, dict) else value or "").strip()
        if name and name.casefold() not in {x.casefold() for x in out}:
            out.append(name)
    return out


def _save_operations(values: list[str]) -> None:
    path = _ops_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding="utf-8")


def _used_operations(model) -> set[str]:
    used = set()
    for rec in getattr(model, "polprodukty", {}).values():
        if isinstance(rec, dict):
            used.update(str(x).strip() for x in (rec.get("czynnosci") or []) if str(x).strip())
    return used


def install_planista_operations_runtime() -> None:
    import gui_magazyn_bom as GMB
    import gui_planista_panel as GPP

    if "Operacje technologiczne" not in GPP.PlanistaPanel._CATALOG_TABS:
        GPP.PlanistaPanel._CATALOG_TABS["Operacje technologiczne"] = 4

    original_build = GPP.PlanistaPanel._build
    if not getattr(original_build, "_wm_operations_tab", False):
        def build_panel(self):
            original_build(self)
            if "Operacje technologiczne" not in self._catalog_hosts:
                host = ttk.Frame(self.nb)
                self.nb.add(host, text="Operacje technologiczne")
                self._catalog_hosts["Operacje technologiczne"] = host
        build_panel._wm_operations_tab = True
        GPP.PlanistaPanel._build = build_panel

    UI = GMB.MagazynBOM
    if getattr(UI, "_wm_operations_dictionary", False):
        return

    old_build_ui = UI._build_ui
    old_build_pp = UI._build_polprodukty
    old_load_pp = UI._on_pp_select

    def build_ui(self):
        old_build_ui(self)
        frm_ops = ttk.Frame(self.nb)
        self.nb.add(frm_ops, text="Operacje technologiczne")
        self._build_operations_dictionary(frm_ops)

    def build_operations_dictionary(self, parent):
        top = ttk.Frame(parent, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="Nazwa operacji").grid(row=0, column=0, sticky="w")
        self.operation_name = tk.StringVar()
        ttk.Entry(top, textvariable=self.operation_name).grid(row=1, column=0, sticky="ew")
        ttk.Button(top, text="Dodaj", command=self._add_operation).grid(row=1, column=1, padx=(8, 0))
        add_help_button(top, "Dodaj operację technologiczną używaną przy półproduktach, np. Cięcie, Wiercenie lub Spawanie. Po dodaniu pojawi się ona na liście Operacje w karcie półproduktu.", row=1, column=2, padx=(4, 0))
        top.columnconfigure(0, weight=1)
        self.tree_operations = ttk.Treeview(parent, columns=("nazwa",), show="headings", height=12)
        self.tree_operations.heading("nazwa", text="Operacja technologiczna")
        self.tree_operations.column("nazwa", width=360, anchor="w")
        self.tree_operations.pack(fill="both", expand=True, padx=8, pady=(0, 6))
        bottom = ttk.Frame(parent)
        bottom.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(bottom, text="Usuń zaznaczoną", command=self._delete_operation).pack(side="right")
        add_help_button(bottom, "Usuwa operację ze słownika, jeśli nie jest używana przez żaden półprodukt. Operacje zapisane w istniejących półproduktach są chronione przed przypadkowym usunięciem.", command_only=False).pack(side="right", padx=(0, 4))
        def add_catalogue_variant():
            def add(label):
                values = _load_operations()
                if label.casefold() in {item.casefold() for item in values}:
                    raise ValueError("Ten wariant jest już w słowniku.")
                _save_operations(insert_sized_operation(values, label))
                self._refresh_operations_tree()
                self._refresh_pp_operations()

            kind = "Gwintowanie" if self.operation_name.get().strip().casefold().startswith("gwintowanie") else "Wiercenie"
            _add_sized_dialog(parent, add, kind=kind, catalogue=True)

        ttk.Button(bottom, text="Dodaj wariant z wymiarem…", command=add_catalogue_variant).pack(side="left")
        self._refresh_operations_tree()

    def refresh_operations_tree(self):
        if not hasattr(self, "tree_operations"):
            return
        self.tree_operations.delete(*self.tree_operations.get_children())
        for idx, name in enumerate(_load_operations()):
            self.tree_operations.insert("", "end", iid=str(idx), values=(name,))

    def refresh_pp_operations(self, selected=None):
        if not hasattr(self, "pp_operation_grid"):
            return
        if selected is None:
            selected = self.pp_operation_grid.selected()
        selected = list(dict.fromkeys(selected))
        operations = _load_operations()
        # Zachowaj starsze operacje używane już przez kartę, nawet jeśli słownik był pusty.
        for name in selected:
            if name and name.casefold() not in {x.casefold() for x in operations}:
                if re.fullmatch(r"(?:Wiercenie \(Ø|Gwintowanie \(M).+\)", name):
                    operations = insert_sized_operation(operations, name)
                else:
                    operations.append(name)
        self.pp_ops = operations
        self.pp_operation_grid.set_choices(operations, selected)
        self.pp_draft.refresh()

    def add_operation(self):
        name = self.operation_name.get().strip()
        if not name:
            _msg_error(self, "Operacje technologiczne", "Podaj nazwę operacji.")
            return
        values = _load_operations()
        if any(x.casefold() == name.casefold() for x in values):
            _msg_error(self, "Operacje technologiczne", "Taka operacja już istnieje.")
            return
        values.append(name)
        _save_operations(values)
        self.operation_name.set("")
        self._refresh_operations_tree()
        self._refresh_pp_operations()
        return True

    def delete_operation(self):
        selection = self.tree_operations.selection()
        if not selection:
            _msg_error(self, "Operacje technologiczne", "Zaznacz operację do usunięcia.")
            return
        values = _load_operations()
        idx = int(selection[0])
        if idx < 0 or idx >= len(values):
            return
        name = values[idx]
        used = _used_operations(self.model)
        if name in used:
            _msg_error(self, "Operacje technologiczne", "Nie można usunąć operacji używanej przez półprodukt.")
            return
        _save_operations([x for pos, x in enumerate(values) if pos != idx])
        self._refresh_operations_tree()
        self._refresh_pp_operations()

    def build_pp(self, parent):
        old_build_pp(self, parent)
        self._refresh_pp_operations()

    def load_pp(self, event=None):
        old_load_pp(self, event)
        sel = self.tree_pp.selection() if hasattr(self, "tree_pp") else ()
        if not sel:
            return
        code = str(self.tree_pp.item(sel[0], "values")[-1])
        rec = self.model.polprodukty.get(code, {})
        self._refresh_pp_operations(rec.get("czynnosci", []) if isinstance(rec, dict) else [])
        self.pp_draft.mark_clean(code)

    UI._build_ui = build_ui
    UI._build_operations_dictionary = build_operations_dictionary
    UI._refresh_operations_tree = refresh_operations_tree
    UI._refresh_pp_operations = refresh_pp_operations
    UI._add_operation = add_operation
    UI._delete_operation = delete_operation
    UI._build_polprodukty = build_pp
    UI._on_pp_select = load_pp
    UI._wm_operations_dictionary = True


__all__ = ["install_planista_operations_runtime", "_load_operations", "_save_operations", "_used_operations"]
