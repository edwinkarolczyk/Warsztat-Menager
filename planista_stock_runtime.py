# WM-VERSION: 0.1
# Plik: planista_stock_runtime.py
# version: 1.4
# 1.4: katalog rozmiarów i opcjonalny wymiar w karcie powiązanej z Magazynem.
# 1.3: obsługa trybu „Ilość oczek” z jednostką oczek.
# 1.2: nowy surowiec startuje ze standardową długością sztangi 6000 mm.
# 1.1: bezpieczne, transakcyjne usuwanie definicji i pustej karty Magazynu.
"""Jedno źródło stanu surowców: Magazyn; Planista przechowuje definicję."""

from __future__ import annotations

import copy
import json
import re
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from unicodedata import combining, normalize

from config_manager import ConfigManager
from planista_audit_runtime import warehouse_full_operation


_DYNAMIC_RAW_FIELDS = {
    "stan",
    "liczba_sztang",
    "rezerwacje",
    "dostepne",
    "dostępne",
    "lokalizacja",
}


def _raw_search_text(value):
    """Match the printed names/dimensions, also when typed without Polish letters."""
    text = normalize("NFKD", str(value or "").casefold().replace("ł", "l"))
    text = "".join(char for char in text if not combining(char))
    text = re.sub(r"(?<=\d)\s*[x×]\s*(?=\d)", "x", text)
    text = re.sub(r"(?<!\w)(?:fi\s*|[ø⌀]\s*)(?=\d)", "ø", text)
    return re.sub(r"(?<=\d)[.,](?=\d)", ".", text)


def _num(value, default=0.0) -> float:
    try:
        return float(str(value if value is not None else default).strip().replace(",", "."))
    except (TypeError, ValueError):
        return float(default)


def _fmt_num(value) -> str:
    number = _num(value)
    return str(int(number)) if number.is_integer() else f"{number:.3f}".rstrip("0").rstrip(".")


def _raw_file() -> Path:
    value = ConfigManager().path_data()
    root = Path(value) if value else Path("data")
    return root / "magazyn" / "surowce.json"


def raw_kind_modes() -> dict[str, str]:
    """Zwróć tryb wymiaru dla rodzaju surowca bez zmiany danych."""
    root = _raw_file().parent
    path = root / "rodzaje_surowcow.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        payload = [
            {"nazwa": "Rura", "pole": "fi"},
            {"nazwa": "Pręt", "pole": "fi"},
            {"nazwa": "Profil", "pole": "wymiar"},
        ]

    out: dict[str, str] = {}
    if isinstance(payload, list):
        for item in payload:
            if not isinstance(item, dict):
                continue
            name = str(item.get("nazwa") or "").strip()
            mode = str(item.get("pole") or "wymiar").strip().casefold()
            if name:
                out[name] = mode if mode in {"fi", "wymiar", "szt", "oczka", "brak"} else "wymiar"
    return out


def _apply_raw_definition_changes(
    record: dict,
    *,
    name: str,
    kind: str,
    size: str,
    bar_length_mm: float,
    mode: str,
) -> dict:
    """Czysta transformacja definicji; nie dotyka stanu ani rezerwacji."""
    rec = dict(record)
    normalized_mode = str(mode or "wymiar").strip().casefold()
    if normalized_mode not in {"fi", "wymiar", "szt", "oczka", "brak"}:
        normalized_mode = "wymiar"

    rec["nazwa"] = str(name or "").strip()
    rec["rodzaj"] = str(kind or "").strip()
    rec["rozmiar"] = str(size or "").strip()
    rec.pop("fi", None)
    rec.pop("wymiar", None)

    if normalized_mode == "fi":
        rec["fi"] = rec["rozmiar"]
    elif normalized_mode == "wymiar":
        rec["wymiar"] = rec["rozmiar"]

    unit = "szt" if normalized_mode == "szt" else "oczek" if normalized_mode == "oczka" else "mm"
    if normalized_mode == "brak":
        unit = str(record.get("jednostka") or "mm")
    length = 0.0 if unit in {"szt", "oczek"} else max(0.0, _num(bar_length_mm))
    rec["jednostka"] = unit
    rec["dlugosc_sztangi_mm"] = length
    rec["dlugosc"] = length
    return rec


class RawUnitChangeError(ValueError):
    """The material still has quantities recorded in its previous unit."""


def _normalized_raw_unit(value) -> str:
    unit = str(value or "mm").strip().casefold()
    if unit in {"szt", "szt."}:
        return "szt"
    if unit in {"oczek", "oczka"}:
        return "oczek"
    return "mm"


def _has_stock_or_reservations(record: dict) -> bool:
    return _num(record.get("stan")) > 0 or _num(record.get("rezerwacje")) > 0


