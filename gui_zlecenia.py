# version: 1.15
# Zmiany 1.15: stałe szerokości kolumn z zapisem ręcznej korekty; czytelne ID i obiekt poleceń ogólnych.
# Zmiany 1.14:
# - Timer Dyspozycji nie przebudowuje tabeli co 5 s, jeśli dane się nie zmieniły.
# - Przy rzeczywistym odświeżeniu zachowywane są zaznaczenie oraz pozycja przewijania.
# Zmiany 1.13:
# - Dyspozycje: rozdzielono Typ / ID / Obiekt i dodano Lokalizację oraz Utworzono.
# - Kolumny dopasowują szerokość do najdłuższej widocznej wartości z limitami i poziomym przewijaniem.
# - Lokalizacja i Utworzono mogą być włączane/wyłączane z menu Kolumny.
# Zmiany 1.12:
# - Uproszczono pasek Dyspozycji do Dodaj + Usuń/Ukryj; nawigacja i edycja są dostępne z wiersza.
# - Automatycznych Dyspozycji nie można już trwale usunąć z listy; akcja Ukryj / Pomiń zachowuje powiązanie ze źródłem.
# Zmiany 1.11:
# - Brygadzista i administrator domyślnie widzą wszystkie Dyspozycje; pozostali zachowują widok Moje + Dla wszystkich.
# Zmiany 1.10:
# - Widok Dyspozycji odpina globalny event po zniszczeniu i nie odświeża nieistniejącego Treeview.
# - Usunięto TclError 'invalid command name' po ponownym otwieraniu/przełączaniu Dyspozycji.
# Zmiany 1.9:
# - Termin w tabeli Dyspozycji jest wyświetlany w formacie jak w Maszynach: dzień tygodnia + DD-MM-RR.
# - Zapis terminu w danych pozostaje bez zmian (ISO), zmienia się wyłącznie prezentacja.
# Zmiany 1.8:
# - Automatyczna Dyspozycja przeglądu maszyny synchronizuje start i zamknięcie z wpisem serwisowym maszyny.
# Zmiany 1.7:
# - Dyspozycje automatycznie dodają zadanie dla cyklicznego przeglądu maszyny do 7 dni przed terminem.
# - Automatyczny wpis zachowuje typ Maszyna, konkretną maszynę, opis źródła oraz roczny klucz bez duplikatów.
# Zmiany 1.6:
# - Rozpoczęcie Dyspozycji wykonania rezerwuje potrzebne dostępne stany Magazynu.
# - Zamknięcie rozlicza faktyczną ilość, zużywa rezerwacje i dopiero potem księguje naddatek półproduktu.
# - Usunięcie aktywnej Dyspozycji wykonania zwalnia jej rezerwacje; edycja po rozpoczęciu jest blokowana.
# Zmiany 1.5:
# - Zamknięcie Dyspozycji wykonania zapisuje faktyczną ilość wykonaną.
# - Dla półproduktu naddatek ponad plan automatycznie zwiększa stan Magazynu.
# - Rozliczenie naddatku jest chronione przed podwójnym zaksięgowaniem po ID Dyspozycji.
# Zmiany 1.4:
# - Kolumna przypisania pokazuje osobno zleconego i faktycznego wykonawcę.
# - Rozpoczęcie cudzej Dyspozycji wymaga potwierdzenia i nie zmienia przypisania.
# - Dyspozycja dla wszystkich po rozpoczęciu pokazuje osobę, która ją podjęła.
# Zmiany 1.3:
# - Dodano filtry widoku: Moje + Dla wszystkich, Moje, Dla wszystkich oraz Wszystkie dla brygadzisty/administratora.
# - Dodano filtr statusu: Aktywne, Nowa, W toku, Wstrzymana, Zamknięte i Wszystkie statusy.
# - Sortowanie aktywnych Dyspozycji uwzględnia priorytet przed terminem.
# Zmiany 1.2:
# - Dodano obieg statusów: Nowa -> W toku -> Wstrzymana -> Zamknięta.
# - Przyciski Rozpocznij/Wstrzymaj/Wznów/Zamknij są aktywne zależnie od statusu.
# - Statusy mają czytelne polskie etykiety i kolory; zmiany zapisują kto i kiedy.
# Zmiany 1.1:
# - Nowe i zamykane Dyspozycje zapisują faktycznie zalogowanego użytkownika.
# - Anulowanie okna uwag nie zamyka Dyspozycji.
"""Panel Dyspozycji (dawniej: Zlecenia) – lista oparta o wspólny store Dyspozycji."""

from __future__ import annotations

import datetime as _dt
import json
import logging
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from typing import Any, Callable
from functools import wraps

from config_manager import ConfigManager
from dyspozycje_store import (
    DispatchStorageError,
    delete_dyspozycja,
    validate_dyspozycje_for_write,
    get_dyspozycje_path,
    load_dyspozycje,
    set_dyspozycja_status,
    update_dyspozycja,
)
from dyspozycje_exact_source import resolve_entry, show_exact_entry, source_link
from dyspozycje_sources import load_machine_choices, load_tool_choices
from maszyny_dyspozycje import (
    ensure_due_machine_cycle_dyspozycje,
    sync_machine_review_from_dyspozycja,
)
from services.profile_service import ProfileService
from planowanie_magazyn import (
    WarehouseIntegrationError,
    add_semiproduct_surplus,
    get_operation_settlement,
    reconcile_and_consume_execution,
    release_execution_reservations,
    reserve_execution_requirements,
    stock_snapshot_for_operation,
)

from ui_dialogs_safe import error_box


logger = logging.getLogger(__name__)


_DYSP_COLUMN_WIDTHS = {
    "typ": 160, "id": 90, "obiekt": 220, "zadanie": 300,
    "stan_obiektu": 160, "status_dyspozycji": 110, "przypisane": 120,
    "termin": 100, "za_ile": 150, "priorytet": 100,
    "lokalizacja": 150, "utworzono": 145,
}
_DYSP_COLUMN_MIN_WIDTHS = {**dict.fromkeys(_DYSP_COLUMN_WIDTHS, 60), "typ": 160, "id": 70}
_DYSP_COLUMN_WIDTHS_KEY = "dyspozycje.ui.column_widths"


def _validated_column_widths(saved=None) -> dict[str, int]:
    widths = dict(_DYSP_COLUMN_WIDTHS)
    if isinstance(saved, dict):
        for column in widths:
            value = saved.get(column)
            if isinstance(value, int) and not isinstance(value, bool):
                widths[column] = max(_DYSP_COLUMN_MIN_WIDTHS[column], min(4000, value))
    return widths


def _dysp_ui_config() -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "blink_enabled": True,
        "closed_foreground": "#9ca3af",
        "new_foreground": "#facc15",
        "in_progress_foreground": "#60a5fa",
        "paused_foreground": "#fb923c",
        "new_blink_foreground": "#ffffff",
        "overdue_foreground": "#ef4444",
        "overdue_blink_foreground": "#ffffff",
        "overdue_blink_background": "#7f1d1d",
        "ready_to_close_foreground": "#d97706",
        "new_blink_ms": 2000,
        "overdue_blink_ms": 500,
    }
    try:
        cfg = ConfigManager()
        data = cfg.load()
        ui = (((data or {}).get("dyspozycje") or {}).get("ui") or {})
        out = dict(defaults)
        out.update({k: v for k, v in ui.items() if v not in (None, "")})
        out["new_blink_ms"] = int(
            out.get("new_blink_ms") or defaults["new_blink_ms"]
        )
        out["overdue_blink_ms"] = int(
            out.get("overdue_blink_ms") or defaults["overdue_blink_ms"]
        )
        blink_enabled = out.get("blink_enabled", True)
        if isinstance(blink_enabled, str):
            blink_enabled = blink_enabled.strip().lower() not in {
                "0",
                "false",
                "nie",
                "no",
                "off",
            }
        out["blink_enabled"] = bool(blink_enabled)
        return out
    except Exception:
        return defaults


def _dysp_status(item: dict[str, Any]) -> str:
    return str(item.get("status") or "").strip().lower()


def _dysp_is_closed(item: dict[str, Any]) -> bool:
    return _dysp_status(item) in {
        "zamknieta",
        "zamknięta",
        "closed",
        "done",
        "wykonane",
    }


def _dysp_is_new(item: dict[str, Any]) -> bool:
    return _dysp_status(item) in {"nowa", "new"}


def _dysp_is_in_progress(item: dict[str, Any]) -> bool:
    return _dysp_status(item) == "w_toku"


def _dysp_is_paused(item: dict[str, Any]) -> bool:
    return _dysp_status(item) == "wstrzymana"


def _dysp_is_overdue(item: dict[str, Any]) -> bool:
    if _dysp_is_closed(item) or _dysp_needs_close_confirmation(item):
        return False
    raw = str(item.get("termin") or item.get("deadline") or "").strip()
    if not raw:
        return False
    try:
        deadline = _dt.date.fromisoformat(raw[:10])
        return deadline < _dt.date.today()
    except Exception:
        return False


def _dysp_priority_rank(item: dict[str, Any]) -> int:
    value = str(item.get("priorytet") or "normalny").strip().lower()
    ranks = {
        "krytyczny": 0,
        "critical": 0,
        "wysoki": 1,
        "high": 1,
        "normalny": 2,
        "normal": 2,
        "niski": 3,
        "low": 3,
    }
    return ranks.get(value, 4)


def _dysp_sort_key(item: dict[str, Any]) -> tuple[int, int, str, str]:
    closed = 1 if _dysp_is_closed(item) else 0
    priority = _dysp_priority_rank(item)
    termin = str(item.get("termin") or "9999-12-31")
    created = str(item.get("utworzono") or "")
    return (closed, priority, termin, created)


def _dysp_object_label(item: dict[str, Any]) -> str:
    if item.get("typ_dyspozycji") == "zlecenie_ogolne":
        return str((item.get("meta") or {}).get("object_label") or "Zadanie ogólne")
    object_id = str(
        item.get("obiekt_id")
        or item.get("object_id")
        or item.get("narzedzie_id")
        or item.get("maszyna_id")
        or ""
    ).strip()
    if object_id:
        return object_id
    return "—"


