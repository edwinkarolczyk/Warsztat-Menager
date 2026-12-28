"""Read-only movement history for a selected warehouse card."""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from math import isfinite
from pathlib import Path

_OPS = {
    "pz": "PZ", "przyjecie": "PZ", "przyjęcie": "PZ",
    "rw": "RW", "zuzycie": "RW", "zużycie": "RW",
    "zw": "ZW", "zwrot": "ZW",
    "check": "CHECK",
    "adjust": "ADJUST", "korekta_stanu": "ADJUST", "korekta": "ADJUST",
    "reserve": "RESERVE", "rezerwacja": "RESERVE",
    "unreserve": "UNRESERVE", "zwolnienie": "UNRESERVE", "zwolnienie_rezerwacji": "UNRESERVE",
}
LABELS = {
    "CHECK": "Sprawdzenie stanu",
    "PZ": "Przyjęcie", "RW": "Zużycie", "ZW": "Zwrot", "ADJUST": "Korekta stanu",
    "RESERVE": "Rezerwacja", "UNRESERVE": "Zwolnienie rezerwacji",
}
_ORDER = re.compile(
    r"(?:zlecenie|anulowanie|przeliczenie|rozliczenie-materialu|nadprodukcja(?:-wyrobu)?):"
    r"([a-zA-Z0-9][a-zA-Z0-9_.-]*)"
)


def _records(value):
    return value if isinstance(value, list) else ()


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _first(record, *keys):
    for key in keys:
        value = record.get(key)
        if value is not None and value != "":
            return value
    return None


def _text(record, *keys):
    return str(_first(record, *keys) or "").strip()


def _number(value):
    try:
        number = float(str(value).replace(",", "."))
    except (ValueError, TypeError):
        return None
    return number if isfinite(number) else None


