# Plik: gui_magazyn.py
# version: 1.8.1
# Zmiany 1.8.1:
# - Duże stany są wyświetlane bez notacji naukowej.
# - Nazwa w tabeli nie powiela wymiaru z osobnej kolumny Rozmiar.
# - Lokalizację zastąpiono liczbą dostępnych sztang; dodano długość sztangi.
# Zmiany 1.8.0:
# - Podział widoku Magazynu na sekcje: Surowce / Półprodukty / Produkty.
# - Tabela pokazuje osobno: Stan, Zarezerwowane, Dostępne, Jednostkę i Lokalizację.
# - Widok korzysta ze wspólnego loadera Magazynu z dołączeniem surowców i półproduktów.
# - Brak zmian w mechanice rezerwacji i zapisu stanów.
# Zmiany 1.7.0:
# - Integracja z kreatorem zleceń (`open_order_creator`) zamiast lokalnego dialogu zamówień.
# - Usunięto zależność od `gui_magazyn_order` (stary kreator zamówień).
# Zmiany 1.6.0:
# - Dodano filtry nad tabelą:
#   * Combobox "Typ" (wartości dynamiczne z danych)
#   * Pole "Szukaj" (filtrowanie po Nazwa/Rozmiar, case-insensitive, substring)
# - Brak zmian w IO/strukturze danych; widok 6 kolumn zostaje:
#   ID | Typ | Rozmiar | Nazwa | Stan | Tech. zadania
#
# Zmiany 1.5.x:
# - Tryb osadzony (embed): open_panel_magazyn renderuje widok w panelu (bez Toplevel).
# - open_window pozostaje (Toplevel) dla zgodności.
#
# Zasada: minimalne modyfikacje, bez naruszania istniejących API.

import json
import math
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import tkinter as tk
from tkinter import messagebox, ttk

from core.settings_manager import Settings
from gui_magazyn_autobind import (
    ensure_magazyn_kreator_binding,
    register_magazyn_widgets,
)
from rc1_magazyn_fix import _open_selected_pz, ensure_magazyn_toolbar_once
from gui_magazyn_kreator_bind import invoke_creator_from_magazyn

try:
    import magazyn_io  # type: ignore[attr-defined]

    HAVE_MAG_IO = True
except Exception:  # pragma: no cover - optional dependency
    magazyn_io = None
    HAVE_MAG_IO = False

from config.paths import get_path
from gui_magazyn_bridge import refresh_inventory
from wm_log import dbg as wm_dbg, err as wm_err

from ui_theme import apply_theme_safe as apply_theme

import logika_magazyn as LM
from gui_magazyn_edit import open_edit_dialog
from gui_magazyn_stock_adjustment import open_stock_adjustment_dialog
from gui_magazyn_rezerwacje import (
    open_rezerwuj_dialog,
    open_zwolnij_rezerwacje_dialog,
)

try:
    from gui_orders import open_orders_window
except Exception as _e:
    open_orders_window = None
    print(
        "[ERROR][ORDERS] Nie można zaimportować gui_orders.open_orders_window – przycisk będzie nieaktywny."
    )

from logika_zakupy import auto_order_missing

COLUMNS = (
    "id",
    "nazwa",
    "rozmiar",
    "stan",
    "rezerwacje",
    "dostepne",
    "sztangi_dostepne",
    "dl_sztangi",
    "jednostka",
    "typ",
    "sekcja",
)

_FORECAST_BAR_WIDTH = 360
_FORECAST_BAR_HEIGHT = 30
_AUTO_REFRESH_MS = 2000


def _stock_files_revision():
    """Sprawdź metadane plików, bez odczytu JSON ani przeładowywania tabeli."""
    warehouse = Path(LM._warehouse_path())
    paths = (
        warehouse, Path(LM._surowce_path()), Path(LM._polprodukty_path()),
        warehouse.with_name("stany.json"), warehouse.with_name("przyjecia.json"),
        warehouse.with_name("magazyn_history.json"),
    )
    revision = []
    for path in paths:
        try:
            info = path.stat()
        except OSError:
            revision.append((path, None))
        else:
            revision.append((path, info.st_mtime_ns, info.st_size, info.st_ino))
    return tuple(revision)


WAREHOUSE_SECTIONS = ("(wszystkie)", "Surowce", "Półprodukty", "Produkty")


def _warehouse_section(item: dict) -> str:
    """Mapuje istniejące typy Magazynu na trzy sekcje robocze UI."""
    raw = str(
        item.get("typ")
        or item.get("type")
        or item.get("rodzaj")
        or ""
    ).strip().lower()
    normalized = (
        raw.replace("ł", "l")
        .replace("ó", "o")
        .replace("ą", "a")
        .replace("ę", "e")
        .replace("ś", "s")
        .replace("ć", "c")
        .replace("ń", "n")
        .replace("ż", "z")
        .replace("ź", "z")
    )
    normalized = " ".join(normalized.replace("_", " ").replace("-", " ").split())

    if normalized in {
        "surowiec", "surowce", "material", "materialy", "raw material", "raw materials"
    }:
        return "Surowce"
    if normalized in {
        "polprodukt", "polprodukty", "komponent", "komponenty", "semi product", "semiproduct"
    }:
        return "Półprodukty"
    if normalized in {
        "produkt", "produkty", "produkt gotowy", "produkty gotowe",
        "wyrob", "wyroby", "wyrob gotowy", "gotowy", "finished product"
    }:
        return "Produkty"
    return ""


def _warehouse_number(value) -> float:
    try:
        if isinstance(value, str):
            value = value.strip().replace(",", ".")
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _warehouse_number_text(value) -> str:
    return f"{_warehouse_number(value):g}"


ROLE_PERMS = {
    "view": "",
    "add": "",
    "edit": "",
    "pz": "",
    "reserve": "",
    "unreserve": "",
    "to_orders": "",
}


def _magazyn_runtime_paths() -> dict:
    out = {
        "root": "",
        "data": "",
        "warehouse": "",
        "bom": "",
        "warehouse_exists": False,
        "bom_exists": False,
    }

    try:
        from core import root_paths as wm_root_paths

        out["root"] = str(wm_root_paths.get_root_anchor())
        out["data"] = str(wm_root_paths.get_data_root())
        out["warehouse"] = str(wm_root_paths.path_warehouse())
        out["bom"] = str(wm_root_paths.path_bom())
    except Exception:
        pass

    try:
        from config_manager import ConfigManager, resolve_rel

        cfg = ConfigManager().load()
        if not out["data"]:
            out["data"] = str(ConfigManager().path_data())
        if not out["warehouse"]:
            out["warehouse"] = str(resolve_rel(cfg, "warehouse_stock"))
    except Exception:
        pass

    try:
        if not out["warehouse"]:
            out["warehouse"] = str(get_path("warehouse.stock_source"))
    except Exception:
        pass

    try:
        import os

        out["warehouse_exists"] = bool(
            out["warehouse"] and os.path.exists(out["warehouse"])
        )
        out["bom_exists"] = bool(out["bom"] and os.path.exists(out["bom"]))
    except Exception:
        pass

    return out