def require_raw_unit_change_allowed(code: str, new_unit, definition: dict, physical=None) -> None:
    numbers = physical if isinstance(physical, dict) else definition
    old_unit = _normalized_raw_unit(numbers.get("jednostka") or definition.get("jednostka"))
    if old_unit != _normalized_raw_unit(new_unit) and _has_stock_or_reservations(numbers):
        name = numbers.get("nazwa") or definition.get("nazwa") or code
        raise RawUnitChangeError(
            f"Pole Jednostka · {name} [{code}]\n"
            f"Zmiana {old_unit} → {_normalized_raw_unit(new_unit)} jest zablokowana: "
            f"stan {_fmt_num(_num(numbers.get('stan')))} {old_unit}, "
            f"łączna rezerwacja {_fmt_num(_num(numbers.get('rezerwacje')))} {old_unit}.\n"
            "Sprawdź Magazyn → Historia surowca → Rezerwacje. "
            "Nie zeruj ilości, żeby zmienić jednostkę."
        )


@warehouse_full_operation()
def update_linked_raw_definition(
    code: str,
    *,
    name: str,
    kind: str,
    size: str,
    bar_length_mm: float,
    location: str,
    stock_min: float,
) -> dict:
    """Edytuj metadane surowca Planista↔Magazyn bez zmiany stanu i rezerwacji."""
    code = str(code or "").strip()
    path, definitions = _load_raw_definitions()
    if code not in definitions:
        raise KeyError(f"Brak definicji surowca {code} w Planista.")

    modes = raw_kind_modes()
    mode = str(modes.get(str(kind or "").strip()) or "").casefold()
    if mode not in {"fi", "wymiar", "szt", "oczka", "brak"}:
        raise ValueError("Wybrany rodzaj surowca nie ma poprawnego trybu Ø / Wymiar / Szt. / Ilość oczek / Brak.")

    LM, warehouse, items = _physical_items()
    item = items.get(code)
    if not isinstance(item, dict):
        raise KeyError(f"Brak karty Magazynu dla surowca {code}.")

    old_unit = _normalized_raw_unit(item.get("jednostka") or definitions[code].get("jednostka"))
    new_unit = "szt" if mode == "szt" else "oczek" if mode == "oczka" else "mm"
    if mode == "brak":
        new_unit = old_unit
    require_raw_unit_change_allowed(code, new_unit, definitions[code], item)

    definitions_snapshot = copy.deepcopy(definitions)
    warehouse_snapshot = copy.deepcopy(warehouse)
    try:
        definitions[code] = _apply_raw_definition_changes(
            definitions[code],
            name=name,
            kind=kind,
            size=size,
            bar_length_mm=bar_length_mm,
            mode=mode,
        )
        _save_raw_definitions(path, definitions)

        # Synchronizacja przenosi do karty Magazynu wyłącznie metadane wspólne.
        sync_raw_material_cards()

        LM2, data2, items2 = _physical_items()
        current = items2.get(code)
        if not isinstance(current, dict):
            raise KeyError(f"Po synchronizacji brak karty Magazynu dla {code}.")
        current["lokalizacja"] = str(location or "").strip()
        current["stan_min"] = max(0.0, _num(stock_min))
        data2["items"] = items2
        if isinstance(data2.get("pozycje"), dict):
            data2["pozycje"] = items2
        LM2.save_magazyn(data2)
        return dict(current)
    except Exception:
        try:
            _save_raw_definitions(path, definitions_snapshot)
        except Exception:
            pass
        try:
            LM.save_magazyn(warehouse_snapshot)
        except Exception:
            pass
        raise


def _load_raw_definitions() -> tuple[Path, dict[str, dict]]:
    path = _raw_file()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        payload = []

    records: dict[str, dict] = {}
    if isinstance(payload, list):
        iterable = payload
    elif isinstance(payload, dict):
        iterable = []
        for key, value in payload.items():
            if isinstance(value, dict):
                rec = dict(value)
                rec.setdefault("kod", key)
                iterable.append(rec)
    else:
        iterable = []

    for rec in iterable:
        if not isinstance(rec, dict):
            continue
        code = str(rec.get("kod") or rec.get("id") or "").strip()
        if code:
            records[code] = dict(rec)
    return path, records