_DYSP_TOOL_STATUS_CACHE: dict[str, str] | None = None
_DYSP_MACHINE_STATUS_CACHE: dict[str, str] | None = None
_DYSP_TOOL_INFO_CACHE: dict[str, dict[str, Any]] | None = None
_DYSP_MACHINE_INFO_CACHE: dict[str, dict[str, Any]] | None = None
_DYSP_ORDER_INFO_CACHE: dict[str, dict[str, Any]] | None = None
_DYSP_WAREHOUSE_INFO_CACHE: dict[str, dict[str, Any]] | None = None


def _normalize_object_id(value: Any) -> set[str]:
    raw = str(value or "").strip()
    if not raw:
        return set()
    out = {raw, raw.lower()}
    if raw.isdigit():
        out.add(str(int(raw)))
        out.add(raw.zfill(3))
    return {item for item in out if item}


def _load_tool_status_cache() -> dict[str, str]:
    global _DYSP_TOOL_STATUS_CACHE
    if _DYSP_TOOL_STATUS_CACHE is not None:
        return _DYSP_TOOL_STATUS_CACHE

    cache: dict[str, str] = {}
    try:
        from gui_narzedzia import _external_load_tools_rows

        rows = _external_load_tools_rows()
    except Exception:
        rows = []

    for row in rows or []:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("id") or row.get("nr") or row.get("numer") or "").strip()
        status = str(row.get("status") or "").strip()
        if not rid or not status:
            continue
        for key in _normalize_object_id(rid):
            cache[key] = status

    _DYSP_TOOL_STATUS_CACHE = cache
    return cache


def _load_machine_rows_with_status_label() -> tuple[
    list[dict], Callable[[Any], str] | None
]:
    from gui_maszyny import _machine_status_label, load_machines_rows

    return load_machines_rows(), _machine_status_label


def _load_machine_status_cache() -> dict[str, str]:
    global _DYSP_MACHINE_STATUS_CACHE
    if _DYSP_MACHINE_STATUS_CACHE is not None:
        return _DYSP_MACHINE_STATUS_CACHE

    cache: dict[str, str] = {}
    try:
        rows, machine_status_label = _load_machine_rows_with_status_label()
    except Exception:
        rows = []
        machine_status_label = None

    for row in rows or []:
        if not isinstance(row, dict):
            continue
        rid = str(
            row.get("id")
            or row.get("nr_ewid")
            or row.get("nr")
            or row.get("numer")
            or ""
        ).strip()
        raw_status = row.get("status")
        if machine_status_label is not None:
            status = machine_status_label(raw_status)
        else:
            status = str(raw_status or "").strip()
        if not rid or not status:
            continue
        for key in _normalize_object_id(rid):
            cache[key] = status

    _DYSP_MACHINE_STATUS_CACHE = cache
    return cache


def _resolve_related_status(item: dict[str, Any]) -> str:
    typ = str(item.get("typ_dyspozycji") or item.get("typ") or "").strip().lower()
    object_id = _dysp_object_label(item)
    variants = _normalize_object_id(object_id)
    if not variants:
        return "—"

    if typ == "narzedzie":
        cache = _load_tool_status_cache()
    elif typ == "maszyna":
        cache = _load_machine_status_cache()
    else:
        return "—"

    for key in variants:
        value = cache.get(key)
        if value:
            return value
    return "—"


def _source_type(item: dict[str, Any]) -> str:
    typ = str(item.get("typ_dyspozycji") or item.get("typ") or "").strip().lower()
    if typ in {"zlecenie_wykonania", "zamowienie"}:
        return "planista"
    if typ == "maszyna":
        return "maszyna"
    if typ == "narzedzie":
        return "narzedzie"
    if typ == "magazyn":
        return "magazyn"
    return ""


def _source_object_id(item: dict[str, Any]) -> str:
    raw = str(
        item.get("obiekt_id")
        or item.get("object_id")
        or item.get("narzedzie_id")
        or item.get("maszyna_id")
        or ""
    ).strip()
    meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
    kind = _source_type(item)
    if kind == "planista":
        if raw.lower().startswith("zlecenie:"):
            raw = raw.split(":", 1)[1].strip()
        return raw or str(
            meta.get("order_id")
            or meta.get("nr_zlecenia")
            or meta.get("zlecenie_id")
            or ""
        ).strip()
    if kind == "magazyn":
        marker = ":surowiec:"
        if marker in raw.casefold():
            return str(meta.get("surowiec") or raw.split(marker, 1)[1]).strip()
        return raw or str(
            meta.get("surowiec")
            or meta.get("item_id")
            or meta.get("kod")
            or ""
        ).strip()
    return raw


def _load_tool_info_cache() -> dict[str, dict[str, Any]]:
    global _DYSP_TOOL_INFO_CACHE
    if _DYSP_TOOL_INFO_CACHE is not None:
        return _DYSP_TOOL_INFO_CACHE
    cache: dict[str, dict[str, Any]] = {}
    try:
        from gui_narzedzia import _external_load_tools_rows
        rows = _external_load_tools_rows()
    except Exception:
        rows = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("id") or row.get("nr") or row.get("numer") or "").strip()
        if not rid:
            continue
        info = {
            "id": rid,
            "name": str(row.get("nazwa") or row.get("name") or "").strip(),
            "status": str(row.get("status") or "").strip(),
            "lokalizacja": str(row.get("lokalizacja") or row.get("location") or "").strip(),
        }
        for key in _normalize_object_id(rid):
            cache[key] = info
    _DYSP_TOOL_INFO_CACHE = cache
    return cache


def _load_machine_info_cache() -> dict[str, dict[str, Any]]:
    global _DYSP_MACHINE_INFO_CACHE
    if _DYSP_MACHINE_INFO_CACHE is not None:
        return _DYSP_MACHINE_INFO_CACHE
    cache: dict[str, dict[str, Any]] = {}
    try:
        rows, status_label = _load_machine_rows_with_status_label()
    except Exception:
        rows, status_label = [], None
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        rid = str(
            row.get("id")
            or row.get("nr_ewid")
            or row.get("nr")
            or row.get("numer")
            or ""
        ).strip()
        if not rid:
            continue
        raw_status = row.get("status")
        status = status_label(raw_status) if status_label is not None else str(raw_status or "").strip()
        info = {
            "id": rid,
            "name": str(row.get("nazwa") or row.get("name") or row.get("typ") or "").strip(),
            "status": status,
            "lokalizacja": str(row.get("lokalizacja") or row.get("location") or "").strip(),
        }
        for key in _normalize_object_id(rid):
            cache[key] = info
    _DYSP_MACHINE_INFO_CACHE = cache
    return cache


def _load_warehouse_info_cache() -> dict[str, dict[str, Any]]:
    global _DYSP_WAREHOUSE_INFO_CACHE
    if _DYSP_WAREHOUSE_INFO_CACHE is not None:
        return _DYSP_WAREHOUSE_INFO_CACHE

    cache: dict[str, dict[str, Any]] = {}
    try:
        from gui_magazyn import _load_data
        items, _order = _load_data()
    except Exception:
        items = {}

    for item_id, row in (items or {}).items():
        if not isinstance(row, dict):
            continue
        rid = str(
            row.get("id")
            or row.get("kod")
            or row.get("symbol")
            or item_id
            or ""
        ).strip()
        if not rid:
            continue
        try:
            stan = float(str(row.get("stan", row.get("ilosc", row.get("ilość", 0))) or 0).replace(",", "."))
        except Exception:
            stan = 0.0
        try:
            rezerwacje = max(0.0, float(str(row.get("rezerwacje", 0) or 0).replace(",", ".")))
        except Exception:
            rezerwacje = 0.0
        cache[rid.casefold()] = {
            "id": rid,
            "name": str(row.get("nazwa") or row.get("name") or "").strip(),
            "typ": str(row.get("typ") or row.get("type") or "").strip(),
            "stan": stan,
            "rezerwacje": rezerwacje,
            "dostepne": max(0.0, stan - rezerwacje),
            "jednostka": str(row.get("jednostka") or row.get("jm") or "").strip(),
            "rozmiar": str(row.get("rozmiar") or row.get("wymiar") or row.get("fi") or "").strip(),
            "lokalizacja": str(row.get("lokalizacja") or row.get("location") or "").strip(),
        }

    _DYSP_WAREHOUSE_INFO_CACHE = cache
    return cache


def _load_order_info_cache() -> dict[str, dict[str, Any]]:
    global _DYSP_ORDER_INFO_CACHE
    if _DYSP_ORDER_INFO_CACHE is not None:
        return _DYSP_ORDER_INFO_CACHE
    cache: dict[str, dict[str, Any]] = {}
    try:
        import zlecenia_logika as ZL
        rows = ZL.list_zlecenia()
    except Exception:
        rows = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("id") or "").strip()
        if rid:
            cache[rid.casefold()] = dict(row)
    _DYSP_ORDER_INFO_CACHE = cache
    return cache


def _source_live_info(item: dict[str, Any]) -> dict[str, Any] | None:
    kind = _source_type(item)
    object_id = _source_object_id(item)
    if not kind or not object_id:
        return None
    if kind == "planista":
        return _load_order_info_cache().get(object_id.casefold())
    if kind == "magazyn":
        return _load_warehouse_info_cache().get(object_id.casefold())
    cache = _load_machine_info_cache() if kind == "maszyna" else _load_tool_info_cache()
    for key in _normalize_object_id(object_id):
        info = cache.get(key)
        if info:
            return info
    return None


def _has_source_navigation(item: dict[str, Any]) -> bool:
    return bool(_source_type(item) and _source_object_id(item))


