"""Read-only availability and stock projections; never changes the saved plan."""
from collections import defaultdict
from math import isfinite

_EPS = 1e-8
_LINEAR = {"mm", "milimetr", "milimetry", "milimetrów"}


def _qty(value):
    try:
        value = float(value)
        return max(0.0, value) if isfinite(value) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _mapping(value):
    return value if isinstance(value, dict) else {}


def project_stock(items, orders):
    """Deduct each planned quantity once; keep unrelated reservations unavailable."""
    demand, overlapping = defaultdict(float), defaultdict(float)
    pending = False
    for order in orders:
        if not isinstance(order, dict) or order.get("status") == "anulowane":
            continue
        planned = _qty(order.get("pozostalo", order.get("ilosc")))
        done = _qty(order.get("wykonano"))
        pending |= done > _qty(order.get("materialy_rozliczono_do")) + _EPS
        remaining = max(0.0, _qty(order.get("ilosc")) - done)
        status = str(order.get("status", "")).casefold()
        active = not order.get("archiwum") and status not in {"zakończone", "do akceptacji"}
        factor = min(1.0, remaining / planned) if active and planned else 0
        for plan_field, qty_field, reservations_field in (
            ("zapotrzebowanie_surowce", "ilosc", "rezerwacje_surowce"),
            ("plan_polprodukty", "z_magazynu", "rezerwacje_polprodukty"),
        ):
            reservations = _mapping(order.get(reservations_field))
            for code, row in _mapping(order.get(plan_field)).items():
                needed = _qty(_mapping(row).get(qty_field)) * factor
                demand[code] += needed
            if status != "do akceptacji":
                # Own reservations already represented by the order must not
                # depress future stock again, including its performed portion.
                for code, amount in reservations.items():
                    overlapping[code] += _qty(amount)
    result = {}
    for code, item in items.items():
        stock = _qty(item.get("stan", item.get("ilosc", item.get("ilość"))))
        reserved = _qty(item.get("rezerwacje"))
        left = stock - demand[code] - max(0, reserved - overlapping[code])
        result[code] = {
            "stock": stock, "left": max(0, left), "shortage": max(0, -left),
            "fraction": max(0, left) / stock if stock else 0,
        }
    return result, pending


def order_availability(order):
    """Compare the saved material plan to live stock and this order's reservations."""
    import zlecenia_logika as ZL

    if order.get("brak_bom") or not order.get("plan_polprodukty"):
        return [("Sprawdź plan materiałowy", "", None)]
    try:
        raw = ZL.material_bar_summary(order)
        inventory = ZL.read_magazyn()
    except Exception:
        return [("Nie można sprawdzić dostępności", "", None)]
    rows = []
    reservations = _mapping(order.get("rezerwacje_surowce"))
    planned_cuts = set()
    for rec in _mapping(order.get("plan_polprodukty")).values():
        rec = _mapping(rec)
        source = _mapping(rec.get("surowiec"))
        if _qty(rec.get("do_wykonania", rec.get("ilosc"))) and _qty(source.get("ilosc_na_szt")):
            planned_cuts.add(str(source.get("kod") or source.get("id") or "").strip())
    for code, row in raw.items():
        need = _qty(row.get("ilosc"))
        if need <= _EPS:
            continue
        item = _mapping(inventory.get(code))
        unit = str(row.get("jednostka") or item.get("jednostka") or "")
        current_unit = str(item.get("jednostka") or unit)
        if current_unit.casefold() != unit.casefold() and not {
            current_unit.casefold(), unit.casefold()
        } <= _LINEAR:
            rows.append((f"{code}: Sprawdź jednostkę", "", None))
            continue
        if unit.casefold() in _LINEAR:
            bar_len = _qty(row.get("dlugosc_sztangi_mm"))
            bars = row.get("sztangi_potrzebne")
            if code not in planned_cuts or row.get("blad_ciecia") or not bar_len or not _qty(bars):
                rows.append((f"{code}: Sprawdź rozkrój", "", None))
                continue
            need = max(need, bar_len * _qty(bars))
        reserved = _qty(item.get("rezerwacje"))
        other_reserved = reserved - min(reserved, _qty(reservations.get(code)))
        available = max(0, _qty(item.get("stan")) - other_reserved)
        if unit.casefold() in _LINEAR:
            available = int((available + _EPS) / bar_len) * bar_len
        short = max(0, need - available)
        rows.append((f"{code}: Zamówić" if short > _EPS else f"{code}: Wystarczy",
                     unit, short if short > _EPS else None))
    return rows