def _log_magazyn_paths(context: str = "") -> None:
    paths = _magazyn_runtime_paths()
    try:
        print("[WM-ROOT][MAGAZYN]", context)
        print(f"[WM-ROOT][MAGAZYN] ROOT      = {paths.get('root')}")
        print(f"[WM-ROOT][MAGAZYN] DATA      = {paths.get('data')}")
        print(
            "[WM-ROOT][MAGAZYN] WAREHOUSE = "
            f"{paths.get('warehouse')} "
            f"exists={int(paths.get('warehouse_exists'))}"
        )
        print(
            "[WM-ROOT][MAGAZYN] BOM       = "
            f"{paths.get('bom')} exists={int(paths.get('bom_exists'))}"
        )
    except Exception:
        pass


def _add_orders_button(toolbar: ttk.Frame, owner):
    if False:  # DISABLED: używamy natywnego przycisku „Dodaj zlecenie (Kreator)”
        btn_orders = ttk.Button(
            toolbar,
            text="Zamówienia",
            command=lambda: open_orders_window(owner) if open_orders_window else None,
        )
        btn_orders.pack(side="left", padx=(6, 0))
        if open_orders_window is None:
            try:
                btn_orders.state(["disabled"])
            except Exception:
                pass
        print("[WM-DBG][MAGAZYN] Dodano przycisk 'Zamówienia' w toolbarze")
        return btn_orders
    return None


@ensure_magazyn_toolbar_once
def build_magazyn_toolbar(toolbar: ttk.Frame, owner):
    toolbar.columnconfigure(0, weight=1)
    filters = ttk.Frame(toolbar, style="WM.TFrame")
    filters.grid(row=0, column=0, sticky="w")
    actions = ttk.Frame(toolbar, style="WM.TFrame")
    actions.grid(row=0, column=1, sticky="e")

    selectors = ttk.Frame(filters, style="WM.TFrame")
    selectors.grid(row=0, column=0, sticky="w")
    search = ttk.Frame(filters, style="WM.TFrame")
    search.grid(row=0, column=1, sticky="w")
    ttk.Label(selectors, text="Sekcja:", style="WM.TLabel").pack(side="left", padx=(0, 4))
    owner.cbo_section = ttk.Combobox(selectors, textvariable=owner._filter_section,
        values=WAREHOUSE_SECTIONS, state="readonly", width=13)
    owner.cbo_section.pack(side="left", padx=(0, 8))
    owner.cbo_section.bind("<<ComboboxSelected>>", lambda _e: owner._apply_filters())

    ttk.Label(selectors, text="Typ:", style="WM.TLabel").pack(side="left", padx=(0, 4))
    owner.cbo_typ = ttk.Combobox(selectors, textvariable=owner._filter_typ, state="readonly", width=14)
    owner.cbo_typ.pack(side="left", padx=(0, 8))
    owner.cbo_typ.bind("<<ComboboxSelected>>", lambda _e: owner._apply_filters())

    ttk.Label(search, text="Szukaj:", style="WM.TLabel").pack(side="left", padx=(0, 4))
    owner.ent_q = ttk.Entry(search, textvariable=owner._filter_query, width=19)
    owner.ent_q.pack(side="left")
    owner.ent_q.bind("<KeyRelease>", lambda _e: owner._apply_filters())
    owner.ent_q.bind("<Escape>", lambda _e: owner._clear_filters())
    clear = ttk.Button(search, text="×", width=3, command=owner._clear_filters)
    clear_slot = ttk.Frame(search, width=34)
    clear_slot.pack(side="left")
    clear.pack(in_=clear_slot)
    def update_clear(*_):
        active = bool(owner._filter_query.get()) or any(
            var.get() not in ("", "(wszystkie)") for var in (owner._filter_section, owner._filter_typ)
        )
        if active:
            clear.pack(in_=clear_slot)
        else:
            clear.pack_forget()
    for var in (owner._filter_section, owner._filter_typ, owner._filter_query):
        token = var.trace_add("write", update_clear)
        filters.bind("<Destroy>", lambda _e, v=var, t=token: v.trace_remove("write", t), add="+")
    update_clear()

    ttk.Button(actions, text="↻ Odśwież", command=owner.refresh).pack(side="left", padx=3)
    owner._wm_pz_toolbar_button = ttk.Button(
        actions, text="Przyjmij", command=lambda: _open_selected_pz(owner)
    )
    owner._wm_pz_toolbar_button.pack(side="left", padx=3)
    if str(getattr(owner, "user_role", "") or "").strip().casefold() == "brygadzista":
        ttk.Button(actions, text="Stan faktyczny", command=owner._adjust_selected_stock).pack(side="left", padx=3)

    more = ttk.Menubutton(actions, text="Więcej ⋯")
    menu = tk.Menu(more, tearoff=0)
    more.configure(menu=menu)
    menu.add_command(label="Nowa pozycja", command=owner._add_item)
    menu.add_command(label="Edytuj pozycję", command=owner._edit_selected_item)
    menu.add_separator()
    menu.add_command(label="Rezerwuj", command=owner._rez_do_polproduktu)
    menu.add_command(label="Zwolnij rezerwację", command=owner._rez_release)
    menu.add_separator()
    menu.add_command(label="Kreator zleceń", command=owner._quick_add_to_orders)
    menu.add_command(label="Zamów brakujące", command=lambda: _open_orders_for_shortages(owner))
    if str(getattr(owner, "user_role", "") or "").strip().casefold() == "brygadzista":
        menu.add_command(label="Zleć sprawdzenie stanu…",
                         command=lambda: owner._assign_stock_check())

    more.pack(side="left", padx=3)

    # Natural widths account for Windows scaling and the current theme.
    def place(event=None):
        width = event.width if event else toolbar.winfo_width()
        controls_need = selectors.winfo_reqwidth() + search.winfo_reqwidth()
        search_row = int(width < controls_need)
        if search.grid_info().get("row") != search_row:
            search.grid_configure(row=search_row, column=0 if search_row else 1,
                                  pady=(4, 0) if search_row else 0)
        need = controls_need + actions.winfo_reqwidth() + 8
        target = 0 if width >= need else 1
        if actions.grid_info().get("row") != target:
            actions.grid_configure(row=target, column=1 if target == 0 else 0,
                                   sticky="e" if target == 0 else "w",
                                   pady=(4, 0) if target else 0)
    toolbar.bind("<Configure>", place, add="+")
    toolbar.after_idle(place)


def _role_rank(role: str) -> int:
    order = ["", "brygadzista", "magazynier"]
    role = (role or "").lower()
    return order.index(role) if role in order else 0


def _can(self, action: str) -> bool:
    required = ROLE_PERMS.get(action, "brygadzista")
    user_role = getattr(self, "user_role", "") or getattr(self, "role", "")
    return _role_rank(user_role) >= _role_rank(required)


