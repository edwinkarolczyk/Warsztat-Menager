"""Show which orders would still deduct this material before accepting a stocktake."""
from collections.abc import Mapping
from pathlib import Path


def _ready_order_for_raw_settlement(order, key, done, settled):
    """Preview a full close only when workshop output, not reservations, is recorded."""
    from planista_operation_undo import is_closed
    from planista_semi_progress_runtime import proposed_product_completion
    from zlecenia_progress import _f

    plan = order.get("zapotrzebowanie_surowce")
    raw = plan.get(key) if isinstance(plan, Mapping) else None
    if not isinstance(raw, Mapping) or _f(raw.get("ilosc")) <= 1e-9:
        return order
    if is_closed(order) or order.get("archiwum") or not order.get("sledzenie_polproduktow"):
        return order
    made = order.get("wykonano_polprodukty")
    if not isinstance(made, Mapping) or not any(_f(value) > 1e-9 for value in made.values()):
        return order
    planned = _f(order.get("ilosc"))
    if planned <= max(done, settled) + 1e-9:
        return order
    proposal = proposed_product_completion(order)
    if not proposal["available"] or proposal["from_semis"] + 1e-9 < planned:
        return order
    # Nothing is reported or posted here. The persisted order remains open.
    return {**order, "wykonano": planned}


def pending_stock_movements(item_id, *, orders_dir: Path):
    from zlecenia_progress import (
        _f, _has_legacy_material_posting, material_settlement_quantities,
    )
    from zlecenia_logika import _read_json

    key = str(item_id).strip()
    rows = []
    try:
        # iterdir (unlike glob) surfaces read errors so a correction cannot
        # bypass the check when the order folder is inaccessible.
        paths = sorted(orders_dir.iterdir())
    except FileNotFoundError:
        return rows
    except OSError as exc:
        raise RuntimeError("Nie można sprawdzić zleceń Planisty. Korekta nie została zapisana.") from exc

    for path in paths:
        if path.name.startswith("_") or path.suffix.casefold() != ".json":
            continue
        try:
            order = _read_json(path)
        except (OSError, ValueError) as exc:
            raise RuntimeError(
                f"Nie można odczytać zlecenia {path.stem}. Sprawdź je w Planiście przed korektą."
            ) from exc
        if not isinstance(order, dict):
            continue
        done, settled = _f(order.get("wykonano")), _f(order.get("materialy_rozliczono_do"))
        if _has_legacy_material_posting(order):
            continue
        saved = order.get("materialy_oczekujace")
        pending = saved if isinstance(saved, Mapping) else {}
        tracked = any(isinstance(group, Mapping) and key in group for group in (
            order.get("zapotrzebowanie_surowce"), order.get("rezerwacje_polprodukty"),
            pending.get("surowce"), pending.get("polprodukty"),
        ))
        preview = _ready_order_for_raw_settlement(order, key, done, settled)
        done = _f(preview.get("wykonano"))
        if done <= settled + 1e-9:
            continue
        # Only surplus may require a new BOM lookup for a previously absent code.
        if not tracked and done <= max(_f(order.get("ilosc")), settled) + 1e-9:
            continue
        try:
            totals = material_settlement_quantities(preview)
        except (ValueError, KeyError, TypeError, AttributeError, OSError, RuntimeError):
            if not tracked:
                continue
            amount = None
        else:
            if totals is None:
                continue
            semis, raw, _, _ = totals
            amount = _f(semis.get(key)) + _f(raw.get(key))
            if amount <= 1e-9:
                continue
        code = str(order.get("id") or path.stem)
        internal = str(order.get("zlec_wew") or "").strip()
        rows.append((f"{internal} (WM {code})" if internal and internal != code else code, amount))
    return rows


def correction_block_message(rows, unit=""):
    from planista_stock_view import order_material_cell_amount

    shown = [
        f"• {number}: {order_material_cell_amount(amount, unit) if amount is not None else 'sprawdź plan'}"
        for number, amount in rows[:8]
    ]
    if len(rows) > 8:
        shown.append(f"… i jeszcze {len(rows) - 8} zleceń.")
    return (
        "Ten materiał ma nierozliczone zużycie w Planiście:\n"
        + "\n".join(shown)
        + "\nNajpierw rozlicz zgłoszone zużycie w tych zleceniach. "
          "Jeśli wszystkie komplety są gotowe, ale zlecenie jest nadal otwarte, "
          "użyj „Zamknij zlecenie…” w Planiście, aby rozliczyć materiał. "
          "Dopiero potem otwórz korektę ponownie i wpisz faktyczny stan."
    )
