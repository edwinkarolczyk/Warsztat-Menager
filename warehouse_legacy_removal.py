"""Remove an unused standalone raw material without changing the catalog or journal."""
from datetime import datetime
import json
import math
from pathlib import Path

import logika_magazyn as LM
from config.paths import get_path
from machine_file_guard import warehouse_transaction_lock
from magazyn_stock_adjustment import _write_json_atomic


def _json_records(text):
    """Check all objects in a legacy JSON stream, never just the first one."""
    decoder = json.JSONDecoder()
    records = []
    pos = 0
    while pos < len(text):
        while pos < len(text) and text[pos] in " \t\n\r":
            pos += 1
        if pos == len(text):
            break
        record, pos = decoder.raw_decode(text, pos)
        if not isinstance(record, (dict, list)):
            raise ValueError("Znaleziona dodatkowa wartość nie jest rekordem JSON.")
        records.append(record)
    return records


def _read_json(path, default, *, multiple=False):
    """Accept Windows encoding and complete legacy objects in discovered documents."""
    try:
        text = path.read_text(encoding="utf-8-sig")
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            if not multiple or exc.msg != "Extra data":
                raise
            return _json_records(text)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Nie można odczytać {path.name}: {exc}\nPlik: {path}") from exc


def _key(value):
    return str(value or "").strip().casefold()


def _has_id(value, key):
    if isinstance(value, dict):
        return any(_key(k) == key or _has_id(v, key) for k, v in value.items())
    if isinstance(value, list):
        return any(_has_id(v, key) for v in value)
    return isinstance(value, str) and _key(value) == key


def _zero(value):
    if value is None or value == "":
        return True
    if isinstance(value, (dict, list)):
        return not value
    try:
        n = float(str(value).replace(",", "."))
    except (ValueError, TypeError):
        return False
    return math.isfinite(n) and n == 0


def _stock_map(payload):
    if not isinstance(payload, dict):
        raise ValueError("Nie można ustalić formatu danych Magazynu.")
    for name in ("pozycje", "items"):
        if isinstance(payload.get(name), dict):
            return payload[name]
    return {}


def removed_material_ids(payload=None):
    if payload is None:
        payload = _read_json(Path(LM._warehouse_path()), {})
    meta = payload.get("meta") if isinstance(payload, dict) else None
    archived = meta.get("removed_standalone_materials") if isinstance(meta, dict) else None
    if not isinstance(archived, list):
        return set()
    return {entry["id"] for entry in archived
            if isinstance(entry, dict) and isinstance(entry.get("id"), str)}


def planner_stock_status(item_id):
    """Report a separate stock record, not existence of the merged display row."""
    path = Path(LM._warehouse_path())
    try:
        states = _read_json(path.parent / "stany.json", {})
        stock = _stock_map(_read_json(path, {}))
        if not isinstance(states, dict):
            raise ValueError("Niepoprawny zapis stanów.")
        if item_id in stock or item_id in states:
            return "Magazyn: jest osobny zapis stanu."
        return "Magazyn: brak osobnego zapisu stanu. Karta jest w katalogu Planisty."
    except (ValueError, RuntimeError, OSError):
        return "Magazyn: nie udało się sprawdzić zapisu stanu."


