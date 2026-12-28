"""Korekta faktycznego stanu Magazynu wykonywana przez Brygadzistę."""

from __future__ import annotations

import json
import math
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from core.root_paths import get_data_root
from machine_file_guard import warehouse_transaction_lock


def _warehouse_dir() -> Path:
    return get_data_root() / "magazyn"


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Nie można odczytać {path.name}: {exc}") from exc


def _write_json_atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp, path)


def _number(value: Any, field_name: str) -> float:
    try:
        number = float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} musi być liczbą.") from exc
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{field_name} nie może być ujemny ani nieskończony.")
    return number


def _event_time(value: Any) -> float | None:
    """Porównuje daty korekt lokalnych i ruchów PZ zapisanych w UTC."""
    try:
        moment = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.astimezone()
        return moment.timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


def _latest_mobile_receipts(directory: Path) -> dict[str, dict]:
    """Ostatni stary PZ WMM dla pozycji (nowe PZ zapisują też magazyn.json)."""
    try:
        rows = _read_json(directory / "przyjecia.json", [])
    except RuntimeError:
        return {}
    if isinstance(rows, dict):
        rows = rows.get("items") or rows.get("rows") or rows.get("data") or []
    latest = {}
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict) or row.get("source") != "WMM":
                continue
            if str(row.get("op") or row.get("typ") or "").upper() != "PZ":
                continue
            key = str(row.get("item_id") or row.get("kod") or "")
            moment = _event_time(row.get("ts"))
            if key and moment is not None and (
                key not in latest or moment >= _event_time(latest[key]["ts"])
            ):
                latest[key] = row
    return latest


