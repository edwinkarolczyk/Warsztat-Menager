"""Podgląd ponownego planowania bez zapisu lub zwalniania rezerwacji."""
from copy import deepcopy
from math import isclose, isfinite

from planista_material_units import conflicting_units, legacy_eye_count, unit_key

EPS = 1e-8


def _amount(value):
    result = float(value or 0)
    if not isfinite(result) or result < 0:
        raise ValueError("Plan lub magazyn zawiera nieprawidłową ilość.")
    return result


def _raw_code(source):
    return str(source.get("kod") or source.get("id") or "").strip()


def can_suggest(order):
    return (not order.get("archiwum")
            and str(order.get("status") or "").strip().casefold() not in {
                "zakończone", "zakończony", "zamknięte", "anulowane", "anulowany", "do akceptacji",
            }
            and _amount(order.get("ilosc")) > _amount(order.get("wykonano")))


def preview_bom(order):
    import bom
    import zlecenia_logika as ZL
    import zlecenia_progress as ZP
    from planista_batch_progress import guard_replan_result, guard_replan_scope
    from planista_order_version import _fingerprint
    from planista_print_history import PRINT_PENDING, PRINT_UNCONFIRMED, print_status
    from planista_work_revision import expanded_components, row_locked

    if not can_suggest(order):
        raise ValueError("To zlecenie nie ma aktywnej, niezrealizowanej części do przeliczenia.")
    if print_status(order) in {PRINT_PENDING, PRINT_UNCONFIRMED}:
        raise ValueError("Najpierw wyjaśnij stan poprzedniego wydruku w kolejce.")
    candidate = deepcopy(order)
    ZP._prepare_current_bom(candidate)
    remaining = _amount(candidate.get("ilosc")) - _amount(candidate.get("wykonano"))
    guard_replan_scope(candidate, remaining)
    before_raw = order.get("zapotrzebowanie_surowce") or {}
    before_pp = order.get("plan_polprodukty") or {}
    old_raw = order.get("rezerwacje_surowce") or {}
    old_pp = order.get("rezerwacje_polprodukty") or {}
    if set(old_pp) & set(old_raw):
        raise ValueError("Ten sam kod jest zapisany jako rezerwacja surowca i półproduktu. Sprawdź magazyn.")

    # Potwierdź normy przed kalkulacją. Pole Jednostka w UI samo nie potwierdza normy.
    components = expanded_components(candidate, remaining)
    if not components:
        raise ValueError("Brak półproduktów w składzie produktu. Uzupełnij kartę produktu.")
    inventory = ZL.read_magazyn()
    catalog = ZL._raw_definitions()
    overrides = ZP._remaining_overrides(candidate, remaining)
    requested_codes = set()
    for code, component in components.items():
        qty = _amount((overrides or {}).get(code, component["ilosc"]))
        pp = inventory.get(code, {})
        free = max(0.0, pp.get("stan", 0) - max(0.0, pp.get("rezerwacje", 0) - _amount(old_pp.get(code))))
        if qty <= EPS or (not component.get("bez_zapasu_polproduktu") and qty <= free + EPS):
            continue
        if "lokalny_sklad" in candidate:
            card = component
            label = "w lokalnym składzie tego zlecenia"
        else:
            card = bom.get_polprodukt(code)
            label = "na karcie półproduktu w Planista → Półprodukty → Zmień zużycie surowca"
        source = card.get("surowiec") or {}
        raw = _raw_code(source)
        name = card.get("nazwa") or code
        unit = unit_key(source.get("jednostka"))
        expected = unit_key(catalog.get(raw, {}).get("jednostka"))
        try:
            valid = _amount(source.get("ilosc_na_szt")) > 0
        except (ValueError, TypeError):
            valid = False
        if not raw or not unit or not valid or (conflicting_units(unit, expected) and not legacy_eye_count(unit, expected)):
            raise ValueError(f"{name} [{code}] / {raw or 'brak surowca'}: sprawdź dodatnią ilość na sztukę "
                             f"i jednostkę ({unit or 'brak'}; kartoteka: {expected or 'brak'}) {label}.")
        requested_codes.add(raw)

    cut = candidate.get("rzaz_mm")
    plan, materials = ZL.build_production_plan(
        candidate["produkt"], remaining, cut_mm=ZL.DEFAULT_CUT_MM if cut is None else _amount(cut),
        version=candidate.get("version"), overrides=overrides, released_semis=old_pp,
        **({"local_components": candidate["lokalny_sklad"]} if "lokalny_sklad" in candidate else {}),
    )
    candidate.update(pozostalo=remaining, plan_polprodukty=plan)
    guard_replan_result(before_pp, candidate)

    # Guard also covers legacy per-operation progress outside numbered batches.
    for code in set(before_pp) | set(plan):
        old, fresh = before_pp.get(code, {}), plan.get(code, {})
        if row_locked(order, code) and any(old.get(key) != fresh.get(key) for key in ("surowiec", "czynnosci")):
            raise ValueError(f"{code}: operacje albo norma rozpoczętej pozycji uległy zmianie. Nie można jej przeliczyć.")

    pending = dict((order.get("materialy_oczekujace") or {}).get("surowce") or {})
    for code, amount in (ZP._pending_materials(order) or {}).get("surowce", {}).items():
        pending[code] = _amount(pending.get(code)) + _amount(amount)
    raw_codes = set(before_raw) | set(materials) | set(old_raw) | set(pending)
    if (set(plan) | set(old_pp)) & raw_codes:
        raise ValueError("Ten sam kod byłby użyty jako surowiec i półprodukt. Sprawdź kartoteki.")
    rows = []
    reservations = {}
    for code in sorted(raw_codes):
        old, new, item = before_raw.get(code, {}), materials.get(code, {}), inventory.get(code, {})
        previous_unit = unit_key(old.get("jednostka"))
        next_unit = unit_key(new.get("jednostka"))
        stock_unit = unit_key(item.get("jednostka"))
        old_booked = _amount(old_raw.get(code))
        total_booked = _amount(item.get("rezerwacje"))
        if old_booked > total_booked + EPS:
            raise ValueError(f"{code}: rezerwacja zlecenia nie zgadza się z magazynem. Sprawdź ją przed przeliczeniem.")
        if (old_booked > 0 or _amount(pending.get(code)) > 0) and (
            not previous_unit or any(conflicting_units(previous_unit, unit) and not legacy_eye_count(previous_unit, unit)
                                     for unit in (next_unit, stock_unit, catalog.get(code, {}).get("jednostka")))
        ):
            raise ValueError(f"{code}: rezerwacja lub nierozliczone wykonanie pozostaje w starej jednostce. Sprawdź je ręcznie.")
        if code in materials and (not next_unit or conflicting_units(next_unit, stock_unit)):
            raise ValueError(f"{code}: nowy plan ({next_unit or 'brak jednostki'}) nie pasuje do jednostki magazynu ({stock_unit or 'brak'}).")
        if code in materials and (_amount(new.get("ilosc")) <= 0 or code not in requested_codes):
            raise ValueError(f"{code}: nie można potwierdzić dodatniego zapotrzebowania z norm półproduktów.")
        free = max(0.0, _amount(item.get("stan")) - max(0.0, total_booked - old_booked))
        need = _amount(new.get("ilosc"))
        reserved = min(need, free)
        if code in materials:
            reservations[code] = reserved
        rows.append((code, item.get("nazwa") or new.get("nazwa") or old.get("nazwa") or code,
                     _amount(old.get("ilosc")), previous_unit, need, next_unit,
                     old_booked, reserved, max(0, need - reserved)))

    pp_bookings = {code: _amount(row.get("z_magazynu")) for code, row in plan.items()
                   if _amount(row.get("z_magazynu")) > 0}
    for code, old in old_pp.items():
        if _amount(old) > _amount(inventory.get(code, {}).get("rezerwacje")) + EPS:
            raise ValueError(f"{code}: rezerwacja półproduktu nie zgadza się z magazynem.")
    relevant = {code: inventory.get(code) for code in raw_codes | set(plan) | set(old_pp)}
    warehouse_expected = {}
    for code in set(old_pp) | set(old_raw) | set(reservations) | set(pp_bookings):
        item = relevant.get(code) or {}
        left = max(0.0, _amount(item.get("rezerwacje")) - _amount(old_raw.get(code)) - _amount(old_pp.get(code)))
        warehouse_expected[code] = (_amount(item.get("stan")), left + reservations.get(code, 0) + pp_bookings.get(code, 0))
    return {"remaining": remaining, "rows": rows, "plan_polprodukty": plan,
            "zapotrzebowanie_surowce": materials, "rezerwacje_surowce": reservations,
            "rezerwacje_polprodukty": pp_bookings, "old_pp": dict(old_pp),
            "warehouse_expected": warehouse_expected,
            "token": _fingerprint([order, candidate.get("version"), plan, materials, relevant, rows])}


def verify_applied_preview(order, proposal):
    """Raise before save if the transaction did not reproduce the confirmed preview."""
    import zlecenia_logika as ZL

    for key in ("plan_polprodukty", "zapotrzebowanie_surowce"):
        if order.get(key) != proposal[key]:
            break
    else:
        for key in ("rezerwacje_surowce", "rezerwacje_polprodukty"):
            got = order.get(key) or {}
            expected = proposal[key]
            if any(not isclose(_amount(got.get(code)), _amount(expected.get(code)), abs_tol=EPS)
                   for code in got.keys() | expected.keys()):
                break
        else:
            inventory = ZL.read_magazyn()
            if all(isclose(_amount(inventory.get(code, {}).get("stan")), stock, abs_tol=EPS)
                   and isclose(_amount(inventory.get(code, {}).get("rezerwacje")), booked, abs_tol=EPS)
                   for code, (stock, booked) in proposal["warehouse_expected"].items()):
                return
    raise ValueError("Plan lub rezerwacje zmieniły się przy zapisie. Pokaż różnice ponownie.")
