"""One read-only view of recorded operations for WM, WMM and printed batches."""
from planista_order_parts import order_parts_for_mobile

_EPS = 1e-9


def _f(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def batch_state(order, code, parts, operations, total):
    """Existing whole-order totals cannot identify which physical batch was done."""
    quantities = [p["polprodukty"].get(code, {}).get("do_wykonania", 0) for p in parts]
    plan = [[p["ilosc"] for p in parts], quantities, operations]
    record = (order.get("postep_operacji_partii") or {}).get(code)
    checks = {i: list(ops) for i, ops in record["checks"].items()} if record else {}
    if record:
        frozen_parts, frozen_quantities, frozen_operations = record["plan"]
        if (frozen_parts != plan[0] or frozen_operations != operations
                or len(frozen_quantities) != len(quantities)
                or abs(sum(frozen_quantities) - total) > _EPS):
            return plan, checks, "Plan partii zmienił się po odhaczeniu. Sprawdź zlecenie w WM."
        # The current material plan can cover only remaining products. The
        # operation ledger still covers the complete original production run.
        if plan[1] != frozen_quantities and not (
            _f(order.get("pozostalo", order.get("ilosc"))) < _f(order.get("ilosc"))
            and all(current <= original for current, original in zip(quantities, frozen_quantities))
        ):
            return plan, checks, "Plan partii zmienił się po odhaczeniu. Sprawdź zlecenie w WM."
        quantities = frozen_quantities
        plan = record["plan"]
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


def operation_rows(plan, checks, number):
    qty = plan[1][number - 1]
    operations = plan[2]
    checked = checks.get(str(number), [])
    return [
        {"nazwa": op, "wykonano": qty if op in checked else 0,
         "do_wykonania": qty, "wykonana": op in checked,
         "dostepna": qty > 0 and op not in checked and
         all(prev in checked for prev in operations[:i])}
        for i, op in enumerate(operations)
    ]


def batch_progress_rows(order, *, parts=None):
    """Build by part and by semi; keep totals consistent with the production ledger."""
    import planista_semi_progress_runtime as PS

    parts = order_parts_for_mobile(order) if parts is None else parts
    if not parts:
        return {}
    targets = PS._full_semi_targets(order)
    baseline = PS._preview_stock_baseline(order, targets)
    result = {p["numer"]: {} for p in parts}
    ledger = order.get("postep_operacji_partii") or {}
    for code in dict.fromkeys([*targets, *ledger]):
        target = targets.get(code) or {}
        operations = [str(op).strip() for op in target.get("czynnosci") or [] if str(op).strip()]
        record = ledger.get(code)
        if not operations and not record:
            continue
        total = max(0.0, _f(target.get("potrzeba")) - _f(baseline.get(code)))
        plan, checks, problem = batch_state(order, code, parts, operations, total)
        frozen_counts = record["plan"][1] if record else []
        for part in parts:
            number = part["numer"]
            qty = plan[1][number - 1]
            # Zmieniony BOM nie może ukryć niezakończonego, zapisanego planu.
            frozen_qty = _f(frozen_counts[number - 1]) if number <= len(frozen_counts) else 0
            if qty > 0 or (problem and frozen_qty > 0):
                rows = [] if problem else operation_rows(plan, checks, number)
                result[number][code] = {"operacje": rows, "blokada_operacji": problem}
    return result


def first_incomplete_part(order, *, parts=None):
    """Zakres tylko dla odhaczanych operacji, nie dla osobnego odbioru produktu."""
    rows = batch_progress_rows(order, parts=parts)
    if not rows:
        return None
    for number, semis in sorted(rows.items()):
        if any(semi["blokada_operacji"] or
               any(not step["wykonana"] for step in semi["operacje"])
               for semi in semis.values()):
            return number
    return None


def batch_order_message(first_incomplete, number):
    if first_incomplete is not None and number > first_incomplete:
        return f"Najpierw zakończ wszystkie operacje w partii {first_incomplete}. Partia {number} jest na razie tylko do podglądu."
    return ""


def guard_replan_scope(order, remaining):
    """Do not let aggregate reporting move unfinished work off a physical batch."""
    from planista_order_parts import _part_weights, saved_parts

    records = order.get("postep_operacji_partii") or {}
    parts = saved_parts(order)
    if not records or not parts:
        return
    scope = _part_weights({**order, "pozostalo": remaining}, parts)
    for code, record in records.items():
        sizes, quantities, operations = record["plan"]
        if sizes != parts or not operations:
            raise ValueError(f"{code}: zapisany postęp nie pasuje do podziału partii.")
        for number, (nominal, left, count) in enumerate(zip(parts, scope, quantities), 1):
            if count > 0 and left < nominal and operations[-1] not in record["checks"].get(str(number), []):
                raise ValueError(
                    f"Partia {number}: {code} nie ma odhaczonej ostatniej operacji. "
                    "Przeliczenie nie przesunie jej pracy na inną partię."
                )


def guard_replan_result(previous_plan, order):
    """Refuse a new material/technology target that would orphan existing checks."""
    records = order.get("postep_operacji_partii") or {}
    if not records:
        return
    import planista_semi_progress_runtime as PS

    parts = order_parts_for_mobile(order)
    targets = PS._full_semi_targets(order)
    baseline = PS._preview_stock_baseline(order, targets)

    def geometry(row):
        raw = (row or {}).get("surowiec") or {}
        return (str(raw.get("kod") or raw.get("id") or "").casefold(),
                str(raw.get("jednostka") or "").casefold(), _f(raw.get("ilosc_na_szt")))

    plan = order.get("plan_polprodukty") or {}
    for code in records:
        target = targets.get(code) or {}
        operations = [str(op).strip() for op in target.get("czynnosci") or [] if str(op).strip()]
        total = max(0.0, _f(target.get("potrzeba")) - _f(baseline.get(code)))
        _, _, problem = batch_state(order, code, parts, operations, total)
        old, fresh = previous_plan.get(code), plan.get(code)
        if old and fresh and geometry(old) != geometry(fresh):
            problem = "Zmieniono surowiec lub wymiar pozycji już rozliczanej partiami."
        if problem:
            raise ValueError(f"{code}: {problem} Przeliczenia nie zapisano.")


def protected_part_prefix(order):
    """Numery partii wykorzystanych w produkcji lub z choć jednym odhaczeniem."""
    from planista_order_parts import saved_parts

    records = order.get("postep_operacji_partii") or {}
    if not records:
        # Starszy łączny zapis produktu nie wskazuje fizycznej partii.
        return 0
    sizes = saved_parts(order)
    used = max(_f(order.get("wykonano")), _f(order.get("materialy_rozliczono_do")))
    locked = 0
    for number, size in enumerate(sizes, 1):
        if used <= _EPS:
            break
        locked = number
        used -= size
    for record in records.values():
        for number, checked in record["checks"].items():
            if checked:
                locked = max(locked, int(number))
    return locked


def protect_changed_part_layout(previous, candidate):
    """Pozwala edytować tylko dalszy, nieużyty fragment planu partii."""
    from planista_order_parts import part_quantities, saved_parts
    import planista_semi_progress_runtime as PS

    old_sizes = saved_parts(previous)
    new_sizes = saved_parts(candidate)
    locked = protected_part_prefix(previous)
    ledger = previous.get("postep_operacji_partii") or {}
    if locked and (len(old_sizes) < locked or len(new_sizes) < locked or
                   new_sizes[:locked] != old_sizes[:locked]):
        raise ValueError(f"Zachowaj ilości i kolejność rozpoczętych partii 1–{locked}. "
                         "Możesz zmienić tylko kolejne partie.")
    if not ledger:
        return

    targets = PS._full_semi_targets(candidate)
    baseline = PS._preview_stock_baseline(previous, targets)
    rebuilt = {}
    for code, record in ledger.items():
        sizes, quantities, operations = record["plan"]
        current = targets.get(code) or {}
        steps = [str(op).strip() for op in current.get("czynnosci") or [] if str(op).strip()]
        if sizes != old_sizes or len(quantities) != len(old_sizes) or operations != steps:
            raise ValueError(f"{code}: zapisany postęp nie zgadza się z technologią. "
                             "Skoryguj odhaczenia przed zmianą planu.")
        total = max(0.0, _f(current.get("potrzeba")) - _f(baseline.get(code)))
        counts = part_quantities({**candidate, "pozostalo": candidate["ilosc"]}, total, new_sizes)
        if abs(sum(counts) - total) > _EPS or counts[:locked] != quantities[:locked]:
            raise ValueError(f"{code}: nowy podział zmieniłby liczbę półproduktów w partiach 1–{locked}. "
                             "Zapisany postęp i magazyn pozostały bez zmian.")
        rebuilt[code] = {"plan": [new_sizes, counts, operations], "checks": record["checks"]}
    candidate["postep_operacji_partii"] = rebuilt