def _resolve_order_author(widget) -> str:
    """Spróbuj ustalić nazwę autora dla kreatora zleceń."""

    attrs = ("user_login", "user_name", "username", "login", "autor", "author")
    for attr in attrs:
        value = getattr(widget, attr, None)
        if value:
            return str(value)

    try:
        top = widget.winfo_toplevel()
    except Exception:
        top = None

    if top and top is not widget:
        for attr in attrs:
            value = getattr(top, attr, None)
            if value:
                return str(value)

    return "magazyn"


def _detect_panel_role(panel_root: tk.Misc) -> str:
    for attr in ("user_role", "role"):
        value = getattr(panel_root, attr, None)
        if value:
            return str(value)

    try:
        top = panel_root.winfo_toplevel()
    except Exception:
        top = None

    if top and top is not panel_root:
        for attr in ("user_role", "role"):
            value = getattr(top, attr, None)
            if value:
                return str(value)

    return "brygadzista"


def _setup_magazyn_autobind(panel_root: tk.Misc) -> None:
    if not isinstance(panel_root, tk.Misc):
        return
    if getattr(panel_root, "_mag_autobind_ready", False):
        return

    panel_root._mag_autobind_ready = True
    cfg_obj = Settings(path="config.json", project_root=__file__)

    def _role() -> str:
        return _detect_panel_role(panel_root)

    def _on_panel_mapped(event=None):
        target = getattr(event, "widget", panel_root) if event else panel_root
        try:
            ensure_magazyn_kreator_binding(
                target,
                get_user_role=_role,
                get_cfg=lambda: cfg_obj,
            )
        except Exception as exc:
            print("[Magazyn] autobind error:", exc)

    try:
        panel_root.bind("<Map>", _on_panel_mapped)
    except Exception:
        try:
            panel_root.after(
                150,
                lambda: ensure_magazyn_kreator_binding(
                    panel_root,
                    get_user_role=_role,
                    get_cfg=lambda: cfg_obj,
                ),
            )
        except Exception:
            pass


def load_stock():
    path = get_path("warehouse.stock_source")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        wm_dbg("gui.magazyn", "stock loaded", path=path)
        return data
    except Exception as e:  # pragma: no cover - log + fallback handled below
        wm_err("gui.magazyn", "stock load failed", e, path=path)
        return {}


def _normalize_magazyn_payload(data):
    """Normalizuje różne formaty magazynu do (items, order, format_name)."""

    if not isinstance(data, (dict, list)):
        return {}, [], type(data).__name__

    if isinstance(data, list):
        items = {}
        order = []
        for idx, rec in enumerate(data):
            if not isinstance(rec, dict):
                continue
            item_id = str(
                rec.get("id")
                or rec.get("kod")
                or rec.get("symbol")
                or rec.get("nr")
                or f"poz_{idx + 1:04d}"
            ).strip()
            if not item_id:
                continue
            copy = dict(rec)
            copy.setdefault("id", item_id)
            items[item_id] = copy
            order.append(item_id)
        return items, order, "list"

    if isinstance(data.get("items"), dict):
        items = data.get("items") or {}
        meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
        order = meta.get("order") if isinstance(meta.get("order"), list) else []
        return items, order, "items"

    if isinstance(data.get("pozycje"), dict):
        items = data.get("pozycje") or {}
        meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
        order = meta.get("order") if isinstance(meta.get("order"), list) else []
        return items, order, "pozycje"

    if isinstance(data.get("items"), list):
        items, order, _format_name = _normalize_magazyn_payload(
            data.get("items") or []
        )
        return items, order, "items_list"

    if isinstance(data.get("pozycje"), list):
        items, order, _format_name = _normalize_magazyn_payload(
            data.get("pozycje") or []
        )
        return items, order, "pozycje_list"

    flat_items = {}
    flat_order = []
    for key, value in data.items():
        if not isinstance(value, dict):
            continue
        copy = dict(value)
        copy.setdefault("id", key)
        flat_items[str(key)] = copy
        flat_order.append(str(key))
    if flat_items:
        return flat_items, flat_order, "flat_dict"

    return {}, [], "empty" if not data else "unknown_dict"


def _load_data():
    """Czyta wspólny Magazyn, łącznie z surowcami i półproduktami."""
    path = get_path("warehouse.stock_source")
    _log_magazyn_paths("_load_data")
    print(f"[WM-ROOT][MAGAZYN] loader path from config.paths = {path}")

    data = {}
    try:
        data = LM.load_magazyn(include_external=True)
    except Exception as exc:
        wm_err("gui.magazyn", "canonical stock load failed", exc, path=path)
        data = {}

    # Fallbacki tylko dla starszych instalacji / testów.
    if not isinstance(data, dict) or not data:
        if HAVE_MAG_IO and hasattr(magazyn_io, "load"):
            try:
                if path:
                    try:
                        data = magazyn_io.load(path)
                    except TypeError:
                        data = magazyn_io.load()
                else:
                    data = magazyn_io.load()
            except Exception:
                data = {}

    if not isinstance(data, dict) or not data:
        data = load_stock()

    items, order, format_name = _normalize_magazyn_payload(data)
    try:
        from magazyn_stock_adjustment import overlay_actual_states

        overlay_actual_states(items, directory=Path(LM._warehouse_path()).parent)
    except Exception as exc:
        wm_err("gui.magazyn", "actual stock overlay failed", exc)
    try:
        print(
            "[WM-DBG][MAGAZYN] normalized "
            f"format={format_name} items={len(items)} order={len(order)}"
        )
    except Exception:
        pass
    return items, order


def _format_warehouse_number(value) -> str:
    """Czytelna liczba bez e+06; duże wartości grupujemy spacją."""
    number = _warehouse_number(value)
    if abs(number - round(number)) < 1e-9:
        return f"{int(round(number)):,}".replace(",", " ")
    text = f"{number:,.3f}"
    whole, frac = text.split(".", 1)
    whole = whole.replace(",", " ")
    frac = frac.rstrip("0")
    return f"{whole},{frac}" if frac else whole


def _diameter_symbol_text(value: str) -> str:
    """Warstwa prezentacji: historyczne 'Fi' pokazuj jako symbol średnicy Ø."""
    text = str(value or "")
    return re.sub(r"(?i)(?<![A-Za-z0-9_])fi\s*", "Ø", text)


def _display_name_without_size(name: str, size: str) -> str:
    """Nie pokazuj drugi raz wymiaru, jeśli ma już własną kolumnę."""
    text = _diameter_symbol_text(str(name or "").strip())
    dimension = str(size or "").strip()
    if not text or not dimension:
        return text
    pattern = rf"\s*[-–—]\s*(?:Ø\s*)?{re.escape(dimension)}\s*$"
    cleaned = re.sub(pattern, "", text, flags=re.IGNORECASE).strip()
    return cleaned or text


def _bar_length_mm(item: dict) -> float:
    for key in ("dlugosc_sztangi_mm", "dlugosc_sztangi", "dlugosc"):
        try:
            value = float(str(item.get(key, 0) or 0).replace(",", "."))
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return 0.0


