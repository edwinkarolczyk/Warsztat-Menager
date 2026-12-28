"""Read-only stock-check queue and durable, explicit physical-count confirmations."""

from collections import defaultdict
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re

from config_manager import ConfigManager
import logika_magazyn as LM
from machine_file_guard import warehouse_transaction_lock
from magazyn_stock_adjustment import (
    StockAdjustmentConflict, _write_json_atomic, overlay_actual_states, stock_correction_notice,
)
from warehouse_item_history import _date, _mapping, _normalize, _number, _records, _text

DEFAULT_DAYS = 30
MAX_DAYS = 3650
SETTING = "magazyn.stock_check_days"
CHECK_FILE = "sprawdzenia_stanu.json"


def reminder_days(config=None):
    if config is None:
        config = ConfigManager()
    value = config.get(SETTING, DEFAULT_DAYS)
    return value if type(value) is int and 0 <= value <= MAX_DAYS else DEFAULT_DAYS


def _read(path, shape):
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return shape()
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Nie można odczytać danych sprawdzeń: {path.name}.") from exc
    if not isinstance(value, shape):
        raise RuntimeError(f"Nieprawidłowy format danych: {path.name}.")
    return value


def _latest(a, b):
    return max(a, b, key=lambda dt: dt.timestamp() if dt else float("-inf"))


def _timestamp(value, now):
    dt = _date(str(value or ""))
    return dt if dt and dt.timestamp() <= now.timestamp() else None


def _public_date(dt, now):
    return dt.astimezone(now.tzinfo).isoformat(timespec="seconds") if dt else None


def _movement_dates(records, item_id, now):
    changed = counted = None
    for raw, scoped, default_op in records:
        event = _normalize(raw, item_id, scoped=scoped, default_op=default_op)
        if not event or event["op"] in {"RESERVE", "UNRESERVE"}:
            continue
        dt = _timestamp(event["ts"], now)
        if dt is None:
            continue
        before, after = event["before"], event["after"]
        if (before != after if before is not None and after is not None
                else event["qty"] not in (0, None)):
            changed = _latest(changed, dt)
        if scoped and str(raw.get("typ") or "").upper() == "KOREKTA_STANU":
            counted = _latest(counted, dt)
    return changed, counted


def _needed_ids(orders):
    active = set()
    for order in orders:
        if not isinstance(order, dict) or order.get("archiwum"):
            continue
        if str(order.get("status", "")).casefold() in {
            "anulowane", "zakończone", "zakonczone", "do akceptacji",
        }:
            continue
        if (_number(order.get("ilosc")) or 0) <= (_number(order.get("wykonano")) or 0):
            continue
        for code, demand in _mapping(order.get("zapotrzebowanie_surowce")).items():
            if (_number(_mapping(demand).get("ilosc", demand)) or 0) > 0:
                active.add(str(code))
    return active


def _id(row):
    return _text(row, "id", "kod", "symbol")


def _days_ago(dt, now):
    return (now.date() - dt.astimezone(now.tzinfo).date()).days if dt else None


