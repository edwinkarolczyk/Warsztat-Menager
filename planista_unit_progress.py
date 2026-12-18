"""Jedna ścieżka zapisu: sztuki w WM i odhaczenie reszty partii z WMM."""
from datetime import datetime
from math import isfinite

from planista_batch_progress import (
    MANUAL_STEP, batch_order_message, batch_record, batch_state, first_incomplete_part,
    operation_record, operation_rows, operation_steps, part_partial, total_for_operation,
)
from planista_operation_undo import is_closed
from planista_order_parts import order_parts_for_mobile, saved_parts

_EPS = 1e-9


def _positive_units(value):
    quantity = float(value)
    if not isfinite(quantity) or quantity <= 0 or int(quantity) != quantity:
        raise ValueError("Wpisz dodatnią, całkowitą liczbę sztuk.")
    return int(quantity)


def _batch_context(order, code, number, *, allow_manual):
    import planista_semi_progress_runtime as PS

    parts = order_parts_for_mobile(order)
    targets = PS._full_semi_targets(order)
    target = targets.get(code) or {}
    operations = operation_steps(order, code, target, allow_manual=allow_manual and bool(target))
    if not 1 <= number <= len(parts) or not operations:
        raise ValueError("Wybrana partia lub półprodukt nie należy do planu zlecenia.")
    baseline = PS._preview_stock_baseline(order, targets)
    total = max(0.0, PS._f(target.get("potrzeba")) - PS._f(baseline.get(code)))
    plan, checks, problem = batch_state(order, code, parts, operations, total)
    if problem:
        raise ValueError(problem)
    partial = part_partial(order, code)
    return parts, plan, checks, partial


def _batch_gate(order, parts, plan, code, number):
    first = first_incomplete_part(order, parts=parts)
    if plan[2] == [MANUAL_STEP] and not batch_record(order, code):
        # Pierwsze rozpoczęcie ręcznego liczenia nie może ominąć wcześniejszych partii.
        earlier = next((i for i, qty in enumerate(plan[1][:number - 1], 1) if qty > 0), None)
        if earlier is not None:
            first = min(first, earlier) if first is not None else earlier
    return batch_order_message(first, number)


def _whole_rows(order, code):
    import planista_semi_progress_runtime as PS

    targets = PS._full_semi_targets(order)
    target = targets.get(code) or {}
    if not target:
        return []
    baseline = PS._preview_stock_baseline(order, targets)
    goal = max(0.0, PS._f(target.get("potrzeba")) - PS._f(baseline.get(code)))
    made = PS._f((order.get("wykonano_polprodukty") or {}).get(code))
    tracking = (order.get("postep_operacji_polproduktow") or {}).get(code) or {}
    operations = operation_steps(order, code, target, allow_manual=True)
    result = []
    limit = goal
    for op in operations:
        done = max(made, PS._f(tracking.get(op)))
        result.append({"nazwa": op, "wykonano": done, "do_wykonania": goal,
                       "mozna_dodac": max(0, min(goal, limit) - done)})
        limit = done
    return result


def unit_options(order, code, number):
    if is_closed(order):
        raise ValueError("Zlecenie jest zakończone lub anulowane.")
    if number is None:
        if order.get("partie") or order.get("postep_operacji_partii"):
            raise ValueError("Zapisz poprawny podział i wybierz konkretną partię.")
        return _whole_rows(order, code)
    parts, plan, checks, partial = _batch_context(order, code, number, allow_manual=True)
    blocked = _batch_gate(order, parts, plan, code, number)
    if blocked:
        raise ValueError(blocked)
    return operation_rows(plan, checks, number, partial=partial)


def write_batch_operation(order, path, number, code, operation, author, marker="", *,
                          increment=None, persist=True, allow_manual=False):
    """Wywołuj wewnątrz blokady pliku. Zapis obejmuje postęp, historię i klucz powtórki."""
    import zlecenia_logika as ZL
    import planista_semi_progress_runtime as PS

    from planista_production_timing import advance_on_operation

    if is_closed(order):
        raise ValueError("To zlecenie jest już zamknięte.")
    parts, plan, checks, partial = _batch_context(
        order, code, number, allow_manual=(allow_manual or increment is not None) and operation == MANUAL_STEP,
    )
    row = next((item for item in operation_rows(plan, checks, number, partial=partial)
                if item["nazwa"] == operation), None)
    if row is None:
        raise ValueError("Wybrana operacja nie należy do planu tej partii.")
    old = row["wykonano"]
    goal = row["do_wykonania"]
    if goal <= _EPS:
        raise ValueError("W tej partii nie ma sztuk do wykonania dla tego półproduktu.")
    if increment is None:
        quantity = goal - old  # WMM dopisuje tylko resztę
    else:
        quantity = _positive_units(increment)
    if quantity > _EPS:
        blocked = _batch_gate(order, parts, plan, code, number)
        if blocked:
            raise ValueError(blocked)
        available = row["mozna_dodac"]
        if quantity > available + _EPS:
            raise ValueError(f"W tej chwili można dopisać najwyżej {available:g} szt. "
                             "Sprawdź plan i wykonanie poprzedniej operacji.")
        key = str(number)
        progress = partial.setdefault(key, {})
        if old + quantity + _EPS >= goal:
            checks.setdefault(key, []).append(operation)
            progress.pop(operation, None)
        else:
            progress[operation] = old + quantity
        order.setdefault("postep_operacji_partii", {})[code] = operation_record(
            plan, checks, partial, manual=plan[2] == [MANUAL_STEP],
        )
        PS._ensure_tracking_baseline(order)
        order["sledzenie_operacji_polproduktow"] = True
        total_done = total_for_operation(plan, checks, partial, operation)
        order.setdefault("postep_operacji_polproduktow", {}).setdefault(code, {})[operation] = total_done
        if operation == plan[2][-1]:
            order["wykonano_polprodukty"][code] = total_done
            if operation == MANUAL_STEP and PS._f(order.get("wykonano")) <= _EPS and order.get("status") == "nowe":
                order["status"] = "w przygotowaniu"
        stamp = datetime.now().isoformat(timespec="seconds")
        order.setdefault("historia", []).append({
            "kiedy": stamp,
            "kto": author,
            "co": f"Partia {number}/{len(parts)}: {operation} półproduktu {code} — +{quantity:g} szt.",
        })
        if operation != MANUAL_STEP:
            advance_on_operation(order, who=author, when=stamp)
    elif not marker or marker in (order.get("wmm_applied_requests") or []):
        return order
    if marker:
        order["wmm_applied_requests"] = [*(order.get("wmm_applied_requests") or []), marker][-2048:]
    if persist:
        ZL._write_json(path, order)
    return order