def _warehouse_length_mm(quantity, unit):
    unit = str(unit or "").strip().casefold().rstrip(".")
    if unit in {"m", "mb", "m.b", "metr", "metry", "metrów"}:
        return quantity * 1000
    if unit in {"mm", "milimetr", "milimetry", "milimetrów"}:
        return quantity
    return None


def _stock_length_label(quantity_mm):
    if abs(quantity_mm) < 1000:
        return f"{_format_warehouse_number(quantity_mm)} mm"
    # Preserve the precision of fractional millimetres when displaying metres.
    metres = f"{quantity_mm / 1000:,.6f}".rstrip("0").rstrip(".")
    return metres.replace(",", " ").replace(".", ",") + " m"


def _stock_bars_label(quantity_mm, bar_length_mm):
    if not quantity_mm:
        return "0"
    equivalent = quantity_mm / bar_length_mm
    if 0 < equivalent < 0.0005:
        return "<0,001"
    if -0.0005 < equivalent < 0:
        return ">−0,001"
    return "≈" + _format_warehouse_number(equivalent)


def _stock_quantity_label(quantity, unit, bar_length_mm):
    length = _warehouse_length_mm(quantity, unit)
    if length is None or not math.isfinite(length):
        return _format_warehouse_number(quantity) if math.isfinite(quantity) else "—"
    length_text = _stock_length_label(length)
    if bar_length_mm <= 0 or not math.isfinite(bar_length_mm):
        return length_text
    bars = _stock_bars_label(length, bar_length_mm)
    noun = "sztanga" if bars == "≈1" else "sztang"
    return f"{bars} {noun} ({length_text})"


def _format_row(item_id: str, item: dict):
    """Mapowanie rekordu na czytelny stan, sztangi i długość sztangi."""
    sekcja = _warehouse_section(item)
    typ = str(item.get("typ") or "").strip()
    rozmiar = str(item.get("rozmiar") or "").strip()
    nazwa = _display_name_without_size(
        str(item.get("nazwa") or "").strip(),
        rozmiar,
    )

    stan = _warehouse_number(item.get("stan", item.get("ilosc", item.get("ilość", 0))))
    rezerwacje = max(0.0, _warehouse_number(item.get("rezerwacje", 0)))
    dostepne = max(0.0, stan - rezerwacje)
    jednostka = str(item.get("jednostka") or item.get("jm") or "").strip()

    bar_length = _bar_length_mm(item)
    available_mm = _warehouse_length_mm(dostepne, jednostka)
    valid_bar = bar_length > 0 and math.isfinite(bar_length) and available_mm is not None
    bars_text = (
        _stock_bars_label(available_mm, bar_length)
        if valid_bar and math.isfinite(available_mm) else "-"
    )
    bar_length_text = (
        f"{_format_warehouse_number(bar_length)} mm "
        f"({_format_warehouse_number(bar_length / 1000.0)} m)"
        if valid_bar else "-"
    )

    return (
        item_id,
        nazwa or "-",
        rozmiar or "-",
        _stock_quantity_label(stan, jednostka, bar_length),
        _stock_quantity_label(rezerwacje, jednostka, bar_length),
        _stock_quantity_label(dostepne, jednostka, bar_length),
        bars_text,
        bar_length_text,
        jednostka or "-",
        typ or "-",
        sekcja or "-",
    )


def _open_orders_for_shortages(self):
    """Automatycznie dodaje pozycje poniżej progu do oczekujących zamówień."""

    try:
        added = auto_order_missing()
    except Exception as exc:
        messagebox.showerror(
            "Zamów brakujące", f"Nie udało się wygenerować zamówień: {exc}"
        )
        return

    if added:
        messagebox.showinfo(
            "Zamów brakujące",
            f"Dodano {added} pozycji do oczekujących zamówień.",
        )
    else:
        messagebox.showinfo(
            "Zamów brakujące", "Brak pozycji poniżej progów minimalnych."
        )
def _tag_low_stock(self, node, item_dict):
    try:
        stan = float(item_dict.get("stan", 0) or 0)
        minp = float(item_dict.get("min_poziom", 0) or 0)
        if minp > 0 and stan <= minp:
            if "low" not in self.tree.tag_names():
                self.tree.tag_configure("low", foreground="#C62828")
            self.tree.item(node, tags=("low",))
    except Exception:
        pass


def _get_selected_item(self):
    sel = self.tree.selection()
    if not sel:
        return None, None
    node = sel[0]
    item_id = (
        self.tree.set(node, "id")
        if "id" in self.tree["columns"]
        else self.tree.item(node, "text")
    )
    data = getattr(self, "_items_map", None) or {}
    return item_id, data.get(item_id)


def _quick_add_to_orders(self):
    if not _can(self, "to_orders"):
        messagebox.showwarning(
            "Uprawnienia", "Brak uprawnień do dodawania do zamówień."
        )
        return
    try:
        invoke_creator_from_magazyn(
            self, get_user_role=lambda: _resolve_order_author(self)
        )
    except Exception as exc:  # pragma: no cover - GUI fallback
        messagebox.showerror(
            "Magazyn",
            f"Nie udało się otworzyć kreatora zleceń: {exc}",
        )


def init_magazyn_panel(parent, tree_widget=None):
    """Załaduj dane magazynu i wypełnij przekazany ``Treeview``."""

    if not tree_widget or not hasattr(tree_widget, "insert"):
        return None

    cfg = Settings(path="config.json", project_root=__file__)

    try:
        refresh_inventory(tree_widget, cfg)
    except Exception as exc:  # pragma: no cover - GUI fallback
        print("[Magazyn] Błąd ładowania:", exc)

    def _mag_refresh_event(_evt=None):
        try:
            cnt = refresh_inventory(tree_widget, cfg)
            print(f"[Magazyn] Odświeżono: {cnt} pozycji")
        except Exception as exc:  # pragma: no cover - GUI fallback
            print("[Magazyn] Błąd odświeżania:", exc)

    binder = getattr(parent, "bind", None)
    if callable(binder):
        try:
            binder("<F5>", _mag_refresh_event)
        except Exception:  # pragma: no cover - optional binding
            pass

    if hasattr(tree_widget, "bind"):
        try:
            tree_widget.bind("<F5>", _mag_refresh_event)
        except Exception:  # pragma: no cover - optional binding
            pass

    return tree_widget


def _stock_view_preference_file() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    base = Path(local) if local else Path.home() / ".config"
    return base / "WarsztatMenager" / "magazyn_view.json"


