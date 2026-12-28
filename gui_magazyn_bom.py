# WM-VERSION: 0.2
# Wersja pliku: 2.4
# 2.4: tryb Brak i wspólna obsługa katalogu wymiarów w karcie surowca.
# 2.3: rodzaje surowców przechowują opcjonalny katalog wymiarów/rozmiarów używany w karcie surowca.
# 2.2: widoki Produktów pokazują aktualną jednostkę surowca półproduktu, np. 13 Oczek zamiast starego 13 szt.
# 2.1: dodano tryb „Ilość oczek” dla rodzajów surowców i dynamiczny opis ilości w półprodukcie.
"""Kartoteki produkcyjne Planisty: surowce, półprodukty i produkty/BOM."""

from __future__ import annotations

import json
from math import isfinite
import re
from tempfile import NamedTemporaryFile
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from config.paths import get_path
from config_manager import ConfigManager
from planista_catalog_draft import CatalogDraft
from planista_catalog_photo import CatalogPhoto
from ui_context_help import SearchableCombobox, add_help_button
from ui_theme import ensure_theme_applied
from ui_utils import _msg_error
from wm_log import dbg as wm_dbg, err as wm_err

try:
    import logika_magazyn as LM
except Exception:  # pragma: no cover
    LM = None


def _data_dir() -> Path:
    """Zawsze korzysta z aktywnego katalogu danych WM."""
    try:
        value = ConfigManager().path_data()
        if value:
            return Path(value)
    except Exception:
        pass
    return Path("data")


# Zachowany alias dla zgodności starszych importów; model nie używa go jako źródła prawdy.
DATA_DIR = _data_dir()

HELP = {
    "new_raw": "Czyści kartę i przygotowuje nowe techniczne ID surowca. Nowy wpis powstanie dopiero po użyciu przycisku Zapisz.",
    "raw_id": "ID techniczne jest nadawane automatycznie i służy tylko do powiązań. Użytkownik pracuje nazwą i rozmiarem surowca.",
    "raw_name": "Wpisz czytelną nazwę surowca, np. Pręt Ø8. Nazwę można później poprawić bez zrywania powiązań.",
    "raw_type": "Wybierz rodzaj surowca: rura, profil albo pręt. Wybór ustala, czy obok podajesz Ø, pełny wymiar albo tryb sztukowy.",
    "raw_size": "Jeśli rodzaj ma katalog rozmiarów, wybierz wartość z listy. Bez katalogu wpisz rozmiar ręcznie. Tryb Brak ukrywa pole.",
    "raw_kinds": "Wybierz Ø/Wymiar/Szt./Ilość oczek lub Brak. Rozmiary oddziel przecinkami. Pusta lista pozwala wpisać rozmiar ręcznie; Brak ukrywa wymiar.",
    "bars": "Podaj liczbę sztuk / pełnych sztang znajdujących się na stanie. WM sam przeliczy łączną długość i pokaże ją także w metrach.",
    "bar_length": "Podaj długość jednej sztangi w milimetrach, np. 6000. Łączny stan jest liczony jako sztangi × długość.",
    "stock": "Łączny stan długości jest zapisywany w milimetrach. Dla surowca liniowego WM pokazuje także metry.",
    "alert": "Próg określa poziom ostrzegawczy zapasu.",
    "semi_code": "ID półproduktu jest nadawane automatycznie. W normalnej pracy rozpoznajesz półprodukt po nazwie oraz ilości surowca na jedną sztukę.",
    "semi_name": "Podaj nazwę półproduktu, np. Hak prosty. Gdy nazwa się powtarza, WM pokazuje obok długość lub ilość surowca na jedną sztukę.",
    "raw_select": "Wybierz surowiec z kartoteki. Lista pokazuje nazwę, rozmiar i ID techniczne.",
    "raw_qty": "Podaj ilość surowca potrzebną na jedną sztukę półproduktu — dla surowca liniowego jest to długość jednej sztuki. Dla trybu Ilość oczek podaj liczbę oczek. Przy surowcu w sztukach podaj liczbę sztuk, nie długość. Jeśli zostawisz pole puste, WM użyje 1 szt. dla nowego surowca albo zachowa dotychczasową ilość.",
    "ops": "Zaznacz operacje technologiczne potrzebne do wykonania półproduktu.",
    "loss": "Opcjonalny procent dodatkowej straty materiału. Rzaz zlecenia jest liczony osobno przez Planistę.",
    "product_code": "Oznaczenie produktu, np. 1.775.250. Jest stałym symbolem produktu.",
    "product_name": "Czytelna nazwa produktu, np. Banaszak.",
    "bom": "Wybierz półprodukt z listy, wpisz ilość na jedną sztukę produktu i dodaj go do składu.",
    "save": "Zapisuje kartę i odświeża powiązane listy.",
    "delete": "Usuwa wybraną definicję po potwierdzeniu.",
}


SEMI_COLUMN_LABELS = {
    "nazwa": "Półprodukt",
    "surowiec": "Surowiec",
    "ilosc": "Ilość na szt.",
    "jednostka": "Jednostka",
    "czynnosci": "Operacje",
    "produkty": "Używany w produktach",
    "id": "ID",
}

SEMI_COLUMN_HELP = {
    "nazwa": "Nazwa elementu wykonywanego w warsztacie.",
    "surowiec": "Materiał, z którego wykonywany jest półprodukt.",
    "ilosc": "Ilość surowca potrzebna do wykonania jednej sztuki półproduktu.",
    "jednostka": "Jednostka surowca, np. mm albo szt.",
    "czynnosci": "Operacje technologiczne przypisane do półproduktu.",
    "produkty": "Produkty, których BOM zawiera ten półprodukt.",
    "id": "Techniczny, niezmienny identyfikator półproduktu.",
}

SEMI_COLUMN_WIDTHS = {
    "nazwa": 150,
    "surowiec": 175,
    "ilosc": 90,
    "jednostka": 70,
    "czynnosci": 410,
    "produkty": 340,
    "id": 95,
}


def _show_semiproduct_column_help(tree, key: str) -> None:
    text = SEMI_COLUMN_HELP.get(str(key), "")
    if not text:
        return
    try:
        parent = tree.winfo_toplevel()
    except Exception:
        parent = None
    messagebox.showinfo(
        f"Kolumna: {SEMI_COLUMN_LABELS.get(key, key)}",
        text,
        parent=parent,
    )


def configure_semiproduct_tree(tree) -> None:
    """Przywróć nagłówki i proporcje także po dynamicznym dodaniu kolumny."""
    try:
        columns = tuple(str(col) for col in tree.cget("columns"))
    except Exception:
        columns = ()
    for key in columns:
        label = SEMI_COLUMN_LABELS.get(key, key)
        if key in SEMI_COLUMN_HELP:
            tree.heading(
                key,
                text=f"{label} ⓘ",
                command=lambda col=key: _show_semiproduct_column_help(tree, col),
            )
        else:
            tree.heading(key, text=label)
        width = SEMI_COLUMN_WIDTHS.get(key, 120)
        tree.column(
            key,
            width=width,
            minwidth=max(55, min(width, 100)),
            anchor="w",
            stretch=(key in {"czynnosci", "produkty"}),
        )



def load_bom():
    path = get_path("bom.file")
    try:
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        wm_dbg("gui.bom", "bom loaded", path=path)
        return payload
    except Exception as exc:  # pragma: no cover
        wm_err("gui.bom", "bom load failed", exc, path=path)
        return []


def _load_json(path: Path, default):
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def _save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)


