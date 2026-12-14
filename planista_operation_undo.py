"""Jawna korekta postępu Planisty w WM; nie zmienia Magazynu ani gotowych produktów."""
from copy import deepcopy
from datetime import datetime
from math import isfinite

from planista_batch_progress import batch_state, operation_rows
from planista_order_parts import order_parts_for_mobile, saved_parts

_EPS = 1e-9
_CLOSED = {"zakończone", "zakończony", "anulowane", "zamknięte"}


def _qty(value):
    quantity = float(value or 0)
    if not isfinite(quantity) or quantity < 0:
        raise ValueError("Nieprawidłowa ilość w zapisanym postępie.")
    return quantity


def is_closed(order):
    return str(order.get("status") or "").strip().casefold() in _CLOSED


def _current_target(order, code):
    import planista_semi_progress_runtime as PS

    targets = PS._full_semi_targets(order)
    target = targets.get(code) or {}
    operations = [str(op).strip() for op in target.get("czynnosci") or [] if str(op).strip()]
    need = _qty(target.get("potrzeba"))
    stock = min(need, _qty(PS._preview_stock_baseline(order, targets).get(code)))
    return operations, need, stock


def _batch_for_undo(order, code):
    record = (order.get("postep_operacji_partii") or {}).get(code)
    if record:
        # Przy zmienionym BOM czytamy zapisany plan, nie przypisujemy starych
        # odhaczeń do nowej technologii ani innych ilości partii.
        plan = record["plan"]
        checks = record["checks"]
        return plan, checks
    operations, need, stock = _current_target(order, code)
    parts = order_parts_for_mobile(order)
    plan, checks, problem = batch_state(order, code, parts, operations, need - stock)
    if problem:
        raise ValueError(problem + " Jeśli to postęp łączny, wybierz „Całe zlecenie”.")
    return plan, checks


def recorded_batch_operations(order, code, number):
    """Pokaż prawdziwe zapisy, również gdy przeliczenie nie przechodzi walidacji."""
    record = (order.get("postep_operacji_partii") or {}).get(code)
    if not record:
        return []
    plan, checks = record["plan"], record["checks"]
    if not 1 <= number <= min(len(plan[0]), len(plan[1])):
        return []
    return [step for step in operation_rows(plan, checks, number) if step["wykonana"]]


def can_correct_whole(order, code):
    """Nie interpretuj sumy jako jednej partii, jeśli istnieją dokładne odhaczenia."""
    return not (order.get("postep_operacji_partii") or {}).get(code)


def _protect_finished(order, code, old_made, new_made, *, sizes=None, number=None):
    if new_made + _EPS >= old_made:
        return
    credited = _qty((order.get("nadprodukcja_polproduktow_zaksiegowana") or {}).get(code))
    if credited > _EPS:
        raise ValueError("Korekta zmieniłaby nadwyżkę już przekazaną do Magazynu. Najpierw rozlicz ją osobno.")
    used = max(_qty(order.get("wykonano")), _qty(order.get("materialy_rozliczono_do")))
    if used <= _EPS:
        return
    if number is not None and used > sum(sizes[:number - 1]) + _EPS:
        raise ValueError(f"W partii {number} zgłoszono już gotowe produkty lub rozliczono materiał. "
                         "Cofnięcie operacji nie może zmienić tego rozliczenia.")
    _, need, stock = _current_target(order, code)
    total = _qty(order.get("ilosc"))
    if total <= _EPS or need <= _EPS or new_made + stock + _EPS < need * min(1.0, used / total):
        raise ValueError("Korekta zmniejszyłaby liczbę półproduktów poniżej zużycia potwierdzonych produktów.")


