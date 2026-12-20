"""Show which orders would still deduct this material before accepting a stocktake."""
from collections.abc import Mapping
from pathlib import Path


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
        if done <= settled + 1e-9 or _has_legacy_material_posting(order):
            continue
        saved = order.get("materialy_oczekujace")
        pending = saved if isinstance(saved, Mapping) else {}
        tracked = any(isinstance(group, Mapping) and key in group for group in (
            order.get("zapotrzebowanie_surowce"), order.get("rezerwacje_polprodukty"),
            pending.get("surowce"), pending.get("polprodukty"),
        ))
        # Only surplus may require a new BOM lookup for a previously absent code.
        if not tracked and done <= max(_f(order.get("ilosc")), settled) + 1e-9:
            continue
        try:
            totals = material_settlement_quantities(order)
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
        + "\nNajpierw rozlicz materiał w tych zleceniach. Potem otwórz korektę ponownie "
          "i wpisz faktyczny stan, bez odliczania zużycia po raz drugi."
    )