def _is_linked_source_disposition(item: dict[str, Any]) -> bool:
    # Planista/Maszyny/Narzędzia mają własny workflow stanu i blokują drugi
    # edytor w Dyspozycjach. Magazyn dostaje nawigację i dane live, ale ręczne
    # dyspozycje magazynowe zachowują dotychczasowe akcje statusu.
    link = source_link(item)
    if link is not None and link["kind"] != "machine_cycle":
        # Ręczne polecenie ma własny obieg; zmiana jego stanu nie zamyka awarii ani zadania źródłowego.
        return False
    return bool(
        _source_type(item) in {"planista", "maszyna", "narzedzie"}
        and _source_object_id(item)
    )


def _source_object_label(item: dict[str, Any]) -> str:
    kind = _source_type(item)
    object_id = _source_object_id(item)
    live = _source_live_info(item)
    if not kind or not object_id:
        return _dysp_object_label(item)
    if kind == "planista":
        return f"Planista • {object_id}"
    if kind == "magazyn":
        name = str((live or {}).get("name") or "").strip()
        return f"Magazyn • {object_id}" + (f" {name}" if name else "")
    label = "Maszyna" if kind == "maszyna" else "Narzędzie"
    name = str((live or {}).get("name") or "").strip()
    return f"{label} • {object_id}" + (f" {name}" if name else "")


def _source_type_label(item: dict[str, Any]) -> str:
    kind = _source_type(item)
    labels = {
        "planista": "Planista",
        "magazyn": "Magazyn",
        "maszyna": "Maszyna",
        "narzedzie": "Narzędzie",
    }
    return labels.get(kind, _dysp_type_label(item))


def _general_object_display(item: dict[str, Any]) -> tuple[str, str]:
    """Odczytaj powiązanie do prezentacji, bez zmiany identyfikatora w danych."""
    meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
    raw = str(item.get("obiekt_id") or "").strip()
    parts = raw.split(":", 2)
    subtype = parts[1].casefold() if len(parts) > 1 and parts[0].casefold() == "ogolne" else ""
    if subtype == "inne" or meta.get("zakres_ogolny") == "Inne zadanie":
        return "—", "Zadanie własne"
    oid = str(meta.get("powiazanie_id") or (parts[2] if subtype and len(parts) == 3 else "")).strip()
    label = str(meta.get("object_label") or "").strip()
    if oid:
        for separator in (" — ", " - ", " | "):
            if label.startswith(oid + separator):
                label = label[len(oid + separator):].strip()
                break
        if label == oid:
            label = ""
    if subtype == "pozycja":
        live = _load_order_info_cache().get(oid.casefold(), {})
        product = str(live.get("produkt") or meta.get("produkt") or "").strip()
        label = product or label.split(" — pozostało", 1)[0].strip() or "Pozycja zlecenia"
    elif subtype == "polprodukt":
        name = str(meta.get("polprodukt_nazwa") or "").strip()
        code = str(meta.get("polprodukt_kod") or "").strip()
        label = f"Półprodukt: {name} [{code}]" if name and code and name != code else (
            f"Półprodukt: {name or code}" if name or code else label
        )
    elif subtype == "calosc":
        label = "Całe zlecenie"
    elif subtype in {"maszyna", "narzędzie", "narzedzie"}:
        cache = _load_machine_info_cache() if subtype == "maszyna" else _load_tool_info_cache()
        for key in _normalize_object_id(oid):
            name = str((cache.get(key) or {}).get("name") or "").strip()
            if name:
                label = name
                break
        label = label or ("Maszyna" if subtype == "maszyna" else "Narzędzie")
    return oid or "—", label or "Zadanie ogólne"


def _source_id_label(item: dict[str, Any]) -> str:
    if item.get("typ_dyspozycji") == "zlecenie_ogolne":
        return _general_object_display(item)[0]
    return _source_object_id(item) or _dysp_object_label(item) or "—"


def _source_name_label(item: dict[str, Any]) -> str:
    if item.get("typ_dyspozycji") == "zlecenie_ogolne":
        return _general_object_display(item)[1]
    kind = _source_type(item)
    live = _source_live_info(item) or {}
    if kind == "planista":
        value = str(
            live.get("produkt")
            or live.get("product_code")
            or live.get("nazwa")
            or live.get("name")
            or ""
        ).strip()
        return value or "—"
    if kind == "magazyn":
        name = str(live.get("name") or "").strip()
        size = str(live.get("rozmiar") or "").strip()
        if name and size and size.casefold() not in name.casefold():
            return f"{name} {size}"
        return name or "—"
    name = str(live.get("name") or "").strip()
    return name or "—"


def _source_location_label(item: dict[str, Any]) -> str:
    live = _source_live_info(item) or {}
    meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
    return str(
        live.get("lokalizacja")
        or live.get("location")
        or item.get("lokalizacja")
        or item.get("location")
        or meta.get("lokalizacja")
        or meta.get("location")
        or ""
    ).strip() or "—"