def overlay_actual_states(
    items: dict[str, dict[str, Any]], *, directory: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Uwzględnij korekty i potwierdzone starsze PZ zapisane tylko w migawce."""
    directory = directory if directory is not None else _warehouse_dir()
    states = _read_json(directory / "stany.json", {})
    if not isinstance(states, dict):
        raise RuntimeError("Nieprawidłowy plik stany.json.")
    mobile_receipts = _latest_mobile_receipts(directory)
    for item_id, item in items.items():
        state = states.get(item_id)
        if state is None:
            continue
        if "stan" in item:
            if not isinstance(state, dict):
                continue
            changes = [
                _event_time(event.get("ts"))
                for event in (state.get("historia") or [])
                if isinstance(event, dict) and event.get("typ") == "KOREKTA_STANU"
            ]
            receipt = mobile_receipts.get(item_id)
            # Nie przywracaj historycznej dostawy, jeśli migawka nie potwierdza
            # jej wyniku. Nie przeliczaj dostawy ponownie przy każdym odczycie.
            if receipt and receipt.get("stan_po") == state.get("stan"):
                changes.append(_event_time(receipt.get("ts")))
            latest_change = max((t for t in changes if t is not None), default=None)
            if latest_change is None:
                continue
            movements = (
                _event_time(event.get("ts"))
                for event in (item.get("historia") or [])
                if isinstance(event, dict)
                and str(event.get("op") or "").upper() in {"PZ", "ZW", "RW"}
            )
            if any(at is not None and at >= latest_change for at in movements):
                continue

        if isinstance(state, dict) and "stan" in state:
            item["stan"] = state["stan"]
        elif not isinstance(state, dict):
            item["stan"] = state
    return items



def synchronize_stock_snapshot(item_id: str, new_stock: Any, item: dict | None = None) -> None:
    """Po udanym PZ synchronizuj stan konkretnej pozycji bez utraty korekt innych."""
    key = str(item_id or "").strip()
    if not key:
        raise ValueError("Brak ID pozycji magazynowej.")
    amount = _number(new_stock, "Stan po przyjęciu")
    path = _warehouse_dir() / "stany.json"
    with warehouse_transaction_lock(path):
        states = _read_json(path, {})
        if not isinstance(states, dict):
            raise RuntimeError("Nieprawidłowy plik stany.json.")
        previous = states.get(key)
        record = dict(previous) if isinstance(previous, dict) else {}
        source = item if isinstance(item, dict) else {}
        record["stan"] = amount
        record.setdefault("nazwa", str(source.get("nazwa") or key))
        record.setdefault("jednostka", str(source.get("jednostka") or ""))
        states[key] = record
        _write_json_atomic(path, states)


class StockAdjustmentConflict(RuntimeError):
    """Stan lub identyfikator żądania zmienił się od chwili podglądu."""


class StockCorrectionRequiresSettlement(StockAdjustmentConflict):
    """Planista must be checked before accepting a new physical count."""


def stock_correction_notice(item_id, unit=""):
    from warehouse_correction_guard import correction_block_message, pending_stock_movements
    from zlecenia_logika import _paths

    rows = pending_stock_movements(item_id, orders_dir=_paths()[3])
    return correction_block_message(rows, unit) if rows else ""


def stocktake_bars_total(rows: Any) -> int:
    """Przelicz faktyczny spis sztang na milimetry, bez zaokrąglania."""
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise ValueError("Podaj od 1 do 100 grup sztang.")
    total = 0
    for row in rows:
        count = row.get("count") if isinstance(row, dict) else None
        length = row.get("length_mm") if isinstance(row, dict) else None
        if type(count) is not int or not 0 <= count <= 1_000_000 or (count == 0 and len(rows) != 1):
            raise ValueError("Podaj całkowitą liczbę sztang (zero tylko przy pustym magazynie).")
        if type(length) is not int or not 1 <= length <= 1_000_000:
            raise ValueError("Podaj poprawną długość jednej sztangi.")
        total += count * length
    if total > 1_000_000_000:
        raise ValueError("Łączna długość sztang jest zbyt duża.")
    return total


def adjust_actual_stock(
    item_id: str,
    new_stock: Any,
    *,
    current_stock: Any,
    user: str,
    reason: str,
    item: dict[str, Any] | None = None,
    expected_stock: Any = None,
    request_id: str = "",
    existing_item=None,
    bars: list[dict[str, int]] | None = None,
) -> dict[str, Any]:
    """Ustaw stan faktyczny i zachowaj pełny ślad korekty w ``stany.json``."""

    key = str(item_id or "").strip()
    actor = str(user or "").strip()
    comment = str(reason or "").strip()
    if not key:
        raise ValueError("Brak ID pozycji magazynowej.")
    if not actor:
        raise ValueError("Nie udało się ustalić użytkownika wykonującego korektę.")
    if not comment:
        raise ValueError("Podaj powód korekty stanu.")

    requested = _number(new_stock, "Nowy stan")
    if bars is not None:
        if stocktake_bars_total(bars) != requested:
            raise ValueError("Metraż nie zgadza się z liczbą i długością sztang.")
        bars = [{"count": row["count"], "length_mm": row["length_mm"]} for row in bars]
    fallback = _number(current_stock, "Aktualny stan")
    states_path = _warehouse_dir() / "stany.json"

    with warehouse_transaction_lock(states_path):
        states = _read_json(states_path, {})
        if not isinstance(states, dict):
            raise RuntimeError("Nieprawidłowy plik stany.json.")
        # WMM sprawdza istnienie i aktualny stan pod tą samą blokadą co zapis.
        if existing_item is not None:
            item = existing_item()
            if item is None:
                raise ValueError("Nie znaleziono surowca w Magazynie.")
            fallback = _number(item.get("stan", item.get("ilosc", 0)), "Aktualny stan")
        if bars is not None and str((item or {}).get("jednostka") or "").strip().casefold() != "mm":
            raise ValueError("Spis sztang jest dostępny dla surowców liczonych w mm.")
        raw = states.get(key)
        state = dict(raw) if isinstance(raw, dict) else {}
        history = state.get("historia")
        history = list(history) if isinstance(history, list) else []
        if request_id:
            for event in reversed(history):
                if not isinstance(event, dict) or event.get("request_id") != request_id:
                    continue
                if (event.get("user"), event.get("stan_przed"), event.get("stan_po"), event.get("comment")) == (
                    actor, _number(expected_stock, "Stan przed korektą"), requested, comment
                ):
                    if event.get("bars") == bars:
                        return event
                raise StockAdjustmentConflict("Identyfikator korekty został już użyty.")
        before = _number(
            state.get("stan", state.get("ilosc", raw if raw is not None and not isinstance(raw, dict) else fallback)),
            "Aktualny stan",
        )
        if expected_stock is not None and before != _number(expected_stock, "Stan przed korektą"):
            raise StockAdjustmentConflict("Stan zmienił się od podglądu. Odśwież Magazyn.")
        source = item if isinstance(item, dict) else {}
        try:
            notice = stock_correction_notice(key, str(source.get("jednostka") or state.get("jednostka") or ""))
        except RuntimeError as exc:
            raise StockCorrectionRequiresSettlement(str(exc)) from exc
        if notice:
            raise StockCorrectionRequiresSettlement(notice)
        record = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "typ": "KOREKTA_STANU",
            "op": "ADJUST",
            "item_id": key,
            "user": actor,
            "comment": comment,
            "stan_przed": before,
            "stan_po": requested,
            "roznica": requested - before,
        }
        if bars is not None:
            record["bars"] = bars
        if request_id:
            record.update(request_id=request_id, source="WMM")
        state["stan"] = requested
        if "ilosc" in state:
            state["ilosc"] = requested
        source = item if isinstance(item, dict) else {}
        state.setdefault("nazwa", str(source.get("nazwa") or key))
        state.setdefault("jednostka", str(source.get("jednostka") or ""))
        history.append(record)
        state["historia"] = history[-200:]
        # Korekta jest operacją magazynową, dlatego edytor i tabela muszą
        # odczytywać identyczny stan również po ponownym uruchomieniu WM.
        import logika_magazyn as LM

        canonical = LM.load_magazyn(include_external=False)
        canonical_items = canonical.get("items") or {}
        current_item = canonical_items.get(key)
        previous = dict(current_item) if isinstance(current_item, dict) else None
        added = False
        if previous is None and existing_item is not None:
            catalog_item = (LM.load_magazyn().get("items") or {}).get(key)
            if isinstance(catalog_item, dict):
                # W Planiscie i magazynie jest ten sam stan, także przy
                # pierwszej korekcie surowca pochodzącego z kartoteki.
                current_item = dict(catalog_item)
                canonical_items = canonical["items"]
                canonical_items[key] = current_item
                added = True
        if previous is not None or added:
            current_item["stan"] = requested
            LM.save_magazyn(canonical)
        # Stare instalacje dopuszczały korekty pozycji zapisanych wyłącznie
        # w stany.json; nie blokuj ich historii, jeśli brak kartoteki.

        states[key] = state
        try:
            _write_json_atomic(states_path, states)
        except Exception:
            if added:
                canonical_items.pop(key, None)
            elif previous is not None:
                current_item.clear()
                current_item.update(previous)
            if added or previous is not None:
                LM.save_magazyn(canonical)
            raise
        return record