def _validate(path, item_id):
    key = _key(item_id)
    if not key:
        raise ValueError("Wybierz pozycję z Magazynu.")
    payload = _read_json(path, {})
    stock = _stock_map(payload)
    catalog = Path(LM._surowce_path())
    if _has_id(_read_json(catalog, []), key):
        raise ValueError("Ta karta należy do katalogu Planista → Surowce. Magazyn jej nie usuwa.")
    legacy = Path(LM._legacy_warehouse_path())
    if legacy.resolve() != path.resolve() and _has_id(_read_json(legacy, {}), key):
        raise ValueError("To ID występuje także w starszym pliku Magazynu. Operacja nie zmieniła żadnego pliku.")
    record = stock.get(item_id)
    if not isinstance(record, dict):
        raise ValueError("Nie ma samodzielnego wpisu pod tym ID w bieżącym Magazynie.")
    if _key(record.get("typ")) not in {"surowiec", "surowce", "materiał", "material"} and _key(record.get("sekcja")) != "surowce":
        raise ValueError("Tu można usunąć tylko samodzielne wpisy surowców.")
    if record.get("powiazanie_planista"):
        raise ValueError("Wpis ma powiązanie z Planistą.")
    if any(k != item_id and _key(k) == key for k in stock):
        raise ValueError("Jest więcej niż jeden wpis o tym ID.")
    for name in ("items", "pozycje"):
        data = payload.get(name)
        if isinstance(data, dict) and item_id in data and data[item_id] != record:
            raise ValueError("Zapisy tej pozycji są niespójne.")
    states = _read_json(path.parent / "stany.json", {})
    if not isinstance(states, dict):
        raise ValueError("Nie udało się zweryfikować stanów fizycznych.")
    snapshots = [v for k, v in states.items() if _key(k) == key]
    for entry in [record, *snapshots]:
        if isinstance(entry, dict):
            if not all(_zero(entry.get(k)) for k in ("stan", "ilosc", "rezerwacje", "zarezerwowane")):
                raise ValueError("Stan i rezerwacje muszą wynosić 0.")
        elif not _zero(entry):
            raise ValueError("Stan faktyczny musi wynosić 0.")
    root = Path(LM._root_data_dir())
    from logika_zakupy import PENDING_ORDERS_PATH
    explicit_sources = {Path(LM._polprodukty_path()), root / "zamowienia_oczekujace.json",
                        PENDING_ORDERS_PATH}
    discovered = set()
    for dirname in ("polprodukty", "produkty", "zlecenia", "dyspozycje", "zamowienia"):
        # This auxiliary switch list is not a WM product/order/dispatch record.
        # Only skip discovery by filename; explicitly configured sources remain strict.
        discovered.update(p for p in (root / dirname).glob("**/*.json")
                     if p.name.casefold() != "smart_switch_list.json")
        explicit_sources.add(root / (dirname + ".json"))
    bom = get_path("bom.file")
    if bom:
        explicit_sources.add(Path(bom))
    explicit_resolved = {p.resolve() for p in explicit_sources}
    for candidate in sorted(explicit_sources | discovered):
        payload_refs = _read_json(candidate, None, multiple=candidate.resolve() not in explicit_resolved)
        if _has_id(payload_refs, key):
            raise ValueError(f"Wpis jest używany w pliku {candidate.name}.")
    return payload, record


def removal_preview(item_id):
    path = Path(LM._warehouse_path())
    _, record = _validate(path, item_id)
    return path, record


def remove_standalone_material(item_id, *, role, author, expected_path, expected_record):
    if _key(role) != "brygadzista":
        raise ValueError("Usunięcie wpisu wymaga uprawnień Brygadzisty.")
    path = Path(LM._warehouse_path())
    if path.resolve() != expected_path.resolve():
        raise ValueError("Zmieniono źródło Magazynu. Otwórz ponownie kartę.")
    with warehouse_transaction_lock(path):
        payload, current = _validate(path, item_id)
        if current != expected_record:
            raise ValueError("Wpis zmienił się od podglądu. Otwórz ponownie kartę.")
        meta = payload.setdefault("meta", {})
        if not isinstance(meta, dict):
            raise ValueError("Nie można zapisać historii usunięcia.")
        removed = meta.setdefault("removed_standalone_materials", [])
        if not isinstance(removed, list):
            raise ValueError("Nie można zapisać historii usunięcia.")
        now = datetime.now().isoformat(timespec="seconds")
        removed.append({"id": item_id, "kiedy": now, "kto": author, "wpis": current})
        for name in ("pozycje", "items"):
            if isinstance(payload.get(name), dict):
                payload[name].pop(item_id, None)
        if isinstance(meta.get("order"), list):
            meta["order"] = [key for key in meta["order"] if key != item_id]
        meta["updated"] = now
        _write_json_atomic(path, payload)
