# WM-VERSION: 0.1
# Plik: planista_semi_progress_runtime.py
# version: 1.5
# 1.5: w katalogu Półproduktów jednostka oczek jest wyświetlana jako „Oczek”.
# 1.4: wyszukiwarka w katalogu Półproduktów na zasadzie wyszukiwarki Produktów.
# 1.3: atomowe odhaczenie pełnej operacji półproduktu dla WM/WMM.
# 1.2: kontrolowana nadprodukcja półproduktu trafia do Magazynu z rozliczeniem surowca.
# 1.1: postęp półproduktów pozostaje w backendzie, a przycisk przeniesiono do wspólnego edytora zlecenia.
"""Postęp półproduktów w zleceniu oraz powiązania Półprodukt -> Produkt."""
from __future__ import annotations

import copy
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk


_EPS = 1e-9


def _f(value) -> float:
    try:
        return float(value or 0)
    except Exception:
        return 0.0


def _fmt(value) -> str:
    number = _f(value)
    return str(int(number)) if number.is_integer() else f"{number:.3f}".rstrip("0").rstrip(".")


def _full_semi_targets(order: dict) -> dict[str, dict]:
    """Zwróć docelowe ilości półproduktów dla całego zlecenia."""
    import bom

    qty = max(0.0, _f(order.get("ilosc")))
    product = str(order.get("produkt") or "").strip()
    overrides = order.get("korekty_polproduktow") or {}
    targets: dict[str, dict] = {}

    if product and qty > 0:
        try:
            from planista_work_revision import expanded_components
            expanded = expanded_components(order, qty)
        except Exception:
            expanded = {}
        for code, rec in (expanded or {}).items():
            if not isinstance(rec, dict):
                continue
            code = str(code)
            target = _f(overrides.get(code, rec.get("ilosc", 0)))
            plan_rec = (order.get("plan_polprodukty") or {}).get(code) or {}
            targets[code] = {
                "nazwa": str(rec.get("nazwa") or code),
                "potrzeba": max(0.0, target),
                "czynnosci": list((plan_rec.get("czynnosci", rec.get("czynnosci"))
                                       if "lokalny_sklad" in order else
                                       (plan_rec.get("czynnosci") or rec.get("czynnosci"))) or []),
            }

    for code, value in overrides.items():
        code = str(code)
        if code not in targets:
            plan_rec = (order.get("plan_polprodukty") or {}).get(code) or {}
            targets[code] = {
                "nazwa": str(plan_rec.get("nazwa") or code),
                "potrzeba": max(0.0, _f(value)),
                "czynnosci": list(plan_rec.get("czynnosci") or []),
            }

    if not targets:
        for code, rec in (order.get("plan_polprodukty") or {}).items():
            if not isinstance(rec, dict):
                continue
            targets[str(code)] = {
                "nazwa": str(rec.get("nazwa") or code),
                "potrzeba": max(0.0, _f(rec.get("potrzeba", rec.get("wyliczone", 0)))),
                "czynnosci": list(rec.get("czynnosci") or []),
            }
    return targets


def _preview_stock_baseline(order: dict, targets: dict[str, dict] | None = None) -> dict[str, float]:
    targets = targets or _full_semi_targets(order)
    saved = order.get("polprodukty_z_magazynu_baza")
    if isinstance(saved, dict):
        return {str(code): max(0.0, _f(value)) for code, value in saved.items()}

    plan = order.get("plan_polprodukty") or {}
    out = {}
    for code, target in targets.items():
        rec = plan.get(code) if isinstance(plan.get(code), dict) else {}
        out[code] = min(max(0.0, _f(target.get("potrzeba"))), max(0.0, _f(rec.get("z_magazynu"))))
    return out


def _ensure_tracking_baseline(order: dict) -> None:
    targets = _full_semi_targets(order)
    if not isinstance(order.get("polprodukty_z_magazynu_baza"), dict):
        order["polprodukty_z_magazynu_baza"] = _preview_stock_baseline(order, targets)
    order["sledzenie_polproduktow"] = True
    order.setdefault("wykonano_polprodukty", {})


def semi_progress_rows(order: dict) -> list[dict]:
    targets = _full_semi_targets(order)
    baseline = _preview_stock_baseline(order, targets)
    made = order.get("wykonano_polprodukty") or {}
    rows = []
    for code, target in targets.items():
        need = max(0.0, _f(target.get("potrzeba")))
        from_stock = min(need, max(0.0, _f(baseline.get(code))))
        to_make = max(0.0, need - from_stock)
        done = max(0.0, _f(made.get(code)))
        rows.append(
            {
                "kod": code,
                "nazwa": str(target.get("nazwa") or code),
                "potrzeba": need,
                "z_magazynu": from_stock,
                "do_wykonania": to_make,
                "wykonano": done,
                "pozostalo": max(0.0, to_make - done),
            }
        )
    return rows



