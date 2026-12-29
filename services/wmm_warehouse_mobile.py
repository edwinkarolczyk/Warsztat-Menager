# -*- coding: utf-8 -*-
"""Przyjęcia, korekty i tworzenie kart surowców z WMM."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import math
import re
from pathlib import Path
import secrets
from typing import Any, Callable
from urllib.parse import unquote, urlparse

from magazyn_stock_adjustment import (
    StockAdjustmentConflict, StockCorrectionRequiresSettlement, adjust_actual_stock, overlay_actual_states,
)
from services.wmm_raw_catalog import catalog_request


WarehouseLoader = Callable[[], list[dict[str, Any]]]


def _item_id(row: dict[str, Any]) -> str:
    return str(row.get("id") or row.get("kod") or row.get("symbol") or "").strip()


def _read_optional_json(impl: Any, path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return impl._read_json(path)
    except RuntimeError:
        return default


def _list_payload(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [dict(row) for row in value if isinstance(row, dict)]
    if isinstance(value, dict):
        for key in ("items", "rows", "data"):
            rows = value.get(key)
            if isinstance(rows, list):
                return [dict(row) for row in rows if isinstance(row, dict)]
    return []


def _receipt_rows(impl: Any) -> list[dict[str, Any]]:
    path = impl._data_dir() / "magazyn" / "przyjecia.json"
    return _list_payload(_read_optional_json(impl, path, []))


def _with_receipts(
    impl: Any,
    base_loader: WarehouseLoader,
) -> list[dict[str, Any]]:
    rows = [dict(row) for row in base_loader()]
    receipts = _receipt_rows(impl)
    warehouse_dir = impl._data_dir() / "magazyn"
    states = _read_optional_json(impl, warehouse_dir / "stany.json", {})
    catalog = _read_optional_json(impl, warehouse_dir / "magazyn.json", {})
    items = (catalog.get("pozycje") or catalog.get("items") or {}) if isinstance(catalog, dict) else {}

    by_item: dict[str, list[dict[str, Any]]] = {}
    for receipt in receipts:
        key = str(receipt.get("item_id") or receipt.get("kod") or "").strip().casefold()
        if not key:
            continue
        by_item.setdefault(key, []).append(dict(receipt))

    for row in rows:
        row.pop("wmm_creation", None)
        key = _item_id(row)
        row["id"] = key
        history = by_item.get(key.casefold(), [])
        history.sort(
            key=lambda record: str(record.get("ts") or record.get("timestamp") or record.get("data") or ""),
            reverse=True,
        )
        row["receipts"] = history[:50]
        state = states.get(key) if isinstance(states, dict) else None
        corrections = state.get("historia") if isinstance(state, dict) else None
        row["corrections"] = [
            event for event in reversed(corrections or [])
            if isinstance(event, dict) and event.get("typ") == "KOREKTA_STANU"
        ][:50] if isinstance(corrections, list) else []
        row["can_adjust_stock"] = bool(key)
        row["can_adjust_bars"] = bool(key) and str(row.get("jednostka") or "").strip().casefold() == "mm"
        canonical = items.get(key) if isinstance(items, dict) else None
        if isinstance(canonical, dict):
            row["reserved_stock"] = _current_stock(canonical.get("rezerwacje", 0))
    return rows


def _find_existing(rows: list[dict[str, Any]], item_id: str) -> dict[str, Any] | None:
    needle = str(item_id or "").strip().casefold()
    if not needle:
        return None
    for row in rows:
        values = (row.get("id"), row.get("kod"), row.get("symbol"))
        if any(str(value or "").strip().casefold() == needle for value in values):
            return dict(row)
    return None


def _positive_qty(value: Any) -> float:
    try:
        qty = float(str(value).replace(",", "."))
    except (TypeError, ValueError) as exc:
        raise RuntimeError("Ilość przyjęcia musi być liczbą.") from exc
    if not math.isfinite(qty) or qty <= 0:
        raise RuntimeError("Ilość przyjęcia musi być większa od zera.")
    if qty > 1_000_000_000:
        raise RuntimeError("Ilość przyjęcia jest zbyt duża.")
    return qty


def _current_stock(state: Any) -> float:
    if isinstance(state, dict):
        value = state.get("stan", state.get("ilosc", 0.0))
    else:
        value = state
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _append_record(impl: Any, path: Path, record: dict[str, Any]) -> None:
    raw = _read_optional_json(impl, path, [])
    if isinstance(raw, list):
        rows = list(raw)
        rows.append(record)
        impl._write_json_atomic(path, rows)
        return
    if isinstance(raw, dict):
        value = dict(raw)
        rows = value.get("items")
        if not isinstance(rows, list):
            rows = []
        rows = list(rows)
        rows.append(record)
        value["items"] = rows
        impl._write_json_atomic(path, value)
        return
    impl._write_json_atomic(path, [record])


def receive_existing_material(
    impl: Any,
    base_loader: WarehouseLoader,
    item_id: str,
    payload: dict[str, Any],
    author: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Zapisz przyjęcie do wspólnego stanu i historii, bez edycji kartoteki."""
    import logika_magazyn as LM
    from planista_audit_runtime import _file_snapshot, _restore_file, warehouse_full_operation

    qty = _positive_qty(payload.get("qty", payload.get("ilosc")))
    document = str(payload.get("document") or payload.get("dokument") or "").strip()[:120]
    supplier = str(payload.get("supplier") or payload.get("dostawca") or "").strip()[:160]
    note = str(payload.get("note") or payload.get("uwaga") or "").strip()[:500]
    warehouse_dir = impl._data_dir() / "magazyn"
    states_path = warehouse_dir / "stany.json"
    receipts_path = warehouse_dir / "przyjecia.json"
    history_path = warehouse_dir / "magazyn_history.json"

    canonical_path = Path(LM._warehouse_path())
    if canonical_path.resolve().parent != warehouse_dir.resolve():
        raise RuntimeError("WM i WMM wskazują różne katalogi Magazynu.")

    with warehouse_full_operation():
        # Sprawdzamy ponownie pod blokadą. WMM nie może utworzyć nowej kartoteki.
        master = _find_existing(base_loader(), item_id)
        if master is None:
            raise RuntimeError(
                "Nie znaleziono surowca w Magazynie. Dodaj lub popraw kartotekę w desktopowym WM."
            )

        states = impl._read_json(states_path) if states_path.exists() else {}
        if not isinstance(states, dict):
            raise RuntimeError("Nieprawidłowy plik stanów Magazynu.")

        key = _item_id(master)
        state_raw = states.get(key)
        if canonical_path.exists():
            raw = impl._read_json(canonical_path)
            if not isinstance(raw, dict):
                raise RuntimeError("Nieprawidłowy plik Magazynu WM.")
        canonical = LM.load_magazyn(include_external=False)
        items = canonical["items"]
        physical = items.get(key)
        if isinstance(physical, dict) and "stan" in physical:
            current = {key: deepcopy(physical)}
            overlay_actual_states(current, directory=warehouse_dir)
            before = _current_stock(current[key])
        else:
            before = _current_stock(state_raw if state_raw is not None else master)
            external = LM.load_magazyn().get("items", {}).get(key) or {}
            physical = {**master, **external, **(physical or {}), "id": key}
            items[key] = physical
        after = before + qty
        if isinstance(state_raw, dict):
            state = dict(state_raw)
        else:
            state = {}
        state["stan"] = after
        if "ilosc" in state:
            state["ilosc"] = after
        state.setdefault("nazwa", str(master.get("nazwa") or master.get("name") or key).strip())
        states[key] = state

        now = datetime.now()
        user = str(author or "WMM").strip() or "WMM"
        receipt = {
            "id": f"PZ-WMM-{now.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2).upper()}",
            "typ": "PZ",
            "op": "PZ",
            "ts": now.isoformat(),
            "data": now.strftime("%Y-%m-%d"),
            "item_id": key,
            "qty": qty,
            "jednostka": str(master.get("jednostka") or "").strip(),
            "user": user,
            "source": "WMM",
            "document": document,
            "supplier": supplier,
            "comment": note,
            "stan_przed": before,
            "stan_po": after,
        }

        physical["stan"] = after
        history = physical.get("historia")
        physical["historia"] = (history if isinstance(history, list) else []) + [receipt]
        snapshots = {
            path: _file_snapshot(path)
            for path in (canonical_path, states_path, receipts_path, history_path)
        }
        try:
            _append_record(impl, receipts_path, receipt)
            _append_record(impl, history_path, receipt)
            impl._write_json_atomic(states_path, states)
            LM.save_magazyn(canonical)
        except Exception:
            for path in (states_path, history_path, receipts_path, canonical_path):
                snapshot = snapshots[path]
                if _file_snapshot(path) != snapshot:
                    _restore_file(path, snapshot)
            raise

    updated = _find_existing(_with_receipts(impl, base_loader), item_id)
    if updated is None:
        raise RuntimeError("Przyjęcie zapisano, ale nie udało się odświeżyć pozycji Magazynu.")
    # To krok po zapisie PZ: awaria sprawdzania nie może zmienić odpowiedzi
    # w błąd sugerujący ponowienie zapisanego już przyjęcia.
    try:
        from dyspozycje_magazyn import reconcile_material_dispositions

        result = reconcile_material_dispositions(key)
        if result.closed:
            receipt["dispatches_closed_count"] = len(result.closed)
        if result.warnings:
            receipt["dispatch_warnings"] = ["Nie zamknięto dyspozycji: sprawdź jednostki w WM."]
    except Exception:
        import logging

        logging.getLogger(__name__).exception("WMM: sprawdzenie dyspozycji po zapisanym PZ")
        receipt["dispatch_warnings"] = ["Przyjęcie zapisano, ale nie udało się sprawdzić dyspozycji."]
    return updated, receipt