def _format_dysp_created(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return "—"
    normalized = raw.replace("Z", "+00:00")
    try:
        parsed = _dt.datetime.fromisoformat(normalized)
        return parsed.strftime("%d-%m-%y %H:%M")
    except Exception:
        pass
    try:
        parsed_date = _dt.date.fromisoformat(raw[:10])
        return parsed_date.strftime("%d-%m-%y")
    except Exception:
        return raw


def _live_object_state_label(item: dict[str, Any]) -> str:
    kind = _source_type(item)
    live = _source_live_info(item)
    if not live:
        return _dysp_related_status_label(item)
    if kind == "planista":
        try:
            qty = float(live.get("ilosc") or 0)
            done = float(live.get("wykonano") or 0)
            qty_txt = str(int(qty)) if qty.is_integer() else f"{qty:g}"
            done_txt = str(int(done)) if done.is_integer() else f"{done:g}"
        except Exception:
            qty_txt = str(live.get("ilosc") or "0")
            done_txt = str(live.get("wykonano") or "0")
        status = str(live.get("status") or "").strip()
        return f"{done_txt}/{qty_txt} szt." + (f" • {status}" if status else "")
    if kind == "magazyn":
        stan = float(live.get("stan") or 0)
        dostepne = float(live.get("dostepne") or 0)
        unit = str(live.get("jednostka") or "").strip()
        suffix = f" {unit}" if unit else ""
        return f"Stan {stan:g}{suffix} • dostępne {dostepne:g}{suffix}"
    return str(live.get("status") or "—").strip() or "—"


def _task_label(item: dict[str, Any]) -> str:
    kind = _source_type(item)
    live = _source_live_info(item)
    if kind == "planista" and live:
        product = str(live.get("produkt") or live.get("product_code") or "").strip()
        return f"Wykonanie produktu {product}" if product else _dysp_title_label(item)
    return _dysp_title_label(item)


def _dysp_title_label(item: dict[str, Any]) -> str:
    return str(item.get("tytul") or item.get("opis") or "Dyspozycja").strip()


def _dysp_needs_close_confirmation(item: dict[str, Any]) -> bool:
    """Starsza dyspozycja aktywna mimo pełnego wykonania zlecenia."""
    if _dysp_is_closed(item) or _source_type(item) != "planista":
        return False
    live = _source_live_info(item)
    if not live:
        return False
    import zlecenia_logika as ZL
    return ZL._production_fully_done(live)


def _dysp_status_label(item: dict[str, Any]) -> str:
    if _dysp_needs_close_confirmation(item):
        return "Do zamknięcia"
    labels = {
        "nowa": "Nowa",
        "w_toku": "W toku",
        "wstrzymana": "Wstrzymana",
        "zamknieta": "Zamknięta",
    }
    status = _dysp_status(item) or "nowa"
    meta = item.get("meta")
    history = meta.get("historia_statusow") if isinstance(meta, dict) else None
    if (item.get("typ_dyspozycji") == "magazyn" and status == "nowa"
            and isinstance(history, list) and history and isinstance(history[-1], dict)
            and history[-1].get("powod") == "Brak pojawił się ponownie"):
        return "Nowa · brak wrócił"
    return labels.get(status, str(item.get("status") or "Nowa").strip() or "Nowa")


def _dysp_type_label(item: dict[str, Any]) -> str:
    value = str(item.get("typ_dyspozycji") or item.get("typ") or "").strip()
    if value == "zlecenie_wykonania":
        return "zlecenie wykonania"
    if value == "zlecenie_ogolne":
        return "Zlecenie ogólne"
    return value or "—"


def _dysp_assigned_label(item: dict[str, Any]) -> str:
    for_all = item.get("dla_wszystkich") is True
    assigned = str(item.get("przypisane_do") or "").strip()
    base = "wszyscy" if for_all else (assigned or "—")
    performer = str(item.get("wykonuje") or "").strip()
    if not performer:
        return base
    mismatch = bool(
        not for_all
        and assigned
        and assigned.lower() != performer.lower()
    )
    prefix = "⚠ " if mismatch else ""
    return f"{prefix}{base} → {performer}"


def _dysp_related_status_label(item: dict[str, Any]) -> str:
    meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
    value = str(
        item.get("status_obiektu")
        or item.get("status_narzedzia")
        or item.get("status_maszyny")
        or meta.get("status_obiektu")
        or meta.get("status")
        or ""
    ).strip()
    if value:
        return value
    return _resolve_related_status(item)


_DYSP_WEEKDAY_LABELS_PL = ("Pon", "Wt", "Śr", "Czw", "Pt", "Sob", "Nie")


def _format_dysp_deadline(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return "—"
    try:
        parsed_date = _dt.date.fromisoformat(raw[:10])
    except Exception:
        return raw

    weekday = _DYSP_WEEKDAY_LABELS_PL[parsed_date.weekday()]
    date_text = parsed_date.strftime("%d-%m-%y")

    time_text = ""
    if len(raw) >= 16 and ("T" in raw[:16] or " " in raw[:16]):
        candidate = raw[11:16]
        if len(candidate) == 5 and candidate[2] == ":":
            time_text = candidate

    return f"{weekday} {date_text}" + (f" {time_text}" if time_text else "")


def _dysp_due_in_label(item: dict[str, Any]) -> str:
    if _dysp_is_closed(item):
        return "—"
    raw = str(item.get("termin") or item.get("deadline") or "").strip()
    if not raw:
        return "—"
    try:
        deadline = _dt.date.fromisoformat(raw[:10])
    except Exception:
        return "—"
    days = (deadline - _dt.date.today()).days
    if days == 0:
        return "dziś"
    if days == 1:
        return "jutro"
    return f"{days} dni"


def _dysp_priority_label(item: dict[str, Any]) -> str:
    return str(item.get("priorytet") or "normalny").strip() or "normalny"


def _resolve_creator() -> Callable[..., tk.Toplevel] | None:
    try:
        from gui_dyspozycje_creator import open_dyspozycje_creator  # type: ignore

        return open_dyspozycje_creator
    except Exception:
        return None


def _is_automatic_disposition(item: dict[str, Any]) -> bool:
    from dyspozycje_pracownicze import is_automatic_disposition
    return is_automatic_disposition(item)


def _is_hidden_disposition(item: dict[str, Any]) -> bool:
    if not isinstance(item, dict):
        return False
    meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
    return bool(meta.get("ukryta") or meta.get("hidden"))


def _load_orders_rows() -> list[dict]:
    rows = load_dyspozycje(strict=True)
    return [
        row
        for row in rows
        if isinstance(row, dict) and not _is_hidden_disposition(row)
    ]


def _dysp_rows_signature(rows: list[dict]) -> str:
    """Stabilny podpis danych używany do pominięcia zbędnego przebudowania tabeli."""
    try:
        return json.dumps(
            rows,
            ensure_ascii=False,
            sort_keys=True,
            default=str,
            separators=(",", ":"),
        )
    except Exception:
        return repr(rows)


class _AfterGuard:
    """Helper zabezpieczający wywołania `after` przed zniszczeniem widgetu."""

    def __init__(self, widget: tk.Misc) -> None:
        self._widget = widget
        self._tokens: list[str] = []

    def call_later(self, ms: int, callback: Callable[[], None]) -> str | None:
        try:
            token = self._widget.after(ms, callback)
        except Exception:  # pragma: no cover - brak w testach GUI
            logger.exception("[DYSP] after() failed")
            return None
        self._tokens.append(token)
        return token

    def cancel_all(self) -> None:
        for token in self._tokens:
            try:
                self._widget.after_cancel(token)
            except Exception:  # pragma: no cover - brak w testach GUI
                continue
        self._tokens.clear()


def _guard_dispatch_write(fn):
    @wraps(fn)
    def checked(self, *args, **kwargs):
        try:
            validate_dyspozycje_for_write()
            return fn(self, *args, **kwargs)
        except DispatchStorageError as exc:
            messagebox.showerror("Dyspozycje", str(exc), parent=self)
            return False
    return checked


class ZleceniaView(ttk.Frame):
    """Widok listy Dyspozycji z automatycznym odświeżaniem."""

    _REFRESH_INTERVAL_MS = 5000

    def __init__(self, master: tk.Widget) -> None:
        super().__init__(master, padding=8)
        self._login_user = self._resolve_login_user()
        self._login_role = self._resolve_login_role()
        self._can_view_all = self._login_role in {"brygadzista", "administrator", "admin"}
        self._after = _AfterGuard(self)
        self._refresh_error_shown = False
        self._last_rows_signature: str | None = None
        self._order_rows: dict[str, dict] = {}
        self._order_ids: dict[str, str] = {}
        self._dysp_ui = _dysp_ui_config()
        self._open_order_creator = _resolve_creator()
        self._dysp_event_root: tk.Misc | None = None
        self._dysp_event_bind_id: str | None = None
        self._optional_column_vars = {
            "lokalizacja": tk.BooleanVar(value=True),
            "utworzono": tk.BooleanVar(value=True),
        }
        self._build_toolbar()
        self._build_tree()
        self._bind_orders_event()
        self.bind("<Destroy>", self._on_destroy, add=True)
        self._refresh()
        self._schedule_refresh()

    def _resolve_login_user(self) -> str:
        attrs = (
            "login_sesji",
            "current_user",
            "user_login",
            "active_login",
            "_wm_login",
            "login",
        )
        for attr in attrs:
            value = getattr(self.master, attr, None)
            if isinstance(value, str) and value.strip():
                return value.strip()
        try:
            root = self.winfo_toplevel()
        except Exception:
            root = None
        if root is not None:
            for attr in attrs:
                value = getattr(root, attr, None)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        try:
            active = ProfileService.ensure_active_user_or_none()
        except Exception:
            active = None
        return str(active or "").strip()

    def _resolve_login_role(self) -> str:
        login = str(self._login_user or "").strip().lower()
        try:
            profile = ProfileService.get_active_profile()
        except Exception:
            profile = None
        if isinstance(profile, dict):
            role = str(profile.get("rola") or profile.get("role") or "").strip().lower()
            if role:
                return role
        if login:
            try:
                for profile in ProfileService.list_profiles():
                    if str(profile.get("login") or "").strip().lower() != login:
                        continue
                    return str(profile.get("role") or "").strip().lower()
            except Exception:
                pass
        return ""

    # region UI helpers -------------------------------------------------
    def _build_toolbar(self) -> None:
        toolbar = ttk.Frame(self)
        toolbar.pack(fill="x", pady=(0, 6))

        btn_add = ttk.Button(toolbar, text="Dodaj Dyspozycję")
        if self._open_order_creator:
            btn_add.configure(command=self._on_add)
        else:
            btn_add.state(["disabled"])
        btn_add.pack(side="left")

        from dyspozycje_access import ACTION_ADD, is_role_action_allowed
        self.btn_new_wizard = ttk.Button(toolbar, text="Dodaj dyspozycję (nowy kreator)",
                                         command=self._on_add_wizard)
        if not self._open_order_creator or not is_role_action_allowed(self._login_role, ACTION_ADD):
            self.btn_new_wizard.state(["disabled"])
        self.btn_new_wizard.pack(side="left", padx=(8, 0))


        self.btn_remove = ttk.Button(
            toolbar,
            text="Usuń Dyspozycję",
            command=self._on_delete,
        )
        self.btn_remove.pack(side="left", padx=(8, 0))
        from dyspozycje_access import ACTION_EDIT, is_role_action_allowed
        self.btn_sync_planista = ttk.Button(
            toolbar, text="Synchronizuj z Planistą", command=self._on_sync_planista,
        )
        self.btn_sync_planista.pack(side="left", padx=(8, 0))
        if not is_role_action_allowed(self._login_role, ACTION_EDIT):
            self.btn_sync_planista.state(["disabled"])

        ttk.Button(toolbar, text="Wydruk dla pracownika", command=self._on_print_employee).pack(side="left", padx=(8, 0))
        filters = ttk.Frame(toolbar)
        filters.pack(side="right")

        self.columns_menu_button = ttk.Menubutton(filters, text="Kolumny")
        self.columns_menu = tk.Menu(self.columns_menu_button, tearoff=False)
        self.columns_menu_button.configure(menu=self.columns_menu)
        self.columns_menu.add_checkbutton(
            label="Lokalizacja",
            variable=self._optional_column_vars["lokalizacja"],
            command=self._apply_visible_columns,
        )
        self.columns_menu.add_checkbutton(
            label="Utworzono",
            variable=self._optional_column_vars["utworzono"],
            command=self._apply_visible_columns,
        )
        self.columns_menu_button.pack(side="left", padx=(0, 10))

        ttk.Label(filters, text="Widok:").pack(side="left", padx=(0, 4))
        scope_values = ["Moje + Dla wszystkich", "Moje", "Dla wszystkich"]
        if self._can_view_all:
            scope_values.append("Wszystkie")
        default_scope = "Wszystkie" if self._can_view_all else "Moje + Dla wszystkich"
        self._scope_filter_var = tk.StringVar(value=default_scope)
        self.scope_filter = ttk.Combobox(
            filters,
            textvariable=self._scope_filter_var,
            values=scope_values,
            state="readonly",
            width=22,
        )
        self.scope_filter.pack(side="left", padx=(0, 10))
        self.scope_filter.bind("<<ComboboxSelected>>", self._on_filters_changed, add=True)

        ttk.Label(filters, text="Status:").pack(side="left", padx=(0, 4))
        self._status_filter_var = tk.StringVar(value="Aktywne")
        self.status_filter = ttk.Combobox(
            filters,
            textvariable=self._status_filter_var,
            values=(
                "Aktywne",
                "Nowa",
                "W toku",
                "Wstrzymana",
                "Zamknięte",
                "Wszystkie statusy",
            ),
            state="readonly",
            width=17,
        )
        self.status_filter.pack(side="left")
        self.status_filter.bind("<<ComboboxSelected>>", self._on_filters_changed, add=True)

        groups = ttk.Frame(self)
        groups.pack(fill="x", pady=(0, 6))
        self._task_group_var = tk.StringVar(value="employee")
        for value, label in (
            ("employee", "Polecenia pracy"),
            ("automatic", "Dyspozycje automatyczne"),
        ):
            ttk.Radiobutton(
                groups, text=label, variable=self._task_group_var, value=value,
                style="Toolbutton", command=self._on_filters_changed,
            ).pack(side="left", padx=(0, 6))

    def _build_tree(self) -> None:
        self._tree_columns = (
            "typ",
            "id",
            "obiekt",
            "zadanie",
            "stan_obiektu",
            "status_dyspozycji",
            "przypisane",
            "termin",
            "za_ile",
            "priorytet",
            "lokalizacja",
            "utworzono",
        )
        self._tree_headings = {
            "typ": "Typ",
            "id": "ID",
            "obiekt": "Obiekt",
            "zadanie": "Zadanie",
            "stan_obiektu": "Stan obiektu",
            "status_dyspozycji": "Status",
            "przypisane": "Przypisane",
            "termin": "Termin",
            "za_ile": "Za ile",
            "priorytet": "Priorytet",
            "lokalizacja": "Lokalizacja",
            "utworzono": "Utworzono",
        }
        try:
            saved_widths = ConfigManager().get(_DYSP_COLUMN_WIDTHS_KEY, {})
        except Exception:
            logger.exception("[DYSP] Nie udało się odczytać szerokości kolumn.")
            saved_widths = {}
        self._column_widths = _validated_column_widths(saved_widths)
        self._resizing_column = False

        tree_frame = ttk.Frame(self)
        tree_frame.pack(fill="both", expand=True)

        self.tree = ttk.Treeview(
            tree_frame,
            columns=self._tree_columns,
            show="headings",
        )
        for column in self._tree_columns:
            self.tree.heading(column, text=self._tree_headings[column])
            self.tree.column(
                column,
                width=self._column_widths[column],
                minwidth=_DYSP_COLUMN_MIN_WIDTHS[column],
                anchor="w" if column in {
                    "obiekt",
                    "zadanie",
                    "stan_obiektu",
                    "przypisane",
                    "lokalizacja",
                } else "center",
                stretch=False,
            )

        x_scroll = ttk.Scrollbar(
            tree_frame,
            orient="horizontal",
            command=self.tree.xview,
        )
        self.tree.configure(xscrollcommand=x_scroll.set)

        self._apply_dysp_ui_config()
        self.tree.pack(fill="both", expand=True)
        x_scroll.pack(fill="x", side="bottom")
        self._apply_visible_columns()

        self.tree.bind("<ButtonPress-1>", self._on_column_resize_start, add=True)
        self.tree.bind("<ButtonRelease-1>", self._on_column_resize_end, add=True)
        self.tree.bind("<Double-1>", self._on_double_click, add=True)
        self.tree.bind(
            "<<TreeviewSelect>>",
            lambda _event: self._update_status_actions(),
            add=True,
        )
        self._update_status_actions()
        self._ensure_blink_started()

    def _visible_tree_columns(self) -> tuple[str, ...]:
        optional = {
            "lokalizacja": bool(self._optional_column_vars["lokalizacja"].get()),
            "utworzono": bool(self._optional_column_vars["utworzono"].get()),
        }
        return tuple(
            column
            for column in self._tree_columns
            if column not in optional or optional[column]
        )

    def _apply_visible_columns(self) -> None:
        if not hasattr(self, "tree"):
            return
        try:
            self.tree.configure(displaycolumns=self._visible_tree_columns())
        except Exception:
            return

    def _on_column_resize_start(self, event) -> None:
        self._resizing_column = self.tree.identify_region(event.x, event.y) == "separator"

    def _on_column_resize_end(self, _event) -> None:
        if self._resizing_column:
            self._resizing_column = False
            self.after_idle(self._save_column_widths)

    def _save_column_widths(self) -> None:
        try:
            if not self.tree.winfo_exists():
                return
            widths = _validated_column_widths({
                column: int(self.tree.column(column, "width"))
                for column in self._tree_columns
            })
            if widths == self._column_widths:
                return
            cfg = ConfigManager()
            cfg.set(_DYSP_COLUMN_WIDTHS_KEY, widths)
            cfg.save()
            self._column_widths = widths
        except Exception:
            logger.exception("[DYSP] Nie udało się zapisać szerokości kolumn.")

    def _apply_dysp_ui_config(self) -> None:
        self._dysp_ui = _dysp_ui_config()
        ui = self._dysp_ui
        try:
            style = ttk.Style(self.tree)
            style.configure(
                "Dyspozycje.Treeview", font=("Segoe UI", 11), rowheight=30
            )
            style.configure(
                "Dyspozycje.Treeview.Heading", font=("Segoe UI", 11, "bold")
            )
            self.tree.configure(style="Dyspozycje.Treeview")
        except Exception:
            pass

        self.tree.tag_configure("dysp_closed", foreground=ui["closed_foreground"])
        self.tree.tag_configure(
            "dysp_in_progress", foreground=ui["in_progress_foreground"]
        )
        self.tree.tag_configure(
            "dysp_ready_to_close", foreground=ui["ready_to_close_foreground"]
        )
        self.tree.tag_configure("dysp_paused", foreground=ui["paused_foreground"])
        self.tree.tag_configure("dysp_new", foreground=ui["new_foreground"])
        self.tree.tag_configure(
            "dysp_new_blink", foreground=ui["new_blink_foreground"]
        )
        self.tree.tag_configure("dysp_overdue", foreground=ui["overdue_foreground"])
        self.tree.tag_configure(
            "dysp_overdue_blink",
            foreground=ui["overdue_blink_foreground"],
            background=ui["overdue_blink_background"],
        )

    def _ensure_blink_started(self) -> None:
        if not self._dysp_ui.get("blink_enabled", True):
            return
        if getattr(self.tree, "_wm_dysp_blink_started", False):
            return
        self.tree._wm_dysp_blink_started = True
        self._blink_state = {"new": False, "overdue": False}
        self._blink_dysp_new()
        self._blink_dysp_overdue()

    def _blink_dysp_new(self) -> None:
        self._blink_state["new"] = not self._blink_state["new"]
        for iid in self.tree.get_children(""):
            tags = set(self.tree.item(iid, "tags") or ())
            if "dysp_new" in tags or "dysp_new_blink" in tags:
                tags.discard("dysp_new")
                tags.discard("dysp_new_blink")
                tags.add("dysp_new_blink" if self._blink_state["new"] else "dysp_new")
                self.tree.item(iid, tags=tuple(tags))
        if not self._dysp_ui.get("blink_enabled", True):
            self.tree._wm_dysp_blink_started = False
            return
        try:
            self.tree.after(
                int(self._dysp_ui.get("new_blink_ms", 2000)),
                self._blink_dysp_new,
            )
        except Exception:
            pass

    def _blink_dysp_overdue(self) -> None:
        self._blink_state["overdue"] = not self._blink_state["overdue"]
        for iid in self.tree.get_children(""):
            tags = set(self.tree.item(iid, "tags") or ())
            if "dysp_overdue" in tags or "dysp_overdue_blink" in tags:
                tags.discard("dysp_overdue")
                tags.discard("dysp_overdue_blink")
                if self._blink_state["overdue"]:
                    tags.add("dysp_overdue_blink")
                else:
                    tags.add("dysp_overdue")
                self.tree.item(iid, tags=tuple(tags))
        if not self._dysp_ui.get("blink_enabled", True):
            self.tree._wm_dysp_blink_started = False
            return
        try:
            self.tree.after(
                int(self._dysp_ui.get("overdue_blink_ms", 500)),
                self._blink_dysp_overdue,
            )
        except Exception:
            pass

    # endregion ---------------------------------------------------------

    def _view_is_alive(self) -> bool:
        try:
            return bool(self.winfo_exists() and self.tree.winfo_exists())
        except Exception:
            return False

    def _on_dyspozycje_updated(self, _event: Any = None) -> None:
        if not self._view_is_alive():
            return
        self._reload_orders()

    def _bind_orders_event(self) -> None:
        # kompatybilność wsteczna – lokalny bind znika razem z widokiem
        self.bind("<<OrdersUpdated>>", self._on_dyspozycje_updated, add=True)
        try:
            root = self.winfo_toplevel()
        except Exception:
            root = None
        if not root:
            return
        # Event jest emitowany na root, więc zapamiętujemy identyfikator binda
        # i odpinamy dokładnie ten callback przy niszczeniu ZleceniaView.
        try:
            bind_id = root.bind(
                "<<DyspozycjeUpdated>>",
                self._on_dyspozycje_updated,
                add="+",
            )
        except Exception:
            bind_id = None
        self._dysp_event_root = root
        self._dysp_event_bind_id = str(bind_id) if bind_id else None

    def _on_filters_changed(self, _event: Any = None) -> None:
        self._refresh(force=True)

    def _filter_rows(self, rows: list[dict]) -> list[dict]:
        login = str(self._login_user or "").strip().lower()
        scope = str(self._scope_filter_var.get() or "Moje + Dla wszystkich").strip()
        status_filter = str(self._status_filter_var.get() or "Aktywne").strip()
        filtered: list[dict] = []
        from dyspozycje_pracownicze import matches_task_group
        group_var = getattr(self, "_task_group_var", None)
        group = group_var.get() if group_var is not None else "all"

        for item in rows:
            if not matches_task_group(item, group):
                continue

            assigned = str(item.get("przypisane_do") or "").strip().lower()
            for_all = item.get("dla_wszystkich") is True
            mine = bool(login and assigned == login and not for_all)

            if scope == "Moje":
                scope_match = mine
            elif scope == "Dla wszystkich":
                scope_match = for_all
            elif scope == "Wszystkie" and self._can_view_all:
                scope_match = True
            else:
                scope_match = mine or for_all

            if not scope_match:
                continue

            status = _dysp_status(item)
            if status_filter == "Aktywne":
                status_match = not _dysp_is_closed(item)
            elif status_filter == "Nowa":
                status_match = _dysp_is_new(item)
            elif status_filter == "W toku":
                status_match = _dysp_is_in_progress(item)
            elif status_filter == "Wstrzymana":
                status_match = _dysp_is_paused(item)
            elif status_filter == "Zamknięte":
                status_match = _dysp_is_closed(item)
            else:
                status_match = True

            if status_match:
                filtered.append(item)

        return filtered

    def _fill_orders_table(self, rows: list[dict]) -> None:
        selection = self.tree.selection()
        selected_iid = selection[0] if selection else ""
        try:
            yview = self.tree.yview()
        except Exception:
            yview = ()
        try:
            xview = self.tree.xview()
        except Exception:
            xview = ()

        for item in self.tree.get_children():
            self.tree.delete(item)
        self._order_rows = {}
        self._order_ids = {}
        filtered_rows = self._filter_rows(rows)
        for idx, order in enumerate(sorted(filtered_rows, key=_dysp_sort_key)):
            if not isinstance(order, dict):
                continue
            order_id = (
                order.get("id")
                or order.get("nr")
                or order.get("kod")
                or order.get("numer")
            )
            order_key = str(order_id) if order_id is not None else ""
            iid = order_key if order_key else f"row-{idx}"
            tags: list[str] = []
            if _dysp_is_closed(order):
                tags.append("dysp_closed")
            elif _dysp_is_overdue(order):
                tags.append("dysp_overdue")
            elif _dysp_needs_close_confirmation(order):
                tags.append("dysp_ready_to_close")
            elif _dysp_is_new(order):
                tags.append("dysp_new")
            elif _dysp_is_in_progress(order):
                tags.append("dysp_in_progress")
            elif _dysp_is_paused(order):
                tags.append("dysp_paused")
            try:
                self.tree.insert(
                    "",
                    "end",
                    values=(
                        _source_type_label(order),
                        _source_id_label(order),
                        _source_name_label(order),
                        _task_label(order),
                        _live_object_state_label(order),
                        _dysp_status_label(order),
                        _dysp_assigned_label(order),
                        _format_dysp_deadline(order.get("termin") or order.get("deadline")),
                        _dysp_due_in_label(order),
                        _dysp_priority_label(order),
                        _source_location_label(order),
                        _format_dysp_created(
                            order.get("utworzono")
                            or order.get("created_at")
                            or order.get("created")
                        ),
                    ),
                    iid=iid,
                    tags=tuple(tags),
                )
            except Exception as exc:  # pragma: no cover - wymagane GUI
                logger.exception("[DYSP] Błąd dodawania Dyspozycji do listy: %s", exc)
                continue
            self._order_rows[iid] = order
            if order_key:
                self._order_ids[iid] = order_key
        if selected_iid:
            try:
                if self.tree.exists(selected_iid):
                    self.tree.selection_set(selected_iid)
                    self.tree.focus(selected_iid)
            except Exception:
                pass
        try:
            if yview:
                self.tree.yview_moveto(yview[0])
        except Exception:
            pass
        try:
            if xview:
                self.tree.xview_moveto(xview[0])
        except Exception:
            pass
        self._update_status_actions()

    def _reload_orders(self) -> None:
        if not self._view_is_alive():
            return
        global _DYSP_TOOL_STATUS_CACHE, _DYSP_MACHINE_STATUS_CACHE
        global _DYSP_TOOL_INFO_CACHE, _DYSP_MACHINE_INFO_CACHE, _DYSP_ORDER_INFO_CACHE
        global _DYSP_WAREHOUSE_INFO_CACHE
        _DYSP_TOOL_STATUS_CACHE = None
        _DYSP_MACHINE_STATUS_CACHE = None
        _DYSP_TOOL_INFO_CACHE = None
        _DYSP_MACHINE_INFO_CACHE = None
        _DYSP_ORDER_INFO_CACHE = None
        _DYSP_WAREHOUSE_INFO_CACHE = None
        self._apply_dysp_ui_config()
        self._ensure_blink_started()
        try:
            rows = load_dyspozycje(strict=True)
        except DispatchStorageError as exc:
            messagebox.showerror("Dyspozycje", str(exc), parent=self)
            return
        except Exception as exc:  # pragma: no cover - wymagane GUI
            logger.exception("[DYSP] Błąd wczytywania listy Dyspozycji: %s", exc)
            return
        cleaned = [row for row in rows if isinstance(row, dict)]
        self._last_rows_signature = _dysp_rows_signature(cleaned)
        self._fill_orders_table(cleaned)

    # region Actions ----------------------------------------------------
    def _on_add(self) -> None:
        self._open_add_dialog()

    def _on_add_wizard(self) -> None:
        from dyspozycje_access import ACTION_ADD, is_role_action_allowed

        if not is_role_action_allowed(self._login_role, ACTION_ADD):
            messagebox.showwarning("Dyspozycje", "Nie masz uprawnień do dodawania dyspozycji.", parent=self)
            return
        self._open_add_dialog(wizard=True)

    def _open_add_dialog(self, *, wizard=False) -> None:
        if not self._open_order_creator:
            return
        if hasattr(self, "_task_group_var"):
            self._task_group_var.set("employee")
            self._status_filter_var.set("Aktywne")
            self._refresh(force=True)
        try:
            self._open_order_creator(
                self,
                autor=self._login_user,
                context={"modul_zrodlowy": "dyspozycje", "typ_dyspozycji": "zlecenie_ogolne",
                         **({"kreator_krokowy": True} if wizard else {})},
            )
        except Exception as exc:  # pragma: no cover - wymagane GUI
            logger.exception("[DYSP] Błąd otwierania kreatora: %s", exc)
            error_box(
                self,
                "Dyspozycje",
                f"Nie udało się otworzyć kreatora Dyspozycji.\n{exc}",
            )

    def _on_edit(self) -> None:
        if not self._open_order_creator:
            return
        selection = self.tree.selection()
        if not selection:
            messagebox.showinfo(
                "Dyspozycje",
                "Najpierw wybierz Dyspozycję do edycji.",
                parent=self,
            )
            return
        iid = selection[0]
        mapped = dict(self._order_rows.get(iid, {}) or {})
        if not mapped:
            return
        if _is_linked_source_disposition(mapped):
            self._on_open_source()
            return
        if (
            str(mapped.get("typ_dyspozycji") or "").strip().lower() == "zlecenie_wykonania"
            and _dysp_status(mapped) != "nowa"
        ):
            messagebox.showinfo(
                "Dyspozycje",
                "Dyspozycji wykonania nie można edytować po rozpoczęciu, ponieważ ma już powiązane rezerwacje Magazynu.",
                parent=self,
            )
            return
        mapped["edit_mode"] = True
        try:
            self._open_order_creator(
                self,
                autor=self._login_user or str(mapped.get("autor") or ""),
                context=mapped,
            )
        except Exception as exc:  # pragma: no cover - wymagane GUI
            logger.exception("[DYSP] Błąd otwierania edycji Dyspozycji: %s", exc)
            error_box(
                self,
                "Dyspozycje",
                f"Nie udało się otworzyć edycji Dyspozycji.\n{exc}",
            )

    def _selected_row(self) -> dict[str, Any] | None:
        selection = self.tree.selection()
        if not selection:
            return None
        iid = selection[0]
        mapped = dict(self._order_rows.get(iid, {}) or {})
        return mapped or None

    def _on_open_source(self) -> None:
        mapped = self._selected_row()
        if not mapped:
            messagebox.showinfo(
                "Dyspozycje",
                "Najpierw wybierz Dyspozycję.",
                parent=self,
            )
            return
        kind = _source_type(mapped)
        object_id = _source_object_id(mapped)
        if not kind or not object_id:
            messagebox.showinfo(
                "Dyspozycje",
                "Ta Dyspozycja nie ma identyfikatora powiązanego obiektu. "
                "Pozostaje obsługiwana jak zwykła Dyspozycja.",
                parent=self,
            )
            return

        module_key = {
            "planista": "planowanie",
            "maszyna": "maszyny",
            "narzedzie": "narzedzia",
            "magazyn": "magazyn",
        }.get(kind, "")
        root = self.winfo_toplevel()
        try:
            opener = getattr(root, "_wm_open_module", None)
            if not callable(opener):
                raise RuntimeError("Główny panel WM nie udostępnia nawigacji modułów.")
            if not opener(module_key, object_id):
                raise RuntimeError("Nie udało się przełączyć na moduł źródłowy.")
            if source_link(mapped) is not None:
                entry = resolve_entry(mapped)
                if entry is None:
                    messagebox.showinfo(
                        "Dyspozycje", "Powiązany wpis nie jest już dostępny w kartotece.",
                        parent=root,
                    )
                else:
                    show_exact_entry(root, mapped, entry)
        except Exception as exc:
            logger.exception("[DYSP][SOURCE] Nie udało się przełączyć do źródła: %s", exc)
            messagebox.showerror(
                "Dyspozycje",
                f"Nie udało się przejść do powiązanego obiektu:\n{exc}",
                parent=root,
            )

    def _update_status_actions(self) -> None:
        mapped = self._selected_row()
        status = _dysp_status(mapped or {})
        linked = bool(mapped and _is_linked_source_disposition(mapped))
        enabled = {
            "start": (not linked) and status == "nowa",
            "pause": (not linked) and status == "w_toku",
            "resume": (not linked) and status == "wstrzymana",
            "close": (not linked) and status in {"w_toku", "wstrzymana"},
        }
        for button, key in (
            (getattr(self, "btn_start", None), "start"),
            (getattr(self, "btn_pause", None), "pause"),
            (getattr(self, "btn_resume", None), "resume"),
            (getattr(self, "btn_close", None), "close"),
        ):
            if button is None:
                continue
            try:
                button.state(["!disabled"] if enabled[key] else ["disabled"])
            except Exception:
                pass

        edit_button = getattr(self, "btn_edit", None)
        if edit_button is not None:
            try:
                role_can_edit = True
                try:
                    from dyspozycje_access import ACTION_EDIT, is_role_action_allowed
                    role_can_edit = is_role_action_allowed(self._login_role, ACTION_EDIT)
                except Exception:
                    pass
                edit_button.state(
                    ["disabled"] if linked or not role_can_edit else ["!disabled"]
                )
            except Exception:
                pass

        open_button = getattr(self, "btn_open_source", None)
        if open_button is not None:
            navigable = bool(mapped and _has_source_navigation(mapped))
            kind = _source_type(mapped or {}) if navigable else ""
            labels = {
                "planista": "Otwórz w Planista",
                "maszyna": "Otwórz maszynę",
                "narzedzie": "Otwórz narzędzie",
                "magazyn": "Otwórz w Magazynie",
            }
            try:
                caption = "Otwórz powiązany wpis" if navigable and source_link(mapped) else labels.get(kind, "Otwórz obiekt")
                open_button.configure(text=caption)
                open_button.state(["!disabled"] if navigable else ["disabled"])
            except Exception:
                pass

        remove_button = getattr(self, "btn_remove", None)
        if remove_button is not None:
            automatic = bool(mapped and _is_automatic_disposition(mapped))
            try:
                remove_button.configure(
                    text="Ukryj / Pomiń" if automatic else "Usuń Dyspozycję"
                )
                remove_button.state(["!disabled"] if mapped else ["disabled"])
            except Exception:
                pass

    def _change_status(self, target: str) -> bool:
        mapped = self._selected_row()
        if not mapped:
            messagebox.showinfo(
                "Dyspozycje",
                "Najpierw wybierz Dyspozycję.",
                parent=self,
            )
            return False
        dysp_id = str(mapped.get("id") or "").strip()
        if not dysp_id:
            return False
        who = self._login_user or str(mapped.get("autor") or "").strip()
        changed = set_dyspozycja_status(dysp_id, target, changed_by=who)
        if not changed:
            messagebox.showerror(
                "Dyspozycje",
                "Ta zmiana statusu nie jest dozwolona.",
                parent=self,
            )
            return False
        try:
            sync_machine_review_from_dyspozycja(changed, actor=who)
        except Exception as exc:
            logger.exception(
                "[DYSP][MASZYNY] Nie udało się zsynchronizować statusu przeglądu: %s",
                exc,
            )
        try:
            self.winfo_toplevel().event_generate("<<DyspozycjeUpdated>>", when="tail")
        except Exception:
            self._reload_orders()
        return True

    def _calculate_execution_requirements(self, mapped: dict[str, Any], qty: float, *, stock_snapshot=None) -> dict[str, Any]:
        meta = dict(mapped.get("meta") or {}) if isinstance(mapped.get("meta"), dict) else {}
        level = str(meta.get("poziom_wykonania") or "").strip().lower()
        from produkty_store import ProductCatalog
        from polprodukty_store import SemiProductCatalog
        from planowanie_zapotrzebowanie import RequirementCalculator, RequirementError
        products = ProductCatalog()
        calc = RequirementCalculator(products, SemiProductCatalog(products.cfg))
        if level in {"zlecenie", "produkt"}:
            code = str(meta.get("product_code") or "").strip()
            if not code:
                raise RequirementError("Brak produktu w Dyspozycji wykonania.")
            return calc.calculate_with_stock(code, qty, stock_snapshot=stock_snapshot)
        if level == "polprodukt":
            code = str(meta.get("polprodukt_code") or "").strip()
            if not code:
                raise RequirementError("Brak półproduktu w Dyspozycji wykonania.")
            return calc.calculate_semi_with_stock(code, qty, ignore_root_stock=True, stock_snapshot=stock_snapshot)
        raise RequirementError("Nieznany poziom wykonania Dyspozycji.")

    @_guard_dispatch_write
    def _on_start(self) -> None:
        mapped = self._selected_row()
        if not mapped:
            messagebox.showinfo(
                "Dyspozycje",
                "Najpierw wybierz Dyspozycję.",
                parent=self,
            )
            return
        who = str(self._login_user or mapped.get("autor") or "").strip()
        assigned = str(mapped.get("przypisane_do") or "").strip()
        for_all = mapped.get("dla_wszystkich") is True
        if (
            not for_all
            and assigned
            and who
            and assigned.lower() != who.lower()
        ):
            ok = messagebox.askyesno(
                "Rozpocznij cudzą Dyspozycję",
                f"Dyspozycja jest przypisana do: {assigned}.\n"
                f"Jesteś zalogowany jako: {who}.\n\n"
                "Czy na pewno chcesz ją rozpocząć?",
                parent=self,
            )
            if not ok:
                return
        dysp_id = str(mapped.get("id") or "").strip()
        is_execution = str(mapped.get("typ_dyspozycji") or "").strip().lower() == "zlecenie_wykonania"
        if is_execution:
            meta = dict(mapped.get("meta") or {}) if isinstance(mapped.get("meta"), dict) else {}
            try:
                planned = float(str(meta.get("ilosc_do_wykonania") or 0).replace(",", "."))
                requirements = self._calculate_execution_requirements(mapped, planned)
                reservations = reserve_execution_requirements(
                    dysp_id,
                    list(requirements.get("rows") or []),
                    user=who,
                    context=f"Rozpoczęcie Dyspozycji {dysp_id}",
                )
            except Exception as exc:
                messagebox.showerror(
                    "Rezerwacja Magazynu",
                    f"Nie udało się przygotować Dyspozycji wykonania:\n{exc}",
                    parent=self,
                )
                return
            meta["zapotrzebowanie_start"] = list(requirements.get("rows") or [])
            meta["magazyn_rezerwacje"] = reservations
            store_error = None
            try:
                updated = update_dyspozycja(dysp_id, {"meta": meta})
            except DispatchStorageError as exc:
                updated, store_error = None, exc
            if not updated:
                try:
                    release_execution_reservations(dysp_id, user=who, context="Błąd zapisu Dyspozycji")
                except Exception:
                    pass
                messagebox.showerror("Dyspozycje", str(store_error) if store_error else
                                     "Nie udało się zapisać rezerwacji w Dyspozycji.", parent=self)
                return
        if not self._change_status("w_toku") and is_execution:
            try:
                release_execution_reservations(dysp_id, user=who, context="Nieudane rozpoczęcie Dyspozycji")
            except Exception:
                pass

    @_guard_dispatch_write
    def _on_pause(self) -> None:
        self._change_status("wstrzymana")

    @_guard_dispatch_write
    def _on_resume(self) -> None:
        self._change_status("w_toku")

    @_guard_dispatch_write
    def _on_close(self) -> None:
        mapped = self._selected_row()
        if not mapped:
            messagebox.showinfo(
                "Dyspozycje",
                "Najpierw wybierz Dyspozycję do zamknięcia.",
                parent=self,
            )
            return
        dysp_id = str(mapped.get("id") or "").strip()
        if not dysp_id:
            return
        if _dysp_status(mapped) not in {"w_toku", "wstrzymana"}:
            messagebox.showinfo(
                "Dyspozycje",
                "Zamknąć można Dyspozycję W toku albo Wstrzymaną.",
                parent=self,
            )
            return
        note = simpledialog.askstring(
            "Zamknij Dyspozycję",
            "Uwagi przy zamknięciu (opcjonalnie):",
            parent=self,
        )
        if note is None:
            return
        who = self._login_user or str(mapped.get("autor") or "").strip()
        typ = str(mapped.get("typ_dyspozycji") or "").strip().lower()
        if typ == "zlecenie_wykonania":
            meta = dict(mapped.get("meta") or {}) if isinstance(mapped.get("meta"), dict) else {}
            try:
                planned = float(str(meta.get("ilosc_do_wykonania") or 0).replace(",", "."))
            except (TypeError, ValueError):
                planned = 0.0
            actual = simpledialog.askfloat(
                "Rozlicz wykonanie",
                "Ile faktycznie wykonano?",
                initialvalue=planned if planned > 0 else 1,
                minvalue=0.0,
                parent=self,
            )
            if actual is None:
                return
            meta["ilosc_wykonana"] = actual
            meta["brak_wykonania"] = max(0.0, planned - actual)
            level = str(meta.get("poziom_wykonania") or "").strip().lower()

            try:
                if actual <= 0:
                    release_execution_reservations(
                        dysp_id,
                        user=who,
                        context=f"Zamknięcie bez wykonania {dysp_id}",
                    )
                    requirements_actual = {"rows": [], "warnings": []}
                    consumption = []
                else:
                    own_snapshot = stock_snapshot_for_operation(dysp_id)
                    requirements_actual = self._calculate_execution_requirements(
                        mapped,
                        actual,
                        stock_snapshot=own_snapshot,
                    )
                    raw_shortages = []
                    for row in requirements_actual.get("rows") or []:
                        if str(row.get("typ") or "").strip().lower() != "surowiec":
                            continue
                        try:
                            missing = float(row.get("brak") or 0)
                        except (TypeError, ValueError):
                            missing = 0.0
                        if missing > 1e-9:
                            raw_shortages.append(
                                f"{row.get('kod','')}: {missing:g} {row.get('jednostka','')}"
                            )
                    critical_warnings = [
                        str(x) for x in (requirements_actual.get("warnings") or [])
                        if str(x).startswith("Brak definicji półproduktu")
                        or "nie ma surowca ani własnego składu" in str(x)
                    ]
                    if raw_shortages or critical_warnings:
                        details = []
                        if raw_shortages:
                            details.append("Braki surowców:\n" + "\n".join(raw_shortages[:15]))
                        if critical_warnings:
                            details.append("Braki definicji:\n" + "\n".join(critical_warnings[:10]))
                        messagebox.showerror(
                            "Rozliczenie produkcji",
                            "Nie można zamknąć wykonania, bo Magazyn/Skład nie pozwala rozliczyć podanej ilości.\n\n"
                            + "\n\n".join(details),
                            parent=self,
                        )
                        return
                    consumption = reconcile_and_consume_execution(
                        dysp_id,
                        list(requirements_actual.get("rows") or []),
                        user=who,
                        context=f"Dyspozycja {dysp_id}",
                    )
            except WarehouseIntegrationError as exc:
                messagebox.showerror(
                    "Rozliczenie produkcji",
                    f"Nie udało się rozliczyć Magazynu:\n{exc}\n\nDyspozycja nie została zamknięta.",
                    parent=self,
                )
                return
            except Exception as exc:
                messagebox.showerror(
                    "Rozliczenie produkcji",
                    f"Nie udało się przeliczyć wykonanej ilości:\n{exc}\n\nDyspozycja nie została zamknięta.",
                    parent=self,
                )
                return

            meta["zapotrzebowanie_wykonane"] = list(requirements_actual.get("rows") or [])
            meta["magazyn_zuzycie"] = consumption
            if level == "polprodukt":
                surplus = max(0.0, actual - planned)
                meta["naddatek"] = surplus
                if surplus > 0:
                    code = str(meta.get("polprodukt_code") or "").strip()
                    name = str(meta.get("polprodukt_name") or code)
                    try:
                        result = add_semiproduct_surplus(
                            code,
                            surplus,
                            name=name,
                            user=who,
                            context=f"Dyspozycja {dysp_id}",
                            operation_id=dysp_id,
                        )
                    except WarehouseIntegrationError as exc:
                        messagebox.showerror(
                            "Rozliczenie produkcji",
                            f"Zużycie zostało rozliczone, ale nie udało się zaksięgować naddatku:\n{exc}\n\n"
                            "Dyspozycja nie została zamknięta. Ponowna próba nie zużyje materiału drugi raz.",
                            parent=self,
                        )
                        return
                    meta["naddatek_zaksiegowany"] = bool(result.get("dodano") or result.get("already_settled"))
            updated = update_dyspozycja(dysp_id, {"meta": meta})
            if updated:
                mapped = updated

        changed = set_dyspozycja_status(
            dysp_id,
            "zamknieta",
            changed_by=who,
            uwagi=note or "",
        )
        if not changed:
            messagebox.showerror(
                "Dyspozycje",
                "Nie udało się zamknąć Dyspozycji.",
                parent=self,
            )
            return
        try:
            sync_machine_review_from_dyspozycja(
                changed,
                actor=who,
                result_note=note or "",
            )
        except Exception as exc:
            logger.exception(
                "[DYSP][MASZYNY] Nie udało się zamknąć wpisu przeglądu maszyny: %s",
                exc,
            )
        try:
            self.winfo_toplevel().event_generate("<<DyspozycjeUpdated>>", when="tail")
        except Exception:
            pass
        messagebox.showinfo(
            "Dyspozycje",
            f"Dyspozycja została zamknięta przez: {who or '-'}",
            parent=self,
        )

    @_guard_dispatch_write
    def _on_delete(self) -> None:
        mapped = self._selected_row()
        if not mapped:
            messagebox.showinfo(
                "Dyspozycje",
                "Najpierw wybierz Dyspozycję.",
                parent=self,
            )
            return
        dysp_id = str(mapped.get("id") or "").strip()
        if not dysp_id:
            return

        if _is_automatic_disposition(mapped):
            ok = messagebox.askyesno(
                "Ukryj / Pomiń Dyspozycję",
                "To jest Dyspozycja automatyczna sterowana przez moduł źródłowy.\n"
                "Nie zostanie usunięta ani odłączona od źródła.\n\n"
                "Ukryć ją na liście Dyspozycji?",
                parent=self,
            )
            if not ok:
                return
            meta = dict(mapped.get("meta") or {}) if isinstance(mapped.get("meta"), dict) else {}
            meta["ukryta"] = True
            meta["ukryta_przez"] = str(self._login_user or "").strip()
            meta["ukryta_at"] = _dt.datetime.now().isoformat(timespec="seconds")
            changed = update_dyspozycja(dysp_id, {"meta": meta})
            if not changed:
                messagebox.showerror(
                    "Dyspozycje",
                    "Nie udało się ukryć Dyspozycji.",
                    parent=self,
                )
                return
            try:
                self.winfo_toplevel().event_generate("<<DyspozycjeUpdated>>", when="tail")
            except Exception:
                self._reload_orders()
            return

        if str(mapped.get("typ_dyspozycji") or "").strip().lower() == "zlecenie_wykonania":
            settlement = get_operation_settlement(dysp_id)
            settlement_status = str(settlement.get("status") or "")
            if settlement_status in {"consumed", "done"} and not _dysp_is_closed(mapped):
                messagebox.showerror(
                    "Dyspozycje",
                    "Ta Dyspozycja ma już rozliczone zużycie Magazynu. Najpierw dokończ jej zamknięcie.",
                    parent=self,
                )
                return
        ok = messagebox.askyesno(
            "Usuń Dyspozycję",
            f"Czy na pewno usunąć Dyspozycję:\n{dysp_id}?",
            parent=self,
        )
        if not ok:
            return
        if str(mapped.get("typ_dyspozycji") or "").strip().lower() == "zlecenie_wykonania":
            try:
                release_execution_reservations(
                    dysp_id,
                    user=self._login_user or str(mapped.get("autor") or ""),
                    context=f"Usunięcie Dyspozycji {dysp_id}",
                )
            except WarehouseIntegrationError as exc:
                messagebox.showerror(
                    "Dyspozycje",
                    f"Nie można usunąć Dyspozycji, bo nie udało się zwolnić jej rezerwacji:\n{exc}",
                    parent=self,
                )
                return
        deleted = delete_dyspozycja(dysp_id)
        if not deleted:
            messagebox.showerror(
                "Dyspozycje",
                "Nie udało się usunąć Dyspozycji.",
                parent=self,
            )
            return
        try:
            self.winfo_toplevel().event_generate("<<DyspozycjeUpdated>>", when="tail")
        except Exception:
            pass
        messagebox.showinfo(
            "Dyspozycje",
            "Dyspozycja została usunięta.",
            parent=self,
        )

    def _on_print_employee(self) -> None:
        from dyspozycje_pracownicze import open_employee_print
        open_employee_print(self, login=self._login_user, role=self._login_role, selected=self._selected_row())

    def _on_sync_planista(self) -> None:
        from planista_dispatch_runtime import reconcile_finished_planista_dispatches

        if not messagebox.askyesno(
            "Synchronizacja z Planistą",
            "Zamknąć dyspozycje wykonanych w 100% zleceń i ich nieaktualne braki materiałowe?\n\n"
            "Stany, rezerwacje i rozliczenia Magazynu pozostaną bez zmian.",
            parent=self,
        ):
            return
        try:
            report = reconcile_finished_planista_dispatches(
                who=self._login_user or "system", role=self._login_role,
            )
        except Exception as exc:
            messagebox.showerror("Synchronizacja z Planistą", str(exc), parent=self)
            return
        self._refresh(force=True)
        summary = (
            f"Zamknięte dyspozycje produkcji: {report['production']}\n"
            f"Zamknięte zgłoszenia braków: {report['material']}\n"
            "Magazyn i rezerwacje bez zmian."
        )
        if report["errors"]:
            summary += "\n\nBłędy (pozostałe wpisy można sprawdzić ponownie):\n" + "\n".join(report["errors"][:10])
            messagebox.showwarning("Synchronizacja z Planistą", summary, parent=self)
        else:
            messagebox.showinfo("Synchronizacja z Planistą", summary, parent=self)

    def focus_object(self, disposition_id: str) -> bool:
        """Pokaż dokładną dyspozycję w jej grupie, nie zmieniając uprawnień."""
        wanted = str(disposition_id or "").strip()
        if not wanted:
            return False
        if wanted not in self._order_ids or not self.tree.exists(wanted):
            record = next((
                item for item in _load_orders_rows()
                if str(item.get("id") or item.get("nr") or item.get("kod") or item.get("numer") or "") == wanted
            ), None)
            if record is None:
                return False
            assigned = str(record.get("przypisane_do") or "").strip().casefold()
            login = str(self._login_user or "").strip().casefold()
            for_all = record.get("dla_wszystkich") is True
            if not (self._can_view_all or for_all or (login and assigned == login)):
                return False
            self._task_group_var.set("automatic" if _is_automatic_disposition(record) else "employee")
            self._status_filter_var.set("Zamknięte" if _dysp_is_closed(record) else "Aktywne")
            self._scope_filter_var.set("Wszystkie" if self._can_view_all else "Moje + Dla wszystkich")
            self._refresh(force=True)
        if wanted not in self._order_ids or not self.tree.exists(wanted):
            return False
        self.tree.selection_set(wanted)
        self.tree.focus(wanted)
        self.tree.see(wanted)
        self.tree.focus_set()
        return True

    def _on_double_click(self, event: Any) -> None:
        del event
        selection = self.tree.selection()
        if not selection:
            return
        iid = selection[0]
        mapped = self._order_rows.get(iid, {})
        if not mapped:
            return
        if _has_source_navigation(mapped):
            self._on_open_source()
            return
        self._on_edit()

    # endregion ---------------------------------------------------------

    # region Refresh ----------------------------------------------------
    def _refresh(self, *, force: bool = False) -> None:
        self._apply_dysp_ui_config()
        self._ensure_blink_started()
        try:
            try:
                ensure_due_machine_cycle_dyspozycje(today=_dt.date.today())
            except Exception as exc:
                logger.exception(
                    "[DYSP][MASZYNY] Nie udało się zsynchronizować cyklicznych przeglądów: %s",
                    exc,
                )
            rows = _load_orders_rows()
            try:
                from gui_panel import wm_set_module_source

                wm_set_module_source(
                    self.winfo_toplevel(),
                    "Dyspozycje / Zlecenia",
                    str(get_dyspozycje_path()),
                )
            except Exception:
                pass
        except Exception as exc:  # pragma: no cover - wymagane GUI
            logger.exception("[DYSP] Błąd odświeżania listy Dyspozycji: %s", exc)
            if not self._refresh_error_shown:
                error_box(
                    self,
                    "Dyspozycje",
                    f"Nie udało się odświeżyć listy Dyspozycji.\n{exc}",
                )
            self._refresh_error_shown = True
            return

        self._refresh_error_shown = False
        signature = _dysp_rows_signature(rows)
        if not force and signature == self._last_rows_signature:
            return
        self._last_rows_signature = signature
        self._fill_orders_table(rows)

    def _schedule_refresh(self) -> None:
        if not self.winfo_exists():  # pragma: no cover - brak w testach GUI
            return
        self._after.call_later(self._REFRESH_INTERVAL_MS, self._on_refresh_timer)

    def _on_refresh_timer(self) -> None:
        if not self.winfo_exists():  # pragma: no cover - brak w testach GUI
            self._after.cancel_all()
            return
        self._refresh()
        self._schedule_refresh()

    # endregion ---------------------------------------------------------

    def _on_destroy(self, event: Any) -> None:
        if getattr(event, "widget", None) is not self:
            return
        self._after.cancel_all()
        root = self._dysp_event_root
        bind_id = self._dysp_event_bind_id
        self._dysp_event_root = None
        self._dysp_event_bind_id = None
        if root is not None and bind_id:
            try:
                root.unbind("<<DyspozycjeUpdated>>", bind_id)
            except Exception:
                pass


def panel_zlecenia(parent: tk.Widget) -> ttk.Frame:
    view = ZleceniaView(parent)
    view.pack(fill="both", expand=True)
    return view