def proposed_product_completion(order: dict) -> dict:
    """Read-only count of complete BOM sets; never posts products or stock.

    Older orders without semi tracking keep their existing product progress.
    The product's pinned BOM/version and the order's approved quantity overrides
    are used by _full_semi_targets. Only stock allocated to this order counts.
    """
    from math import floor, isfinite

    planned = max(0.0, _f(order.get("ilosc")))
    confirmed = max(0.0, _f(order.get("wykonano")))
    result = {
        "planned": planned,
        "confirmed": confirmed,
        "complete_sets": confirmed,
        "additional": 0,
        "available": False,
        "reason": "",
    }
    if not order.get("sledzenie_polproduktow"):
        result["reason"] = "Brak śledzenia półproduktów w tym zleceniu."
        return result
    if planned <= _EPS:
        result["reason"] = "Brak dodatniej ilości zlecenia."
        return result
    targets = _full_semi_targets(order)
    if not targets:
        result["reason"] = "Brak kompletnej struktury BOM."
        return result
    baseline = _preview_stock_baseline(order, targets)
    made = order.get("wykonano_polprodukty") or {}
    caps = []
    for code, record in targets.items():
        required = _f(record.get("potrzeba"))
        if required <= _EPS or not isfinite(required):
            result["reason"] = f"Nieprawidłowa ilość BOM dla {code}."
            return result
        stock = min(required, max(0.0, _f(baseline.get(code))))
        finished = max(0.0, _f(made.get(code)))
        caps.append(floor((stock + finished) * planned / required + _EPS))
    if not caps:
        return result
    complete = max(0, min(int(planned), min(caps)))
    result["complete_sets"] = max(confirmed, complete)
    result["from_semis"] = complete
    result["additional"] = max(0, complete - confirmed)
    result["available"] = True
    return result


def prepared_product_closure(order: dict) -> dict:
    """Read-only readiness; stock and order status change only on explicit close."""
    from planista_batch_progress import guard_replan_scope
    from planista_operation_undo import is_closed

    proposal = proposed_product_completion(order)
    ready = {**proposal, "can_close": False}
    status = str(order.get("status") or "").strip().casefold()
    if is_closed(order) or order.get("archiwum") or status in {"wstrzymane", "do akceptacji"}:
        ready["close_reason"] = "Stan zlecenia nie pozwala go zamknąć z gotowych kompletów."
    elif order.get("brak_bom") or not proposal["available"]:
        ready["close_reason"] = proposal["reason"] or "Brak kompletnego składu produktu."
    elif proposal["from_semis"] + _EPS < proposal["planned"]:
        ready["close_reason"] = "Nie wszystkie komplety półproduktów są gotowe."
    else:
        try:
            guard_replan_scope(order, 0)
        except (ValueError, KeyError, TypeError) as exc:
            ready["close_reason"] = f"Sprawdź zapisany postęp partii: {exc}"
        else:
            ready["can_close"] = True
            ready["close_reason"] = ""
    return ready


def semi_shortages_for_completion(order: dict, new_product_done: float) -> list[dict]:
    """Sprawdź, czy zgłoszony postęp półproduktów wystarcza do montażu produktu."""
    if not order.get("sledzenie_polproduktow"):
        return []
    qty = max(0.0, _f(order.get("ilosc")))
    if qty <= _EPS:
        return []

    done_product = max(0.0, min(qty, _f(new_product_done)))
    ratio = done_product / qty
    made = order.get("wykonano_polprodukty") or {}
    targets = _full_semi_targets(order)
    baseline = _preview_stock_baseline(order, targets)
    shortages = []
    for code, target in targets.items():
        total_need = max(0.0, _f(target.get("potrzeba")))
        from_stock = min(total_need, max(0.0, _f(baseline.get(code))))
        # Najpierw wykorzystujemy półprodukty z magazynu; produkcja własna jest
        # wymagana dopiero ponad tę bazę.
        required_made = max(0.0, total_need * ratio - from_stock)
        reported = max(0.0, _f(made.get(code)))
        if reported + _EPS < required_made:
            shortages.append(
                {
                    "kod": code,
                    "nazwa": str(target.get("nazwa") or code),
                    "wymagane_wykonane": required_made,
                    "zgloszone_wykonane": reported,
                    "brakuje": required_made - reported,
                }
            )
    return shortages