def prepare_undo(order, code, operation, *, number=None):
    """Zwróć zmienioną kopię i listę odhaczeń do zatwierdzenia w oknie."""
    if is_closed(order):
        raise ValueError("Zlecenie jest zakończone lub anulowane. Korekta nie wznawia go automatycznie.")
    result = deepcopy(order)
    tracking = result.setdefault("postep_operacji_polproduktow", {})
    rows = tracking.setdefault(code, {})
    made = result.setdefault("wykonano_polprodukty", {})
    old_made = _qty(made.get(code))

    if number is not None:
        plan, checks = _batch_for_undo(result, code)
        sizes, counts, steps = plan
        if not 1 <= number <= min(len(sizes), len(counts)) or operation not in steps:
            raise ValueError("Operacji nie ma w zapisanym planie tej partii.")
        key = str(number)
        checked = checks.get(key, [])
        if operation not in checked:
            raise ValueError("Wybrana operacja nie jest odhaczona w tej partii.")
        removed = [op for op in steps[steps.index(operation):] if op in checked]
        qty = _qty(counts[number - 1])
        new_made = old_made
        for op in removed:
            expected = sum(_qty(count) for i, count in enumerate(counts, 1)
                           if op in checks.get(str(i), []))
            if abs(max(old_made, _qty(rows.get(op))) - expected) > _EPS or expected + _EPS < qty:
                raise ValueError("Zapisane sumy nie odpowiadają partiom. WM nie cofnie nieprzypisanych sztuk.")
            remaining = max(0.0, expected - qty)
            if remaining > _EPS:
                rows[op] = remaining
            else:
                rows.pop(op, None)
            if op == steps[-1]:
                new_made = remaining
        _protect_finished(result, code, old_made, new_made, sizes=sizes, number=number)
        left = [op for op in checked if op not in removed]
        if left:
            checks[key] = left
        else:
            checks.pop(key, None)
        ledger = result.setdefault("postep_operacji_partii", {})
        if any(checks.values()):
            ledger[code] = {"plan": plan, "checks": checks}
        else:
            ledger.pop(code, None)
        if not ledger:
            result.pop("postep_operacji_partii", None)
    else:
        if not can_correct_whole(order, code):
            raise ValueError("Wybierz konkretną partię. Z podsumowania nie można cofnąć odhaczonych partii.")
        steps, _, _ = _current_target(order, code)
        if operation not in steps or max(old_made, _qty(rows.get(operation))) <= _EPS:
            raise ValueError("Wybrana operacja nie ma postępu do cofnięcia.")
        idx = steps.index(operation)
        removed = [op for op in steps[idx:] if max(old_made, _qty(rows.get(op))) > _EPS]
        _protect_finished(result, code, old_made, 0)
        # Starsze wykonanie półproduktu implikowało wykonanie poprzednich kroków.
        # Zachowaj ich ilości, zanim wyzerujemy wybrany krok i dalsze kroki.
        for op in steps[:idx]:
            if old_made > _qty(rows.get(op)):
                rows[op] = old_made
        for op in removed:
            rows.pop(op, None)
        new_made = 0

    if new_made > _EPS:
        made[code] = new_made
    else:
        made.pop(code, None)
    if not rows:
        tracking.pop(code, None)
    return result, removed


def undo_operation(order_id, code, operation, *, number, expected, who):
    from machine_file_guard import file_write_lock
    import zlecenia_logika as ZL

    path = ZL._order_path(order_id)
    with file_write_lock(path, label="korekty operacji Planisty"):
        fresh = ZL._read_json(path)
        if fresh != expected:
            raise ValueError("Zlecenie zmieniło się od podglądu. Odświeżono dane; sprawdź i spróbuj ponownie.")
        corrected, removed = prepare_undo(fresh, code, operation, number=number)
        scope = f"Partia {number}" if number is not None else "Całe zlecenie"
        corrected.setdefault("historia", []).append({
            "kiedy": datetime.now().isoformat(timespec="seconds"),
            "kto": who,
            "co": f"{scope}: cofnięto wykonanie {code} — " + ", ".join(removed),
        })
        ZL._write_json(path, corrected)
        return corrected
