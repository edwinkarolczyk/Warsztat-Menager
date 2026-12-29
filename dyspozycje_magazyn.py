# -*- coding: utf-8 -*-
"""Zamykanie dyspozycji braków surowca po przyjęciu towaru do Magazynu."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from planista_material_units import conflict_caption, conflicting_units, unit_key


def _quantity(value) -> float:
    try:
        result = float(str(value or 0).replace(",", "."))
        return result if math.isfinite(result) and result >= 0 else 0.0
    except (TypeError, ValueError):
        return 0.0


@dataclass
class MaterialDispatchResult:
    closed: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def material_dispatch_target(row, *, statuses=("nowa", "w_toku")):
    if (not isinstance(row, dict) or row.get("typ_dyspozycji") != "magazyn"
            or row.get("modul_zrodlowy") != "zlecenia" or row.get("status") not in statuses):
        return None
    meta = row.get("meta")
    if not isinstance(meta, dict):
        return None
    code = str(meta.get("surowiec") or "").strip()
    order_id = str(meta.get("zlecenie_id") or "").strip()
    if code and order_id and row.get("obiekt_id") == f"zlecenie:{order_id}:surowiec:{code}":
        return order_id, code
    return None


def material_dispatch_unit_issue(plan, warehouse, catalog=None):
    if not unit_key(plan):
        return "Brak jednostki w zapisanym planie zlecenia."
    if conflicting_units(plan, warehouse):
        return conflict_caption(plan, warehouse, source="Magazyn")
    if conflicting_units(plan, catalog):
        return conflict_caption(plan, catalog)
    if not unit_key(warehouse):
        return "Brak jednostki stanu w Magazynie."
    return ""


def _catalog_unit(path, code):
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        # Starsze samodzielne pozycje mają jednostkę tylko w Magazynie.
        return ""
    if isinstance(raw, dict):
        source = raw.items()
    elif isinstance(raw, list):
        source = ((None, record) for record in raw)
    else:
        raise ValueError("Nieprawidłowa kartoteka surowców.")
    units = []
    for key, record in source:
        if isinstance(record, dict) and str(record.get("kod") or record.get("id") or key or "").strip() == code:
            units.append(record.get("jednostka"))
    if len(units) > 1:
        raise ValueError("Niejednoznaczna kartoteka surowca.")
    return units[0] if units else ""


def close_fulfilled_material_dispositions(item_id: str) -> list[str]:
    """Zgodny wstecznie interfejs dla wywołań oczekujących listy ID."""
    return reconcile_material_dispositions(item_id).closed


def reconcile_material_dispositions(item_id: str) -> MaterialDispatchResult:
    """Obsłuż brak po zapisanej zmianie stanu, nie zmieniając samego stanu."""
    from planista_audit_runtime import warehouse_full_operation

    code = str(item_id or "").strip()
    if not code:
        return MaterialDispatchResult()
    with warehouse_full_operation():
        return _reconcile_locked(code)


def _reconcile_locked(code: str) -> MaterialDispatchResult:
    from dyspozycje_store import load_dyspozycje, set_dyspozycja_status
    import logika_magazyn as LM
    import zlecenia_logika as ZL

    result = MaterialDispatchResult()
    active = [(row, target[0]) for row in load_dyspozycje(strict=True)
              if (target := material_dispatch_target(row)) and target[1] == code]
    if not active:
        return result
    item = LM.get_item(code)
    if not isinstance(item, dict):
        return result
    try:
        catalog_unit = _catalog_unit(LM._surowce_path(), code)
    except (OSError, ValueError):
        result.warnings.append(f"{code}: nie można potwierdzić jednostki w kartotece surowców.")
        return result

    stock = _quantity(item.get("stan"))
    reservations = _quantity(item.get("rezerwacje"))
    free = max(0.0, stock - reservations)
    pending = []
    for disposition, order_id in active:
        try:
            order = ZL._read_json(ZL._order_path(order_id))
        except (OSError, ValueError, KeyError, TypeError):
            continue
        plans = order.get("zapotrzebowanie_surowce") if isinstance(order, dict) else None
        requirements = plans.get(code) if isinstance(plans, dict) else None
        if not isinstance(requirements, dict):
            continue
        required = _quantity(requirements.get("ilosc"))
        if required <= 0:
            continue
        issue = material_dispatch_unit_issue(requirements.get("jednostka"), item.get("jednostka"), catalog_unit)
        if issue:
            result.warnings.append(f"{order_id} / {code}: {issue}")
            continue
        reserved_by_order = order.get("rezerwacje_surowce")
        own_reserved = min(required, _quantity(reserved_by_order.get(code) if isinstance(reserved_by_order, dict) else None))
        pending.append((disposition, max(0.0, required - own_reserved), own_reserved))

    # Nie wiemy, ile fizycznego zapasu potrzebują zlecenia z konfliktem.
    # Nie wolno deklarować, że ten sam zapas pokrywa inne braki.
    if not pending or result.warnings:
        return result
    # Uszkodzone/stare rezerwacje nie mogą deklarować większej ilości
    # niż fizycznie istnieje i faktycznie jest zarezerwowana.
    if sum(own for _row, _missing, own in pending) > min(stock, reservations) + 1e-9:
        return result
    if sum(missing for _row, missing, _own in pending) > free + 1e-9:
        return result

    for disposition, _missing, _own in pending:
        dysp_id = str(disposition.get("id") or "").strip()
        if not dysp_id:
            continue
        if disposition.get("status") == "nowa":
            started = set_dyspozycja_status(
                dysp_id, "w_toku", changed_by="system:magazyn", expected_status="nowa"
            )
            if not started:
                continue
        finished = set_dyspozycja_status(
            dysp_id,
            "zamknieta",
            changed_by="system:magazyn",
            expected_status="w_toku",
            uwagi="Zamknięto automatycznie: uzupełniono wymagany stan surowca w Magazynie.",
        )
        if finished:
            result.closed.append(dysp_id)
    return result


def warn_material_dispatch_conflicts(item_id, *, parent):
    """Po zapisie WM pokaż przyczynę, ale nie próbuj ponowić przyjęcia."""
    from tkinter import messagebox

    result = reconcile_material_dispositions(item_id)
    if result.warnings:
        shown = result.warnings[:6]
        if len(result.warnings) > len(shown):
            shown.append(f"… i jeszcze {len(result.warnings) - len(shown)}.")
        messagebox.showwarning(
            "Stan zapisany · Dyspozycje",
            "Nie zamknięto dyspozycji tego surowca.\n\n" + "\n".join(shown),
            parent=parent,
        )
    return result