def _report_polprodukt_wykonano_unlocked(zlec_id, kod_polproduktu, wykonano, kto="system", *, transfer_surplus=False):
    """Zapisz łączny postęp wykonania jednego półproduktu w zleceniu."""
    import zlecenia_logika as ZL

    path = ZL._order_path(zlec_id)
    order = ZL._read_json(path)
    from planista_operation_undo import is_closed

    if is_closed(order):
        raise ValueError("Nie można zgłosić postępu zamkniętego lub anulowanego zlecenia.")
    _ensure_tracking_baseline(order)
    code = str(kod_polproduktu or "").strip()
    targets = _full_semi_targets(order)
    if code not in targets:
        raise KeyError(f"Półprodukt {code} nie należy do tego zlecenia.")

    baseline = _preview_stock_baseline(order, targets)
    target_total = max(0.0, _f(targets[code].get("potrzeba")))
    from_stock = min(target_total, max(0.0, _f(baseline.get(code))))
    max_to_make = max(0.0, target_total - from_stock)
    progress = dict(order.get("wykonano_polprodukty") or {})
    if order.get("sledzenie_operacji_polproduktow"):
        operations = [str(x) for x in targets[code].get("czynnosci") or []]
        if operations:
            operation_rows = (order.get("postep_operacji_polproduktow") or {}).get(code) or {}
            final_qty = max(0.0, _f(operation_rows.get(operations[-1])))
            if float(wykonano) > max(final_qty, _f(progress.get(code))) + _EPS:
                raise ValueError(
                    "Wykonanie półproduktu wymaga zakończenia ostatniej "
                    f"operacji: {operations[-1]}."
                )
    old = max(0.0, _f(progress.get(code)))
    from math import isfinite
    new = float(wykonano)
    if not isfinite(new):
        raise ValueError("Wykonana ilość półproduktu musi być skończoną liczbą.")

    if new < old - _EPS:
        raise ValueError("Nie można zmniejszyć już zgłoszonej ilości półproduktu.")
    if new < 0:
        raise ValueError("Wykonana ilość półproduktu nie może być ujemna.")
    allow_overproduction = bool(order.get("zezwol_nadprodukcja"))
    if new > max_to_make + _EPS and not allow_overproduction:
        raise ValueError(
            f"Dla półproduktu {targets[code].get('nazwa') or code} plan przewiduje do wykonania "
            f"maksymalnie {_fmt(max_to_make)} szt. Włącz w danych zlecenia opcję "
            "nadprodukcji, aby nadwyżka trafiła do Magazynu."
        )
    if abs(new - old) <= _EPS and not transfer_surplus:
        return order

    credited_map = dict(order.get("nadprodukcja_polproduktow_zaksiegowana") or {})
    credited = max(0.0, _f(credited_map.get(code)))
    surplus_target = max(0.0, new - max_to_make)
    surplus_delta = max(0.0, surplus_target - credited)

    warehouse_snapshot = None
    order_snapshot = None
    if surplus_delta > _EPS and transfer_surplus:
        import logika_magazyn as LM
        import planista_audit_runtime as PAR
        import zlecenia_progress as ZP

        local = (order.get("lokalny_sklad") or {}).get(code)
        if local and local.get("bez_zapasu_polproduktu"):
            raise ValueError("Nie można zaksięgować zmienionego wymiaru pod kodem standardowego półproduktu. Zweryfikuj nadwyżkę w Magazynie.")
        raw = ZL._raw_need_for_pp(
            code,
            surplus_delta,
            float(order.get("rzaz_mm", ZL.DEFAULT_CUT_MM) or 0),
            **({"card": local} if local is not None else {}),
        )
        shortages = []
        for raw_code, rec in raw.items():
            amount = _f(rec.get("ilosc"))
            item = LM.get_item(raw_code) or {}
            free = max(0.0, _f(item.get("stan")) - _f(item.get("rezerwacje")))
            if free + _EPS < amount:
                shortages.append(f"{raw_code}: potrzeba {_fmt(amount)}, wolne {_fmt(free)}")
        if shortages:
            raise ValueError(
                "Nie można przyjąć nadwyżki półproduktu — brakuje wolnego surowca:\n"
                + "\n".join(shortages)
            )

        warehouse_snapshot = PAR._canonical_warehouse_snapshot()
        order_snapshot = PAR._file_snapshot(path)
        try:
            for raw_code, rec in raw.items():
                amount = _f(rec.get("ilosc"))
                if amount > _EPS:
                    LM.zuzyj(
                        raw_code,
                        amount,
                        kto,
                        kontekst=f"nadprodukcja-polproduktu:{zlec_id}:{code}",
                    )
            ZP._ensure_semi_item(code)
            LM.zwrot(
                code,
                surplus_delta,
                kto,
                kontekst=f"nadprodukcja-polproduktu:{zlec_id}",
            )
            credited_map[code] = credited + surplus_delta
            order["nadprodukcja_polproduktow_zaksiegowana"] = credited_map
        except Exception:
            PAR._restore_canonical_warehouse(warehouse_snapshot)
            PAR._restore_file(path, order_snapshot)
            raise

    try:
        progress[code] = new
        order["wykonano_polprodukty"] = progress
        if new > 0 and _f(order.get("wykonano")) <= _EPS and str(order.get("status") or "") == "nowe":
            order["status"] = "w przygotowaniu"
        if new > old + _EPS:
            order.setdefault("historia", []).append(
                {
                    "kiedy": datetime.now().isoformat(timespec="seconds"),
                    "kto": kto,
                    "co": f"półprodukt {code}: wykonano -> {_fmt(new)}",
                }
            )
        if surplus_delta > _EPS and transfer_surplus:
            order.setdefault("historia", []).append(
                {
                    "kiedy": datetime.now().isoformat(timespec="seconds"),
                    "kto": kto,
                    "co": f"nadprodukcja półproduktu {code} -> Magazyn ({_fmt(surplus_delta)} szt.)",
                }
            )
        ZL._write_json(path, order)
    except Exception:
        if warehouse_snapshot is not None:
            import planista_audit_runtime as PAR

            PAR._restore_canonical_warehouse(warehouse_snapshot)
            PAR._restore_file(path, order_snapshot)
        raise
    return order



