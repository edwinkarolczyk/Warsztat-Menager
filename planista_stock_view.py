"""Read-only availability and stock projections; never changes the saved plan."""
from collections import defaultdict
from math import isfinite

from planista_material_units import conflict_caption, conflicting_units, unit_key

_EPS = 1e-8


def _qty(value):
    try:
        value = float(value)
        return max(0.0, value) if isfinite(value) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _mapping(value):
    return value if isinstance(value, dict) else {}


def project_stock(items, orders, *, definitions=None):
    """Deduct each planned quantity once; keep unrelated reservations unavailable."""
    demand, overlapping = defaultdict(float), defaultdict(float)
    conflicts = {}
    definitions = _mapping(definitions)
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
                if needed and plan_field == "zapotrzebowanie_surowce":
                    planned_unit = _mapping(row).get("jednostka")
                    stock_unit = _mapping(items.get(code)).get("jednostka")
                    catalog_unit = _mapping(definitions.get(code)).get("jednostka")
                    if conflicting_units(planned_unit, catalog_unit):
                        conflicts.setdefault(code, conflict_caption(planned_unit, catalog_unit))
                        continue
                    if conflicting_units(planned_unit, stock_unit):
                        conflicts.setdefault(code, conflict_caption(planned_unit, stock_unit, source="Magazyn"))
                        continue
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
        if code in conflicts:
            result[code] = {"stock": stock, "left": None, "shortage": None,
                            "fraction": None, "unit_conflict": conflicts[code]}
            continue
        result[code] = {
            "stock": stock, "left": max(0, left), "shortage": max(0, -left),
            "fraction": max(0, left) / stock if stock else 0,
        }
    return result, pending


def order_material_rows(order):
    """Read the saved plan and current stock once, without changing reservations."""
    import zlecenia_logika as ZL

    if str(order.get("status") or "").casefold() == "zakończone" and order.get("automatyczne_rozliczenie"):
        return [{"status": "Materiał rozliczony automatycznie"}]
    if order.get("brak_bom") or not order.get("plan_polprodukty"):
        return [{"status": "Sprawdź plan materiałowy"}]
    try:
        raw = ZL.material_bar_summary(order)
        inventory = ZL.read_magazyn()
    except Exception:
        return [{"status": "Nie można sprawdzić dostępności"}]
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
        reserved = _qty(item.get("rezerwacje"))
        own = min(reserved, _qty(reservations.get(code)))
        row_info = {
            "code": code, "name": str(item.get("nazwa") or row.get("nazwa") or code),
            "unit": unit, "reserved": own, "shortage": None,
        }
        current_unit = str(item.get("jednostka") or unit)
        conflict = str(row.get("konflikt_jednostki") or "")
        if not conflict and conflicting_units(unit, current_unit):
            conflict = conflict_caption(unit, current_unit, source="Magazyn")
        if conflict:
            rows.append({**row_info, "reserved": None, "status": conflict, "unit_conflict": True})
            continue
        if unit_key(unit) == "mm":
            bar_len = _qty(row.get("dlugosc_sztangi_mm"))
            bars = row.get("sztangi_potrzebne")
            if code not in planned_cuts or row.get("blad_ciecia") or not bar_len or not _qty(bars):
                rows.append({**row_info, "status": "Sprawdź rozkrój"})
                continue
            need = max(need, bar_len * _qty(bars))
        other_reserved = reserved - own
        available = max(0, _qty(item.get("stan")) - other_reserved)
        if unit_key(unit) == "mm":
            available = int((available + _EPS) / bar_len) * bar_len
        short = max(0, need - available)
        rows.append({**row_info,
                     "status": "Zamówić" if short > _EPS else "Wystarczy",
                     "shortage": short if short > _EPS else None})
    return rows


def order_availability(order, *, material_rows=None):
    """Keep the original availability format for the rest of Planista."""
    rows = order_material_rows(order) if material_rows is None else material_rows
    return [
        (f"{row['code']}: {row['status']}" if row.get("code") else row["status"],
         row.get("unit", "") if row["status"] in {"Wystarczy", "Zamówić"} else "",
         row.get("shortage"))
        for row in rows
    ]


def order_material_cell_amount(value, unit):
    if value is None:
        return "—"
    if unit_key(unit) == "mm":
        value, unit = value / 1000, "m"
    return f"{value:.8f}".rstrip("0").rstrip(".").replace(".", ",") + (f" {unit}" if unit else "")


def order_material_cell_values(row):
    name, code = row.get("name", ""), row.get("code", "")
    unit = row.get("unit", "")
    shortage = row.get("shortage")
    return (
        f"{name} · {code}" if name != code else name,
        order_material_cell_amount(row.get("reserved"), unit),
        f"Brakuje {order_material_cell_amount(shortage, unit)}" if shortage is not None
        else row["status"],
    )

def automatic_settlement_message(before, after):
    """Only notify for a newly completed order with a recorded settlement."""
    result = after.get("automatyczne_rozliczenie")
    if not isinstance(result, dict) or before.get("automatyczne_rozliczenie") == result:
        return ""
    number = after.get("zlec_wew") or after.get("id") or "—"
    lines = [f"Zlecenie {number} zakończone. Materiał rozliczono automatycznie."]
    for key, title in (("zuzyto", "Odjęto ze stanu"), ("zwolniono", "Zwolniono niewykorzystaną rezerwację")):
        rows = result.get(key) or []
        if rows:
            lines.append("")
            lines.append(f"{title}:")
            for row in rows:
                amount = order_material_cell_amount(row["ilosc"], row["jednostka"])
                lines.append(f"• {row['nazwa']} ({row['kod']}): {amount}")
    if not result.get("zuzyto") and not result.get("zwolniono"):
        lines.extend(["", "Brak nowego rozchodu lub rezerwacji do zwolnienia."])
    return "\n".join(lines)