def add_units(order_id, code, operation, quantity, *, number, who, expected):
    from machine_file_guard import file_write_lock
    import zlecenia_logika as ZL
    import planista_semi_progress_runtime as PS

    quantity = _positive_units(quantity)
    path = ZL._order_path(order_id)
    with file_write_lock(path, label="jednostkowego postępu Planisty"):
        fresh = ZL._read_json(path)
        if fresh != expected:
            raise ValueError("Zlecenie zmieniło się od podglądu. Odświeżono dane; sprawdź i spróbuj ponownie.")
        if number is not None:
            return write_batch_operation(fresh, path, number, code, operation, who, increment=quantity)
        row = next((row for row in unit_options(fresh, code, None) if row["nazwa"] == operation), None)
        if row is None or quantity > row["mozna_dodac"] + _EPS:
            raise ValueError("Ta liczba przekracza plan albo wykonanie poprzedniej operacji.")
        new_value = row["wykonano"] + quantity
        if operation == MANUAL_STEP and not (PS._full_semi_targets(fresh).get(code) or {}).get("czynnosci"):
            return PS._report_polprodukt_wykonano_unlocked(order_id, code, new_value, kto=who)
        return PS._report_polprodukt_operation_unlocked(order_id, code, operation, new_value, kto=who)


def remaining_semiproduct_operations(order, code, number):
    """Zakres zatwierdzany przez użytkownika przed odhaczeniem całego półproduktu."""
    rows = unit_options(order, code, number)
    return [
        (row["nazwa"], row["do_wykonania"] - row["wykonano"])
        for row in rows if row["do_wykonania"] - row["wykonano"] > _EPS
    ]


def complete_semiproduct(order_id, code, *, number, who, expected):
    """Dopisuje wszystkie brakujące kroki w ich kolejności, w jednym zapisie."""
    from machine_file_guard import file_write_lock
    import zlecenia_logika as ZL
    import planista_semi_progress_runtime as PS

    from planista_production_timing import advance_on_operation

    path = ZL._order_path(order_id)
    with file_write_lock(path, label="odhaczania półproduktu w Planiscie"):
        fresh = ZL._read_json(path)
        if fresh != expected:
            raise ValueError("Zlecenie się zmieniło. Sprawdź aktualne wykonanie i ponów odhaczenie.")
        remaining = remaining_semiproduct_operations(fresh, code, number)
        if not remaining:
            return fresh
        if number is not None:
            for operation, _quantity in remaining:
                write_batch_operation(fresh, path, number, code, operation, who,
                                      persist=False, allow_manual=True)
        else:
            rows = _whole_rows(fresh, code)
            PS._ensure_tracking_baseline(fresh)
            fresh["sledzenie_operacji_polproduktow"] = True
            progress = fresh.setdefault("postep_operacji_polproduktow", {}).setdefault(code, {})
            for row in rows:
                goal = row["do_wykonania"]
                if row["wykonano"] + _EPS < goal:
                    progress[row["nazwa"]] = goal
            made = fresh.setdefault("wykonano_polprodukty", {})
            made[code] = max(PS._f(made.get(code)), rows[-1]["do_wykonania"])
            stamp = datetime.now().isoformat(timespec="seconds")
            if any(operation != MANUAL_STEP for operation, _ in remaining):
                advance_on_operation(fresh, who=who, when=stamp)
            elif PS._f(fresh.get("wykonano")) <= _EPS and fresh.get("status") == "nowe":
                fresh["status"] = "w przygotowaniu"
            fresh.setdefault("historia", []).append({
                "kiedy": stamp,
                "kto": who,
                "co": f"Odhaczono półprodukt {code} — " + ", ".join(
                    f"{operation} +{count:g} szt." for operation, count in remaining
                ),
            })
        ZL._write_json(path, fresh)
        return fresh