def _report_polprodukt_operation_unlocked(zlec_id, code, operation, wykonano, kto="system"):
    """Cumulative technological progress; only the last operation creates semi output."""
    import zlecenia_logika as ZL
    from planista_production_timing import advance_on_operation

    path = ZL._order_path(zlec_id)
    order = ZL._read_json(path)
    from planista_operation_undo import is_closed

    if is_closed(order):
        raise ValueError("Nie można zgłosić postępu zamkniętego lub anulowanego zlecenia.")
    from planista_order_parts import saved_parts

    if saved_parts(order) or order.get("postep_operacji_partii"):
        raise ValueError("Ten półprodukt jest rozliczany partiami. Odhacz operację w partii w WMM.")
    targets = _full_semi_targets(order)
    code = str(code)
    operations = [str(item) for item in (targets.get(code) or {}).get("czynnosci") or []]
    if not operations or str(operation) not in operations:
        raise ValueError("Wybierz operację z technologii tego półproduktu.")
    operation = str(operation)
    from math import isfinite
    qty = float(wykonano)
    if not isfinite(qty) or qty < 0:
        raise ValueError("Wykonana ilość operacji musi być skończoną liczbą nieujemną.")
    tracking = dict(order.get("postep_operacji_polproduktow") or {})
    rows = dict(tracking.get(code) or {})
    old = max(0.0, _f(rows.get(operation)))
    if qty < old - _EPS:
        raise ValueError("Nie można cofnąć już zgłoszonej operacji.")
    target = max(0.0, _f(targets[code].get("potrzeba")))
    baseline = _preview_stock_baseline(order, targets)
    max_to_make = max(0.0, target - max(0.0, _f(baseline.get(code))))
    if qty > max_to_make + _EPS and not order.get("zezwol_nadprodukcja"):
        raise ValueError("Ilość operacji przekracza plan; nadprodukcja nie jest dozwolona.")
    idx = operations.index(operation)
    legacy_made = max(0.0, _f((order.get("wykonano_polprodukty") or {}).get(code)))
    if idx > 0:
        preceding = max(legacy_made, _f(rows.get(operations[idx - 1])))
        if qty > preceding + _EPS:
            raise ValueError("Najpierw zgłoś wykonanie poprzedniej operacji.")
    if idx < len(operations) - 1:
        following = max(legacy_made, _f(rows.get(operations[idx + 1])))
        if qty + _EPS < following:
            raise ValueError("Postęp nie może być mniejszy od następnej operacji.")
    if abs(qty - old) <= _EPS and (idx != len(operations) - 1 or qty <= legacy_made + _EPS):
        return order

    # The last operation is the only route to increasing completed semi output.
    # First save the operation so the guard can verify its completion.
    import planista_audit_runtime as PAR
    snapshot = PAR._file_snapshot(path)
    try:
        rows[operation] = qty
        tracking[code] = rows
        order["postep_operacji_polproduktow"] = tracking
        order["sledzenie_operacji_polproduktow"] = True
        stamp = datetime.now().isoformat(timespec="seconds")
        order.setdefault("historia", []).append({
            "kiedy": stamp,
            "kto": kto,
            "co": f"operacja {operation} półproduktu {code}: wykonano -> {_fmt(qty)}",
        })
        if qty > old + _EPS:
            advance_on_operation(order, who=kto, when=stamp)
        ZL._write_json(path, order)
        if idx == len(operations) - 1 and qty > legacy_made + _EPS:
            return _report_polprodukt_wykonano_unlocked(zlec_id, code, qty, kto=kto)
    except Exception:
        PAR._restore_file(path, snapshot)
        raise
    return order