def correct_existing_material(
    impl: Any, base_loader: WarehouseLoader, item_id: str,
    payload: dict[str, Any], author: str, *, bar_mode: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    request_id = str(payload.get("request_id") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", request_id):
        raise ValueError("Brak poprawnego identyfikatora korekty.")
    reason = payload.get("reason")
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 500:
        raise ValueError("Podaj powód korekty (do 500 znaków).")
    if payload.get("expected_stock") is None:
        raise ValueError("Brak stanu wyświetlonego w podglądzie.")
    bars = payload.get("bars") if bar_mode else None
    if bar_mode and not isinstance(bars, list):
        raise ValueError("Podaj liczbę i długość sztang.")
    stock = payload.get("stock")
    try:
        qty = float(str(stock).replace(",", "."))
    except (ValueError, TypeError):
        raise ValueError("Nowy stan musi być liczbą.") from None
    if not math.isfinite(qty) or not 0 <= qty <= 1_000_000_000:
        raise ValueError("Nowy stan musi mieścić się w zakresie 0–1 000 000 000.")

    import logika_magazyn as LM
    from magazyn_stock_adjustment import _warehouse_dir

    if (_warehouse_dir().resolve() != (impl._data_dir() / "magazyn").resolve()
            or Path(LM._warehouse_path()).resolve().parent != _warehouse_dir().resolve()):
        raise RuntimeError("WM i WMM wskazują różne katalogi Magazynu.")
    master = _find_existing(base_loader(), item_id)
    if master is None:
        raise ValueError("Nie znaleziono surowca w Magazynie.")
    key = _item_id(master)
    correction = adjust_actual_stock(
        key, qty, current_stock=0, user=author, reason=reason,
        expected_stock=payload["expected_stock"], request_id=request_id, bars=bars,
        existing_item=lambda: next((row for row in base_loader() if _item_id(row) == key), None),
    )
    updated = _find_existing(_with_receipts(impl, base_loader), key)
    if updated is None:
        raise RuntimeError("Korekta zapisana, ale nie udało się odświeżyć pozycji Magazynu.")
    return updated, correction


def _correct_from_session(handler: Any, impl: Any, loader: WarehouseLoader, item_id: str, payload: dict, *, bar_mode: bool = False) -> None:
    session_id = str(handler.headers.get("X-WMM-Session") or "").strip()
    user = impl._touch_session(session_id)
    if not isinstance(user, dict):
        handler._send(401, {"ok": False, "error": "Zaloguj się ponownie w WMM."})
        return
    if str(user.get("role") or "").strip().casefold() != "brygadzista":
        handler._send(403, {"ok": False, "error": "Korektę może zapisać tylko brygadzista."})
        return
    actor = str(user.get("login") or user.get("name") or "").strip()
    try:
        item, correction = correct_existing_material(impl, loader, item_id, payload, actor, bar_mode=bar_mode)
        handler._send(200, {"ok": True, "item": item, "correction": correction})
    except StockCorrectionRequiresSettlement as exc:
        # WMM 0.5.45 replaces a 409 with its own stale-stock message.
        handler._send(422, {"ok": False, "error": str(exc)})
    except StockAdjustmentConflict as exc:
        handler._send(409, {"ok": False, "error": str(exc)})
    except ValueError as exc:
        handler._send(400, {"ok": False, "error": str(exc)})
    except Exception:
        impl.logger.exception("[WMM API] błąd korekty stanu")
        handler._send(500, {"ok": False, "error": "Nie udało się potwierdzić zapisu korekty."})


def _stock_check_api(handler, impl, loader, item_id=None, payload=None):
    if not handler._require_pairing_key():
        return
    from zlecenia_logika import list_zlecenia
    import warehouse_stock_checks as checks

    user = impl._touch_session(str(handler.headers.get("X-WMM-Session") or "").strip())
    if not isinstance(user, dict):
        handler._send(401, {"ok": False, "error": "Zaloguj się ponownie w WMM."})
        return
    role = str(user.get("role") or "").strip().casefold()
    actor = str(user.get("login") or user.get("name") or "").strip()
    if role != "brygadzista" or not actor:
        handler._send(403, {"ok": False, "error": "Sprawdzenia są dostępne dla brygadzisty."})
        return
    try:
        days = checks.reminder_days()
        if item_id is None:
            items = checks.queue(impl._data_dir(), loader, list_zlecenia, days=days)
            handler._send(200, {"ok": True, "days": days, "items": items})
        else:
            result = checks.confirm(impl._data_dir(), loader, list_zlecenia, item_id,
                                    days=days, author=actor, role=role, payload=payload)
            handler._send(200, {"ok": True, "check": result})
    except StockAdjustmentConflict as exc:
        handler._send(409, {"ok": False, "error": str(exc)})
    except ValueError as exc:
        handler._send(400, {"ok": False, "error": str(exc)})
    except Exception:
        impl.logger.exception("[WMM API] błąd zapisu lub odczytu sprawdzeń stanu")
        handler._send(503, {"ok": False, "error": "Nie udało się odczytać lub zapisać sprawdzenia. Odśwież listę."})


def install(impl: Any) -> None:
    """Dołącz odczyt historii i POST /warehouse/<id>/receive do WMM API."""

    if getattr(impl, "_WMM_WAREHOUSE_RECEIVE_V1", False):
        return

    base_loader = impl._warehouse

    def warehouse_loader() -> list[dict[str, Any]]:
        return _with_receipts(impl, base_loader)

    impl._warehouse = warehouse_loader

    original_do_get = impl._WmmHandler.do_GET
    original_do_post = impl._WmmHandler.do_POST

    def warehouse_do_get(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/v1/warehouse/checks":
            return _stock_check_api(self, impl, base_loader)
        if path == "/api/v1/warehouse/catalog":
            return catalog_request(self, impl, "GET")
        return original_do_get(self)

    def warehouse_do_post(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/v1/warehouse/catalog":
            return catalog_request(self, impl, "POST", self._read_json())
        check = impl.re.fullmatch(r"/api/v1/warehouse/([^/]+)/confirm-check", path)
        if check:
            return _stock_check_api(self, impl, base_loader, unquote(check.group(1)), self._read_json())
        match = impl.re.fullmatch(r"/api/v1/warehouse/([^/]+)/(receive|adjust|adjust-bars)", path)
        if not match:
            return original_do_post(self)

        payload = self._read_json()
        if not self._require_pairing_key():
            return None
        if match.group(2) != "receive":
            return _correct_from_session(self, impl, base_loader, unquote(match.group(1)), payload,
                                         bar_mode=match.group(2) == "adjust-bars")
        try:
            item, receipt = receive_existing_material(
                impl,
                base_loader,
                unquote(match.group(1)),
                payload,
                self._author(),
            )
            self._send(201, {"ok": True, "item": item, "receipt": receipt})
        except RuntimeError as exc:
            self._send(400, {"ok": False, "error": str(exc)})
        except Exception as exc:  # pragma: no cover - awaryjny bezpiecznik API
            impl.logger.exception("[WMM API] przyjęcie magazynowe nieudane")
            self._send(500, {"ok": False, "error": f"Błąd przyjęcia materiału: {exc}"})
        return None

    impl._WmmHandler.do_GET = warehouse_do_get
    impl._WmmHandler.do_POST = warehouse_do_post
    impl._WMM_WAREHOUSE_RECEIVE_V1 = True