def _save_raw_definitions(path: Path, records: dict[str, dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(list(records.values()), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _physical_items() -> tuple[object, dict, dict]:
    import logika_magazyn as LM

    data = LM.load_magazyn(include_external=False)
    if not isinstance(data, dict):
        data = {"items": {}, "meta": {}}
    items = data.get("items")
    if not isinstance(items, dict):
        items = data.get("pozycje") if isinstance(data.get("pozycje"), dict) else {}
    data["items"] = items
    if isinstance(data.get("pozycje"), dict):
        data["pozycje"] = items
    return LM, data, items


def _definition_name(rec: dict, code: str) -> str:
    name = str(rec.get("nazwa") or "").strip()
    if name:
        return name
    kind = str(rec.get("rodzaj") or rec.get("typ") or "").strip()
    size = str(rec.get("rozmiar") or rec.get("wymiar") or rec.get("fi") or "").strip()
    return f"{kind} - {size}".strip(" -") or code


@warehouse_full_operation()
def sync_raw_material_cards() -> dict[str, dict]:
    """Zapewnia fizyczną kartę Magazynu dla każdego surowca Planisty.

    Stary stan zapisany w ``surowce.json`` jest migrowany tylko wtedy, gdy
    karta fizyczna o danym ID jeszcze nie istnieje. Następnie pola stanu są
    usuwane z definicji, aby jedynym źródłem stanu był Magazyn.
    """
    path, definitions = _load_raw_definitions()
    if not definitions:
        return {}

    LM, data, items = _physical_items()
    warehouse_changed = False
    definitions_changed = False

    for code, rec in definitions.items():
        item = items.get(code)
        if not isinstance(item, dict):
            legacy_stock = max(0.0, _num(rec.get("stan", 0)))
            item = {
                "id": code,
                "kod": code,
                "sekcja": "Surowce",
                "typ": "surowiec",
                "nazwa": _definition_name(rec, code),
                "rozmiar": str(
                    rec.get("rozmiar") or rec.get("wymiar") or rec.get("fi") or ""
                ).strip(),
                "stan": legacy_stock,
                "rezerwacje": 0.0,
                "jednostka": str(rec.get("jednostka") or "mm").strip() or "mm",
                "lokalizacja": "",
                "stan_min": 0.0,
                "zadania": [],
                "powiazanie_planista": True,
            }
            items[code] = item
            warehouse_changed = True

        metadata = {
            "id": code,
            "kod": code,
            "sekcja": "Surowce",
            "typ": "surowiec",
            "nazwa": _definition_name(rec, code),
            "rozmiar": str(
                rec.get("rozmiar") or rec.get("wymiar") or rec.get("fi") or ""
            ).strip(),
            "jednostka": str(rec.get("jednostka") or "mm").strip() or "mm",
            "rodzaj": str(rec.get("rodzaj") or "").strip(),
            "dlugosc_sztangi_mm": max(
                0.0, _num(rec.get("dlugosc_sztangi_mm", rec.get("dlugosc", 0)))
            ),
            "powiazanie_planista": True,
        }
        # A pre-existing mismatch must not silently reinterpret physical amounts.
        # Leave both records as they are until the incompatible stock is reconciled.
        if (item.get("jednostka") and _has_stock_or_reservations(item)
                and _normalized_raw_unit(item["jednostka"]) != _normalized_raw_unit(metadata["jednostka"])):
            metadata.pop("jednostka")
        for key, value in metadata.items():
            if item.get(key) != value:
                item[key] = value
                warehouse_changed = True
        if "stan" not in item:
            item["stan"] = 0.0
            warehouse_changed = True
        if "rezerwacje" not in item:
            item["rezerwacje"] = 0.0
            warehouse_changed = True

        for key in tuple(_DYNAMIC_RAW_FIELDS):
            if key in rec:
                rec.pop(key, None)
                definitions_changed = True
        unit = str(rec.get("jednostka") or "mm").strip().casefold()
        normalized_unit = (
            "szt" if unit in {"szt", "szt."}
            else "oczek" if unit in {"oczek", "oczka"}
            else "mm"
        )
        if rec.get("jednostka") != normalized_unit:
            rec["jednostka"] = normalized_unit
            definitions_changed = True

    if warehouse_changed:
        data["items"] = items
        if isinstance(data.get("pozycje"), dict):
            data["pozycje"] = items
        LM.save_magazyn(data)

    if definitions_changed:
        _save_raw_definitions(path, definitions)

    return items


def physical_raw_states() -> dict[str, dict]:
    """Zwraca wyłącznie fizyczne karty surowców z Magazynu."""
    try:
        _LM, _data, items = _physical_items()
    except Exception:
        return {}
    out = {}
    for code, item in items.items():
        if not isinstance(item, dict):
            continue
        raw_type = str(item.get("typ") or "").strip().casefold()
        section = str(item.get("sekcja") or "").strip().casefold()
        if raw_type not in {"surowiec", "surowce", "materiał", "material"} and section != "surowce":
            continue
        out[str(code)] = item
    return out


def _delete_linked_raw_card(code: str, delete_definition):
    """Usuń definicję i pustą kartę Magazynu albo przywróć oba źródła."""
    code = str(code or "").strip()
    LM, data, items = _physical_items()
    item = items.get(code)
    linked = isinstance(item, dict) and bool(item.get("powiazanie_planista"))
    if linked:
        stock = max(0.0, _num(item.get("stan", 0)))
        reserved = max(0.0, _num(item.get("rezerwacje", 0)))
        if stock > 0 or reserved > 0:
            raise ValueError(
                "Nie można usunąć surowca, ponieważ jego karta Magazynu "
                f"ma stan {_fmt_num(stock)} lub rezerwacje {_fmt_num(reserved)}. "
                "Najpierw rozlicz stan i rezerwacje w Magazynie."
            )

    definitions_path = _raw_file()
    definitions_existed = definitions_path.exists()
    definitions_snapshot = (
        definitions_path.read_bytes() if definitions_existed else b""
    )
    warehouse_snapshot = copy.deepcopy(data)
    try:
        result = delete_definition()
        if linked:
            items.pop(code, None)
            data["items"] = items
            if isinstance(data.get("pozycje"), dict):
                data["pozycje"] = items
            LM.save_magazyn(data)
        return result
    except Exception:
        try:
            if definitions_existed:
                definitions_path.parent.mkdir(parents=True, exist_ok=True)
                definitions_path.write_bytes(definitions_snapshot)
            elif definitions_path.exists():
                definitions_path.unlink()
        except Exception:
            pass
        try:
            LM.save_magazyn(warehouse_snapshot)
        except Exception:
            pass
        raise


def _stock_view(code: str, definition: dict, states: dict[str, dict] | None = None) -> dict:
    states = states if states is not None else physical_raw_states()
    item = states.get(str(code)) if isinstance(states, dict) else None
    linked = isinstance(item, dict)
    item = item if linked else {}
    stock = max(0.0, _num(item.get("stan", 0)))
    reserved = max(0.0, _num(item.get("rezerwacje", 0)))
    available = max(0.0, stock - reserved)
    length = max(
        0.0,
        _num(
            definition.get(
                "dlugosc_sztangi_mm",
                definition.get("dlugosc", item.get("dlugosc_sztangi_mm", 0)),
            )
        ),
    )
    unit = str(item.get("jednostka") or definition.get("jednostka") or "mm").strip()
    bars = (
        stock
        if unit.casefold() in {"szt", "szt.", "oczek", "oczka"}
        else (stock / length if length > 0 else 0.0)
    )
    return {
        "linked": linked,
        "stock": stock,
        "reserved": reserved,
        "available": available,
        "bars": bars,
        "length": length,
        "location": str(item.get("lokalizacja") or "").strip(),
        "unit": unit,
    }


def _install_model_link() -> None:
    import gui_magazyn_bom as GMB

    Model = GMB.WarehouseModel
    if getattr(Model, "_wm_physical_stock_link", False):
        return

    old_init = Model.__init__
    old_add_raw = Model.add_or_update_surowiec
    old_delete_raw = Model.delete_surowiec

    def init_with_stock_link(self, *args, **kwargs):
        old_init(self, *args, **kwargs)
        sync_raw_material_cards()
        path, records = _load_raw_definitions()
        if path == self.src_file:
            self.surowce = records

    @warehouse_full_operation()
    def add_raw_definition(self, record):
        rec = dict(record)
        code = str(rec.get("kod") or rec.get("id") or "").strip()
        for key in _DYNAMIC_RAW_FIELDS:
            rec.pop(key, None)
        path, records = _load_raw_definitions()
        definition = records.get(code) if path == self.src_file else self.surowce.get(code)
        definition = definition or {}
        _lm, _warehouse, items = _physical_items()
        physical = items.get(code)
        original_unit = (physical or {}).get("jednostka") if isinstance(physical, dict) else None
        rec["jednostka"] = _normalized_raw_unit(rec.get("jednostka") or original_unit or definition.get("jednostka"))
        require_raw_unit_change_allowed(code, rec["jednostka"], definition, physical)
        if path == self.src_file:
            self.surowce = records
        result = old_add_raw(self, rec)
        sync_raw_material_cards()
        if path == self.src_file:
            _path, self.surowce = _load_raw_definitions()
        return result

    def warehouse_raw_states(self):
        return physical_raw_states()

    def delete_raw_definition(self, code):
        return _delete_linked_raw_card(
            code,
            lambda: old_delete_raw(self, code),
        )

    Model.__init__ = init_with_stock_link
    Model.add_or_update_surowiec = add_raw_definition
    Model.delete_surowiec = delete_raw_definition
    Model.warehouse_raw_states = warehouse_raw_states
    Model._wm_physical_stock_link = True


def _install_planista_raw_ui() -> None:
    import gui_magazyn_bom as GMB

    UI = GMB.MagazynBOM
    if getattr(UI, "_wm_physical_stock_ui", False):
        return

    help_text = {
        "bar_length": (
            "Standardowa długość jednej sztangi używana przez Planistę do przeliczeń. "
            "Nie zmienia stanu Magazynu."
        ),
        "bars": (
            "Dla surowca liniowego liczba sztang wynika ze stanu i długości; dla trybu Szt. pokazujemy liczbę sztuk, a dla Ilość oczek — liczbę oczek. "
            "Tego pola nie edytuje się w Planista."
        ),
        "stock": (
            "Fizyczny stan pochodzi wyłącznie z karty Magazynu o tym samym ID. "
            "Przyjęcia i rozchody wykonuj w module Magazyn."
        ),
        "reserved": (
            "Ilość zarezerwowana przez zlecenia w Magazynie. "
            "Wartość jest tylko do odczytu w Planista."
        ),
        "available": (
            "Dostępne = stan fizyczny minus rezerwacje. "
            "To jest ilość, którą Planista może jeszcze wykorzystać."
        ),
        "location": (
            "Lokalizacja pochodzi z karty Magazynu. "
            "Zmieniaj ją w module Magazyn."
        ),
        "link": (
            "Surowiec i karta Magazynu są połączone tym samym ID technicznym. "
            "Po zapisie nowego surowca WM automatycznie zakłada kartę Magazynu."
        ),
    }

    def build_surowce(self, parent):
        bar = ttk.Frame(parent)
        bar.pack(fill="x", padx=6, pady=4)
        ttk.Button(bar, text="Nowy", command=lambda: self._start_catalog_card(self.raw_draft, self._new_surowiec)).pack(side="left")
        GMB.add_help_button(bar, GMB.HELP["new_raw"], command_only=False).pack(
            side="left", padx=(4, 0)
        )
        save_button = ttk.Button(bar, text="Zapisz", command=self._save_surowiec)
        save_button.pack(side="right", padx=4)
        GMB.add_help_button(bar, GMB.HELP["save"]).pack(side="right", padx=(0, 4))
        ttk.Button(bar, text="Usuń", command=self._delete_surowiec).pack(side="right", padx=4)
        GMB.add_help_button(bar, GMB.HELP["delete"]).pack(side="right", padx=(0, 4))

        search_bar = ttk.Frame(parent)
        search_bar.pack(fill="x", padx=6, pady=(0, 3))
        self.raw_search = tk.StringVar(master=parent)
        self.raw_search_count = tk.StringVar(master=parent)
        self._raw_search_rows = []
        ttk.Label(search_bar, text="Szukaj po nazwie lub rozmiarze:").pack(side="left")
        search_box = ttk.Entry(search_bar, textvariable=self.raw_search)
        search_box.pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(search_bar, text="Wyczyść", command=lambda: self.raw_search.set("")).pack(side="left")
        ttk.Label(search_bar, textvariable=self.raw_search_count).pack(side="left", padx=(8, 0))

        cols = (
            "nazwa", "rodzaj", "rozmiar", "dl_sztangi", "sztangi",
            "stan", "rezerwacje", "dostepne", "lokalizacja", "id",
        )
        labels = {
            "nazwa": "Nazwa",
            "rodzaj": "Rodzaj",
            "rozmiar": "Rozmiar",
            "dl_sztangi": "Długość sztangi [mm]",
            "sztangi": "Sztuki / sztangi",
            "stan": "Stan Magazynu",
            "rezerwacje": "Zarezerwowane",
            "dostepne": "Dostępne",
            "lokalizacja": "Lokalizacja",
            "id": "ID",
        }
        self.tree_sr = ttk.Treeview(parent, columns=cols, show="headings", height=10)
        for key in cols:
            self.tree_sr.heading(key, text=labels[key])
            width = 150
            if key in {"sztangi", "id"}:
                width = 90
            elif key in {"stan", "rezerwacje", "dostepne"}:
                width = 115
            self.tree_sr.column(key, width=width, anchor="w")
        self.tree_sr.pack(fill="both", expand=True, padx=6, pady=4)
        self.tree_sr.bind("<<TreeviewSelect>>", lambda event: self._select_catalog_card(
            self.tree_sr, self.raw_draft, -1, self._on_sr_select, event,
        ))

        trace = self.raw_search.trace_add("write", lambda *_: self._filter_raw_rows())
        search_box.bind("<Destroy>", lambda _event: self.raw_search.trace_remove("write", trace), add="+")
        search_box.bind("<Escape>", lambda _event: self.raw_search.set(""))

        form = ttk.LabelFrame(parent, text="Karta surowca", padding=8)
        form.pack(fill="x", padx=6, pady=(2, 6))
        self.s_vars = {
            key: tk.StringVar()
            for key in (
                "kod", "rodzaj", "rozmiar", "dlugosc_sztangi_mm",
                "liczba_sztang", "stan", "rezerwacje", "dostepne",
                "lokalizacja", "prog_alertu", "powiazanie",
            )
        }

        ttk.Label(form, text="Rodzaj").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        self.s_kind_combo = ttk.Combobox(
            form,
            textvariable=self.s_vars["rodzaj"],
            values=tuple(self._kind_dimension_modes),
            state="readonly",
        )
        self.s_kind_combo.grid(row=0, column=1, sticky="ew", padx=4, pady=2)
        self.s_kind_combo.bind("<<ComboboxSelected>>", self._on_raw_kind_choice)
        self._help(form, 0, GMB.HELP["raw_type"])

        self.s_size_label = ttk.Label(form, text="Ø [mm]")
        self.s_size_label.grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self.s_size_list = tk.Listbox(form, height=4, exportselection=False, activestyle="dotbox")
        self.s_size_list.grid(row=1, column=1, sticky="ew", padx=4, pady=2)
        self.s_size_list.bind("<<ListboxSelect>>", self._on_raw_dimension_select)
        self.s_size_entry = ttk.Entry(form, textvariable=self.s_vars["rozmiar"])
        self.s_size_entry.grid(row=1, column=1, sticky="ew", padx=4, pady=2)
        self.s_size_help = self._help(form, 1, GMB.HELP["raw_size"])

        length_label = ttk.Label(form, text="Standardowa długość sztangi [mm]")
        length_label.grid(row=2, column=0, sticky="w", padx=4, pady=2)
        length_field = ttk.Entry(form, textvariable=self.s_vars["dlugosc_sztangi_mm"])
        length_field.grid(row=2, column=1, sticky="ew", padx=4, pady=2)
        self._raw_length_controls = (length_label, length_field, self._help(form, 2, help_text["bar_length"]))

        bottom = ttk.Frame(parent)
        bottom.pack(fill="x", padx=6, pady=(0, 6))
        self.raw_details_panel = details = ttk.LabelFrame(
            bottom, text="Szczegóły surowca", padding=(8, 3),
        )
        fields = (
            ("liczba_sztang", "Liczba sztang z Magazynu", help_text["bars"], True),
            ("stan", "Stan magazynowy", help_text["stock"], True),
            ("rezerwacje", "Zarezerwowane", help_text["reserved"], True),
            ("dostepne", "Dostępne", help_text["available"], True),
            ("lokalizacja", "Lokalizacja", help_text["location"], True),
            ("prog_alertu", "Próg alertu [%]", GMB.HELP["alert"], False),
            ("kod", "ID techniczne", GMB.HELP["raw_id"], True),
            ("powiazanie", "Karta Magazynu", help_text["link"], True),
        )

        def dismiss_details(_event=None):
            details.pack_forget()
            toggle.configure(text="Pokaż szczegóły surowca ▴")
            toggle.focus_set()
            return "break"

        def toggle_details():
            if details.winfo_manager():
                dismiss_details()
            else:
                details.pack(fill="x", before=button_row, pady=(0, 4))
                toggle.configure(text="Ukryj szczegóły surowca ▾")

        button_row = ttk.Frame(bottom)
        button_row.pack(fill="x")
        self.raw_details_toggle = toggle = ttk.Button(
            button_row, text="Pokaż szczegóły surowca ▴", command=toggle_details,
        )
        toggle.pack(side="left")
        for index, (key, label, field_help, readonly) in enumerate(fields):
            row, col = index % 4, (index // 4) * 3
            label_widget = ttk.Label(details, text=label)
            label_widget.grid(row=row, column=col, sticky="w", padx=4, pady=1)
            if key == "liczba_sztang":
                self._raw_stock_count_label = label_widget
            entry = ttk.Entry(
                details, textvariable=self.s_vars[key], state="readonly" if readonly else "normal",
            )
            entry.grid(row=row, column=col + 1, sticky="ew", padx=4, pady=1)
            entry.bind("<Escape>", dismiss_details)
            self._help(details, row, field_help, column=col + 2)
        details.columnconfigure(1, weight=1)
        details.columnconfigure(4, weight=1)

        self.s_vars["dlugosc_sztangi_mm"].trace_add(
            "write", lambda *_: self._refresh_raw_stock_fields()
        )
        def refresh_kind(*_args):
            self._update_raw_dimension_label()
            self._refresh_raw_stock_fields()
        self.s_vars["rodzaj"].trace_add("write", refresh_kind)
        form.columnconfigure(1, weight=1)
        from planista_catalog_draft import CatalogDraft

        editable = tuple(self.s_vars[key] for key in ("rodzaj", "rozmiar", "dlugosc_sztangi_mm", "prog_alertu"))
        self.raw_draft = CatalogDraft(save_button, lambda: tuple(var.get().strip() for var in editable))
        self.raw_draft.watch(*editable)
        self._new_surowiec()

    def refresh_raw_stock_fields(self, states=None):
        if not hasattr(self, "s_vars"):
            return
        code = self.s_vars["kod"].get().strip()
        kind = self._raw_kind_catalog_key(self.s_vars["rodzaj"].get())
        mode = self._kind_dimension_modes.get(kind)
        form_unit = GMB._raw_mode_unit(mode)
        for widget in self._raw_length_controls:
            if form_unit == "mm":
                widget.grid()
            else:
                widget.grid_remove()

        definition = dict(self.model.surowce.get(code, {}))
        definition["dlugosc_sztangi_mm"] = self.s_vars["dlugosc_sztangi_mm"].get()
        definition.setdefault("jednostka", form_unit)
        state = _stock_view(code, definition, states)
        if not state["linked"] and mode != "brak":
            state["unit"] = form_unit
        unit = state["unit"].casefold()
        self._raw_stock_count_label.configure(text=(
            "Liczba sztuk z Magazynu" if unit in {"szt", "szt."}
            else "Liczba oczek z Magazynu" if unit in {"oczek", "oczka"}
            else "Liczba sztang z Magazynu"
        ))
        self.s_vars["liczba_sztang"].set(_fmt_num(state["bars"]))
        if state["unit"] == "mm":
            self.s_vars["stan"].set(
                f"{_fmt_num(state['stock'])} mm ({state['stock'] / 1000:g} m)"
            )
        else:
            display_unit = GMB._raw_unit_display(state["unit"])
            self.s_vars["stan"].set(
                f"{_fmt_num(state['stock'])} {display_unit}".strip()
            )
        display_unit = GMB._raw_unit_display(state["unit"])
        self.s_vars["rezerwacje"].set(
            f"{_fmt_num(state['reserved'])} {display_unit}".strip()
        )
        self.s_vars["dostepne"].set(
            f"{_fmt_num(state['available'])} {display_unit}".strip()
        )
        self.s_vars["lokalizacja"].set(state["location"] or "—")
        self.s_vars["powiazanie"].set(
            "Połączona" if state["linked"] else "Powstanie po zapisie"
        )

    def new_surowiec(self):
        for var in self.s_vars.values():
            var.set("")
        self.s_vars["kod"].set(GMB._next_code(self.model.surowce.keys(), "SUR"))
        kinds = tuple(self._kind_dimension_modes)
        self.s_vars["rodzaj"].set(kinds[0] if kinds else "")
        self.s_vars["prog_alertu"].set("0")
        self.s_vars["dlugosc_sztangi_mm"].set(
            _fmt_num(getattr(GMB, "DEFAULT_BAR_LENGTH_MM", 6000))
        )
        if hasattr(self, "tree_sr"):
            self.tree_sr.selection_remove(self.tree_sr.selection())
        self._refresh_raw_stock_fields()
        self.raw_draft.mark_clean()

    def on_sr_select(self, _event=None):
        sel = self.tree_sr.selection()
        if not sel:
            return
        code = str(self.tree_sr.item(sel[0], "values")[-1])
        rec = self.model.surowce.get(code, {})
        self.s_vars["kod"].set(code)
        self.s_vars["rodzaj"].set(self._raw_kind_catalog_key(rec.get("rodzaj", "")))
        self.s_vars["rozmiar"].set(
            rec.get("rozmiar") or rec.get("wymiar") or rec.get("fi") or ""
        )
        self._update_raw_dimension_label()
        length = rec.get("dlugosc_sztangi_mm", rec.get("dlugosc", 0))
        self.s_vars["dlugosc_sztangi_mm"].set(_fmt_num(length or 0))
        self.s_vars["prog_alertu"].set(_fmt_num(rec.get("prog_alertu", 0)))
        self._refresh_raw_stock_fields()
        self.raw_draft.mark_clean(code)

    def save_surowiec(self):
        code = self.s_vars["kod"].get().strip() or GMB._next_code(
            self.model.surowce.keys(), "SUR"
        )
        kind = self.s_vars["rodzaj"].get().strip()
        size = self.s_vars["rozmiar"].get().strip()
        length = _num(self.s_vars["dlugosc_sztangi_mm"].get())
        alert = _num(self.s_vars["prog_alertu"].get())
        mode = str(self._kind_dimension_modes.get(kind) or "").casefold()
        existing = self.model.surowce.get(code) or {}
        same_kind = str(existing.get("rodzaj") or "").strip().casefold() == kind.casefold()
        old_size = str(existing.get("rozmiar") or existing.get("wymiar") or existing.get("fi") or "").strip()
        if mode == "brak":
            size = old_size if same_kind else ""
        if not kind or (mode != "brak" and not size):
            GMB._msg_error(self, "Surowce", "Wymagane pola: rodzaj oraz wymiar, jeśli rodzaj go wymaga.")
            return
        allowed = self._kind_dimension_values.get(kind) or []
        if mode != "brak" and allowed and size not in allowed and not (same_kind and size == old_size):
            GMB._msg_error(self, "Surowce", "Wybierz rozmiar z katalogu tego rodzaju.")
            return
        unit = GMB._raw_mode_unit(mode)
        if mode == "brak" and existing:
            unit = str(existing.get("jednostka") or "mm")
        if unit in {"szt", "oczek"}:
            length = 0.0
        if length < 0 or alert < 0:
            GMB._msg_error(
                self, "Surowce", "Długość sztangi i próg alertu nie mogą być ujemne."
            )
            return

        rec = {
            "kod": code,
            "id": code,
            "rodzaj": kind,
            "nazwa": (existing.get("nazwa") or kind) if mode == "brak" and same_kind else (f"{kind} - {size}" if size else kind),
            "dlugosc_sztangi_mm": length,
            "dlugosc": length,
            "jednostka": unit,
            "prog_alertu": alert,
        }
        rec.update(
            GMB._raw_dimension_fields(
                kind,
                size,
                self._kind_dimension_modes.get(kind),
            )
        )
        if mode == "brak" and same_kind:
            for field in ("fi", "wymiar"):
                if field in existing:
                    rec[field] = existing[field]
        try:
            with warehouse_full_operation():
                path, latest = _load_raw_definitions()
                if path == self.model.src_file and not self.raw_draft.identity:
                    # Kod widoczny w otwartym formularzu mógł już zostać przydzielony w WMM.
                    _lm, _warehouse, physical = _physical_items()
                    used = set(latest) | set(physical)
                    if code.casefold() in {item.casefold() for item in used}:
                        code = GMB._next_code(used, "SUR")
                rec.update(kod=code, id=code)
                self.model.add_or_update_surowiec(rec)
        except RawUnitChangeError as exc:
            GMB._msg_error(self, "Surowce", str(exc))
            return
        self._load_surowce()
        self._refresh_raw_selector()
        self._new_surowiec()

    def load_surowce(self):
        sync_raw_material_cards()
        states = physical_raw_states()
        tree = self.tree_sr
        old_rows = [row for row, _fields in self._raw_search_rows if tree.exists(row)]
        if old_rows:
            tree.delete(*old_rows)
        self._raw_search_rows.clear()
        for code, rec in sorted(
            self.model.surowce.items(),
            key=lambda pair: str(pair[1].get("nazwa", "")).casefold(),
        ):
            state = _stock_view(code, rec, states)
            unit = state["unit"] or "mm"
            display_unit = GMB._raw_unit_display(unit)
            stock_txt = (
                f"{_fmt_num(state['stock'])} mm ({state['stock'] / 1000:g} m)"
                if unit == "mm"
                else f"{_fmt_num(state['stock'])} {display_unit}".strip()
            )
            size = rec.get("rozmiar") or rec.get("wymiar") or rec.get("fi") or ""
            row = tree.insert(
                "",
                "end",
                values=(
                    GMB._diameter_display(rec.get("nazwa", "")),
                    rec.get("rodzaj", ""),
                    GMB._diameter_display(size),
                    _fmt_num(state["length"]) if unit == "mm" else "—",
                    _fmt_num(state["bars"]),
                    stock_txt,
                    f"{_fmt_num(state['reserved'])} {display_unit}".strip(),
                    f"{_fmt_num(state['available'])} {display_unit}".strip(),
                    state["location"] or "—",
                    code,
                ),
            )
            fields = (
                rec.get("nazwa"), size, rec.get("wymiar"), rec.get("fi"),
                f"ø{rec['fi']}" if rec.get("fi") and str(rec["fi"]).strip()[:1].isdigit() else "",
            )
            self._raw_search_rows.append((row, tuple(map(_raw_search_text, fields))))
        self._filter_raw_rows()

    def filter_raw_rows(self):
        tree = self.tree_sr
        terms = _raw_search_text(self.raw_search.get()).split()
        matching = [row for row, fields in self._raw_search_rows
                    if all(any(term in field for field in fields) for term in terms)]
        hidden_selection = set(tree.selection()).difference(matching)
        if hidden_selection:
            tree.selection_remove(*hidden_selection)
        tree.set_children("", *matching)
        total = len(self._raw_search_rows)
        self.raw_search_count.set(f"{len(matching)} / {total}" if matching or not terms else "Brak wyników")

    UI._build_surowce = build_surowce
    UI._refresh_raw_stock_fields = refresh_raw_stock_fields
    UI._new_surowiec = new_surowiec
    UI._on_sr_select = on_sr_select
    UI._save_surowiec = save_surowiec
    UI._load_surowce = load_surowce
    UI._filter_raw_rows = filter_raw_rows
    UI._wm_physical_stock_ui = True


def _install_magazyn_sync_before_load() -> None:
    import gui_magazyn as GM

    if getattr(GM._load_data, "_wm_sync_planista_raw", False):
        return

    old_load_data = GM._load_data

    def load_data_with_raw_sync():
        try:
            sync_raw_material_cards()
        except Exception as exc:
            print(f"[WM-WARN][PLANISTA_STOCK] synchronizacja kart surowców: {exc}")
        return old_load_data()

    load_data_with_raw_sync._wm_sync_planista_raw = True
    load_data_with_raw_sync._wm_original = old_load_data
    GM._load_data = load_data_with_raw_sync


def install_planista_stock_runtime() -> None:
    _install_model_link()
    _install_planista_raw_ui()
    _install_magazyn_sync_before_load()