def _complete_polprodukt_operation_unlocked(
    zlec_id,
    code,
    operation,
    kto="system",
    *,
    request_marker="",
):
    """Odhacz pełne wykonanie operacji jednym zapisem pliku zlecenia."""
    import planista_audit_runtime as PAR
    import zlecenia_logika as ZL
    from planista_production_timing import advance_on_operation

    path = ZL._order_path(zlec_id)
    order = ZL._read_json(path)
    from planista_operation_undo import is_closed

    if is_closed(order):
        raise ValueError("Nie można zgłosić postępu zamkniętego lub anulowanego zlecenia.")
    targets = _full_semi_targets(order)
    code = str(code or "").strip()
    target_rec = targets.get(code)
    if not isinstance(target_rec, dict):
        raise KeyError(f"Półprodukt {code} nie należy do tego zlecenia.")

    operations = [str(item) for item in target_rec.get("czynnosci") or []]
    operation = str(operation or "").strip()
    if not operations or operation not in operations:
        raise ValueError("Wybierz operację z technologii tego półproduktu.")

    _ensure_tracking_baseline(order)
    baseline = _preview_stock_baseline(order, targets)
    target_total = max(0.0, _f(target_rec.get("potrzeba")))
    from_stock = min(target_total, max(0.0, _f(baseline.get(code))))
    max_to_make = max(0.0, target_total - from_stock)
    if max_to_make <= _EPS:
        raise ValueError(
            "Ten półprodukt jest w całości pobierany z Magazynu — "
            "nie ma operacji do odhaczania."
        )

    tracking = dict(order.get("postep_operacji_polproduktow") or {})
    rows = dict(tracking.get(code) or {})
    legacy_made = max(
        0.0, _f((order.get("wykonano_polprodukty") or {}).get(code))
    )
    idx = operations.index(operation)
    current = max(legacy_made, _f(rows.get(operation)))

    marker = str(request_marker or "").strip()
    markers = order.get("wmm_applied_requests")
    if not isinstance(markers, list):
        markers = []

    if current + _EPS >= max_to_make:
        if marker and marker not in markers:
            markers.append(marker)
            order["wmm_applied_requests"] = markers[-2048:]
            ZL._write_json(path, order)
        return order

    if idx > 0:
        preceding = max(legacy_made, _f(rows.get(operations[idx - 1])))
        if preceding + _EPS < max_to_make:
            raise ValueError(
                f"Najpierw zakończ poprzednią operację: {operations[idx - 1]}."
            )

    snapshot = PAR._file_snapshot(path)
    try:
        rows[operation] = max_to_make
        tracking[code] = rows
        order["postep_operacji_polproduktow"] = tracking
        order["sledzenie_operacji_polproduktow"] = True
        order["sledzenie_polproduktow"] = True
        stamp = datetime.now().isoformat(timespec="seconds")
        order.setdefault("historia", []).append({
            "kiedy": stamp,
            "kto": kto,
            "co": f"operacja {operation} półproduktu {code}: wykonano -> {_fmt(max_to_make)}",
        })

        advance_on_operation(order, who=kto, when=stamp)
        if idx == len(operations) - 1 and legacy_made + _EPS < max_to_make:
            progress = dict(order.get("wykonano_polprodukty") or {})
            progress[code] = max_to_make
            order["wykonano_polprodukty"] = progress
            order.setdefault("historia", []).append({
                "kiedy": datetime.now().isoformat(timespec="seconds"),
                "kto": kto,
                "co": f"półprodukt {code}: wykonano -> {_fmt(max_to_make)}",
            })

        if marker and marker not in markers:
            markers.append(marker)
            order["wmm_applied_requests"] = markers[-2048:]

        ZL._write_json(path, order)
    except Exception:
        PAR._restore_file(path, snapshot)
        raise
    return order


def complete_polprodukt_operation(zlec_id, code, operation, kto="system"):
    """Publiczne, blokowane odhaczenie całej operacji."""
    from machine_file_guard import file_write_lock
    import zlecenia_logika as ZL

    with file_write_lock(ZL._order_path(zlec_id), label="odhaczenia operacji półproduktu"):
        return _complete_polprodukt_operation_unlocked(
            zlec_id, code, operation, kto=kto
        )

def pending_semi_surplus(order: dict, code: str) -> float:
    """Reported surplus not yet posted to warehouse; safe to inspect repeatedly."""
    targets = _full_semi_targets(order)
    record = targets.get(str(code))
    if not record:
        return 0.0
    baseline = _preview_stock_baseline(order, targets)
    expected = max(0.0, _f(record.get("potrzeba")) - _f(baseline.get(str(code))))
    produced = max(0.0, _f((order.get("wykonano_polprodukty") or {}).get(str(code))))
    booked = max(0.0, _f((order.get("nadprodukcja_polproduktow_zaksiegowana") or {}).get(str(code))))
    return max(0.0, produced - expected - booked)


def _transfer_polprodukt_surplus_unlocked(zlec_id, code, kto="system"):
    """Explicit user-approved warehouse transfer, using existing one-time ledger."""
    import zlecenia_logika as ZL
    order = ZL._read_json(ZL._order_path(zlec_id))
    if not order.get("zezwol_nadprodukcja"):
        raise ValueError("To zlecenie nie zezwala na nadprodukcję.")
    if pending_semi_surplus(order, code) <= _EPS:
        return order
    current = _f((order.get("wykonano_polprodukty") or {}).get(str(code)))
    return _report_polprodukt_wykonano_unlocked(
        zlec_id, code, current, kto=kto, transfer_surplus=True
    )


def transfer_polprodukt_surplus(zlec_id, code, kto="system"):
    """Lock read and warehouse posting; a repeated request sees the credited ledger."""
    from machine_file_guard import file_write_lock
    import zlecenia_logika as ZL

    with file_write_lock(ZL._order_path(zlec_id), label="nadwyżki półproduktu"):
        from planista_audit_runtime import warehouse_full_operation
        with warehouse_full_operation():
            return _transfer_polprodukt_surplus_unlocked(zlec_id, code, kto=kto)



def report_polprodukt_wykonano(zlec_id, kod_polproduktu, wykonano, kto="system", *, transfer_surplus=False):
    """Serialize the full semi read/validate/write across WM and WMM."""
    from machine_file_guard import file_write_lock
    import zlecenia_logika as ZL

    with file_write_lock(ZL._order_path(zlec_id), label="postępu półproduktu"):
        if transfer_surplus:
            from planista_audit_runtime import warehouse_full_operation
            with warehouse_full_operation():
                return _report_polprodukt_wykonano_unlocked(
                    zlec_id, kod_polproduktu, wykonano, kto=kto,
                    transfer_surplus=True,
                )
        return _report_polprodukt_wykonano_unlocked(
            zlec_id, kod_polproduktu, wykonano, kto=kto,
            transfer_surplus=False,
        )


