# -*- coding: utf-8 -*-
"""Mobilne szczegóły Planisty i bezpieczne odhaczanie operacji w WMM."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from urllib.parse import unquote, urlparse

from machine_file_guard import file_write_lock
from planista_batch_progress import (
    batch_order_message, batch_state, first_incomplete_part, operation_rows, operation_steps, part_partial,
)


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


def _card_thumbnail(data_dir, card) -> str:
    """Przygotuj ograniczoną miniaturę zamiast przesyłania oryginału."""
    from base64 import b64encode
    from io import BytesIO
    from planista_product_media_runtime import order_product_preview

    if not isinstance(card, dict):
        return ""
    image = order_product_preview(data_dir, card, (320, 240))
    if image is None:
        return ""
    converted = image.convert("RGB")
    for quality in (78, 60, 42):
        buffer = BytesIO()
        converted.save(buffer, "JPEG", quality=quality, optimize=True)
        blob = buffer.getvalue()
        if len(blob) <= 64 * 1024:
            return b64encode(blob).decode("ascii")
    return ""


def _product_card_media(order, data_dir):
    """Małe zdjęcie wyłącznie w odpowiedzi autoryzowanego GET szczegółów."""
    import bom

    result = {}
    code = str(order.get("produkt") or "").strip()
    if not code:
        return result
    try:
        product = bom.get_produkt(code, version=order.get("version") or None)
        name = str(product.get("nazwa") or "").strip()
        if name:
            result["wmm_produkt_nazwa"] = name
        thumbnail = _card_thumbnail(data_dir, product)
        if thumbnail:
            result["wmm_produkt_jpeg"] = thumbnail
    except (OSError, ValueError, RuntimeError, KeyError, TypeError):
        pass
    return result


_START_PATH = re.compile(r"/api/v1/planista/orders/([^/]+)/start")


_OP_PATH = re.compile(
    r"/api/v1/planista/orders/([^/]+)(?:/parts/([1-9][0-9]{0,2}))?"
    r"/semiproducts/([^/]+)/operations/([^/]+)"
)


def _complete_batch(order, order_path, number, code, operation, author, marker):
    from planista_unit_progress import write_batch_operation

    return write_batch_operation(order, order_path, number, code, operation, author, marker)


def _mobile_order(impl: Any, order: dict[str, Any]) -> dict[str, Any]:
    """Rozszerz zlecenie o czytelny postęp półproduktów i operacji."""
    import planista_semi_progress_runtime as PS
    from planista_order_parts import order_parts_for_mobile

    from planista_production_timing import can_start

    result = dict(order)
    result["production_start_supported"] = True
    result["production_started_at"] = str(order.get("production_started_at") or "")
    result["production_can_start"] = can_start(order)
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

        part_steps = operation_steps(order, code, target)
        if parts and part_steps:
            total = max(0.0, _f(target.get("potrzeba")) - _f(baseline.get(code)))
            plan, checks, problem = batch_state(order, code, parts, part_steps, total)
            for part in parts:
                number = part["numer"]
                row = part["polprodukty"].get(code)
                qty = plan[1][number - 1]
                if row is None:
                    if qty <= 0 or problem:
                        continue
                    row = part["polprodukty"][code] = {"potrzeba": 0, "z_magazynu": 0, "do_wykonania": 0}
                if problem:
                    row["blokada_operacji"] = problem
                else:
                    # Preserve the physical operation count and separately report
                    # the current remaining material plan after recalculation.
                    row["aktualny_plan_do_wykonania"] = row["do_wykonania"]
                    row["do_wykonania"] = qty
                    row["potrzeba"] = max(row["potrzeba"], qty + row["z_magazynu"])
                    row["operacje"] = operation_rows(plan, checks, number, partial=part_partial(order, code))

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

    first = first_incomplete_part(order, parts=parts)
    result["wmm_pierwsza_nieukonczona_partia"] = first
    for part in parts:
        blocked = batch_order_message(first, part["numer"])
        if blocked:
            part["blokada_kolejnosci"] = blocked
            for row in part["polprodukty"].values():
                row.setdefault("blokada_operacji", blocked)
                for step in row.get("operacje") or []:
                    step["dostepna"] = False
    result["wmm_polprodukty"] = mobile_semis
    return impl._wmm_revision_item(result)


def _add_semiproduct_media(detail: dict, data_dir) -> None:
    """Jedna miniatura na półprodukt, współdzielona przez widoki partii WMM."""
    import bom

    for record in detail.get("wmm_polprodukty") or ():
        code = str(record.get("kod") or "").strip()
        if not code:
            continue
        try:
            card = bom.get_polprodukt(code, data_dir=data_dir)
            thumbnail = _card_thumbnail(data_dir, card)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError):
            continue  # Uszkodzony plik zdjęcia/karty nie blokuje zlecenia.
        if thumbnail:
            record["wmm_polprodukt_jpeg"] = thumbnail


def _find_mobile_order(impl: Any, order_id: str) -> dict[str, Any]:
    import zlecenia_logika as ZL

    order = _read_order(order_id)
    data_dir = ZL._data_dir()
    detail = _mobile_order(impl, order)
    _add_semiproduct_media(detail, data_dir)
    return {**detail, **_product_card_media(order, data_dir)}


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
        start = _START_PATH.fullmatch(path)
        if not match and not start:
            return original_post(self)

        payload = self._read_json()
        if not self._require_pairing_key():
            return None
        if not start and payload.get("completed") is not True:
            self._send(
                400,
                {
                    "ok": False,
                    "error": "Operację można z telefonu tylko oznaczyć jako wykonaną.",
                },
            )
            return None

        order_id = unquote((start or match).group(1))
        if start and not re.fullmatch(r"[0-9]+", order_id):
            self._send(400, {"ok": False, "error": "Nieprawidłowy numer zlecenia."})
            return None
        number = int(match.group(2)) if match and match.group(2) is not None else None
        semi_code = unquote(match.group(3)) if match else ""
        operation = unquote(match.group(4)) if match else ""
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
                    if start:
                        from planista_production_timing import mark_start_unlocked
                        updated = mark_start_unlocked(current, order_path, who=author)
                        import zlecenia_logika as ZL
                        return {**_mobile_order(impl, updated), **_product_card_media(updated, ZL._data_dir())}
                    marker = f"{path}|{request_id}" if request_id else ""
                    if number is not None:
                        updated = _complete_batch(current, order_path, number, semi_code, operation, author, marker)
                        return _mobile_order(impl, updated)
                    if current.get("partie") or current.get("postep_operacji_partii"):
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
