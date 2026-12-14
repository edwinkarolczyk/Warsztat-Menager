# -*- coding: utf-8 -*-
"""Mobilne szczegóły Planisty i bezpieczne odhaczanie operacji w WMM."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from urllib.parse import unquote, urlparse

from machine_file_guard import file_write_lock


_EPS = 1e-9


def _f(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _order_path(order_id: str):
    import zlecenia_logika as ZL

    return ZL._order_path(str(order_id))


def _read_order(order_id: str) -> dict[str, Any]:
    import zlecenia_logika as ZL

    path = _order_path(order_id)
    if not path.is_file():
        raise RuntimeError("Nie znaleziono zlecenia.")
    row = ZL._read_json(path)
    if not isinstance(row, dict):
        raise RuntimeError("Nieprawidłowe dane zlecenia.")
    row.setdefault("id", str(order_id))
    return row


def _product_card_media(order, data_dir):
    """Małe zdjęcie wyłącznie w odpowiedzi autoryzowanego GET szczegółów."""
    from base64 import b64encode
    from io import BytesIO

    import bom
    from planista_product_media_runtime import order_product_preview

    result = {}
    code = str(order.get("produkt") or "").strip()
    if not code:
        return result
    try:
        product = bom.get_produkt(code, version=order.get("version") or None)
        name = str(product.get("nazwa") or "").strip()
        if name:
            result["wmm_produkt_nazwa"] = name
        image = order_product_preview(data_dir, product, (320, 240))
        if image is not None:
            buffer = BytesIO()
            image.convert("RGB").save(buffer, "JPEG", quality=78, optimize=True)
            blob = buffer.getvalue()
            if len(blob) <= 64 * 1024:
                result["wmm_produkt_jpeg"] = b64encode(blob).decode("ascii")
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        pass
    return result


_OP_PATH = re.compile(
    r"/api/v1/planista/orders/([^/]+)(?:/parts/([1-9][0-9]{0,2}))?"
    r"/semiproducts/([^/]+)/operations/([^/]+)"
)


def _batch_state(order, code, parts, operations, total):
    """Existing whole-order totals cannot identify which physical batch was done."""
    quantities = [p["polprodukty"].get(code, {}).get("do_wykonania", 0) for p in parts]
    plan = [[p["ilosc"] for p in parts], quantities, operations]
    record = (order.get("postep_operacji_partii") or {}).get(code)
    checks = {i: list(ops) for i, ops in record["checks"].items()} if record else {}
    if record and record["plan"] != plan:
        return plan, checks, "Plan partii zmienił się po odhaczeniu. Sprawdź zlecenie w WM."
    if abs(sum(quantities) - total) > _EPS:
        return plan, checks, "Ilości partii nie pokrywają pełnego planu półproduktu."
    totals = (order.get("postep_operacji_polproduktow") or {}).get(code) or {}
    made = _f((order.get("wykonano_polprodukty") or {}).get(code))
    for op in operations:
        expected = sum(qty for i, qty in enumerate(quantities, 1) if op in checks.get(str(i), []))
        actual = max(made, _f(totals.get(op)))
        if not record and total > _EPS and abs(actual - total) <= _EPS:
            # Only a fully completed operation can be attributed without guessing.
            for i, qty in enumerate(quantities, 1):
                if qty > 0:
                    checks.setdefault(str(i), []).append(op)
            continue
        if abs(actual - expected) > _EPS:
            return plan, checks, "Zapisano wcześniejszy postęp bez przypisania do partii. Nie można go automatycznie rozdzielić."
    return plan, checks, ""


def _complete_batch(order, order_path, number, code, operation, author, marker):
    import zlecenia_logika as ZL
    import planista_semi_progress_runtime as PS
    from datetime import datetime
    from planista_order_parts import order_parts_for_mobile

    parts = order_parts_for_mobile(order)
    targets = PS._full_semi_targets(order)
    target = targets.get(code) or {}
    operations = [str(x).strip() for x in target.get("czynnosci") or [] if str(x).strip()]
    if not 1 <= number <= len(parts) or operation not in operations:
        raise ValueError("Wybrana partia lub operacja nie należy do zlecenia.")
    if str(order.get("status") or "").casefold() in {"zakończone", "zakończony", "anulowane", "zamknięte"}:
        raise ValueError("To zlecenie jest już zamknięte.")
    baseline = PS._preview_stock_baseline(order, targets)
    total = max(0.0, _f(target.get("potrzeba")) - _f(baseline.get(code)))
    plan, checks, problem = _batch_state(order, code, parts, operations, total)
    if problem:
        raise ValueError(problem)
    qty = plan[1][number - 1]
    if qty <= 0:
        raise ValueError("W tej partii nie ma sztuk do wykonania dla tego półproduktu.")

    checked = checks.get(str(number), [])
    if operation not in checked:
        if not all(op in checked for op in operations[:operations.index(operation)]):
            raise ValueError("Najpierw zakończ poprzednią operację w tej partii.")
        checks[str(number)] = [*checked, operation]
        order.setdefault("postep_operacji_partii", {})[code] = {"plan": plan, "checks": checks}
        PS._ensure_tracking_baseline(order)
        order["sledzenie_operacji_polproduktow"] = True
        total_done = sum(q for i, q in enumerate(plan[1], 1) if operation in checks.get(str(i), []))
        order.setdefault("postep_operacji_polproduktow", {}).setdefault(code, {})[operation] = total_done
        if operation == operations[-1]:
            order["wykonano_polprodukty"][code] = total_done
            if _f(order.get("wykonano")) <= _EPS and order.get("status") == "nowe":
                order["status"] = "w przygotowaniu"
        order.setdefault("historia", []).append({
            "kiedy": datetime.now().isoformat(timespec="seconds"),
            "kto": author,
            "co": f"Partia {number}/{len(parts)}: {operation} półproduktu {code} — {qty} szt.",
        })
    else:
        if not marker or marker in (order.get("wmm_applied_requests") or []):
            return order
    if marker:
        order["wmm_applied_requests"] = [*(order.get("wmm_applied_requests") or []), marker][-2048:]
    # Quantities, audit and idempotency marker are committed together.
    ZL._write_json(order_path, order)
    return order


def _mobile_order(impl: Any, order: dict[str, Any]) -> dict[str, Any]:
    """Rozszerz zlecenie o czytelny postęp półproduktów i operacji."""
    import planista_semi_progress_runtime as PS
    from planista_order_parts import order_parts_for_mobile

    result = dict(order)
    parts = result["wmm_partie"] = order_parts_for_mobile(order)
    result["wmm_odhaczanie_partii"] = True
    targets = PS._full_semi_targets(order)
    semi_rows = {str(row.get("kod") or ""): row for row in PS.semi_progress_rows(order)}
    tracking = order.get("postep_operacji_polproduktow")
    tracking = tracking if isinstance(tracking, dict) else {}
    made_map = order.get("wykonano_polprodukty")
    made_map = made_map if isinstance(made_map, dict) else {}
    plan_rows = order.get("plan_polprodukty")
    plan_rows = plan_rows if isinstance(plan_rows, dict) else {}

    try:
        import zlecenia_logika as ZL
        raw_summary = ZL.material_bar_summary(order)
    except Exception:
        raw_summary = order.get("zapotrzebowanie_surowce")
        raw_summary = raw_summary if isinstance(raw_summary, dict) else {}

    baseline = PS._preview_stock_baseline(order, targets)
    mobile_semis: list[dict[str, Any]] = []
    ordered_codes = list(targets)
    for code in semi_rows:
        if code not in targets:
            ordered_codes.append(code)

    for code in ordered_codes:
        if not code:
            continue
        target = targets.get(code) if isinstance(targets.get(code), dict) else {}
        progress = semi_rows.get(code, {})
        plan_rec = plan_rows.get(code) if isinstance(plan_rows.get(code), dict) else {}
        raw = plan_rec.get("surowiec")
        raw = raw if isinstance(raw, dict) else {}
        raw_code = str(raw.get("kod") or raw.get("id") or "").strip()
        raw_info = raw_summary.get(raw_code) if isinstance(raw_summary.get(raw_code), dict) else {}
        raw_unit = str(raw.get("jednostka") or raw_info.get("jednostka") or "").strip()
        raw_per_piece = _f(raw.get("ilosc_na_szt"))
        blade_mm = max(0.0, _f(order.get("rzaz_mm", 2)))
        is_linear_mm = raw_unit.casefold() in {"mm", "milimetr", "milimetry", "milimetrów"}
        cut_per_piece_mm = raw_per_piece + blade_mm if is_linear_mm and raw_per_piece > 0 else 0.0
        to_make = max(0.0, _f(progress.get("do_wykonania")))
        semi_made = max(0.0, _f(made_map.get(code)))
        op_state = tracking.get(code)
        op_state = op_state if isinstance(op_state, dict) else {}
        operation_names = [str(item).strip() for item in target.get("czynnosci") or [] if str(item).strip()]

        operations: list[dict[str, Any]] = []
        previous_complete = True
        for operation in operation_names:
            done = max(semi_made, max(0.0, _f(op_state.get(operation))))
            complete = to_make <= _EPS or done + _EPS >= to_make
            available = to_make > _EPS and previous_complete and not complete
            operations.append(
                {
                    "nazwa": operation,
                    "wykonano": done,
                    "do_wykonania": to_make,
                    "wykonana": complete,
                    "dostepna": available,
                }
            )
            previous_complete = complete

        if parts and operation_names:
            total = max(0.0, _f(target.get("potrzeba")) - _f(baseline.get(code)))
            _, checks, problem = _batch_state(order, code, parts, operation_names, total)
            for part in parts:
                row = part["polprodukty"].get(code)
                if row is None:
                    continue
                qty = row["do_wykonania"]
                checked = checks.get(str(part["numer"]), [])
                if problem:
                    row["blokada_operacji"] = problem
                    continue
                row["operacje"] = [
                    {"nazwa": op, "wykonano": qty if op in checked else 0,
                     "do_wykonania": qty, "wykonana": op in checked,
                     "dostepna": qty > 0 and op not in checked and
                     all(prev in checked for prev in operation_names[:i])}
                    for i, op in enumerate(operation_names)
                ]

        mobile_semis.append(
            {
                "kod": code,
                "nazwa": str(progress.get("nazwa") or target.get("nazwa") or code),
                "potrzeba": _f(progress.get("potrzeba")),
                "z_magazynu": _f(progress.get("z_magazynu")),
                "do_wykonania": to_make,
                "wykonano": _f(progress.get("wykonano")),
                "pozostalo": _f(progress.get("pozostalo")),
                "surowiec": {
                    "kod": raw_code,
                    "nazwa": str(raw.get("nazwa") or raw_info.get("nazwa") or raw_code),
                    "jednostka": raw_unit,
                    "ilosc_na_szt": raw_per_piece,
                    "grubosc_pily_tasmy_mm": blade_mm,
                    "do_odciecia_na_szt_mm": cut_per_piece_mm,
                    "dlugosc_sztangi_mm": _f(raw_info.get("dlugosc_sztangi_mm")),
                    "sztangi_potrzebne": raw_info.get("sztangi_potrzebne"),
                },
                "operacje": operations,
            }
        )

    result["wmm_polprodukty"] = mobile_semis
    return impl._wmm_revision_item(result)


def _find_mobile_order(impl: Any, order_id: str) -> dict[str, Any]:
    import zlecenia_logika as ZL

    order = _read_order(order_id)
    return {**_mobile_order(impl, order), **_product_card_media(order, ZL._data_dir())}


def install(impl: Any) -> None:
    """Dołącz GET szczegółu zlecenia i POST ukończenia operacji."""
    if getattr(impl, "_WMM_PLANISTA_MOBILE_V1", False):
        return

    impl._planista_mobile_order = lambda order: _mobile_order(impl, order)
    impl._planista_mobile_find_order = lambda order_id: _find_mobile_order(impl, order_id)

    base_reconcile = impl._wmm_reconcile_result

    def reconcile(path: str, request_id: str):
        match = _OP_PATH.fullmatch(path)
        if match:
            try:
                order = _read_order(unquote(match.group(1)))
            except RuntimeError:
                return None
            return (
                _mobile_order(impl, order)
                if impl._wmm_applied(order, request_id, path)
                else None
            )
        return base_reconcile(path, request_id)

    impl._wmm_reconcile_result = reconcile

    original_get = impl._WmmHandler.do_GET

    def planista_get(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        match = re.fullmatch(r"/api/v1/planista/orders/([^/]+)", path)
        if not match:
            return original_get(self)
        if not self._require_pairing_key():
            return None
        try:
            self._send(
                200,
                {
                    "ok": True,
                    "item": _find_mobile_order(impl, unquote(match.group(1))),
                },
            )
        except RuntimeError as exc:
            self._send(404, {"ok": False, "error": str(exc)})
        except Exception as exc:  # pragma: no cover
            impl.logger.exception("[WMM API] szczegóły zlecenia nieudane")
            self._send(500, {"ok": False, "error": f"Błąd szczegółów zlecenia: {exc}"})
        return None

    impl._WmmHandler.do_GET = planista_get

    original_post = impl._WmmHandler.do_POST

    def planista_post(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        match = _OP_PATH.fullmatch(path)
        if not match:
            return original_post(self)

        payload = self._read_json()
        if not self._require_pairing_key():
            return None
        if payload.get("completed") is not True:
            self._send(
                400,
                {
                    "ok": False,
                    "error": "Operację można z telefonu tylko oznaczyć jako wykonaną.",
                },
            )
            return None

        order_id = unquote(match.group(1))
        number = int(match.group(2)) if match.group(2) is not None else None
        semi_code = unquote(match.group(3))
        operation = unquote(match.group(4))
        author = self._author()
        request_id = self._request_id()
        fingerprint = hashlib.sha256(
            json.dumps(
                {"author": author, "payload": payload},
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            ).encode("utf-8")
        ).hexdigest()

        try:
            def perform():
                import planista_semi_progress_runtime as PS

                order_path = _order_path(order_id)
                with file_write_lock(order_path, label="operacji Planisty z WMM"):
                    current = _read_order(order_id)
                    impl._wmm_expect_revision(
                        current,
                        str(payload.get("base_revision") or ""),
                    )
                    marker = f"{path}|{request_id}" if request_id else ""
                    if number is not None:
                        updated = _complete_batch(current, order_path, number, semi_code, operation, author, marker)
                        return _mobile_order(impl, updated)
                    from planista_order_parts import saved_parts
                    if saved_parts(current) or current.get("postep_operacji_partii"):
                        raise ValueError("To zlecenie jest podzielone. Wybierz partię w aktualnym WMM.")
                    updated = PS._complete_polprodukt_operation_unlocked(
                        order_id,
                        semi_code,
                        operation,
                        kto=author,
                        request_marker=marker,
                    )
                    return _mobile_order(impl, updated)

            replayed, item = impl._run_idempotent(
                request_id,
                path,
                perform,
                fingerprint,
            )
            self._send(200, {"ok": True, "item": item, "replayed": replayed})
        except impl.WmmRevisionConflict as exc:
            self._send(
                409,
                {"ok": False, "code": "WMM_REVISION_CONFLICT", "error": str(exc)},
            )
        except impl.WmmIdempotencyPending as exc:
            self._send(409, {"ok": False, "code": "WMM_PENDING", "error": str(exc)})
        except impl.WmmIdempotencyConflict as exc:
            self._send(
                409,
                {"ok": False, "code": "WMM_IDEMPOTENCY_CONFLICT", "error": str(exc)},
            )
        except (RuntimeError, ValueError, KeyError) as exc:
            self._send(400, {"ok": False, "error": str(exc)})
        except Exception as exc:  # pragma: no cover
            impl.logger.exception("[WMM API] odhaczenie operacji nieudane")
            self._send(500, {"ok": False, "error": f"Błąd zapisu operacji: {exc}"})
        return None

    impl._WmmHandler.do_POST = planista_post
    impl._WMM_PLANISTA_MOBILE_V1 = True