def report_polprodukt_operation(zlec_id, code, operation, wykonano, kto="system"):
    """One lock spans both the final operation and its semi completion."""
    from machine_file_guard import file_write_lock
    import zlecenia_logika as ZL

    with file_write_lock(ZL._order_path(zlec_id), label="operacji półproduktu"):
        return _report_polprodukt_operation_unlocked(
            zlec_id, code, operation, wykonano, kto=kto,
        )



def _semi_product_links(model) -> dict[str, list[str]]:
    """Odwrócone powiązanie: kod półproduktu -> aktywne produkty."""
    out: dict[str, list[str]] = {}
    for symbol, rec in getattr(model, "produkty", {}).items():
        if not isinstance(rec, dict):
            continue
        product_name = str(rec.get("nazwa") or symbol)
        display = f"{product_name} [{symbol}]"
        rows = rec.get("BOM") or rec.get("bom") or []
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            code = str(row.get("kod") or row.get("id") or "").strip()
            if not code:
                continue
            out.setdefault(code, [])
            if display not in out[code]:
                out[code].append(display)
    return out


def _guard_quantity_change(order: dict, new_qty: float) -> None:
    if not order.get("sledzenie_polproduktow") and not order.get("sledzenie_operacji_polproduktow"):
        return
    candidate = copy.deepcopy(order)
    candidate["ilosc"] = float(new_qty)
    targets = _full_semi_targets(candidate)
    baseline = _preview_stock_baseline(order, targets)
    made = order.get("wykonano_polprodukty") or {}
    errors = []
    for code, value in made.items():
        reported = max(0.0, _f(value))
        if reported <= _EPS:
            continue
        target = max(0.0, _f((targets.get(str(code)) or {}).get("potrzeba")))
        from_stock = min(target, max(0.0, _f(baseline.get(str(code)))))
        max_to_make = max(0.0, target - from_stock)
        if reported > max_to_make + _EPS:
            errors.append(f"{code}: zgłoszono {_fmt(reported)}, nowy plan {_fmt(max_to_make)}")
    for code, steps in (order.get("postep_operacji_polproduktow") or {}).items():
        if not isinstance(steps, dict):
            continue
        reported = max((max(0.0, _f(value)) for value in steps.values()), default=0.0)
        target = max(0.0, _f((targets.get(str(code)) or {}).get("potrzeba")))
        from_stock = min(target, max(0.0, _f(baseline.get(str(code)))))
        max_to_make = max(0.0, target - from_stock)
        if reported > max_to_make + _EPS and not order.get("zezwol_nadprodukcja"):
            errors.append(
                f"{code}: operacje zgłoszono {_fmt(reported)}, nowy plan {_fmt(max_to_make)}"
            )
    if errors:
        raise ValueError(
            "Nie można zmniejszyć ilości zlecenia poniżej już zgłoszonego postępu półproduktów:\n"
            + "\n".join(errors)
        )



def semi_operations_complete(order: dict) -> bool:
    """Czy wszystkie wymagane operacje półproduktów są zakończone dla pełnego planu."""
    if not order.get("sledzenie_operacji_polproduktow"):
        return True

    targets = _full_semi_targets(order)
    if not targets:
        return False
    baseline = _preview_stock_baseline(order, targets)
    made = order.get("wykonano_polprodukty") or {}
    operation_progress = order.get("postep_operacji_polproduktow") or {}

    for code, target in targets.items():
        operations = [str(item) for item in target.get("czynnosci") or []]
        if not operations:
            continue
        required = max(0.0, _f(target.get("potrzeba")))
        from_stock = min(required, max(0.0, _f(baseline.get(code))))
        to_make = max(0.0, required - from_stock)
        if to_make <= _EPS:
            continue

        legacy_done = max(0.0, _f(made.get(code)))
        rows = operation_progress.get(code) or {}
        for operation in operations:
            completed = max(legacy_done, _f(rows.get(operation)))
            if completed + _EPS < to_make:
                return False
    return True