def _save_catalog_record(path: Path, record: dict | list) -> None:
    """Podmień plik karty dopiero po zapisaniu poprawnej zawartości."""
    temp_path = None
    try:
        # Windows pozwala podmienić plik dopiero po zamknięciu uchwytu.
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False,
        ) as temp:
            temp_path = Path(temp.name)
            json.dump(record, temp, ensure_ascii=False, indent=2)
        temp_path.replace(path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _save_ops(lb: tk.Listbox) -> None:
    ops = list(lb.get(0, tk.END))
    path = _data_dir() / "czynnosci.json"
    _save_json(path, ops)
    messagebox.showinfo("Czynności", "Zapisano czynności technologiczne.")


def _next_code(existing, prefix: str) -> str:
    existing = set(existing)
    if prefix == "SUR":
        from warehouse_legacy_removal import removed_material_ids
        try:
            existing.update(removed_material_ids())
        except (RuntimeError, OSError):
            pass  # the surrounding catalog flow handles unreadable stock independently
    rx = re.compile(rf"^{re.escape(prefix)}[-_]?(\d+)$", re.IGNORECASE)
    maximum = 0
    used = {str(value).strip().casefold() for value in existing}
    for value in existing:
        match = rx.match(str(value).strip())
        if match:
            maximum = max(maximum, int(match.group(1)))
    number = maximum + 1
    while True:
        candidate = f"{prefix}-{number:03d}"
        if candidate.casefold() not in used:
            return candidate
        number += 1


def _num(value, default=0.0) -> float:
    try:
        return float(str(value or default).replace(",", "."))
    except (TypeError, ValueError):
        return float(default)


def _fmt_num(value) -> str:
    n = _num(value)
    return str(int(n)) if n.is_integer() else f"{n:.3f}".rstrip("0").rstrip(".")


def _raw_piece_meter_text(pieces, total_mm) -> str:
    return f"{_fmt_num(pieces)} szt. ({_fmt_num(_num(total_mm) / 1000.0)} m)"


def _diameter_display(value) -> str:
    """Tylko prezentacja: historyczne zapisy 'Fi' pokazuj jako Ø."""
    return re.sub(r"(?i)(?<![A-Za-z0-9_])fi\s*", "Ø", str(value or ""))


def _normalize_raw_kind(value: str) -> str:
    raw = str(value or "").strip().casefold()
    aliases = {"rura": "Rura", "profil": "Profil", "pręt": "Pręt", "pret": "Pręt"}
    return aliases.get(raw, str(value or "").strip())


def _raw_kind_dimensions(item: dict) -> list[str]:
    """Normalizuje katalog wymiarów zapisany jako lista lub tekst rozdzielony przecinkami."""
    raw = item.get("wymiary")
    if raw is None:
        raw = item.get("rozmiary", item.get("dostepne_rozmiary", []))
    if isinstance(raw, str):
        values = re.split(r"[,;\n]+", raw)
    elif isinstance(raw, (list, tuple, set)):
        values = raw
    else:
        values = []
    return list(dict.fromkeys(str(value).strip() for value in values if str(value).strip()))


def _raw_dimension_label(kind: str, mode: str | None = None) -> str:
    selected = str(mode or "").strip().casefold()
    if not selected:
        selected = "wymiar" if _normalize_raw_kind(kind) == "Profil" else "fi"
    if selected == "brak":
        return ""
    if selected == "wymiar":
        return "Wymiar"
    if selected == "szt":
        return "Rozmiar / oznaczenie"
    if selected == "oczka":
        return "Ilość oczek"
    return "Ø [mm]"


def _raw_mode_unit(mode: str | None) -> str:
    selected = str(mode or "").strip().casefold()
    if selected == "szt":
        return "szt"
    if selected == "oczka":
        return "oczek"
    return "mm"


def _raw_unit_display(unit: str | None) -> str:
    value = str(unit or "").strip()
    return "Oczek" if value.casefold() in {"oczek", "oczka"} else value


def _raw_dimension_fields(kind: str, value: str, mode: str | None = None) -> dict:
    normalized = _normalize_raw_kind(kind)
    size = str(value or "").strip()
    fields = {"rozmiar": size}
    selected = str(mode or "").strip().casefold()
    if selected in {"szt", "oczka", "brak"}:
        return fields
    if selected == "wymiar" or (not selected and normalized == "Profil"):
        fields["wymiar"] = size
    else:
        fields["fi"] = size
    return fields


DEFAULT_BAR_LENGTH_MM = 6000.0


DEFAULT_RAW_KINDS = [
    {"nazwa": "Rura", "pole": "fi"},
    {"nazwa": "Pręt", "pole": "fi"},
    {"nazwa": "Profil", "pole": "wymiar"},
]


def _product_bom(record: dict) -> list[dict]:
    raw = record.get("BOM")
    if not isinstance(raw, list):
        raw = record.get("polprodukty")
    if isinstance(raw, dict):
        return [{"typ": "polprodukt", "kod": str(k), "ilosc_na_sztuke": _num(v, 1)} for k, v in raw.items()]
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        code = item.get("kod") or item.get("id") or item.get("symbol")
        if not code:
            continue
        qty = item.get("ilosc_na_sztuke") or item.get("ilosc_na_szt") or item.get("ilosc") or item.get("qty") or 1
        out.append({"typ": "polprodukt", "kod": str(code), "ilosc_na_sztuke": _num(qty, 1)})
    return out


def _product_matches_filter(
    symbol: str,
    record: dict,
    *,
    query: str = "",
    unassigned_only: bool = False,
    polprodukty: dict[str, dict] | None = None,
) -> bool:
    """Filtr listy produktów: wyszukiwanie + produkty bez przypisanego BOM-u."""
    bom_rows = _product_bom(record)
    if unassigned_only and bom_rows:
        return False

    needle = str(query or "").strip().casefold()
    if not needle:
        return True

    haystack = [str(symbol), str(record.get("nazwa") or "")]
    semi_map = polprodukty or {}
    for item in bom_rows:
        code = str(item.get("kod") or "")
        haystack.append(code)
        semi = semi_map.get(code, {}) if isinstance(semi_map, dict) else {}
        if isinstance(semi, dict):
            haystack.append(str(semi.get("nazwa") or ""))
    return needle in " ".join(haystack).casefold()


def _assigned_semiproduct_codes(
    products: dict[str, dict] | None,
    *,
    current_symbol: str = "",
    current_rows: list[dict] | None = None,
) -> set[str]:
    """Zwraca półprodukty użyte w dowolnym produkcie.

    Dla aktualnie edytowanego produktu używa bieżących wierszy formularza,
    a nie ostatniego zapisu, dzięki czemu filtr reaguje przed zapisaniem.
    """
    current = str(current_symbol or "").strip()
    assigned: set[str] = set()

    for symbol, record in (products or {}).items():
        if current and str(symbol).strip() == current:
            continue
        if not isinstance(record, dict):
            continue
        for row in _product_bom(record):
            code = str(row.get("kod") or row.get("id") or "").strip()
            if code:
                assigned.add(code)

    for row in (current_rows or []):
        if not isinstance(row, dict):
            continue
        code = str(row.get("kod") or row.get("id") or "").strip()
        if code:
            assigned.add(code)

    return assigned


def _semi_available_for_product(
    code: str,
    *,
    unassigned_only: bool = False,
    assigned_codes: set[str] | None = None,
) -> bool:
    """Czy półprodukt ma być widoczny w selektorze składu produktu."""
    if not unassigned_only:
        return True
    return str(code or "").strip() not in (assigned_codes or set())


class WarehouseModel:
    def __init__(self):
        self.data_dir = _data_dir()
        self.src_file = self.data_dir / "magazyn" / "surowce.json"
        self.raw_kinds_file = self.data_dir / "magazyn" / "rodzaje_surowcow.json"
        self.pol_dir = self.data_dir / "polprodukty"
        self.prd_dir = self.data_dir / "produkty"
        for path in (self.src_file.parent, self.pol_dir, self.prd_dir):
            path.mkdir(parents=True, exist_ok=True)

        payload = _load_json(self.src_file, [])
        if isinstance(payload, list):
            self.surowce = {
                str(rec.get("kod") or rec.get("id")): rec
                for rec in payload
                if isinstance(rec, dict) and (rec.get("kod") or rec.get("id"))
            }
        elif isinstance(payload, dict):
            self.surowce = {str(k): v for k, v in payload.items() if isinstance(v, dict)}
        else:
            self.surowce = {}
        kinds = _load_json(self.raw_kinds_file, DEFAULT_RAW_KINDS)
        self.raw_kinds = [dict(item) for item in kinds if isinstance(item, dict) and item.get("nazwa")]
        if not self.raw_kinds:
            self.raw_kinds = [dict(item) for item in DEFAULT_RAW_KINDS]
        self.polprodukty = self._load_dir(self.pol_dir)
        self.produkty = self._load_dir(self.prd_dir)
        self._load_bom_file()

    @staticmethod
    def _load_dir(folder: Path) -> dict[str, dict]:
        out = {}
        for pth in folder.glob("*.json"):
            rec = _load_json(pth, None)
            if isinstance(rec, dict):
                key = rec.get("kod") or rec.get("symbol") or pth.stem
                out[str(key)] = rec
        return out

    def _load_bom_file(self) -> None:
        path_str = get_path("bom.file")
        if not path_str:
            return
        payload = load_bom()
        if not payload:
            return
        records = payload if isinstance(payload, list) else payload.get("produkty", []) if isinstance(payload, dict) else []
        if isinstance(payload, dict) and not records and (payload.get("symbol") or payload.get("kod")):
            records = [payload]
        for raw in records:
            if not isinstance(raw, dict):
                continue
            symbol = raw.get("symbol") or raw.get("kod")
            if not symbol:
                continue
            current = self.produkty.get(str(symbol), {})
            merged = dict(current)
            merged.setdefault("symbol", str(symbol))
            merged.setdefault("nazwa", raw.get("nazwa") or raw.get("name") or symbol)
            if not merged.get("BOM"):
                merged["BOM"] = _product_bom(raw)
            self.produkty[str(symbol)] = merged

    def inventory_raw_materials(self) -> dict[str, dict]:
        out = {}
        for key, rec in self.surowce.items():
            if not isinstance(rec, dict):
                continue
            item_id = str(rec.get("id") or rec.get("kod") or key).strip()
            if item_id:
                out[item_id] = {**rec, "id": item_id, "kod": item_id}
        if LM is not None and hasattr(LM, "load_magazyn"):
            try:
                payload = LM.load_magazyn(include_external=True)
                items = payload.get("items") or payload.get("pozycje") or {}
            except Exception:
                items = {}
            if isinstance(items, dict):
                for key, rec in items.items():
                    if not isinstance(rec, dict):
                        continue
                    raw_type = str(rec.get("typ") or rec.get("type") or "").strip().casefold()
                    section = str(rec.get("sekcja") or rec.get("section") or "").strip().casefold()
                    if raw_type not in {"surowiec", "surowce", "materiał", "material"} and section != "surowce":
                        continue
                    item_id = str(rec.get("id") or rec.get("kod") or key).strip()
                    if item_id:
                        out[item_id] = {**out.get(item_id, {}), **rec, "id": item_id, "kod": item_id}
        return out

    def add_or_update_surowiec(self, record: dict) -> None:
        code = str(record.get("kod") or record.get("id") or "").strip()
        if not code:
            raise ValueError("ID surowca jest wymagane.")
        rec = dict(record)
        rec["kod"] = code
        rec.setdefault("id", code)
        prior_creation = (self.surowce.get(code) or {}).get("wmm_creation")
        if isinstance(prior_creation, dict):
            rec["wmm_creation"] = prior_creation
        self.surowce[code] = rec
        _save_catalog_record(self.src_file, list(self.surowce.values()))

    def delete_surowiec(self, code: str) -> None:
        self.surowce.pop(code, None)
        _save_catalog_record(self.src_file, list(self.surowce.values()))

    def save_raw_kinds(self, records: list[dict]) -> None:
        self.raw_kinds = [dict(item) for item in records]
        _save_json(self.raw_kinds_file, self.raw_kinds)

    def add_or_update_polprodukt(self, record: dict) -> None:
        code = str(record.get("kod") or "").strip()
        if not code:
            raise ValueError("ID półproduktu jest wymagane.")
        _save_catalog_record(self.pol_dir / f"{code}.json", record)
        self.polprodukty[code] = record

    def delete_polprodukt(self, code: str) -> None:
        self.polprodukty.pop(code, None)
        path = self.pol_dir / f"{code}.json"
        if path.exists():
            path.unlink()

    def add_or_update_produkt(self, record: dict) -> None:
        symbol = str(record.get("symbol") or "").strip()
        if not symbol:
            raise ValueError("Oznaczenie produktu jest wymagane.")
        _save_catalog_record(self.prd_dir / f"{symbol}.json", record)
        self.produkty[symbol] = record

    def delete_produkt(self, symbol: str) -> None:
        self.produkty.pop(symbol, None)
        path = self.prd_dir / f"{symbol}.json"
        if path.exists():
            path.unlink()


class MagazynBOM(ttk.Frame):
    def __init__(self, master: tk.Misc | None = None, model: WarehouseModel | None = None):
        super().__init__(master)
        self.model = model or WarehouseModel()
        self._raw_by_id = {}
        self._raw_display_to_id = {}
        self._raw_id_to_display = {}
        self._semi_display_to_id = {}
        self._semi_id_to_display = {}
        self._product_bom_rows: list[dict] = []
        self._catalog_layouts = {}
        self._planista_modern_catalog = bool(getattr(self.winfo_toplevel(), "_wm_planista_modern", False))
        self._refresh_raw_dimension_catalog()
        self._build_ui()
        self._load_all()

    def _refresh_raw_dimension_catalog(self) -> None:
        kinds = [item for item in self.model.raw_kinds if isinstance(item, dict) and item.get("nazwa")]
        self._kind_dimension_modes = {
            str(item["nazwa"]): str(item.get("pole") or "wymiar").strip().casefold()
            for item in kinds
        }
        self._kind_dimension_values = {
            str(item["nazwa"]): _raw_kind_dimensions(item) for item in kinds
        }
        if hasattr(self, "s_kind_combo"):
            self.s_kind_combo.configure(values=tuple(self._kind_dimension_modes))
            self._update_raw_dimension_label()
            update_stock = getattr(self, "_refresh_raw_stock_fields", None)
            if callable(update_stock):
                update_stock()

    def _raw_kind_catalog_key(self, value: str) -> str:
        # Match the saved kind without requiring the same capitalization as its card.
        value = str(value or "").strip()
        if value in self._kind_dimension_modes:
            return value
        normalized = _normalize_raw_kind(value).casefold()
        return next((key for key in self._kind_dimension_modes
                     if _normalize_raw_kind(key).casefold() == normalized), value)

    @staticmethod
    def _help(parent, row: int, text: str, column: int = 2):
        return add_help_button(parent, text, row=row, column=column, padx=(4, 0), pady=2, sticky="w")

    def _build_ui(self) -> None:
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True)
        frm_sr, frm_pp, frm_pr, frm_types = (
            ttk.Frame(self.nb), ttk.Frame(self.nb), ttk.Frame(self.nb), ttk.Frame(self.nb)
        )
        self.nb.add(frm_sr, text="Surowce")
        self.nb.add(frm_pp, text="Półprodukty")
        self.nb.add(frm_pr, text="Produkty")
        self.nb.add(frm_types, text="Rodzaje surowców")
        self._build_surowce(frm_sr)
        self._build_polprodukty(frm_pp)
        self._build_produkty(frm_pr)
        self._build_raw_kinds(frm_types)

    def set_planista_modern(self, enabled: bool) -> None:
        self._planista_modern_catalog = bool(enabled)
        def place_after_layout():
            if self.winfo_exists():
                for name, state in self._catalog_layouts.items():
                    self._place_catalog(name, state["parent"].winfo_width())
        place_after_layout()
        if self._planista_modern_catalog:
            self.after_idle(place_after_layout)

    def _register_catalog_layout(self, name, parent, tree, form, *, grow_row):
        holder = ttk.Frame(parent)
        horizontal = ttk.Scrollbar(holder, orient="horizontal", command=tree.xview)
        vertical = ttk.Scrollbar(holder, orient="vertical", command=tree.yview)
        horizontal.pack(side="bottom", fill="x")
        vertical.pack(side="right", fill="y")
        self._catalog_layouts[name] = {
            "parent": parent, "tree": tree, "form": form, "holder": holder,
            "xscroll": horizontal, "yscroll": vertical, "side_by_side": False,
            "grow_row": grow_row,
        }
        parent.bind("<Configure>", lambda event: self._place_catalog(name, event.width), add="+")

    def _place_catalog(self, name, width):
        state = self._catalog_layouts[name]
        tree, form, holder = state["tree"], state["form"], state["holder"]
        if name == "product":
            # Treeview stretch publishes the last full-window width as its requested
            # width. Allocate the same original BOM columns in the split editor.
            required = max(790, self.pr_photo.winfo_reqwidth() + 32)
        else:
            required = form.winfo_reqwidth()
        side_by_side = self._planista_modern_catalog and width >= max(1150, required + 340)
        if side_by_side == state["side_by_side"]:
            return
        focused = self.focus_get()
        state["side_by_side"] = side_by_side
        # The split card has spare vertical space. In stacked/Classic view,
        # keep the editor compact so the catalogue above still has room.
        form.rowconfigure(state["grow_row"], weight=int(side_by_side))
        tree.pack_forget()
        form.pack_forget()
        if side_by_side:
            if name == "product":
                for column, pixels in (("nazwa", 260), ("wymiar", 220), ("ilosc", 120), ("id", 100)):
                    self.pr_bom_tree.column(column, width=pixels)
            form.pack(side="right", fill="both", padx=(6, 8), pady=(2, 6))
            holder.pack(side="left", fill="both", expand=True, padx=(8, 6), pady=(2, 6))
            tree.configure(xscrollcommand=state["xscroll"].set, yscrollcommand=state["yscroll"].set)
            tree.pack(in_=holder, side="left", fill="both", expand=True)
            tree.lift(holder)
        else:
            holder.pack_forget()
            tree.configure(xscrollcommand="", yscrollcommand="")
            tree.xview_moveto(0)
            tree.pack(fill="both", expand=True, padx=6, pady=4)
            form.pack(fill="x", padx=6, pady=(2, 6))
        if name == "product":
            self.pr_layout_header(form.winfo_width())
        if focused is not None and not focused.winfo_ismapped():
            def restore_focus():
                if focused.winfo_exists() and focused.winfo_ismapped() and self.focus_get() is None:
                    focused.focus_set()
            self.after_idle(restore_focus)

    def _build_surowce(self, parent) -> None:
        bar = ttk.Frame(parent)
        bar.pack(fill="x", padx=6, pady=4)
        ttk.Button(bar, text="Nowy", command=self._new_surowiec).pack(side="left")
        add_help_button(bar, HELP["new_raw"], command_only=False).pack(side="left", padx=(4, 0))
        ttk.Button(bar, text="Zapisz", command=self._save_surowiec).pack(side="right", padx=4)
        ttk.Button(bar, text="Usuń", command=self._delete_surowiec).pack(side="right", padx=4)

        cols = ("nazwa", "rodzaj", "rozmiar", "sztangi", "dl_sztangi", "stan", "id")
        labels = {
            "nazwa": "Nazwa", "rodzaj": "Rodzaj", "rozmiar": "Rozmiar",
            "sztangi": "Sztangi", "dl_sztangi": "Długość sztangi [mm]",
            "stan": "Stan łączny", "id": "ID",
        }
        self.tree_sr = ttk.Treeview(parent, columns=cols, show="headings", height=10)
        for key in cols:
            self.tree_sr.heading(key, text=labels[key])
            self.tree_sr.column(key, width=150 if key != "id" else 90, anchor="w")
        self.tree_sr.pack(fill="both", expand=True, padx=6, pady=4)
        self.tree_sr.bind("<<TreeviewSelect>>", self._on_sr_select)

        form = ttk.LabelFrame(parent, text="Karta surowca", padding=8)
        form.pack(fill="x", padx=6, pady=(2, 6))
        self.s_vars = {k: tk.StringVar() for k in ("kod", "nazwa", "rodzaj", "rozmiar", "liczba_sztang", "dlugosc_sztangi_mm", "stan", "prog_alertu")}
        fields = [
            ("nazwa", "Nazwa", HELP["raw_name"], False),
            ("liczba_sztang", "Liczba sztuk / sztang", HELP["bars"], False),
            ("dlugosc_sztangi_mm", "Długość sztangi [mm]", HELP["bar_length"], False),
            ("stan", "Stan łączny [mm]", HELP["stock"], True),
            ("prog_alertu", "Próg alertu [%]", HELP["alert"], False),
            ("kod", "ID techniczne", HELP["raw_id"], True),
        ]
        ttk.Label(form, text="Rodzaj").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        self.s_kind_combo = ttk.Combobox(
            form,
            textvariable=self.s_vars["rodzaj"],
            values=tuple(self._kind_dimension_modes),
            state="readonly",
        )
        self.s_kind_combo.grid(row=1, column=1, sticky="ew", padx=4, pady=2)
        self.s_kind_combo.bind("<<ComboboxSelected>>", self._on_raw_kind_choice)
        self._help(form, 1, HELP["raw_type"])
        self.s_size_label = ttk.Label(form, text="Ø [mm]")
        self.s_size_label.grid(row=2, column=0, sticky="w", padx=4, pady=2)
        # Widoczna lista katalogowa zamiast pola, które wygląda jak zwykłe wpisywanie.
        self.s_size_list = tk.Listbox(
            form, height=4, exportselection=False, activestyle="dotbox",
        )
        self.s_size_list.grid(row=2, column=1, sticky="ew", padx=4, pady=2)
        self.s_size_list.bind("<<ListboxSelect>>", self._on_raw_dimension_select)
        self.s_size_entry = ttk.Entry(form, textvariable=self.s_vars["rozmiar"])
        self.s_size_entry.grid(row=2, column=1, sticky="ew", padx=4, pady=2)
        self.s_size_help = self._help(form, 2, HELP["raw_size"])
        for row, (key, label, help_text, readonly) in enumerate(fields):
            if row:
                row += 2
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", padx=4, pady=2)
            ttk.Entry(form, textvariable=self.s_vars[key], state="readonly" if readonly else "normal").grid(row=row, column=1, sticky="ew", padx=4, pady=2)
            self._help(form, row, help_text)
        self.s_vars["liczba_sztang"].trace_add("write", lambda *_: self._recalc_raw_total())
        self.s_vars["dlugosc_sztangi_mm"].trace_add("write", lambda *_: self._recalc_raw_total())
        self.s_vars["rodzaj"].trace_add("write", lambda *_: self._update_raw_dimension_label())
        self._raw_stock_status = tk.StringVar()
        ttk.Label(form, textvariable=self._raw_stock_status, wraplength=420).grid(
            row=8, column=0, columnspan=3, sticky="w", padx=4, pady=(6, 2)
        )
        form.columnconfigure(1, weight=1)
        self._new_surowiec()

    def _new_surowiec(self) -> None:
        if hasattr(self, "_raw_stock_status"):
            self._raw_stock_status.set("")
        for var in self.s_vars.values():
            var.set("")
        self.s_vars["kod"].set(_next_code(self.model.surowce.keys(), "SUR"))
        kinds = tuple(self._kind_dimension_modes)
        self.s_vars["rodzaj"].set(kinds[0] if kinds else "")
        self.s_vars["prog_alertu"].set("0")
        self.s_vars["dlugosc_sztangi_mm"].set(_fmt_num(DEFAULT_BAR_LENGTH_MM))
        self.s_vars["stan"].set("0 mm (0 m)")
        if hasattr(self, "tree_sr"):
            self.tree_sr.selection_remove(self.tree_sr.selection())
        # Ustaw katalog wymiarów także jawnie; nie polegaj wyłącznie na trace StringVar.
        self._update_raw_dimension_label()

    def _on_raw_kind_choice(self, _event=None) -> None:
        self.s_vars["rozmiar"].set("")
        self._update_raw_dimension_label()

    def _update_raw_dimension_label(self) -> None:
        kind = self._raw_kind_catalog_key(self.s_vars["rodzaj"].get())
        mode = self._kind_dimension_modes.get(kind)
        hidden = mode == "brak"
        for name in ("s_size_label", "s_size_help"):
            widget = getattr(self, name, None)
            if widget is not None:
                if hidden:
                    widget.grid_remove()
                else:
                    widget.grid()
        if hasattr(self, "s_size_label"):
            self.s_size_label.configure(text=_raw_dimension_label(kind, mode))
        if hasattr(self, "s_size_list") and hasattr(self, "s_size_entry"):
            if hidden:
                self.s_size_list.grid_remove()
                self.s_size_entry.grid_remove()
                return
            values = tuple(self._kind_dimension_values.get(kind, ()))
            current = self.s_vars["rozmiar"].get().strip()
            self.s_size_list.delete(0, "end")
            for value in values:
                self.s_size_list.insert("end", value)
            if values and current and current not in values:
                # Starszy zapis spoza katalogu pozostaje widoczny przy edycji.
                self.s_size_list.insert("end", current)
                values = (*values, current)
            if values:
                self.s_size_entry.grid_remove()
                self.s_size_list.grid()
                current = self.s_vars["rozmiar"].get().strip()
                if current in values:
                    index = values.index(current)
                    self.s_size_list.selection_set(index)
                    self.s_size_list.see(index)
                else:
                    self.s_size_list.selection_clear(0, "end")
            else:
                self.s_size_list.grid_remove()
                self.s_size_entry.grid()

    def _on_raw_dimension_select(self, _event=None) -> None:
        if not hasattr(self, "s_size_list"):
            return
        selection = self.s_size_list.curselection()
        if selection:
            self.s_vars["rozmiar"].set(self.s_size_list.get(selection[0]))

    def _recalc_raw_total(self) -> None:
        if not hasattr(self, "s_vars"):
            return
        pieces = _num(self.s_vars["liczba_sztang"].get())
        kind = self.s_vars["rodzaj"].get().strip()
        mode = str(self._kind_dimension_modes.get(kind) or "").casefold()
        if mode in {"szt", "oczka"}:
            unit = "szt." if mode == "szt" else "oczek"
            self.s_vars["stan"].set(f"{_fmt_num(pieces)} {unit}")
            return
        total = pieces * _num(self.s_vars["dlugosc_sztangi_mm"].get())
        self.s_vars["stan"].set(f"{_fmt_num(total)} mm ({total / 1000:g} m)")

    def _on_sr_select(self, _event=None) -> None:
        sel = self.tree_sr.selection()
        if not sel:
            return
        code = str(self.tree_sr.item(sel[0], "values")[-1])
        rec = self.model.surowce.get(code, {})
        if hasattr(self, "_raw_stock_status"):
            from warehouse_legacy_removal import planner_stock_status
            self._raw_stock_status.set(planner_stock_status(code))
        self.s_vars["kod"].set(code)
        self.s_vars["nazwa"].set(rec.get("nazwa", ""))
        self.s_vars["rodzaj"].set(self._raw_kind_catalog_key(rec.get("rodzaj", "")))
        self.s_vars["rozmiar"].set(rec.get("rozmiar") or rec.get("wymiar") or rec.get("fi") or "")
        self._update_raw_dimension_label()
        length = rec.get("dlugosc_sztangi_mm", rec.get("dlugosc", 0))
        bars = rec.get("liczba_sztang")
        if bars is None and _num(length) > 0:
            bars = _num(rec.get("stan")) / _num(length)
        self.s_vars["liczba_sztang"].set(_fmt_num(bars or 0))
        self.s_vars["dlugosc_sztangi_mm"].set(_fmt_num(length or 0))
        self.s_vars["prog_alertu"].set(_fmt_num(rec.get("prog_alertu", 0)))
        self._recalc_raw_total()

    def _save_surowiec(self) -> None:
        code = self.s_vars["kod"].get().strip() or _next_code(self.model.surowce.keys(), "SUR")
        name = self.s_vars["nazwa"].get().strip()
        kind = self.s_vars["rodzaj"].get().strip()
        if not name or not kind:
            _msg_error(self, "Surowce", "Wymagane pola: nazwa i rodzaj.")
            return
        bars = _num(self.s_vars["liczba_sztang"].get())
        length = _num(self.s_vars["dlugosc_sztangi_mm"].get())
        alert = _num(self.s_vars["prog_alertu"].get())
        if bars < 0 or length < 0 or alert < 0:
            _msg_error(self, "Surowce", "Ilości i długości nie mogą być ujemne.")
            return
        mode = str(self._kind_dimension_modes.get(kind) or "").casefold()
        unit = _raw_mode_unit(mode)
        if unit in {"szt", "oczek"}:
            length = 0.0
            total = bars
        else:
            total = bars * length
        rec = {
            "kod": code, "id": code, "nazwa": name, "rodzaj": kind,
            "liczba_sztang": bars, "dlugosc_sztangi_mm": length,
            "dlugosc": length, "jednostka": unit, "stan": total,
            "prog_alertu": alert,
        }
        rec.update(_raw_dimension_fields(
            kind,
            self.s_vars["rozmiar"].get(),
            self._kind_dimension_modes.get(kind),
        ))
        self.model.add_or_update_surowiec(rec)
        self._load_surowce()
        self._refresh_raw_selector()
        self._new_surowiec()

    def _build_raw_kinds(self, parent) -> None:
        top = ttk.Frame(parent, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="Rodzaj surowca").grid(row=0, column=0, sticky="w")
        ttk.Label(top, text="Pole wymiaru").grid(row=0, column=1, sticky="w", padx=(8, 0))
        ttk.Label(top, text="Dostępne rozmiary (po przecinku)").grid(row=0, column=2, sticky="w", padx=(8, 0))
        self.raw_kind_name = tk.StringVar()
        self.raw_kind_mode = tk.StringVar(value="Wymiar")
        self.raw_kind_dimensions = tk.StringVar()
        ttk.Entry(top, textvariable=self.raw_kind_name, width=28).grid(row=1, column=0, sticky="ew")
        ttk.Combobox(
            top,
            textvariable=self.raw_kind_mode,
            values=("Ø", "Wymiar", "Szt.", "Ilość oczek", "Brak"),
            state="readonly",
            width=14,
        ).grid(row=1, column=1, sticky="w", padx=(8, 0))
        ttk.Entry(top, textvariable=self.raw_kind_dimensions, width=42).grid(row=1, column=2, sticky="ew", padx=(8, 0))
        ttk.Button(top, text="Dodaj", command=self._add_raw_kind).grid(row=1, column=3, padx=(8, 0))
        add_help_button(top, HELP["raw_kinds"], row=1, column=4, padx=(4, 0))
        top.columnconfigure(0, weight=1)

        self.tree_raw_kinds = ttk.Treeview(
            parent, columns=("nazwa", "pole", "wymiary"), show="headings", height=12
        )
        self.tree_raw_kinds.heading("nazwa", text="Rodzaj surowca")
        self.tree_raw_kinds.heading("pole", text="Pole w karcie surowca")
        self.tree_raw_kinds.heading("wymiary", text="Zdefiniowane rozmiary")
        self.tree_raw_kinds.column("nazwa", width=260, anchor="w")
        self.tree_raw_kinds.column("pole", width=180, anchor="w")
        self.tree_raw_kinds.column("wymiary", width=420, anchor="w")
        self.tree_raw_kinds.pack(fill="both", expand=True, padx=8, pady=(0, 6))
        ttk.Button(parent, text="Usuń zaznaczony", command=self._delete_raw_kind).pack(
            anchor="e", padx=8, pady=(0, 8)
        )
        self._refresh_raw_kinds_tree()

    def _refresh_raw_kinds_tree(self) -> None:
        if not hasattr(self, "tree_raw_kinds"):
            return
        self.tree_raw_kinds.delete(*self.tree_raw_kinds.get_children())
        for idx, item in enumerate(self.model.raw_kinds):
            raw_mode = str(item.get("pole") or "").casefold()
            mode = (
                "Ø" if raw_mode == "fi"
                else "Szt." if raw_mode == "szt"
                else "Ilość oczek" if raw_mode == "oczka"
                else "Brak" if raw_mode == "brak"
                else "Wymiar"
            )
            dimensions = ", ".join(str(value) for value in (item.get("wymiary") or []))
            self.tree_raw_kinds.insert("", "end", iid=str(idx), values=(item["nazwa"], mode, dimensions))

    def _add_raw_kind(self) -> None:
        name = self.raw_kind_name.get().strip()
        if not name:
            _msg_error(self, "Rodzaje surowców", "Podaj nazwę rodzaju surowca.")
            return
        if any(str(item.get("nazwa", "")).casefold() == name.casefold() for item in self.model.raw_kinds):
            _msg_error(self, "Rodzaje surowców", "Taki rodzaj surowca już istnieje.")
            return
        selected_mode = self.raw_kind_mode.get()
        mode = (
            "fi" if selected_mode == "Ø"
            else "szt" if selected_mode == "Szt."
            else "oczka" if selected_mode == "Ilość oczek"
            else "brak" if selected_mode == "Brak"
            else "wymiar"
        )
        dimensions = [] if mode == "brak" else _raw_kind_dimensions({"wymiary": self.raw_kind_dimensions.get()})
        records = [*self.model.raw_kinds, {"nazwa": name, "pole": mode, "wymiary": dimensions}]
        self.model.save_raw_kinds(records)
        self._kind_dimension_modes[name] = mode
        self._kind_dimension_values[name] = dimensions
        self.raw_kind_dimensions.set("")
        self._update_raw_dimension_label()
        self.s_kind_combo.configure(values=tuple(self._kind_dimension_modes))
        self.raw_kind_name.set("")
        self._refresh_raw_kinds_tree()
        return True

    def _delete_raw_kind(self) -> None:
        selection = self.tree_raw_kinds.selection()
        if not selection:
            _msg_error(self, "Rodzaje surowców", "Zaznacz rodzaj do usunięcia.")
            return
        idx = int(selection[0])
        if not 0 <= idx < len(self.model.raw_kinds):
            _msg_error(self, "Rodzaje surowców", "Lista się zmieniła. Zaznacz rodzaj ponownie.")
            return
        item = self.model.raw_kinds[idx]
        name = str(item.get("nazwa") or "")
        if any(str(rec.get("rodzaj") or "").casefold() == name.casefold() for rec in self.model.surowce.values()):
            _msg_error(self, "Rodzaje surowców", "Nie można usunąć rodzaju używanego przez surowce.")
            return
        draft = getattr(self, "raw_kind_draft", None)
        note = "\n\nNiezapisane zmiany tego formularza zostaną odrzucone." if draft and draft.pending else ""
        if not messagebox.askyesno("Usuń rodzaj surowca", f"Usunąć rodzaj „{name}”?{note}",
                                   default=messagebox.NO, parent=self):
            return
        records = [rec for pos, rec in enumerate(self.model.raw_kinds) if pos != idx]
        self.model.save_raw_kinds(records)
        self._kind_dimension_modes.pop(name, None)
        self._kind_dimension_values.pop(name, None)
        self.s_kind_combo.configure(values=tuple(self._kind_dimension_modes))
        if draft:
            self._editing_raw_kind_original = ""
            self.raw_kind_name.set("")
            self.raw_kind_mode.set("Wymiar")
            self.raw_kind_dimensions.set("")
            draft.mark_clean()
        self._refresh_raw_kinds_tree()

    def _delete_surowiec(self) -> None:
        code = self.s_vars["kod"].get().strip()
        if not code or code not in self.model.surowce:
            messagebox.showinfo("Usuń surowiec", "Wybierz zapisany surowiec z listy.", parent=self)
            return
        name = self.model.surowce[code].get("nazwa") or code
        draft = getattr(self, "raw_draft", None)
        note = "\n\nNiezapisane zmiany tego formularza zostaną odrzucone." if draft and draft.pending else ""
        if messagebox.askyesno("Usuń surowiec", f"Usunąć „{name}” [{code}]?{note}",
                               default=messagebox.NO, parent=self):
            self.model.delete_surowiec(code)
            self._load_surowce()
            self._refresh_raw_selector()
            self._new_surowiec()

    def _raw_display(self, item_id: str, rec: dict) -> str:
        name = str(rec.get("nazwa") or rec.get("name") or "").strip()
        size = str(rec.get("rozmiar") or rec.get("wymiar") or rec.get("size") or "").strip()
        left = " — ".join(part for part in (name, size) if part) or item_id
        return f"{left}  [{item_id}]"

    def _refresh_raw_selector(self) -> None:
        self._raw_by_id = self.model.inventory_raw_materials()
        self._raw_display_to_id.clear()
        self._raw_id_to_display.clear()
        values = []
        for item_id, rec in sorted(self._raw_by_id.items(), key=lambda pair: (str(pair[1].get("nazwa", "")).casefold(), pair[0])):
            display = self._raw_display(item_id, rec)
            values.append(display)
            self._raw_display_to_id[display] = item_id
            self._raw_id_to_display[item_id] = display
        if hasattr(self, "pp_raw_combo"):
            self.pp_raw_combo.set_values(values)

    @staticmethod
    def _start_catalog_card(draft, new_card) -> None:
        if draft.confirm_discard():
            new_card()

    @staticmethod
    def _select_catalog_card(tree, draft, column, select_card, event) -> None:
        selection = tree.selection()
        if not selection:
            return

        def identity(row):
            return str(tree.item(row, "values")[column])

        if draft.pending:
            if identity(selection[0]) == draft.identity:
                return
            if not draft.confirm_discard():
                original = next(
                    (row for row in tree.get_children() if identity(row) == draft.identity), "",
                )
                if original:
                    tree.selection_set(original)
                    tree.focus(original)
                    tree.see(original)
                else:
                    tree.selection_remove(*tree.selection())
                return
        select_card(event)

    def _catalog_drafts(self):
        for name in ("pr_draft", "pp_draft", "raw_draft", "raw_kind_draft", "operation_draft"):
            draft = getattr(self, name, None)
            if draft is not None:
                yield draft

    def has_pending_catalog_changes(self) -> bool:
        return any(draft.pending for draft in self._catalog_drafts())

    def confirm_leave_catalog(self) -> bool:
        return all(draft.confirm_discard() for draft in self._catalog_drafts())

    def _build_polprodukty(self, parent) -> None:
        bar = ttk.Frame(parent)
        bar.pack(fill="x", padx=6, pady=4)
        ttk.Button(bar, text="Nowy", command=lambda: self._start_catalog_card(self.pp_draft, self._new_polprodukt)).pack(side="left")
        save_button = ttk.Button(bar, text="Zapisz", command=self._save_polprodukt)
        save_button.pack(side="right", padx=4)
        ttk.Button(bar, text="Usuń", command=self._delete_polprodukt).pack(side="right", padx=4)

        cols = ("nazwa", "surowiec", "ilosc", "jednostka", "czynnosci", "id")
        self.tree_pp = ttk.Treeview(parent, columns=cols, show="headings", height=10)
        configure_semiproduct_tree(self.tree_pp)
        self.tree_pp.pack(fill="both", expand=True, padx=6, pady=4)
        self.tree_pp.bind(
            "<<TreeviewSelect>>", lambda event: self._select_catalog_card(
                self.tree_pp, self.pp_draft, -1, self._on_pp_select, event,
            ),
        )

        form = ttk.LabelFrame(parent, text="Karta półproduktu", padding=8)
        form.pack(fill="x", padx=6, pady=(2, 6))
        self.pp_vars = {k: tk.StringVar() for k in ("kod", "nazwa", "sr_kod", "sr_ilosc", "sr_jednostka", "norma_strat")}
        self.pp_raw_choice = tk.StringVar()
        self.pp_ops = list(ConfigManager().get("czynnosci_technologiczne", []) or [])
        rows = [
            ("nazwa", "Nazwa", HELP["semi_name"]),
            ("sr_kod", "Surowiec", HELP["raw_select"]),
            ("sr_ilosc", "Ilość surowca na szt. (długość 1 sztuki)", HELP["raw_qty"]),
            ("sr_jednostka", "Jednostka", HELP["raw_qty"]),
        ]
        for row, (key, label, help_text) in enumerate(rows):
            label_widget = ttk.Label(form, text=label)
            label_widget.grid(row=row, column=0, sticky="w", padx=4, pady=2)
            if key == "sr_ilosc":
                self.pp_qty_label = label_widget
            if key == "sr_kod":
                self.pp_raw_combo = SearchableCombobox(form, textvariable=self.pp_raw_choice, state="normal", open_on_click=True)
                self.pp_raw_combo.grid(row=row, column=1, sticky="ew", padx=4, pady=2)
                self.pp_raw_combo.bind("<<ComboboxSelected>>", self._on_raw_selected, add="+")
                self.pp_raw_combo.bind("<FocusOut>", self._on_raw_selected, add="+")
            elif key == "sr_ilosc":
                controls = ttk.Frame(form)
                controls.grid(row=row, column=1, sticky="ew", padx=4, pady=2)
                self.pp_qty_entry = ttk.Entry(controls, textvariable=self.pp_vars[key])
                self.pp_qty_button = ttk.Button(controls, text="Zmień zużycie surowca…",
                                               command=self._toggle_pp_quantity)
                self._pp_qty_expanded = False
                self.pp_qty_entry.pack(side="left", fill="x", expand=True)
            else:
                ttk.Entry(form, textvariable=self.pp_vars[key], state="readonly" if key == "sr_jednostka" else "normal").grid(row=row, column=1, sticky="ew", padx=4, pady=2)
            help_button = self._help(form, row, help_text)
            if key == "sr_ilosc":
                self.pp_qty_help = help_button
        ttk.Label(form, text="Operacje").grid(row=4, column=0, sticky="nw", padx=4, pady=2)
        from planista_operations_grid import OperationsGrid
        self.pp_operation_grid = OperationsGrid(form, single_column=True)
        self.pp_operation_grid.set_choices(self.pp_ops)
        self.pp_operation_grid.grid(row=5, column=0, columnspan=3, sticky="nsew", padx=4, pady=2)
        self._help(form, 4, HELP["ops"])
        def add_sized_to_card():
            from planista_operations_runtime import _add_sized_dialog

            cursor = self.pp_operation_grid.active_label()
            kind = "Gwintowanie" if cursor.casefold().startswith("gwintowanie") else "Wiercenie"

            def add(label):
                # An optional per-card operation; do not modify the global dictionary.
                base = label.partition(" (")[0].casefold()
                current = [name for name in self.pp_operation_grid.selected() if name.casefold() != base]
                if label.casefold() not in {item.casefold() for item in current}:
                    current.append(label)
                self._refresh_pp_operations(current)
                self.pp_operation_grid.reveal(label)

            _add_sized_dialog(form, add, kind=kind)

        if hasattr(self, "_refresh_pp_operations"):
            ttk.Button(form, text="Dodaj operację z wymiarem…", command=add_sized_to_card).grid(
                row=4, column=1, sticky="w", padx=4, pady=2,
            )
        ttk.Label(form, text="Norma strat [%]").grid(row=6, column=0, sticky="w", padx=4, pady=2)
        ttk.Entry(form, textvariable=self.pp_vars["norma_strat"]).grid(row=6, column=1, sticky="ew", padx=4, pady=2)
        self._help(form, 6, HELP["loss"])
        ttk.Label(form, text="ID techniczne").grid(row=7, column=0, sticky="w", padx=4, pady=2)
        ttk.Entry(form, textvariable=self.pp_vars["kod"], state="readonly").grid(row=7, column=1, sticky="ew", padx=4, pady=2)
        self._help(form, 7, HELP["semi_code"])
        self.pp_photo = CatalogPhoto(form, self.model.data_dir, semi=True)
        self.pp_photo.grid(row=8, column=0, columnspan=3, sticky="ew", padx=4, pady=4)
        form.columnconfigure(1, weight=1)
        self.pp_draft = CatalogDraft(save_button, self._snapshot_semiproduct, self.pp_photo)
        self.pp_draft.watch(
            self.pp_vars["nazwa"], self.pp_vars["sr_ilosc"],
            self.pp_vars["norma_strat"], self.pp_raw_choice,
        )
        self.pp_operation_grid.bind("<<OperationsChanged>>", self.pp_draft.refresh, add="+")
        self._register_catalog_layout("semi", parent, self.tree_pp, form, grow_row=5)
        self._new_polprodukt()

    def _snapshot_semiproduct(self):
        return (
            *(self.pp_vars[key].get().strip() for key in ("nazwa", "sr_ilosc", "norma_strat")),
            self.pp_raw_choice.get().strip(),
            tuple(self.pp_operation_grid.selected()),
        )

    def _new_polprodukt(self) -> None:
        if not hasattr(self, "pp_vars"):
            return
        self.pp_photo.load_record({})
        self.tree_pp.selection_remove(*self.tree_pp.selection())
        for var in self.pp_vars.values():
            var.set("")
        self.pp_vars["kod"].set(_next_code(self.model.polprodukty.keys(), "POL"))
        self.pp_vars["norma_strat"].set("0")
        self.pp_raw_choice.set("")
        self.pp_operation_grid.set_selection(())
        self._pp_qty_expanded = False
        self._update_pp_quantity_label()
        self.pp_draft.mark_clean()

    @staticmethod
    def _pp_unit_family(unit) -> str:
        value = str(unit or "").strip().casefold().rstrip(".")
        if value in {"szt", "sztuka", "sztuki", "sztuk"}:
            return "szt"
        if value in {"oczko", "oczka", "oczek"}:
            return "oczka"
        return value

    def _update_pp_quantity_label(self, rec: dict | None = None) -> None:
        if not hasattr(self, "pp_qty_label"):
            return
        if rec is None:
            item_id = self._raw_display_to_id.get(self.pp_raw_choice.get().strip())
            rec = self._raw_by_id.get(item_id, {}) if item_id else {}
        unit = self._pp_unit_family(
            rec.get("jednostka") or rec.get("unit") or self.pp_vars["sr_jednostka"].get()
        )
        self.pp_qty_label.configure(
            text="Sztuki surowca na 1 półprodukt" if unit == "szt"
            else "Ilość oczek" if unit == "oczka"
            else "Ilość surowca na szt. (długość 1 sztuki)"
        )

        if not hasattr(self, "pp_qty_button"):
            return
        pieces = unit == "szt"
        visible = not pieces or self._pp_qty_expanded
        if visible:
            self.pp_qty_label.grid()
            self.pp_qty_help.grid()
            if not self.pp_qty_entry.winfo_manager():
                opts = {"before": self.pp_qty_button} if self.pp_qty_button.winfo_manager() else {}
                self.pp_qty_entry.pack(side="left", fill="x", expand=True, **opts)
        else:
            self.pp_qty_label.grid_remove()
            self.pp_qty_help.grid_remove()
            self.pp_qty_entry.pack_forget()
        if pieces:
            self.pp_qty_button.configure(text="Schowaj" if visible else "Zmień zużycie surowca…")
            if not self.pp_qty_button.winfo_manager():
                self.pp_qty_button.pack(side="left", padx=(4, 0) if visible else 0)
        else:
            self.pp_qty_button.pack_forget()

    def _toggle_pp_quantity(self) -> None:
        self._pp_qty_expanded = not self._pp_qty_expanded
        self._update_pp_quantity_label()
        if self._pp_qty_expanded:
            self.pp_qty_entry.focus_set()

    def _on_raw_selected(self, _event=None) -> None:
        item_id = self._raw_display_to_id.get(self.pp_raw_choice.get().strip())
        if not item_id:
            return
        rec = self._raw_by_id.get(item_id, {})
        old_family = self._pp_unit_family(self.pp_vars["sr_jednostka"].get())
        unit = rec.get("jednostka") or rec.get("unit") or "mm"
        family = self._pp_unit_family(unit)
        qty_var = self.pp_vars["sr_ilosc"]
        changed_raw = self.pp_vars["sr_kod"].get() != item_id
        if changed_raw:
            self._pp_qty_expanded = False
        # Never reinterpret an amount for a different unit or piece material.
        if (old_family and old_family != family) or (family == "szt" and changed_raw):
            qty_var.set("")
        if family == "szt" and not qty_var.get().strip():
            code = self.pp_vars["kod"].get().strip()
            saved_raw = (self.model.polprodukty.get(code) or {}).get("surowiec") or {}
            qty_var.set(self._pp_saved_quantity_text(saved_raw) if saved_raw.get("kod") == item_id else "1")
        self.pp_vars["sr_kod"].set(item_id)
        self.pp_vars["sr_jednostka"].set(_raw_unit_display(unit))
        self._update_pp_quantity_label(rec)

    @staticmethod
    def _pp_saved_quantity_text(raw: dict) -> str:
        qty = _num(raw.get("ilosc_na_szt", 0))
        return str(int(qty)) if qty.is_integer() else str(qty)

    def _resolve_raw_id(self) -> str:
        display = self.pp_raw_choice.get().strip()
        item_id = self._raw_display_to_id.get(display)
        if item_id:
            return item_id
        direct = self.pp_vars["sr_kod"].get().strip()
        return direct if direct in self._raw_by_id else ""

    def _on_pp_select(self, _event=None) -> None:
        sel = self.tree_pp.selection()
        if not sel:
            return
        code = str(self.tree_pp.item(sel[0], "values")[-1])
        rec = self.model.polprodukty.get(code, {})
        self.pp_photo.load_record(rec)
        raw = rec.get("surowiec") if isinstance(rec.get("surowiec"), dict) else {}
        self.pp_vars["kod"].set(code)
        self.pp_vars["nazwa"].set(rec.get("nazwa", ""))
        raw_id = str(raw.get("kod") or "")
        self.pp_vars["sr_kod"].set(raw_id)
        self.pp_raw_choice.set(self._raw_id_to_display.get(raw_id, raw_id))
        self.pp_vars["sr_ilosc"].set(self._pp_saved_quantity_text(raw))
        current_raw = self._raw_by_id.get(raw_id, {})
        self.pp_vars["sr_jednostka"].set(_raw_unit_display(
            current_raw.get("jednostka") or current_raw.get("unit") or raw.get("jednostka", "")
        ))
        self._pp_qty_expanded = False
        self._update_pp_quantity_label(current_raw)
        self.pp_vars["norma_strat"].set(_fmt_num(rec.get("norma_strat_procent", 0)))
        self.pp_operation_grid.set_selection(rec.get("czynnosci", []) or [])
        self.pp_draft.mark_clean(code)

    def _save_polprodukt(self) -> None:
        self._refresh_raw_selector()
        code = self.pp_vars["kod"].get().strip() or _next_code(self.model.polprodukty.keys(), "POL")
        name = self.pp_vars["nazwa"].get().strip()
        raw_id = self._resolve_raw_id()
        if raw_id and raw_id != self.pp_vars["sr_kod"].get().strip():
            self._on_raw_selected()
        raw_rec = self._raw_by_id.get(raw_id, {})
        unit = str(raw_rec.get("jednostka") or raw_rec.get("unit") or "mm")
        qty_text = self.pp_vars["sr_ilosc"].get().strip()
        if not qty_text and self._pp_unit_family(unit) == "szt":
            saved_raw = (self.model.polprodukty.get(code) or {}).get("surowiec") or {}
            # Blank means keep the existing amount, or use one for a new relation.
            qty_text = self._pp_saved_quantity_text(saved_raw) if saved_raw.get("kod") == raw_id else "1"
        qty = _num(qty_text)
        if not name or not raw_id or not isfinite(qty) or qty <= 0:
            _msg_error(self, "Półprodukty", "Wymagane: nazwa półproduktu, istniejący surowiec i ilość większa od zera.")
            return
        rec = {
            "kod": code, "nazwa": name,
            "surowiec": {"kod": raw_id, "ilosc_na_szt": qty, "jednostka": unit},
            "czynnosci": self.pp_operation_grid.selected(),
            "norma_strat_procent": max(0, _num(self.pp_vars["norma_strat"].get())),
        }
        if not self.pp_photo.save_with(
            rec, code, self.model.add_or_update_polprodukt, self.model.polprodukty.get(code, {}),
        ):
            return
        self._load_polprodukty()
        self._refresh_semi_selector()
        self._new_polprodukt()

    def _delete_polprodukt(self) -> None:
        code = self.pp_vars["kod"].get().strip()
        if code and code in self.model.polprodukty and messagebox.askyesno("Potwierdź", f"Usunąć półprodukt '{self.model.polprodukty[code].get('nazwa') or code}'?", parent=self):
            self.model.delete_polprodukt(code)
            self._load_polprodukty()
            self._refresh_semi_selector()
            self._new_polprodukt()

    @staticmethod
    def _semi_measure(rec: dict) -> str:
        raw = rec.get("surowiec") if isinstance(rec.get("surowiec"), dict) else {}
        qty = _num(raw.get("ilosc_na_szt", 0))
        if qty <= 0:
            return ""
        unit = _raw_unit_display(raw.get("jednostka") or "mm")
        return f"{_fmt_num(qty)} {unit}".strip()

    def _semi_measure_for_display(self, rec: dict) -> str:
        raw = rec.get("surowiec") if isinstance(rec.get("surowiec"), dict) else {}
        qty = _num(raw.get("ilosc_na_szt", 0))
        if qty <= 0:
            return ""
        raw_id = str(raw.get("kod") or raw.get("id") or "").strip()
        current_raw = self._raw_by_id.get(raw_id, {}) if raw_id else {}
        unit = _raw_unit_display(
            current_raw.get("jednostka")
            or current_raw.get("unit")
            or raw.get("jednostka")
            or "mm"
        )
        return f"{_fmt_num(qty)} {unit}".strip()

    def _semi_display(self, code: str, rec: dict) -> str:
        name = str(rec.get("nazwa") or code).strip()
        measure = self._semi_measure_for_display(rec)
        label = f"{name} — {measure}" if measure else name
        return f"{label}  [{code}]"

    def _refresh_semi_selector(self) -> None:
        self._semi_display_to_id.clear()
        self._semi_id_to_display.clear()
        values = []
        unassigned_only = (
            bool(self.pr_semi_unassigned_only.get())
            if hasattr(self, "pr_semi_unassigned_only")
            else False
        )
        current_symbol = (
            self.pr_vars["symbol"].get().strip()
            if hasattr(self, "pr_vars") and "symbol" in self.pr_vars
            else ""
        )
        assigned_codes = _assigned_semiproduct_codes(
            self.model.produkty,
            current_symbol=current_symbol,
            current_rows=self._product_bom_rows,
        )
        for code, rec in sorted(
            self.model.polprodukty.items(),
            key=lambda pair: (str(pair[1].get("nazwa", "")).casefold(), self._semi_measure_for_display(pair[1]), pair[0]),
        ):
            if not _semi_available_for_product(
                code,
                unassigned_only=unassigned_only,
                assigned_codes=assigned_codes,
            ):
                continue
            display = self._semi_display(code, rec)
            values.append(display)
            self._semi_display_to_id[display] = code
            self._semi_id_to_display[code] = display
        if hasattr(self, "pr_semi_combo"):
            current = self.pr_semi_choice.get().strip() if hasattr(self, "pr_semi_choice") else ""
            self.pr_semi_combo.set_values(values)
            if unassigned_only and current and current not in self._semi_display_to_id:
                self.pr_semi_choice.set("")

        if hasattr(self, "pr_semi_filter_hint"):
            if not self.model.polprodukty:
                hint = "Brak półproduktów w katalogu."
            elif unassigned_only and not values:
                hint = "Brak nieprzypisanych półproduktów."
            else:
                hint = "(nieużyte jeszcze w żadnym produkcie)"
            self.pr_semi_filter_hint.configure(text=hint)
            if unassigned_only and not values and self.model.polprodukty:
                self.pr_semi_show_all.pack(side="left", padx=(6, 0))
            else:
                self.pr_semi_show_all.pack_forget()

    def _show_all_semi_choices(self) -> None:
        self.pr_semi_unassigned_only.set(False)
        self._refresh_semi_selector()
        self.pr_semi_combo.focus_set()
        self.pr_semi_combo.open_choices()

    def _build_produkty(self, parent) -> None:
        bar = ttk.Frame(parent)
        bar.pack(fill="x", padx=6, pady=4)
        ttk.Button(bar, text="Nowy", command=lambda: self._start_catalog_card(self.pr_draft, self._new_produkt)).pack(side="left")
        save_button = ttk.Button(bar, text="Zapisz produkt", command=self._save_produkt)
        save_button.pack(side="right", padx=4)
        ttk.Button(bar, text="Usuń", command=self._delete_produkt).pack(side="right", padx=4)

        filters = ttk.Frame(parent)
        filters.pack(fill="x", padx=6, pady=(0, 4))
        self.pr_search_var = tk.StringVar()
        self.pr_unassigned_only = tk.BooleanVar(value=False)
        ttk.Label(filters, text="Szukaj:").pack(side="left")
        search_entry = ttk.Entry(filters, textvariable=self.pr_search_var, width=34)
        search_entry.pack(side="left", padx=(6, 12))
        ttk.Checkbutton(
            filters,
            text="Tylko nieprzypisane",
            variable=self.pr_unassigned_only,
            command=self._load_produkty,
        ).pack(side="left")
        ttk.Label(
            filters,
            text="(bez przypisanych półproduktów)",
        ).pack(side="left", padx=(4, 0))
        self.pr_search_var.trace_add("write", lambda *_: self._load_produkty())

        self.tree_pr = ttk.Treeview(parent, columns=("symbol", "nazwa", "sklad"), show="headings", height=9)
        for key, label, width in (("symbol", "Oznaczenie", 150), ("nazwa", "Nazwa produktu", 240), ("sklad", "Skład", 420)):
            self.tree_pr.heading(key, text=label)
            self.tree_pr.column(key, width=width, anchor="w")
        self.tree_pr.tag_configure("missing_bom", foreground="#e59b32")
        self.tree_pr.pack(fill="both", expand=True, padx=6, pady=4)
        self.tree_pr.bind(
            "<<TreeviewSelect>>", lambda event: self._select_catalog_card(
                self.tree_pr, self.pr_draft, 0, self._on_pr_select, event,
            ),
        )

        form = ttk.LabelFrame(parent, text="Karta produktu", padding=8)
        form.pack(fill="x", padx=6, pady=(2, 6))
        self.pr_vars = {"symbol": tk.StringVar(), "nazwa": tk.StringVar()}
        ttk.Label(form, text="Oznaczenie produktu").grid(row=0, column=0, sticky="w", padx=4, pady=2)
        self.pr_symbol_entry = ttk.Entry(form, textvariable=self.pr_vars["symbol"], width=26)
        self.pr_symbol_entry.grid(row=0, column=1, sticky="w", padx=4, pady=2)
        self._help(form, 0, HELP["product_code"] + " Zapisany produkt zachowuje oznaczenie.")
        ttk.Label(form, text="Nazwa").grid(row=1, column=0, sticky="w", padx=4, pady=2)
        ttk.Entry(form, textvariable=self.pr_vars["nazwa"], width=54).grid(
            row=1, column=1, sticky="w", padx=4, pady=2,
        )
        self._help(form, 1, HELP["product_name"])

        self.pr_photo = CatalogPhoto(form, self.model.data_dir)

        # Na szerokim ekranie zdjęcie i metryka mieszczą się po prawej,
        # w wąskim oknie wracają pod podstawowe pola.
        def layout_product_header(width):
            identity_width = sum(form.grid_bbox(col, 1)[2] for col in range(3))
            details = getattr(self, "pr_version_fields", None)
            details_width = details.winfo_reqwidth() if details is not None else 0
            media_width = self.pr_photo.winfo_reqwidth()
            compact = (self._catalog_layouts.get("product", {}).get("side_by_side", False)
                       or width < max(400, identity_width) + max(details_width, media_width) + 32)
            if compact:
                if details is not None:
                    details.grid(row=2, column=0, columnspan=4, sticky="w", padx=4, pady=1)
                self.pr_photo.grid(row=3, column=0, columnspan=4, sticky="w", padx=4, pady=(2, 4))
            else:
                if details is not None:
                    details.grid(row=0, column=3, columnspan=1, sticky="w", padx=(16, 4), pady=1)
                self.pr_photo.grid(row=1, column=3, columnspan=1, sticky="w", padx=(16, 4), pady=2)

        self.pr_layout_header = layout_product_header
        self.pr_photo.grid(row=3, column=0, columnspan=4, sticky="w", padx=4, pady=(2, 4))
        form.bind("<Configure>", lambda event: layout_product_header(event.width), add="+")
        self.pr_draft = CatalogDraft(save_button, self._snapshot_product, self.pr_photo)
        self.pr_draft.watch(*self.pr_vars.values())
        bom_box = ttk.LabelFrame(form, text="Półprodukty w produkcie", padding=6)
        bom_box.grid(row=4, column=0, columnspan=4, sticky="nsew", padx=4, pady=(2, 0))
        self.pr_semi_choice = tk.StringVar()
        self.pr_semi_qty = tk.StringVar(value="1")
        self.pr_semi_unassigned_only = tk.BooleanVar(value=True)
        self.pr_semi_combo = SearchableCombobox(bom_box, textvariable=self.pr_semi_choice, state="normal", open_on_click=True)
        self.pr_semi_combo.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        ttk.Entry(bom_box, textvariable=self.pr_semi_qty, width=8).grid(row=0, column=1, padx=(0, 6))
        ttk.Button(bom_box, text="Dodaj / zmień", command=self._add_bom_row).grid(row=0, column=2, padx=(0, 6))
        row_actions = ttk.Frame(bom_box)
        row_actions.grid(row=0, column=3, sticky="e")
        self.pr_bom_edit_qty = ttk.Button(
            row_actions, text="Zmień ilość…", command=self._edit_bom_qty, state="disabled",
        )
        self.pr_bom_edit_qty.pack(side="left", padx=(0, 6))
        self.pr_bom_open_card = ttk.Button(
            row_actions, text="Otwórz kartę", command=self._open_selected_bom_card, state="disabled",
        )
        self.pr_bom_open_card.pack(side="left", padx=(0, 6))
        ttk.Button(row_actions, text="Usuń ze składu", command=self._remove_bom_row).pack(side="left")
        picker_filter = ttk.Frame(bom_box)
        picker_filter.grid(row=1, column=0, columnspan=4, sticky="w", pady=(2, 0))
        ttk.Checkbutton(
            picker_filter,
            text="Tylko nieprzypisane",
            variable=self.pr_semi_unassigned_only,
            command=self._refresh_semi_selector,
        ).pack(side="left")
        self.pr_semi_filter_hint = ttk.Label(picker_filter, text="(nieużyte jeszcze w żadnym produkcie)")
        self.pr_semi_filter_hint.pack(side="left", padx=(5, 0))
        self.pr_semi_show_all = ttk.Button(
            picker_filter, text="Pokaż wszystkie", command=self._show_all_semi_choices,
        )
        self.pr_bom_tree = ttk.Treeview(bom_box, columns=("nazwa", "wymiar", "ilosc", "id"), show="headings", height=5, selectmode="browse")
        self.pr_bom_tree.heading("nazwa", text="Półprodukt")
        self.pr_bom_tree.heading("wymiar", text="Długość / surowiec na 1 szt.")
        self.pr_bom_tree.heading("ilosc", text="Ilość na produkt")
        self.pr_bom_tree.heading("id", text="ID")
        self.pr_bom_tree.column("nazwa", width=260)
        self.pr_bom_tree.column("wymiar", width=220)
        self.pr_bom_tree.column("ilosc", width=120)
        self.pr_bom_tree.column("id", width=100)
        self.pr_bom_tree.grid(row=2, column=0, columnspan=4, sticky="nsew", pady=(6, 0))
        bom_scroll = ttk.Scrollbar(bom_box, orient="vertical", command=self.pr_bom_tree.yview)
        bom_scroll.grid(row=2, column=4, sticky="ns", pady=(6, 0))
        self.pr_bom_tree.configure(yscrollcommand=bom_scroll.set)
        self.pr_bom_tree.bind("<<TreeviewSelect>>", lambda _event: self._update_bom_qty_button(), add="+")
        self.pr_bom_tree.bind("<Double-1>", self._edit_bom_qty_cell, add="+")
        bom_box.columnconfigure(0, weight=1)
        bom_box.rowconfigure(2, weight=1)
        form.columnconfigure(3, weight=1)
        self._register_catalog_layout("product", parent, self.tree_pr, form, grow_row=4)
        self._refresh_semi_selector()

    def _snapshot_product(self):
        return (
            tuple((key, var.get().strip()) for key, var in self.pr_vars.items()),
            tuple((row["kod"], row["ilosc_na_sztuke"]) for row in self._product_bom_rows),
        )

    def _new_produkt(self) -> None:
        if not hasattr(self, "pr_vars"):
            return
        self.pr_photo.load_record({})
        self.tree_pr.selection_remove(*self.tree_pr.selection())
        self.pr_symbol_entry.state(["!readonly"])
        self.pr_vars["symbol"].set("")
        self.pr_vars["nazwa"].set("")
        self._product_bom_rows = []
        self._render_bom_rows()
        self.pr_semi_choice.set("")
        self.pr_semi_qty.set("1")
        self._refresh_semi_selector()
        self.pr_draft.mark_clean()

    def _add_bom_row(self) -> None:
        code = self._semi_display_to_id.get(self.pr_semi_choice.get().strip())
        qty = _num(self.pr_semi_qty.get())
        if not code or code not in self.model.polprodukty or not isfinite(qty) or qty <= 0:
            _msg_error(self, "Produkty", "Wybierz półprodukt i podaj ilość większą od zera.")
            return
        updated = False
        for row in self._product_bom_rows:
            if row["kod"] == code:
                row["ilosc_na_sztuke"] = qty
                updated = True
                break
        if not updated:
            self._product_bom_rows.append({"typ": "polprodukt", "kod": code, "ilosc_na_sztuke": qty})
        self._render_bom_rows()
        self.pr_semi_choice.set("")
        self._refresh_semi_selector()

    def _update_bom_qty_button(self) -> None:
        state = "normal" if self.pr_bom_tree.selection() else "disabled"
        self.pr_bom_edit_qty.configure(state=state)
        self.pr_bom_open_card.configure(state=state)

    def _open_selected_bom_card(self):
        tree = self.pr_bom_tree
        selected = tree.selection()
        if len(selected) != 1:
            return
        code = str(tree.item(selected[0], "values")[-1])
        open_in_planista = getattr(self.master, "_wm_open_semiproduct", None)
        if callable(open_in_planista):
            open_in_planista(code)
        elif self.open_semiproduct_card(code):
            self.nb.select(self.tree_pp.master)

    def open_semiproduct_card(self, code):
        """Open an existing editable card by its technical ID, not display name."""
        tree = self.tree_pp
        iid = next((row for row in tree.get_children() if str(tree.item(row, "values")[-1]) == code), "")
        if not iid:
            messagebox.showwarning("Półprodukty", f"Półprodukt {code} nie jest już dostępny w kartotece.", parent=self)
            return False
        same_draft = self.pp_draft.pending and self.pp_draft.identity == code
        if self.pp_draft.pending and not same_draft and not self.pp_draft.confirm_discard():
            return False
        tree.selection_set(iid)
        tree.focus(iid)
        tree.see(iid)
        if not same_draft:
            self._on_pp_select()
        return True

    def _edit_bom_qty_cell(self, event):
        tree = self.pr_bom_tree
        if tree.identify_region(event.x, event.y) != "cell":
            return None
        column = tree.identify_column(event.x)
        iid = tree.identify_row(event.y)
        if iid and column:
            column_id = tree.column(column, "id")
            if column_id in {"ilosc", "nazwa"}:
                tree.selection_set(iid)
                if column_id == "ilosc":
                    self._edit_bom_qty()
                else:
                    self._open_selected_bom_card()
                return "break"
        return None

    def _edit_bom_qty(self) -> None:
        tree = self.pr_bom_tree
        selected = tree.selection()
        if len(selected) != 1:
            return
        index = tree.index(selected[0])
        if not 0 <= index < len(self._product_bom_rows):
            return
        row = self._product_bom_rows[index]
        values = tree.item(selected[0], "values")
        entered = simpledialog.askstring(
            "Zmień ilość półproduktu",
            f"{values[0]} [{row['kod']}]\nIlość na jeden produkt:",
            initialvalue=str(row["ilosc_na_sztuke"]), parent=self,
        )
        if entered is None:
            return
        qty = _num(entered)
        if not isfinite(qty) or qty <= 0:
            _msg_error(self, "Produkty", "Podaj ilość większą od zera.")
            return
        if not 0 <= index < len(self._product_bom_rows) or self._product_bom_rows[index] is not row:
            return
        if qty == row["ilosc_na_sztuke"]:
            return
        row["ilosc_na_sztuke"] = qty
        self._render_bom_rows()
        iid = tree.get_children()[index]
        tree.selection_set(iid)
        tree.focus(iid)
        tree.see(iid)
        self._update_bom_qty_button()

    def _remove_bom_row(self) -> None:
        sel = self.pr_bom_tree.selection()
        if not sel:
            return
        code = str(self.pr_bom_tree.item(sel[0], "values")[-1])
        self._product_bom_rows = [row for row in self._product_bom_rows if row.get("kod") != code]
        self._render_bom_rows()
        self._refresh_semi_selector()

    def _render_bom_rows(self) -> None:
        if not hasattr(self, "pr_bom_tree"):
            return
        self.pr_bom_tree.delete(*self.pr_bom_tree.get_children())
        for row in self._product_bom_rows:
            code = str(row.get("kod") or "")
            rec = self.model.polprodukty.get(code, {})
            name = rec.get("nazwa") or code
            measure = self._semi_measure_for_display(rec)
            self.pr_bom_tree.insert("", "end", values=(name, measure, _fmt_num(row.get("ilosc_na_sztuke", 1)), code))
        self.pr_draft.refresh()
        self._update_bom_qty_button()

    def _on_pr_select(self, _event=None) -> None:
        sel = self.tree_pr.selection()
        if not sel:
            return
        symbol = str(self.tree_pr.item(sel[0], "values")[0])
        rec = self.model.produkty.get(symbol, {})
        self.pr_photo.load_record(rec)
        self.pr_vars["symbol"].set(symbol)
        self.pr_vars["nazwa"].set(rec.get("nazwa", ""))
        self._product_bom_rows = _product_bom(rec)
        self._render_bom_rows()
        self.pr_semi_choice.set("")
        self._refresh_semi_selector()
        self.pr_symbol_entry.state(["readonly"])
        self.pr_draft.mark_clean(symbol)

    def _product_save_identity_ok(self, symbol: str) -> bool:
        """Zapis karty ma zmieniać tylko wczytany produkt lub utworzyć jawnie nowy."""
        original = self.pr_draft.identity
        if original and symbol != original:
            _msg_error(self, "Produkty", "Nie można zmienić oznaczenia zapisanej karty. "
                       f"Przywrócono {original}; pozostałe zmiany nie zostały zapisane.")
            self.pr_vars["symbol"].set(original)
            return False
        if not original and any(
            str(existing).strip().casefold() == symbol.casefold()
            for existing in self.model.produkty
        ):
            _msg_error(self, "Produkty", "Produkt o tym oznaczeniu już istnieje. "
                       "Aby go edytować, wybierz jego kartę z listy.")
            return False
        return True

    def _save_produkt(self) -> None:
        symbol = self.pr_vars["symbol"].get().strip()
        name = self.pr_vars["nazwa"].get().strip()
        if not symbol or not name:
            _msg_error(self, "Produkty", "Wymagane pola: oznaczenie produktu i nazwa.")
            return
        if not self._product_save_identity_ok(symbol):
            return
        rec = {"symbol": symbol, "nazwa": name, "BOM": [dict(row) for row in self._product_bom_rows]}
        if not self.pr_photo.save_with(
            rec, symbol, self.model.add_or_update_produkt, self.model.produkty.get(symbol, {}),
        ):
            return
        self._load_produkty()
        self._new_produkt()

    def _delete_produkt(self) -> None:
        symbol = self.pr_vars["symbol"].get().strip()
        if symbol and symbol in self.model.produkty and messagebox.askyesno("Potwierdź", f"Usunąć produkt '{self.model.produkty[symbol].get('nazwa') or symbol}'?", parent=self):
            self.model.delete_produkt(symbol)
            self._load_produkty()
            self._new_produkt()

    # Zachowana dla zgodności ze starszymi testami/importami.
    def _parse_bom(self, text: str) -> list:
        out = []
        for chunk in [part.strip() for part in str(text).split("|") if part.strip()]:
            item = {}
            for part in [part.strip() for part in chunk.split(";") if part.strip()]:
                if "=" in part:
                    key, value = part.split("=", 1)
                    item[key.strip()] = value.strip()
            if not item.get("kod"):
                continue
            qty = _num(item.get("ilosc") or item.get("ilosc_na_sztuke") or 1, 1)
            out.append({"typ": "polprodukt", "kod": item["kod"], "ilosc_na_sztuke": qty})
        return out

    def _load_all(self) -> None:
        self._load_surowce()
        self._refresh_raw_selector()
        self._load_polprodukty()
        self._refresh_semi_selector()
        self._load_produkty()

    def _load_surowce(self) -> None:
        self.tree_sr.delete(*self.tree_sr.get_children())
        for code, rec in sorted(self.model.surowce.items(), key=lambda pair: str(pair[1].get("nazwa", "")).casefold()):
            bars = rec.get("liczba_sztang", "")
            length = rec.get("dlugosc_sztangi_mm", rec.get("dlugosc", ""))
            total = _num(rec.get("stan", 0))
            pieces_and_meters = _raw_piece_meter_text(bars, total)
            self.tree_sr.insert(
                "",
                "end",
                values=(
                    rec.get("nazwa", ""),
                    rec.get("rodzaj", ""),
                    rec.get("rozmiar", ""),
                    pieces_and_meters,
                    _fmt_num(length),
                    f"{_fmt_num(total)} mm",
                    code,
                ),
            )

    def _load_polprodukty(self) -> None:
        self.tree_pp.delete(*self.tree_pp.get_children())
        for code, rec in sorted(self.model.polprodukty.items(), key=lambda pair: str(pair[1].get("nazwa", "")).casefold()):
            raw = rec.get("surowiec") if isinstance(rec.get("surowiec"), dict) else {}
            raw_id = str(raw.get("kod") or "")
            raw_name = self._raw_by_id.get(raw_id, {}).get("nazwa") or raw_id
            self.tree_pp.insert("", "end", values=(rec.get("nazwa", ""), raw_name, _fmt_num(raw.get("ilosc_na_szt", 0)), _raw_unit_display(raw.get("jednostka", "")), ", ".join(rec.get("czynnosci", []) or []), code))

    def _load_produkty(self) -> None:
        if not hasattr(self, "tree_pr"):
            return
        self.tree_pr.delete(*self.tree_pr.get_children())
        query = self.pr_search_var.get() if hasattr(self, "pr_search_var") else ""
        unassigned_only = (
            bool(self.pr_unassigned_only.get())
            if hasattr(self, "pr_unassigned_only")
            else False
        )
        for symbol, rec in sorted(
            self.model.produkty.items(),
            key=lambda pair: str(pair[1].get("nazwa", "")).casefold(),
        ):
            if not _product_matches_filter(
                symbol,
                rec,
                query=query,
                unassigned_only=unassigned_only,
                polprodukty=self.model.polprodukty,
            ):
                continue
            parts = []
            for item in _product_bom(rec):
                code = item["kod"]
                semi = self.model.polprodukty.get(code, {})
                name = semi.get("nazwa") or code
                measure = self._semi_measure_for_display(semi)
                label = f"{name} — {measure}" if measure else name
                parts.append(f"{label} ×{_fmt_num(item.get('ilosc_na_sztuke', 1))}")
            self.tree_pr.insert("", "end", values=(symbol, rec.get("nazwa", ""), ", ".join(parts) if parts else "⚠ Brak półproduktów (BOM)"), tags=() if parts else ("missing_bom",))


def make_window(root: tk.Misc) -> ttk.Frame:
    return MagazynBOM(root)


if __name__ == "__main__":  # pragma: no cover
    root = tk.Tk()
    ensure_theme_applied(root)
    root.title("Kartoteki produkcyjne")
    MagazynBOM(root).pack(fill="both", expand=True)
    root.mainloop()