def _load_stock_view_preference() -> str:
    try:
        options = json.loads(_stock_view_preference_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "list"
    return "tree" if isinstance(options, dict) and options.get("view") == "tree" else "list"


def _save_stock_view_preference(view: str) -> None:
    target = _stock_view_preference_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent, delete=False,
        ) as handle:
            temporary = Path(handle.name)
            json.dump({"view": view}, handle, indent=2)
        temporary.replace(target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class MagazynFrame(ttk.Frame):
    """Widok Magazynu osadzony w kontenerze (bez Toplevel)."""

    def __init__(self, master, config=None):
        super().__init__(master, padding=(8, 8, 8, 8), style="WM.TFrame")
        self.config_obj = config or {}
        top = self.master.winfo_toplevel()
        self.user_role = (
            getattr(self.master, "role", "")
            or getattr(self.master, "rola", "")
            or getattr(top, "role", "")
            or getattr(top, "rola", "")
            or getattr(top, "_wm_rola", "")
        )
        self.user_login = (
            getattr(self.master, "login", "")
            or getattr(top, "active_login", "")
            or getattr(top, "current_user", "")
            or getattr(top, "username", "")
        )
        self._quick_add_to_orders = _quick_add_to_orders.__get__(self, self.__class__)

        # stan filtrów
        self._filter_section = tk.StringVar(value="(wszystkie)")
        self._filter_typ = tk.StringVar(value="(wszystkie)")
        self._filter_query = tk.StringVar(value="")
        self._stock_view = tk.StringVar(master=self, value=_load_stock_view_preference())
        self._stock_group_nodes = {}
        self._stock_open_groups = set()
        self._stock_search_open = False
        self._stock_leaf_nodes = {}

        self._build_ui()
        self._configure_stock_view()
        _setup_magazyn_autobind(self)
        self._stock_refresh_job = None
        self.refresh()
        self.bind("<Destroy>", self._stop_stock_refresh, add="+")
        self._stock_refresh_job = self.after(_AUTO_REFRESH_MS, self._poll_stock_files)

    def _stop_stock_refresh(self, event):
        if event.widget is self and self._stock_refresh_job is not None:
            self.after_cancel(self._stock_refresh_job)
            self._stock_refresh_job = None

    def _poll_stock_files(self):
        self._stock_refresh_job = None
        try:
            if self.winfo_viewable():
                if _stock_files_revision() != self._stock_revision:
                    self.refresh()
                else:
                    self._show_stock_change_age()
        except Exception as exc:
            wm_err("gui.magazyn", "auto-refresh failed", exc)
        finally:
            if self.winfo_exists():
                self._stock_refresh_job = self.after(_AUTO_REFRESH_MS, self._poll_stock_files)

    # UI ----------------------------------------------------
    def _build_ui(self):
        # Pasek narzędzi (filtry + odśwież)
        toolbar = ttk.Frame(self, style="WM.TFrame")
        toolbar.pack(fill="x", pady=(0, 6))

        build_magazyn_toolbar(toolbar, self)

        if not hasattr(self, "cbo_typ"):
            container = ttk.Frame(self, style="WM.TFrame")
            container.pack(fill="x", pady=(0, 6))
            self.cbo_typ = ttk.Combobox(
                container,
                values=["surowce", "półprodukty", "produkty"],
                state="readonly",
                textvariable=self._filter_typ,
            )
            try:
                self.cbo_typ.current(0)
            except Exception:
                self._filter_typ.set("surowce")
            self.cbo_typ.grid(row=0, column=0, padx=6, pady=6, sticky="w")
            self.cbo_typ.bind("<<ComboboxSelected>>", lambda _e: self._apply_filters())

        # Tabela
        self.tree = ttk.Treeview(
            self,
            columns=(*COLUMNS, "prognoza"),
            show="headings",
            selectmode="browse",
            height=22,
        )
        self.tree.pack(fill="both", expand=True)
        forecast_frame = ttk.Frame(self, padding=(6, 8, 6, 6))
        forecast_frame.pack(fill="x")
        self._forecast_label = ttk.Label(forecast_frame, text="Zaznacz pozycję, aby zobaczyć prognozę.")
        ttk.Button(
            forecast_frame, text="Historia surowca", command=self._open_selected_history,
            style="WM.Side.TButton",
        ).pack(side="right", padx=(8, 0))
        self._suggestions_button = ttk.Button(
            forecast_frame, text="Sugestie surowców", command=self._open_material_suggestions,
            style="WM.Side.TButton",
        )
        self._suggestions_button.pack(side="right", padx=(8, 0))
        view_controls = ttk.Frame(forecast_frame)
        view_controls.pack(side="right", padx=(8, 0))
        for button_text, mode in (("Lista", "list"), ("Drzewko", "tree")):
            ttk.Radiobutton(view_controls, text=button_text, value=mode,
                            variable=self._stock_view, command=self._switch_stock_view).pack(side="left", padx=3)
        self._forecast_label.pack(anchor="w", pady=(0, 5))
        self._forecast_bar = tk.Canvas(
            forecast_frame, height=_FORECAST_BAR_HEIGHT, width=_FORECAST_BAR_WIDTH,
            highlightthickness=0,
        )
        self._forecast_bar.pack(anchor="w")
        self._stock_change_label = ttk.Label(forecast_frame)
        self._stock_change_label.pack(anchor="w", pady=(5, 0))
        self.tree.bind("<<TreeviewSelect>>", lambda _evt: self._show_stock_forecast(), add="+")

        # Nagłówki
        self.tree.heading("id", text="ID")
        self.tree.heading("nazwa", text="Nazwa")
        self.tree.heading("rozmiar", text="Rozmiar")
        self.tree.heading("stan", text="Stan")
        self.tree.heading("rezerwacje", text="Zarezerwowane")
        self.tree.heading("dostepne", text="Dostępne")
        self.tree.heading("sztangi_dostepne", text="Dostępne sztangi")
        self.tree.heading("dl_sztangi", text="Dł. sztangi")
        self.tree.heading("jednostka", text="Jednostka")
        self.tree.heading("typ", text="Typ")
        self.tree.heading("sekcja", text="Sekcja")
        self.tree.heading("prognoza", text="Po zleceniach")
        self.tree.column("prognoza", width=132, minwidth=112, anchor="center", stretch=False)

        # Stałe kolumny zachowują proporcje; Nazwa przejmuje wolne miejsce.
        self.tree.column("id", width=75, minwidth=70, anchor="w", stretch=False)
        self.tree.column("nazwa", width=210, minwidth=140, anchor="w", stretch=True)
        self.tree.column("rozmiar", width=90, minwidth=80, anchor="w", stretch=False)
        self.tree.column("stan", width=203, minwidth=90, anchor="center", stretch=False)
        self.tree.column("rezerwacje", width=203, minwidth=105, anchor="center", stretch=False)
        self.tree.column("dostepne", width=203, minwidth=95, anchor="center", stretch=False)
        self.tree.column("sztangi_dostepne", width=120, minwidth=105, anchor="center", stretch=False)
        self.tree.column("dl_sztangi", width=165, minwidth=145, anchor="center", stretch=False)
        self.tree.column("jednostka", width=80, minwidth=70, anchor="center", stretch=False)
        self.tree.column("typ", width=105, minwidth=90, anchor="w", stretch=False)
        self.tree.column("sekcja", width=110, minwidth=95, anchor="w", stretch=False)

        self.tree.heading("#0", text="Rodzaj / wymiar")
        self.tree.column("#0", width=205, minwidth=155, stretch=False)
        self._stock_hbar = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(xscrollcommand=self._update_stock_xscroll)

        # Scrollbar pionowy
        vsb = ttk.Scrollbar(self.tree, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")

        # Double-click → edycja
        self.tree.bind("<Double-1>", self._on_double_click)
        menu = tk.Menu(self.tree, tearoff=0)
        menu.add_command(
            label="Dodaj zlecenie (Kreator)",
            command=self._quick_add_to_orders,
        )
        menu.add_command(label="Historia surowca", command=self._open_selected_history)
        self.tree.bind("<Button-3>", lambda e: self._on_right_click(e, menu))

        register_magazyn_widgets(
            self,
            tree_widget=self.tree,
            btn_kreator=getattr(self, "btn_creator", None),
        )

    # Logika ------------------------------------------------
    def _clear_filters(self):
        self._filter_section.set("(wszystkie)")
        self._filter_typ.set("(wszystkie)")
        self._filter_query.set("")
        section = getattr(self, "cbo_section", None)
        if section is not None:
            try:
                section.set(self._filter_section.get())
            except Exception:
                pass
        cbo = getattr(self, "cbo_typ", None)
        if cbo is not None:
            try:
                cbo.set(self._filter_typ.get())
            except Exception:
                pass
        self._apply_filters()

    def refresh(self):
        # Migawka przed odczytem: zapis równoległy zostanie wykryty w następnym cyklu.
        revision = _stock_files_revision()
        self._stock_change_cache = {}
        yview = self.tree.yview()
        items, order = _load_data()

        # cache do filtrowania
        self._all_rows = []  # lista krotek (id, dict_item)
        self._items_map = {}
        seen = set(order or [])
        sorted_ids = list(order or []) + sorted([k for k in items.keys() if k not in seen])

        for item_id in sorted_ids:
            item = items.get(item_id)
            if isinstance(item, dict):
                item.setdefault("id", item_id)
                item.setdefault("nazwa", item.get("kod") or item_id)
                item.setdefault("typ", item.get("type") or item.get("rodzaj") or "")
                item.setdefault("rozmiar", item.get("wymiar") or item.get("size") or "")
                item.setdefault("stan", item.get("ilosc", item.get("ilość", 0)))
                self._all_rows.append((item_id, item))
                self._items_map[item_id] = item

        self._refresh_material_suggestions()

        try:
            print(f"[WM-DBG][MAGAZYN] rows={len(self._all_rows)}")
        except Exception:
            pass

        # wartości do combobox Typ
        typy = ["(wszystkie)"]
        bucket = set()
        for _id, it in self._all_rows:
            t = str(it.get("typ", "")).strip()
            if t:
                bucket.add(t)
        typy.extend(sorted(bucket, key=lambda s: s.lower()))
        # zachowaj wybór jeśli istnieje
        cur = self._filter_typ.get()
        cbo = getattr(self, "cbo_typ", None)
        if cbo is not None:
            try:
                cbo["values"] = typy
            except Exception:
                pass
            if cur not in typy:
                self._filter_typ.set("(wszystkie)")
                try:
                    cbo.set(self._filter_typ.get())
                except Exception:
                    pass
        else:
            self._filter_typ.set("(wszystkie)")

        from planista_stock_view import project_stock
        from zlecenia_logika import _raw_definitions, list_zlecenia

        try:
            self._forecasts, self._forecast_pending = project_stock(
                self._items_map, list_zlecenia(), definitions=_raw_definitions(),
            )
        except Exception:
            self._forecasts, self._forecast_pending = {}, False
        self._apply_filters()
        if yview and self._stock_view.get() != "tree":
            self.tree.yview_moveto(yview[0])
        self._show_stock_forecast()
        self._stock_revision = revision

    def _show_stock_change_age(self):
        from warehouse_item_history import latest_stock_change, stock_change_caption

        code, item = _get_selected_item(self)
        label = ""
        if item and _warehouse_section(item) == "Surowce":
            if code not in self._stock_change_cache:
                self._stock_change_cache[code] = latest_stock_change(
                    code, warehouse_path=Path(LM._warehouse_path()),
                )
            label = stock_change_caption(self._stock_change_cache[code])
        self._stock_change_label.configure(text=label)

    def _show_stock_forecast(self):
        if not hasattr(self, "_forecast_bar"):
            return
        self._show_stock_change_age()
        self._forecast_bar.delete("all")
        code, item = _get_selected_item(self)
        forecast = getattr(self, "_forecasts", {}).get(code)
        if not forecast or not item:
            self._forecast_label.configure(text="Zaznacz pozycję, aby zobaczyć prognozę.")
            return
        unit = str(item.get("jednostka") or item.get("jm") or "").strip()
        n = _format_warehouse_number
        width, height = _FORECAST_BAR_WIDTH, _FORECAST_BAR_HEIGHT
        if forecast.get("unit_conflict"):
            self._forecast_bar.create_rectangle(0, 0, width, height, fill="#526071", outline="")
            self._forecast_label.configure(text=f"{code} · Bez prognozy. {forecast['unit_conflict']}")
            return
        if forecast["shortage"] > 1e-8:
            label = f"{code} · Brakuje {n(forecast['shortage'])} {unit}".rstrip()
            self._forecast_bar.create_rectangle(0, 0, width, height, fill="#ef4444", outline="")
        else:
            label = f"{code} · Zostanie {n(forecast['left'])} z {n(forecast['stock'])} {unit} ({forecast['fraction']:.0%})"
            self._forecast_bar.create_rectangle(0, 0, width, height, fill="#526071", outline="")
            if forecast["fraction"] > 0:
                self._forecast_bar.create_rectangle(0, 0, width * forecast["fraction"], height, fill="#32c875", outline="")
        if getattr(self, "_forecast_pending", False):
            label += " · Bez wykonania czekającego na rozliczenie"
        self._forecast_label.configure(text=label)

    def focus_object(self, item_id: str) -> bool:
        """Wyczyść filtry i zaznacz pozycję wskazaną z Dyspozycji."""
        wanted = str(item_id or "").strip()
        if not wanted:
            return False

        self.refresh()
        self._clear_filters()

        wanted_cf = wanted.casefold()
        for code in self._stock_leaf_nodes:
            if str(code).strip().casefold() == wanted_cf:
                self._restore_stock_selection(code)
                self.tree.focus_set()
                return True
        return False

    def _restore_stock_selection(self, item_id):
        node = self._stock_leaf_nodes.get(item_id)
        if not node:
            return
        self.tree.selection_set(node)
        self.tree.focus(node)
        self.tree.see(node)

    def _switch_stock_view(self):
        try:
            _save_stock_view_preference(self._stock_view.get())
        except OSError as exc:
            wm_err("gui.magazyn", "stock view preference write failed", exc)
        self._configure_stock_view()
        self._apply_filters()

    def _update_stock_xscroll(self, first, last):
        self._stock_hbar.set(first, last)
        clipped = float(first) > 0 or float(last) < 1
        needed = clipped or self._stock_view.get() == "tree"
        shown = self._stock_hbar.winfo_manager() == "pack"
        if needed and not shown:
            self._stock_hbar.pack(fill="x", after=self.tree)
        elif shown and not needed:
            self._stock_hbar.pack_forget()

    def _configure_stock_view(self):
        grouped = self._stock_view.get() == "tree"
        self.tree.configure(show=("tree", "headings") if grouped else ("headings",))
        if grouped:
            self._stock_hbar.pack(fill="x", after=self.tree)
        else:
            self._stock_hbar.pack_forget()
            self.tree.xview_moveto(0)
        self.tree.after_idle(lambda: self._update_stock_xscroll(*self.tree.xview()))

    def _apply_filters(self):
        from warehouse_material_suggestions import warehouse_search_text

        selected = self._selected_item_id()
        if not self._stock_search_open:
            # Nie zapamiętuj automatycznego rozwinięcia gałęzi podczas wyszukiwania.
            for key, node in self._stock_group_nodes.items():
                if self.tree.exists(node):
                    if self.tree.item(node, "open"):
                        self._stock_open_groups.add(key)
                    else:
                        self._stock_open_groups.discard(key)
        self.tree.delete(*self.tree.get_children())
        self._stock_group_nodes = {}
        self._stock_leaf_nodes = {}
        grouped = self._stock_view.get() == "tree"
        grouped_raws = []

        q = self._filter_query.get().strip().lower()
        cbo = getattr(self, "cbo_typ", None)
        section_box = getattr(self, "cbo_section", None)
        if cbo is None:
            return
        try:
            t = cbo.get()
        except Exception:
            t = self._filter_typ.get()
        try:
            section = section_box.get() if section_box is not None else self._filter_section.get()
        except Exception:
            section = self._filter_section.get()

        query = warehouse_search_text(q)
        self._stock_search_open = bool(query)

        for item_id, item in getattr(self, "_all_rows", []):
            # filtr po sekcji roboczej
            section_val = _warehouse_section(item)
            if section != "(wszystkie)" and section_val != section:
                continue

            # filtr po dokładnym typie źródłowym
            typ_val = str(item.get("typ", "")).strip()
            if t != "(wszystkie)" and typ_val.lower() != t.lower():
                continue

            # Wymiar może być wpisany jako 30×30 albo 30x30.
            hay = warehouse_search_text(f"{item.get('nazwa', '')} {item.get('rozmiar', '')}")
            if query and query not in hay:
                continue

            # dodaj wiersz
            forecast = getattr(self, "_forecasts", {}).get(item_id)
            if forecast is None:
                summary = "—"
            elif forecast.get("unit_conflict"):
                summary = "Sprawdź jednostkę"
            elif forecast["shortage"] > 1e-8:
                summary = f"Brak {_format_warehouse_number(forecast['shortage'])}"
            else:
                level = min(8, round(8 * forecast["fraction"]))
                summary = f"{'■' * level}{'□' * (8 - level)} {forecast['fraction']:.0%}"
            values = (*_format_row(item_id, item), summary)
            if grouped and section_val == "Surowce":
                grouped_raws.append((item_id, item, values))
            else:
                self._insert_stock_leaf("", item_id, item, values, grouped)
        if grouped:
            self._insert_stock_groups(grouped_raws, bool(query))
        self._restore_stock_selection(selected)
        self._show_stock_forecast()

    def _insert_stock_leaf(self, parent, item_id, item, values, grouped):
        node = self.tree.insert(parent, "end", text=values[1] if grouped else "", values=values)
        self._stock_leaf_nodes[item_id] = node
        _tag_low_stock(self, node, item)

    def _insert_stock_groups(self, rows, expand):
        from gui_magazyn_tree import group_material_rows

        for kind, family, variants in group_material_rows(rows):
            key = (kind,)
            family_node = self.tree.insert("", "end", text=family,
                                           open=expand or key in self._stock_open_groups)
            self._stock_group_nodes[key] = family_node
            for dimension, label, cards in variants:
                key = (kind, dimension)
                warning = f"  ⚠ kart: {len(cards)}" if dimension and len(cards) > 1 else ""
                variant_node = self.tree.insert(family_node, "end", text=label + warning,
                                                open=expand or key in self._stock_open_groups)
                self._stock_group_nodes[key] = variant_node
                for item_id, _size, values in cards:
                    self._insert_stock_leaf(variant_node, item_id, self._items_map[item_id], values, True)

    def _on_double_click(self, event):
        row = self.tree.identify_row(event.y)
        if not row:
            return
        if not self.tree.item(row, "values"):
            return  # Tk rozwija gałąź domyślną obsługą dwukliku.
        self.tree.selection_set(row)
        self.tree.focus(row)
        self._edit_selected_item()

    def _add_item(self):
        open_edit_dialog(self, None, on_saved=lambda _id=None: self.refresh())

    def _edit_selected_item(self):
        self.open_selected_card()

    def open_selected_card(self) -> bool:
        """Same card as the regular double-click; opening alone saves nothing."""
        item_id = self._selected_item_id()
        if not item_id:
            messagebox.showinfo(
                "Magazyn",
                "Najpierw wybierz pozycję magazynową do edycji.",
                parent=self,
            )
            return False
        open_edit_dialog(self, item_id, on_saved=lambda _id=item_id: self.refresh())
        return True

    def _adjust_selected_stock(self):
        if str(self.user_role or "").strip().casefold() != "brygadzista":
            messagebox.showwarning(
                "Uprawnienia",
                "Korektę faktycznego stanu może wykonać tylko Brygadzista.",
                parent=self,
            )
            return
        item_id = self._selected_item_id()
        if not item_id:
            messagebox.showinfo(
                "Magazyn",
                "Najpierw wybierz pozycję magazynową.",
                parent=self,
            )
            return
        item = getattr(self, "_items_map", {}).get(item_id)
        if not isinstance(item, dict):
            messagebox.showerror("Magazyn", "Nie znaleziono wybranej pozycji.", parent=self)
            return
        open_stock_adjustment_dialog(
            self,
            item_id,
            item,
            self.user_login or "brygadzista",
            on_saved=lambda _id=item_id: self.refresh(),
        )

    def _refresh_material_suggestions(self):
        from warehouse_material_suggestions import material_suggestions

        raws = ((item_id, item) for item_id, item in self._all_rows
                if _warehouse_section(item) == "Surowce")
        self._suggestion_rows = material_suggestions(raws)
        self._suggestions_button.configure(text=f"Sugestie surowców ({len(self._suggestion_rows)})")

    def _open_material_suggestions(self):
        from gui_magazyn_suggestions import open_material_suggestions

        return open_material_suggestions(self, self._suggestion_rows)

    def _open_selected_history(self):
        return self.open_selected_history()

    def open_selected_history(self, *, show_reservations=False):
        item_id = self._selected_item_id()
        item = getattr(self, "_items_map", {}).get(item_id)
        if not isinstance(item, dict):
            messagebox.showinfo("Historia surowca", "Najpierw zaznacz pozycję w Magazynie.", parent=self)
            return
        from gui_magazyn_history import open_item_history
        from zlecenia_logika import _paths

        return open_item_history(
            self, item_id, item, warehouse_path=Path(LM._warehouse_path()), orders_dir=_paths()[3],
            show_reservations=show_reservations,
        )

    def _selected_item_id(self):
        sel = self.tree.selection()
        if not sel:
            return None
        values = self.tree.item(sel[0], "values")
        return values[0] if values else None

    def _assign_stock_check(self):
        if str(self.user_role or "").strip().casefold() != "brygadzista":
            return
        from gui_dyspozycje_creator import open_dyspozycje_creator

        code, item = _get_selected_item(self)
        if not code or not item or _warehouse_section(item) != "Surowce":
            messagebox.showinfo("Sprawdzenie stanu", "Zaznacz surowiec w Magazynie.", parent=self)
            return
        name = str(item.get("nazwa") or code)
        size = str(item.get("rozmiar") or "").strip()
        open_dyspozycje_creator(self, autor=self.user_login, context={
            "typ_dyspozycji": "zlecenie_ogolne",
            "opis": f"Sprawdź stan surowca: {name} {size} [{code}]\n"
                    "Przelicz faktyczny stan i zgłoś, jeśli nie zgadza się z Magazynem.",
            "meta": {"zakres_ogolny": "Inne zadanie", "surowiec_id": code},
        })

    def _rez_do_polproduktu(self):
        item_id = self._selected_item_id()
        if not item_id:
            return
        open_rezerwuj_dialog(self, item_id)
        self.refresh()

    def _rez_release(self):
        item_id = self._selected_item_id()
        if not item_id:
            return
        open_zwolnij_rezerwacje_dialog(self, item_id)
        self.refresh()

    def _on_right_click(self, event, menu):
        iid = self.tree.identify_row(event.y)
        if iid and self.tree.item(iid, "values"):
            self.tree.selection_set(iid)
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()


# Tryb Toplevel (dla zgodności) -----------------------------
class MagazynWindow:
    """Stary tryb: okno Toplevel otwierane niezależnie."""
    def __init__(self, master, config=None):
        self.master = master
        self.config = config or {}

        self.win = tk.Toplevel(master)
        apply_theme(self.win)
        self.win.title("Magazyn")
        self.win.geometry(self.config.get("magazyn.window_geometry", "1024x600"))
        self.win.minsize(900, 480)

        # Osadzamy ramkę wewnątrz okna
        frame = MagazynFrame(self.win, config=self.config)
        frame.pack(fill="both", expand=True)

        self.win.protocol("WM_DELETE_WINDOW", self.win.destroy)
        self.win.transient(master)
        self.win.grab_set()
        self.win.wait_window(self.win)


# Publiczne API ---------------------------------------------
def open_window(parent, config=None, *args, **kwargs):
    """Zachowanie jak dawniej: otwórz Magazyn w Toplevel."""
    MagazynWindow(parent, config or {})


def _resolve_container(parent, notebook=None, container=None):
    """
    Znajduje kontener (widget) do osadzenia widoku:
    - jeśli podano bezpośrednio widget (Frame/Toplevel) -> zwróć
    - jeśli podano string -> potraktuj jako nazwę atrybutu (np. "content")
    - jeśli podano notebook (ttk.Notebook) -> zwróć
    - inaczej spróbuj typowych nazw w parent: content/main_frame/body/container
    - fallback: parent (jeśli jest widgetem)
    """
    # 1) Jawnie przekazany widget
    if isinstance(container, (tk.Widget, ttk.Frame)):
        return container

    # 2) Przekazany notebook
    if isinstance(notebook, (tk.Widget, ttk.Frame)):
        return notebook

    # 3) Jeśli 'container' to string -> spróbuj znaleźć atrybut o tej nazwie
    if isinstance(container, str):
        maybe = getattr(parent, container, None)
        if isinstance(maybe, (tk.Widget, ttk.Frame)):
            return maybe

    # 4) Typowe atrybuty na parent
    for name in ("content", "main_frame", "body", "container"):
        maybe = getattr(parent, name, None)
        if isinstance(maybe, (tk.Widget, ttk.Frame)):
            return maybe

    # 5) Fallback: parent sam w sobie jest widgetem?
    if isinstance(parent, (tk.Widget, ttk.Frame)):
        return parent

    # 6) Ostatecznie: zwróć None (wywołujący obsłuży błąd)
    return None


def open_panel_magazyn(parent, root=None, app=None, notebook=None, *args, **kwargs):
    """
    Renderuje widok Magazynu **wewnątrz programu** (embed).
    Przyjmuje:
     - parent: obiekt ekranu głównego/panelu (ma atrybuty typu 'content' itp.)
     - notebook: opcjonalny ttk.Notebook
     - container: widget **albo** nazwa atrybutu (str), np. "content"
    """
    _log_magazyn_paths("open_panel_magazyn")

    try:
        from gui_panel import wm_set_module_source
        from config_manager import ConfigManager, resolve_rel

        cfg = {}
        try:
            cfg = ConfigManager().load()
        except Exception:
            cfg = {}
        paths = _magazyn_runtime_paths()
        stock_path = paths.get("warehouse") or resolve_rel(cfg, "warehouse_stock")
        target_root = root if root is not None else parent.winfo_toplevel()
        wm_set_module_source(target_root, "Magazyn", stock_path)
    except Exception:
        pass

    # Config
    cfg = kwargs.get("config")
    if not isinstance(cfg, dict):
        maybe = getattr(parent, "config", None)
        cfg = maybe if isinstance(maybe, dict) else {}

    # Rozwiąż kontener
    container = _resolve_container(parent, notebook=notebook, container=kwargs.get("container"))

    if container is None:
        # twardy, czytelny komunikat – bez wysypywania się na .tk
        try:
            from tkinter import messagebox
            messagebox.showerror(
                "Magazyn",
                "Nie znaleziono kontenera do osadzenia widoku Magazynu.\n"
                "Przekaż widget lub nazwę atrybutu, np. container='content'.",
            )
        except Exception:
            pass
        return None

    # Notebook -> dodaj zakładkę
    try:
        if hasattr(container, "add") and hasattr(container, "tabs"):
            # usuń starą instancję, jeśli była
            old = getattr(parent, "_magazyn_embed", None)
            if isinstance(old, tk.Widget) and old.winfo_exists():
                try:
                    container.forget(old)
                except Exception:
                    try:
                        old.destroy()
                    except Exception:
                        pass

            frame = MagazynFrame(container, config=cfg)
            container.add(frame, text="Magazyn")
            container.select(frame)
            parent._magazyn_embed = frame
            return frame
    except Exception:
        # jeśli to nie notebook – lecimy dalej
        pass

    # Standardowy embed w ramce
    old = getattr(parent, "_magazyn_embed", None)
    if isinstance(old, tk.Widget) and old.winfo_exists():
        try:
            old.destroy()
        except Exception:
            pass

    frame = MagazynFrame(container, config=cfg)
    frame.pack(fill="both", expand=True)
    parent._magazyn_embed = frame
    return frame
# ⏹ KONIEC KODU