def _date(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _normalize(raw, item_id, *, scoped=False, default_op=""):
    if not isinstance(raw, dict):
        return None
    raw_item = _text(raw, "item_id", "kod_surowca")
    if (raw_item and raw_item != item_id) or (not scoped and not raw_item):
        return None
    kind = _text(raw, "op", "operacja", "typ").casefold()
    op = _OPS.get(kind, default_op if not kind else "")
    if not op:
        return None
    before = _number(_first(raw, "stan_przed", "before"))
    after = _number(_first(raw, "stan_po", "after"))
    qty = _number(_first(raw, "roznica", "qty", "ilosc"))
    if qty is None and before is not None and after is not None:
        qty = after - before
    if op in {"RW", "UNRESERVE"} and qty is not None:
        qty = -abs(qty)
    context = _text(raw, "comment", "komentarz", "kontekst", "ctx")
    if op == "RESERVE" and context == "rezerwuj_materialy":
        # The legacy helper directly reduced physical stock, unlike RESERVE.
        op, qty = "RW", -abs(qty) if qty is not None else None
    order_ref = _ORDER.fullmatch(context)
    ts = _text(raw, "ts", "kiedy", "data", "timestamp")
    return {
        "op": op, "ts": ts, "user": _text(raw, "user", "kto", "by"),
        "qty": qty, "before": before, "after": after,
        "context": context, "unit": _text(raw, "jednostka", "unit", "jm"),
        "ref": _text(raw, "zlec_wew", "nr_wewnetrzny"),
        "order_id": _text(raw, "order_id", "zlecenie_id") or (order_ref[1] if order_ref else ""),
        "event_id": _text(raw, "id", "pz_id", "request_id"),
        "document": _text(raw, "document"), "supplier": _text(raw, "supplier"),
    }


def _rows_from_sources(sources):
    """Match copies across stores, never collapse repeated id-less events in one store."""
    slots, by_id, by_legacy = [], {}, defaultdict(list)
    bare_rows = []
    for source, rows in sources:
        for row in rows:
            if row is None:
                continue
            if (source == "card" and not row["ts"] and not row["event_id"] and
                    not any(row[k] for k in ("user", "context", "order_id", "ref"))):
                bare_rows.append(row)
                continue
            event_id = (row["op"], row["event_id"]) if row["event_id"] else None
            # A date alone is not precise enough to identify a legacy receipt.
            legacy = (
                (row["op"], row["ts"], row["user"], row["qty"], row["context"])
                if _date(row["ts"]) and len(row["ts"]) > 10 and row["qty"] is not None else None
            )
            slot = by_id.get(event_id) if event_id else None
            if slot is None and legacy is not None:
                slot = next((
                    candidate for candidate in by_legacy[legacy]
                    if source not in candidate[1] and (
                        not row["event_id"] or not candidate[0]["event_id"]
                    ) and all(
                        row[k] in (None, "") or candidate[0][k] in (None, "") or row[k] == candidate[0][k]
                        for k in ("before", "after", "document", "supplier", "order_id", "ref")
                    )
                ), None)
            if slot is None:
                slot = (row.copy(), {source})
                slots.append(slot)
                if legacy is not None:
                    by_legacy[legacy].append(slot)
            else:
                target, seen = slot
                seen.add(source)
                for key, value in row.items():
                    if target[key] in (None, "") and value not in (None, ""):
                        target[key] = value
            if event_id is not None:
                by_id[event_id] = slot

    rows = [slot[0] for slot in slots]
    covered = Counter((row["op"], row["qty"]) for row in rows)
    # Older magazyn.json keeps only operation and quantity in the card.
    # Display unmatched entries without pretending to know when they occurred.
    for row in reversed(bare_rows):
        key = (row["op"], row["qty"])
        if covered[key] > 0:
            covered[key] -= 1
        else:
            rows.append(row)
    return rows


def read_item_history(item_id, *, warehouse_path: Path, orders_dir: Path | None, default_unit=""):
    """Return independent stock/reservation lists plus the names of unreadable sources."""
    warehouse_path = Path(warehouse_path)
    unreadable = []

    def read(path, shape):
        try:
            with path.open(encoding="utf-8-sig") as file:
                data = json.load(file)
            if not isinstance(data, shape):
                raise ValueError("Invalid history schema")
            return data
        except FileNotFoundError:
            return shape()
        except (OSError, ValueError):
            unreadable.append(path.name)
            return shape()

    warehouse = read(warehouse_path, dict)
    card = _mapping(_mapping(warehouse.get("items") or warehouse.get("pozycje")).get(item_id))
    states = read(warehouse_path.with_name("stany.json"), dict)
    account = _mapping(states.get(item_id))
    journal = read(warehouse_path.with_name("magazyn_history.json"), list)
    receipts = read(warehouse_path.with_name("przyjecia.json"), list)
    verification = read(warehouse_path.with_name("sprawdzenia_stanu.json"), dict)
    checks = [
        {**event, "op": "CHECK", "stan_przed": event.get("stan"), "stan_po": event.get("stan"),
         "comment": "Stan fizyczny potwierdzony bez zmiany ilości"}
        for event in _records(verification.get(item_id)) if isinstance(event, dict)
    ]
    rows = _rows_from_sources([
        ("verified", [_normalize(row, item_id, scoped=True) for row in checks]),
        ("journal", [_normalize(row, item_id) for row in journal]),
        ("receipts", [_normalize(row, item_id, default_op="PZ") for row in receipts]),
        ("counts", [_normalize(row, item_id, scoped=True, default_op="ADJUST")
                    for row in _records(account.get("historia"))]),
        ("card", [_normalize(row, item_id, scoped=True) for row in _records(card.get("historia"))]),
    ])
    refs = {}
    movements, reservations = [], []
    for row in rows:
        oid = row["order_id"]
        if oid and not row["ref"]:
            if orders_dir is not None and oid not in refs and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", oid):
                order = read(Path(orders_dir) / f"{oid}.json", dict)
                refs[oid] = _text(order, "zlec_wew")
            row["ref"] = refs.get(oid, "") or f"WM {oid}"
        row["unit"] = row["unit"] or _text(account, "jednostka") or _text(card, "jednostka") or default_unit
        target = reservations if row["op"] in {"RESERVE", "UNRESERVE"} else movements
        target.append(row)

    def sort_key(row):
        date = _date(row["ts"])
        return date.timestamp() if date is not None else float("-inf")

    for group in (movements, reservations):
        group.sort(key=sort_key, reverse=True)
    return movements, reservations, sorted(set(unreadable))


def latest_stock_change(item_id, *, warehouse_path: Path, now=None):
    """Read the latest dated physical quantity change, not reservations or edits to the card."""
    now = datetime.now().astimezone() if now is None else now
    changes, _, _ = read_item_history(item_id, warehouse_path=warehouse_path, orders_dir=None)
    for row in changes:
        date = _date(row["ts"])
        before, after = row["before"], row["after"]
        changed = before != after if before is not None and after is not None else row["qty"] not in (0, None)
        if changed and date is not None and date.timestamp() <= now.timestamp():
            return date
    return None


def stock_change_caption(date, *, now=None):
    if date is None:
        return "Ostatnia zmiana stanu: brak zapisanej daty"
    now = datetime.now().astimezone() if now is None else now
    date = date.astimezone(now.tzinfo) if date.tzinfo else date
    days = max(0, (now.date() - date.date()).days)
    age = {0: "dzisiaj", 1: "wczoraj"}.get(days, f"{days} dni temu")
    return f"Ostatnia zmiana stanu: {age} ({date:%d.%m.%Y})"


def history_display_values(row, *, reservation=False):
    from planista_stock_view import order_material_cell_amount

    date = _date(row["ts"])
    if date is not None:
        date = date.astimezone() if date.tzinfo else date
        stamp = date.strftime("%d.%m.%Y %H:%M:%S" if len(row["ts"]) > 10 else "%d.%m.%Y")
    else:
        stamp = row["ts"] or "—"
    unit = row["unit"]
    qty = order_material_cell_amount(row["qty"], unit)
    if row["qty"] is not None and row["qty"] > 0:
        qty = "+" + qty
    balances = () if reservation else tuple(
        order_material_cell_amount(row[key], unit) for key in ("before", "after")
    )
    note = " | ".join(part for part in (row["context"], row["document"], row["supplier"]) if part)
    return (stamp, LABELS[row["op"]], qty, *balances, row["user"] or "—", row["ref"] or "—", note or "—")
