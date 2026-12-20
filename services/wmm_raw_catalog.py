"""Tworzenie kart w jedynej kartotece surowców Planisty."""
from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any


class RawCatalogConflict(ValueError):
    """Odmowa nadpisania istniejącego surowca."""


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str) or len(value) > limit or any(
        ord(char) < 32 for char in value
    ):
        raise ValueError("Nieprawidłowa wartość w formularzu surowca.")
    return value.strip()


def catalog_options(impl):
    from gui_magazyn_bom import (
        DEFAULT_RAW_KINDS, _raw_dimension_label, _raw_kind_dimensions, _raw_mode_unit,
    )

    path = impl._data_dir() / "magazyn" / "rodzaje_surowcow.json"
    try:
        kinds = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        kinds = DEFAULT_RAW_KINDS
    if not isinstance(kinds, list):
        raise RuntimeError("Nieprawidłowa kartoteka rodzajów surowców.")
    kinds = [row for row in kinds if isinstance(row, dict) and row.get("nazwa")]
    result = {}
    for row in kinds or DEFAULT_RAW_KINDS:
        kind = str(row["nazwa"])
        mode = str(row.get("pole") or "wymiar").strip().casefold()
        result[kind] = {
            "name": kind, "mode": mode, "unit": _raw_mode_unit(mode),
            "label": _raw_dimension_label(kind, mode), "sizes": _raw_kind_dimensions(row),
        }
    return list(result.values())


def _size_key(value):
    normalized = str(value or "").casefold().replace("×", "x")
    return re.sub(r"\s+", "", normalized).removeprefix("ø").removeprefix("fi")


def _same_card(row, kind, size, unit, length):
    if (str(row.get("rodzaj") or "").strip().casefold() != kind.casefold()
            or str(row.get("jednostka") or "mm").strip().casefold() != unit
            or _size_key(row.get("rozmiar") or row.get("wymiar") or row.get("fi")) != _size_key(size)):
        return False
    if unit != "mm":
        return True
    try:
        return float(row.get("dlugosc_sztangi_mm") or row.get("dlugosc") or 0) == length
    except (ValueError, TypeError):
        return False


def create_raw_material(impl, payload, actor):
    """Pod pełną blokadą przydziel ID, zapisz kartę i utwórz powiązanie ze stanem."""
    import gui_magazyn_bom as catalog
    import logika_magazyn as warehouse
    from planista_audit_runtime import warehouse_full_operation
    from planista_stock_runtime import _install_model_link, _raw_file

    kind = _text(payload.get("kind"), 120)
    size = _text(payload.get("size", ""), 120)
    request_id = _text(payload.get("request_id"), 120)
    if not re.fullmatch(r"[a-zA-Z0-9_\-]{8,120}", request_id):
        raise ValueError("Nieprawidłowy identyfikator zapisu.")
    path = impl._data_dir() / "magazyn" / "surowce.json"
    if (
        path.resolve() != _raw_file().resolve()
        or path.parent.resolve() != Path(warehouse._warehouse_path()).resolve().parent
        or path.parent.resolve() != (catalog._data_dir() / "magazyn").resolve()
    ):
        raise RuntimeError("WM i WMM wskazują różne kartoteki.")
    with warehouse_full_operation():
        # Nie wykorzystuj awaryjnego pustego katalogu modelu przy uszkodzonym pliku.
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, (list, dict)):
                raise RuntimeError("Nieprawidłowa kartoteka surowców.")
        option = next((row for row in catalog_options(impl) if row["name"] == kind), None)
        if option is None:
            raise ValueError("Wybierz rodzaj z kartoteki Planisty.")
        unit, mode = option["unit"], option["mode"]
        if mode == "brak":
            size = ""
        elif not size or (option["sizes"] and size not in option["sizes"]):
            raise ValueError("Podaj wymiar lub wybierz go z listy dla tego rodzaju.")
        length = payload.get("length_mm", 0) if unit == "mm" else 0
        if type(length) is not int or (unit == "mm" and not 0 < length <= 1_000_000):
            raise ValueError("Podaj długość sztangi od 1 do 1 000 000 mm.")
        _install_model_link()
        model = catalog.WarehouseModel()
        identity = {"request_id": request_id, "actor": actor,
                    "kind": kind, "size": size, "length_mm": length}
        for row in model.surowce.values():
            prior = row.get("wmm_creation")
            if isinstance(prior, dict) and prior.get("request_id") == request_id:
                if prior != identity:
                    raise RawCatalogConflict("Ten zapis ma już inne dane. Otwórz formularz ponownie.")
                return row, False
            if _same_card(row, kind, size, unit, length):
                raise RawCatalogConflict(f"Ten surowiec już istnieje: {row.get('kod') or row.get('id')}.")
        items = warehouse.load_magazyn(include_external=True).get("items", {})
        code = catalog._next_code(set(model.surowce) | set(items), "SUR")
        record = {
            "kod": code, "id": code, "rodzaj": kind,
            "nazwa": f"{kind} - {size}" if size else kind,
            "dlugosc_sztangi_mm": length, "dlugosc": length,
            "jednostka": unit, "prog_alertu": 0, "wmm_creation": identity,
            **catalog._raw_dimension_fields(kind, size, mode),
        }
        model.add_or_update_surowiec(record)
        return model.surowce[code], True


def catalog_request(handler, impl, method, payload=None):
    if not handler._require_pairing_key():
        return
    session = str(handler.headers.get("X-WMM-Session") or "").strip()
    user = impl._touch_session(session)
    if not isinstance(user, dict):
        handler._send(401, {"ok": False, "error": "Zaloguj się ponownie w WMM."})
        return
    actor = str(user.get("login") or user.get("name") or "").strip()
    if not actor or str(user.get("role") or "").strip().casefold() != "brygadzista":
        handler._send(403, {"ok": False, "error": "Surowiec może dodać tylko brygadzista."})
        return
    try:
        if method == "GET":
            handler._send(200, {"ok": True, "kinds": catalog_options(impl)})
            return
        row, created = create_raw_material(
            impl, {**payload, "request_id": handler.headers.get("X-WMM-Request-ID", "")}, actor,
        )
        item = {key: value for key, value in row.items() if key != "wmm_creation"}
        handler._send(201 if created else 200, {"ok": True, "item": item})
    except RawCatalogConflict as exc:
        handler._send(409, {"ok": False, "error": str(exc)})
    except json.JSONDecodeError:
        handler._send(500, {"ok": False, "error": "Nie można odczytać kartoteki Planisty."})
    except ValueError as exc:
        handler._send(400, {"ok": False, "error": str(exc)})
    except Exception:
        impl.logger.exception("[WMM API] błąd kartoteki surowców")
        handler._send(500, {"ok": False, "error": "Nie udało się potwierdzić zapisu surowca."})