def install_planista_semi_progress_runtime() -> None:
    import gui_magazyn_bom as GMB
    import gui_planista_panel as GPP
    import zlecenia_logika as ZL
    import zlecenia_progress as ZP
    from ui_context_help import add_help_button

    # Backend: ochrona edycji ilości po zgłoszeniu postępu półproduktów.
    current_update = ZP.update_zlecenie
    if not getattr(current_update, "_wm_semi_progress_guard", False):
        def guarded_update(zlec_id, *args, **kwargs):
            if kwargs.get("ilosc") is not None:
                order = ZL._read_json(ZL._order_path(zlec_id))
                _guard_quantity_change(order, float(kwargs["ilosc"]))
            return current_update(zlec_id, *args, **kwargs)
        guarded_update._wm_semi_progress_guard = True
        guarded_update._wm_original = current_update
        ZP.update_zlecenie = guarded_update
        ZL.update_zlecenie = guarded_update

    # Katalog Półproduktów: kolumna z aktywnymi produktami, które używają pozycji.
    UI = GMB.MagazynBOM
    old_build_pp = UI._build_polprodukty
    old_load_pp = UI._load_polprodukty
    if not getattr(old_build_pp, "_wm_product_links_column", False):
        def build_pp(self, parent):
            old_build_pp(self, parent)
            columns = list(self.tree_pp.cget("columns"))
            if "produkty" not in columns:
                if "id" in columns:
                    columns.insert(columns.index("id"), "produkty")
                else:
                    columns.append("produkty")
                self.tree_pp.configure(columns=tuple(columns))
            GMB.configure_semiproduct_tree(self.tree_pp)

            filters = ttk.Frame(parent)
            ttk.Label(filters, text="Szukaj:").pack(side="left")
            self.pp_search_var = tk.StringVar()
            search_entry = ttk.Entry(filters, textvariable=self.pp_search_var, width=34)
            search_entry.pack(side="left", padx=(6, 12))
            filters.pack(fill="x", padx=6, pady=(0, 4), before=self.tree_pp)
            self.pp_search_var.trace_add("write", lambda *_: self._load_polprodukty())
        build_pp._wm_product_links_column = True
        build_pp._wm_original = old_build_pp
        UI._build_polprodukty = build_pp

        def load_pp(self):
            if "produkty" not in list(self.tree_pp.cget("columns")):
                return old_load_pp(self)
            links = _semi_product_links(self.model)
            query = (
                self.pp_search_var.get().strip().casefold()
                if hasattr(self, "pp_search_var")
                else ""
            )
            self.tree_pp.delete(*self.tree_pp.get_children())
            for code, rec in sorted(
                self.model.polprodukty.items(),
                key=lambda pair: str(pair[1].get("nazwa", "")).casefold(),
            ):
                raw = rec.get("surowiec") if isinstance(rec.get("surowiec"), dict) else {}
                raw_id = str(raw.get("kod") or "")
                raw_name = self._raw_by_id.get(raw_id, {}).get("nazwa") or raw_id
                product_links = links.get(code, [])
                if query:
                    haystack = " ".join(
                        (
                            str(rec.get("nazwa") or ""),
                            str(code),
                            str(raw_name),
                            str(raw_id),
                            " ".join(rec.get("czynnosci", []) or []),
                            " ".join(product_links),
                        )
                    ).casefold()
                    if query not in haystack:
                        continue
                self.tree_pp.insert(
                    "",
                    "end",
                    values=(
                        rec.get("nazwa", ""),
                        raw_name,
                        GMB._fmt_num(raw.get("ilosc_na_szt", 0)),
                        GMB._raw_unit_display(raw.get("jednostka", "")),
                        ", ".join(rec.get("czynnosci", []) or []),
                        ", ".join(product_links) or "—",
                        code,
                    ),
                )
        load_pp._wm_product_links_column = True
        load_pp._wm_original = old_load_pp
        UI._load_polprodukty = load_pp

    Panel = GPP.PlanistaPanel
    old_build_orders = Panel._build_orders
    old_report_done = Panel.report_done
    if getattr(old_build_orders, "_wm_semi_progress", False):
        return

    def report_semis(self):
        order = self._selected()
        if not order:
            messagebox.showinfo("Planista", "Wybierz zlecenie.", parent=self)
            return
        dlg = tk.Toplevel(self.root)
        dlg.title(f"Postęp półproduktów — {order.get('id')}")
        dlg.transient(self.root)
        dlg.grab_set()
        frm = ttk.Frame(dlg, padding=12)
        frm.pack(fill="both", expand=True)
        ttk.Label(
            frm,
            text=f"Zlecenie {order.get('id')} — produkt {order.get('produkt')}",
            font=("Arial", 10, "bold"),
        ).pack(anchor="w", pady=(0, 8))

        cols = ("nazwa", "potrzeba", "magazyn", "do_wyk", "wykonano", "pozostalo", "id")
        tree = ttk.Treeview(frm, columns=cols, show="headings", height=8)
        labels = {
            "nazwa": "Półprodukt",
            "potrzeba": "Potrzeba łącznie",
            "magazyn": "Z magazynu",
            "do_wyk": "Plan do wykonania",
            "wykonano": "Wykonano",
            "pozostalo": "Pozostało",
            "id": "ID",
        }
        widths = {"nazwa": 220, "potrzeba": 110, "magazyn": 100, "do_wyk": 120, "wykonano": 100, "pozostalo": 100, "id": 90}
        for col in cols:
            tree.heading(col, text=labels[col])
            tree.column(col, width=widths[col], anchor="w")
        tree.pack(fill="both", expand=True)

        edit = ttk.Frame(frm)
        edit.pack(fill="x", pady=(8, 0))
        ttk.Label(edit, text="Nowa łączna ilość wykonana:").pack(side="left")
        value = tk.StringVar(value="0")
        ttk.Entry(edit, textvariable=value, width=12).pack(side="left", padx=(8, 4))
        add_help_button(
            edit,
            "Wpisz łączną liczbę sztuk wybranego półproduktu wykonaną w tym zleceniu. Ta wartość śledzi postęp produkcji; rozchód materiału pozostaje rozliczany obecnym mechanizmem zlecenia.",
            command_only=False,
        ).pack(side="left", padx=(0, 8))

        def fill(current_order):
            tree.delete(*tree.get_children())
            for row in semi_progress_rows(current_order):
                tree.insert(
                    "",
                    "end",
                    iid=row["kod"],
                    values=(
                        row["nazwa"],
                        _fmt(row["potrzeba"]),
                        _fmt(row["z_magazynu"]),
                        _fmt(row["do_wykonania"]),
                        _fmt(row["wykonano"]),
                        _fmt(row["pozostalo"]),
                        row["kod"],
                    ),
                )

        def on_select(_event=None):
            selection = tree.selection()
            if not selection:
                return
            code = selection[0]
            row = next((item for item in semi_progress_rows(order) if item["kod"] == code), None)
            if row:
                value.set(_fmt(row["wykonano"]))

        def save_progress():
            nonlocal order
            selection = tree.selection()
            if not selection:
                messagebox.showinfo("Postęp półproduktów", "Wybierz półprodukt.", parent=dlg)
                return
            try:
                order = report_polprodukt_wykonano(
                    order["id"],
                    selection[0],
                    float(value.get().replace(",", ".")),
                    kto=self.login or "system",
                )
            except Exception as exc:
                messagebox.showerror("Postęp półproduktów", str(exc), parent=dlg)
                return
            fill(order)
            self.refresh()

        tree.bind("<<TreeviewSelect>>", on_select)
        ttk.Button(edit, text="Zapisz postęp", command=save_progress).pack(side="left")
        ttk.Button(edit, text="Zamknij", command=dlg.destroy).pack(side="right")
        fill(order)

    def report_done(self):
        order = self._selected()
        if not order:
            messagebox.showinfo("Planista", "Wybierz zlecenie.", parent=self)
            return
        dlg = tk.Toplevel(self.root)
        dlg.title("Rozlicz wykonanie")
        dlg.transient(self.root)
        dlg.grab_set()
        frm = ttk.Frame(dlg, padding=12)
        frm.pack(fill="both", expand=True)
        current = _f(order.get("wykonano"))
        ttk.Label(frm, text=f"Dotychczas wykonano: {_fmt(current)}").grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(frm, text="Nowa łączna ilość wykonana:").grid(row=1, column=0, sticky="w", pady=(8, 0))
        var = tk.StringVar(value=_fmt(current))
        ttk.Entry(frm, textvariable=var, width=16).grid(row=1, column=1, padx=(8, 4), pady=(8, 0))
        add_help_button(
            frm,
            "Po włączeniu śledzenia półproduktów WM sprawdzi, czy ich zgłoszony postęp wystarcza do podanej liczby gotowych produktów. Brakujący postęp można zatwierdzić tylko po świadomym potwierdzeniu ostrzeżenia.",
            row=1,
            column=2,
            padx=(0, 0),
            pady=(8, 0),
        )

        def save():
            try:
                new_value = float(var.get().replace(",", "."))
                shortages = semi_shortages_for_completion(order, new_value)
                allow = False
                if shortages:
                    details = "\n".join(
                        f"• {row['nazwa']}: brakuje zgłosić {_fmt(row['brakuje'])} szt."
                        for row in shortages
                    )
                    allow = messagebox.askyesno(
                        "Brak postępu półproduktów",
                        "Zgłoszony postęp półproduktów jest za mały dla tej liczby gotowych produktów:\n\n"
                        + details
                        + "\n\nZatwierdzić wykonanie produktu mimo to?",
                        parent=dlg,
                    )
                    if not allow:
                        return
                saved = ZP.report_wykonano(
                    order["id"],
                    new_value,
                    kto=self.login or "system",
                    allow_incomplete_semis=allow,
                )
            except Exception as exc:
                messagebox.showerror("Rozliczenie", str(exc), parent=dlg)
                return
            from planista_stock_view import automatic_settlement_message
            info = automatic_settlement_message(order, saved)
            if info:
                messagebox.showinfo("Rozliczenie materiału", info, parent=dlg)
            dlg.destroy()
            self.refresh()

        ttk.Button(frm, text="Zapisz", command=save).grid(row=2, column=1, sticky="e", pady=(10, 0))

    def build_orders(self, parent):
        # UI postępu półproduktów jest teraz częścią wspólnego edytora zlecenia
        # otwieranego dwuklikiem. Metoda report_semis zostaje dla zgodności API.
        old_build_orders(self, parent)

    Panel.report_semis = report_semis
    Panel.report_done = report_done
    build_orders._wm_semi_progress = True
    build_orders._wm_original = old_build_orders
    Panel._build_orders = build_orders


__all__ = [
    "install_planista_semi_progress_runtime",
    "report_polprodukt_wykonano",
    "semi_progress_rows",
    "pending_semi_surplus",
    "report_polprodukt_operation",
    "transfer_polprodukt_surplus",
    "proposed_product_completion",
    "semi_shortages_for_completion",
    "_full_semi_targets",
    "_semi_product_links",
]