def _snapshot(path, loader, orders, archive, now):
    raw = _read(path, dict)
    canonical = _mapping(raw.get("pozycje") or raw.get("items"))
    states = _read(path.with_name("stany.json"), dict)
    movements = defaultdict(list)
    for name, op in (("magazyn_history.json", ""), ("przyjecia.json", "PZ")):
        for record in _read(path.with_name(name), list):
            if isinstance(record, dict):
                key = _text(record, "item_id", "kod_surowca")
                if key:
                    movements[key].append((record, False, op))

    # Obtain the same physical quantity as the canonical desktop inventory.
    # Keep only catalog rows understood by both the checklist and the WMM editor.
    items = {}
    for card in loader():
        if isinstance(card, dict) and (key := _id(card)):
            items[key] = {**card, **_mapping(canonical.get(key))}
    overlay_actual_states(items, directory=path.parent)

    needed = _needed_ids(orders)
    rows = {}
    for key, source in items.items():
        quantity = _number(source.get("stan", source.get("ilosc", source.get("ilość", 0))))
        if quantity is None or quantity < 0:
            continue  # never present invalid stock as a verified zero
        if quantity == 0 and key not in needed:
            continue  # unused, empty cards shouldn't flood the login summary
        account = _mapping(states.get(key))
        stock_card = _mapping(canonical.get(key))
        records = movements[key] + [
            (r, True, "ADJUST") for r in _records(account.get("historia"))
        ] + [(r, True, "") for r in _records(stock_card.get("historia"))]
        last_change, last_correction = _movement_dates(records, key, now)
        ledger = _records(archive.get(key))
        last_confirmation = _timestamp(_mapping(ledger[-1]).get("ts"), now) if ledger else None
        verified = _latest(last_confirmation, last_correction)
        age = _days_ago(verified or last_change, now)
        unit = _text(source, "jednostka", "jm", "unit")
        length = max(0, _number(_text(source, "dlugosc_sztangi_mm", "dlugosc_sztangi", "dlugosc")) or 0)
        row = dict(id=key, nazwa=_text(source, "nazwa", "name") or key,
                   rozmiar=_text(source, "rozmiar", "wymiar", "size"), jednostka=unit,
                   stan=quantity, dlugosc_sztangi_mm=length, last_change=_public_date(last_change, now),
                   last_verified=_public_date(verified, now), age_days=age, priority=key in needed)
        revision_fields = [row[k] for k in ("id", "nazwa", "rozmiar", "jednostka", "stan",
                                            "dlugosc_sztangi_mm", "last_change", "last_verified")]
        # Invalidate even same-stock or same-day checks with a newer persisted event.
        revision_fields.extend([len(ledger), _mapping(ledger[-1]).get("request_id") if ledger else None,
                                len(_records(account.get("historia"))), len(records)])
        row["revision"] = hashlib.sha256(json.dumps(revision_fields, ensure_ascii=False).encode()).hexdigest()
        rows[key] = row
    return rows


def _due(row, days):
    return bool(days and (row["age_days"] is None or row["age_days"] > days))


def _warehouse_path(data_dir):
    path = Path(LM._warehouse_path())
    if path.resolve().parent != (Path(data_dir) / "magazyn").resolve():
        raise RuntimeError("WM i WMM wskazują różne katalogi Magazynu.")
    return path


def queue(data_dir, loader, orders_loader, *, days, now=None):
    if days == 0:
        return []
    path = _warehouse_path(data_dir)
    now = now or datetime.now().astimezone()
    with warehouse_transaction_lock(path):
        archive = _read(path.with_name(CHECK_FILE), dict)
        rows = _snapshot(path, loader, orders_loader(), archive, now)
    due = (row for row in rows.values() if _due(row, days))
    return sorted(due, key=lambda row: (
        not row["priority"], row["age_days"] is not None, -(row["age_days"] or 0), row["id"],
    ))


def confirm(data_dir, loader, orders_loader, item_id, *, days, author, role, payload, now=None):
    if str(role).strip().casefold() != "brygadzista" or not str(author).strip():
        raise PermissionError("Wymagany zalogowany brygadzista.")
    if not isinstance(payload, dict):
        raise ValueError("Brak danych sprawdzenia.")
    revision = str(payload.get("revision") or "")
    request_id = str(payload.get("request_id") or "")
    if not re.fullmatch(r"[a-f0-9]{64}", revision) or not re.fullmatch(r"[A-Za-z0-9_-]{8,120}", request_id):
        raise ValueError("Nieprawidłowy identyfikator lub wersja sprawdzenia.")
    path = _warehouse_path(data_dir)
    now = now or datetime.now().astimezone()
    archive_path = path.with_name(CHECK_FILE)
    with warehouse_transaction_lock(path):
        archive = _read(archive_path, dict)
        existing = archive.get(item_id, [])
        if not isinstance(existing, list):
            raise RuntimeError("Nieprawidłowa historia sprawdzeń.")
        for event in reversed(existing):
            if _mapping(event).get("request_id") == request_id:
                if event.get("user") == author and event.get("revision") == revision:
                    return event
                raise StockAdjustmentConflict("Identyfikator sprawdzenia był już użyty.")
        orders = orders_loader()
        row = _snapshot(path, loader, orders, archive, now).get(item_id)
        if not row or not _due(row, days) or row["revision"] != revision:
            raise StockAdjustmentConflict("Lista lub stan się zmieniły. Odśwież i sprawdź stan ponownie.")
        warning = stock_correction_notice(item_id, row["jednostka"])
        if warning:
            raise StockAdjustmentConflict(warning)
        event = dict(id=item_id, ts=now.isoformat(timespec="seconds"), user=author,
                     stan=row["stan"], jednostka=row["jednostka"], request_id=request_id,
                     revision=revision)
        archive[item_id] = (existing + [event])[-200:]
        _write_json_atomic(archive_path, archive)
        return event
