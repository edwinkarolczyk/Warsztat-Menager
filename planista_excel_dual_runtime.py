# WM-VERSION: 0.1
# Plik: planista_excel_dual_runtime.py
"""Dwa równorzędne plany Excel; warstwa źródeł, nie zastępuje silnika zleceń."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import threading

from config_manager import ConfigManager
from planista_excel_auto_runtime import parse_from_detached_copy
from planista_excel_import import DEFAULT_PLAN_SHEET, load_production_plan
from planista_excel_match import (
    STATUS_AMBIGUOUS, STATUS_FOUND, guard_shared_excel_codes, match_production_plan,
    match_summary_for_rows,
    normalize_designation, excel_mapping_key,
)
from planista_excel_changes import compare_plan_rows
from planista_excel_mappings import load_manual_mappings

_LOCK = threading.RLock()
_FILENAME = "excel_dual_state.json"


def _path() -> Path:
    return Path(ConfigManager().path_data()) / "planista" / _FILENAME


def _empty() -> dict:
    return {"schema": 1, "sources": {}, "merged_rows": [], "resolutions": {}, "history": []}


def load_dual_state() -> dict:
    with _LOCK:
        try:
            data = json.loads(_path().read_text(encoding="utf-8"))
            return data if isinstance(data, dict) and data.get("schema") == 1 else _empty()
        except (OSError, ValueError):
            return _empty()


def _save(state: dict) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".json.tmp")
    try:
        temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, path)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _identity(row: dict) -> str:
    order = str(row.get("nr_zlec") or "").strip().casefold()
    code = str(row.get("wm_symbol") or "").strip()
    if row.get("match_status") == STATUS_FOUND and code:
        product = "WM:" + normalize_designation(code)
    else:
        product = "EXCEL:" + excel_mapping_key(row.get("produkt"))
    return order + "|" + product


def _facts(row: dict) -> tuple:
    return (
        str(row.get("produkt") or "").strip().casefold(),
        row.get("ilosc"),
        str(row.get("data_wysylki") or "").strip(),
        str(row.get("proces") or "").strip().casefold(),
    )


def _signature(rows: dict[str, dict]) -> str:
    payload = [
        (key, _facts(row)) for key, row in sorted(rows.items())
    ]
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()


def _read_one(path: str, products: dict, mappings: dict, sheet: str) -> dict:
    source = Path(path).expanduser().resolve()
    before = source.stat()
    def parse(temp: Path) -> dict:
        payload = load_production_plan(temp, sheet_name=sheet)
        result = match_production_plan(payload, products, manual_mappings=mappings)
        result["source_sha256"] = hashlib.sha256(temp.read_bytes()).hexdigest()
        return result
    payload = parse_from_detached_copy(source, parse)
    after = source.stat()
    if before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
        raise ValueError("Plik Excel zmienił się podczas odczytu; próba zostanie ponowiona.")
    payload["source_path"] = str(source)
    payload["source_name"] = source.name
    return payload


def _group(rows: list[dict]) -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        if isinstance(row, dict):
            result[_identity(row)].append(row)
    return result


def _source_scope(state: dict) -> list[str]:
    return [str((state["sources"].get(label) or {}).get("path") or "") for label in ("A", "B")]


def _sheet_scope(state: dict) -> list[str]:
    return [
        (state["sources"].get(label) or {}).get("requested_sheet") or DEFAULT_PLAN_SHEET
        for label in ("A", "B")
    ]


def _resolution_in_scope(selection: dict, state: dict) -> bool:
    return (
        selection.get("source_scope", _source_scope(state)) == _source_scope(state)
        and selection.get("sheet_scope", [DEFAULT_PLAN_SHEET] * 2) == _sheet_scope(state)
    )


def _difference_fields(a: dict, b: dict) -> list[str]:
    names = ("produkt", "ilosc", "data_wysylki", "proces")
    return [name for name, av, bv in zip(names, _facts(a), _facts(b)) if av != bv]


def _product_key(key: str) -> str:
    return key.partition("|")[2]


def _decision_hint(state: dict, key: str, a: dict, b: dict) -> dict | None:
    """Podpowiedź tylko z min. dwóch różnych ręcznych decyzji bez sprzeczności."""
    product = _product_key(key)
    if not product.startswith("WM:"):
        return None
    fields = _difference_fields(a, b)
    votes = [
        item["decision"]
        for other, item in (state.get("resolutions") or {}).items()
        if other != key and _product_key(other) == product
        and isinstance(item, dict) and item.get("source_scope") == _source_scope(state)
        and _resolution_in_scope(item, state)
        and item.get("difference_fields") == fields and item.get("decision") in {"A", "B"}
    ]
    if len(votes) >= 2 and len(set(votes)) == 1:
        return {"source": votes[0], "count": len(votes)}
    return None


def saved_dual_conflicts(source_a: str, source_b: str, sheet_a=None, sheet_b=None) -> list[dict]:
    """Odczytaj trwałą kolejkę bez uruchamiania skanowania Excela."""
    if not source_a or not source_b:
        return []
    state = load_dual_state()
    scope = [str(Path(value).expanduser().resolve()) for value in (source_a, source_b)]
    if _source_scope(state) != scope or _sheet_scope(state) != [
        sheet_a or DEFAULT_PLAN_SHEET, sheet_b or DEFAULT_PLAN_SHEET,
    ]:
        return []
    return _merge(state, fully_available=all(
        (state["sources"].get(label) or {}).get("status") == "OK" for label in ("A", "B")
    ))["conflicts"]


_COMPACT_CONFLICT_LABELS = {
    "produkt": "Produkt", "ilosc": "Ilość", "data_wysylki": "Termin", "proces": "Proces",
}


def _qty_text(value) -> str:
    if value in ("", None):
        return "—"
    try:
        return f"{float(value):g} szt."
    except (TypeError, ValueError):
        return f"{value} szt."


def compact_conflict_fields(conflict: dict) -> tuple[str, str, str]:
    """Krótkie zestawienie do tabeli bez długich opisów w komórkach."""
    sides = [conflict.get(key) or [] for key in ("A", "B")]
    if any(len(side) > 1 for side in sides):
        return "Partie", *tuple(f"Wiersze: {len(side)}" if side else "Brak" for side in sides)
    if not all(sides):
        return "Brak w źródle", *tuple("Jest" if side else "Brak" for side in sides)
    left, right = (side[0] for side in sides)
    fields = _difference_fields(left, right)
    if not fields:
        return "Sprawdź dane", "—", "—"
    change = ", ".join(_COMPACT_CONFLICT_LABELS[key].lower() for key in fields).capitalize()
    main = next((key for key in ("ilosc", "data_wysylki", "proces", "produkt") if key in fields), fields[0])
    def value(row):
        if main == "ilosc":
            return _qty_text(row.get(main))
        if main == "produkt":
            return str(row.get("excel_oznaczenie") or row.get("wm_symbol") or "Inny wariant")
        return str(row.get(main) or "—")
    return change, value(left), value(right)


def conflict_side_details(items: list[dict] | None) -> str:
    """Pełna treść do pola z zawijaniem i przewijaniem."""
    if not items:
        return "Brak pozycji w tym pliku."
    blocks = []
    for row in items:
        product = str(row.get("produkt") or "—")
        code = str(row.get("excel_oznaczenie") or "").strip()
        if code and code not in product:
            product += f"  [{code}]"
        source_row = row.get("source_row_original") or row.get("source_row") or "—"
        blocks.append(
            f"{product}\n"
            f"Ilość: {_qty_text(row.get('ilosc'))}    Termin: {row.get('data_wysylki') or '—'}\n"
            f"Proces: {row.get('proces') or '—'}    Wiersz: {source_row}"
        )
    return "\n\n".join(blocks)


def describe_conflict_side(items: list[dict] | None) -> str:
    if not items:
        return "Brak pozycji"
    lines = []
    for row in items[:3]:
        lines.append(
            f"w. {row.get('source_row_original') or row.get('source_row') or '—'}: "
            f"{row.get('produkt') or '—'} / {row.get('ilosc', '—')} szt. / "
            f"{row.get('data_wysylki') or '—'} / {row.get('proces') or '—'}"
        )
    if len(items) > 3:
        lines.append(f"+{len(items) - 3} wierszy")
    return "; ".join(lines)


def _merge(state: dict, *, fully_available: bool) -> dict:
    sources = state["sources"]
    a = _group(sources.get("A", {}).get("rows") or [])
    b = _group(sources.get("B", {}).get("rows") or [])
    rows = []
    conflicts = []
    resolutions = state.get("resolutions") or {}
    for key in sorted(set(a) | set(b)):
        aa, bb = a.get(key, []), b.get(key, [])
        if len(aa) > 1 or len(bb) > 1:
            # Każda partia pozostaje widoczna. Dopasuj identyczne partie z A/B
            # tylko 1:1, nie wolno zgubić powtarzającego się wiersza.
            reason = "Powtarzający się produkt w jednym zleceniu — rozróżnij partie przed synchronizacją."
            used_b: set[int] = set()
            batch_rows: list[tuple[dict, str]] = []
            for item_a in aa:
                matched = next(
                    (idx for idx, item_b in enumerate(bb)
                     if idx not in used_b and _facts(item_a) == _facts(item_b)),
                    None,
                )
                if matched is not None:
                    used_b.add(matched)
                batch_rows.append((item_a, "A+B" if matched is not None else "A"))
            for idx, item_b in enumerate(bb):
                if idx not in used_b:
                    batch_rows.append((item_b, "B"))
            for raw, source_tag in batch_rows:
                selected_batch = dict(raw)
                selected_batch.update({
                    "dual_conflict_type": "duplicate",
                    "match_note": reason,
                    "source_tag": source_tag,
                    "dual_source_paths": " | ".join(
                        f"{name}:{sources.get(name, {}).get('path', '')}"
                        for name in source_tag.split("+")
                    ),
                    "source_row_original": raw.get("source_row"),
                    "source_row": len(rows) + 1,
                })
                rows.append(selected_batch)
            conflicts.append({
                "key": key, "reason": reason, "A": aa, "B": bb,
                "signature": "", "status": "Do rozróżnienia partii",
            })
            continue
        elif aa and bb and _facts(aa[0]) != _facts(bb[0]):
            options = {"A": aa[0], "B": bb[0]}
            reason = "Excel A i B zawierają różne ilości, terminy, proces lub wariant."
            signature = _signature(options)
            previous = resolutions.get(key) or {}
            decision = previous.get("decision") if (
                previous.get("signature") == signature
                and _resolution_in_scope(previous, state)
            ) else ""
            selected = dict(options.get(decision) or options["A"])
            if decision == "Własne":
                selected.update(previous.get("values") or {})
            if decision:
                reason = ""
        else:
            options = {}
            reason = ""
            signature = ""
            selected = dict((aa or bb)[0])
            # Zgodne terminy nie mogą ukryć, że jedno źródło dopowiedziało rok.
            if aa and bb and bb[0].get("data_wysylki_rok_do_potwierdzenia"):
                for field in ("data_wysylki_rok_do_potwierdzenia",
                              "data_wysylki_rok_domyslny", "data_wysylki_raw"):
                    if field in bb[0]:
                        selected[field] = bb[0][field]
        if reason:
            selected["match_status"] = STATUS_AMBIGUOUS
            selected["match_category"] = "Możliwy produkt — potwierdź"
            selected["match_note"] = reason
            selected["wm_symbol"] = ""
            conflicts.append({"key": key, "reason": reason, "A": aa, "B": bb,
                              "signature": signature, "status": "Do decyzji",
                              "hint": _decision_hint(state, key, aa[0], bb[0])})
        selected["source_tag"] = "A+B" if aa and bb else ("A" if aa else "B")
        selected["dual_source_paths"] = " | ".join(
            f"{name}:{sources.get(name, {}).get('path', '')}"
            for name in selected["source_tag"].split("+")
        )
        selected["source_row_original"] = selected.get("source_row")
        selected["source_row"] = len(rows) + 1
        if not fully_available:
            selected["match_status"] = STATUS_AMBIGUOUS
            selected["wm_symbol"] = ""
            selected["match_note"] = "Niepełny odczyt źródeł — automatyczny zapis zablokowany."
        rows.append(selected)
    return {"rows": rows, "conflicts": conflicts}


def inspect_dual_plans(source_a: str, source_b: str,
                       sheet_a: str = DEFAULT_PLAN_SHEET, sheet_b: str = DEFAULT_PLAN_SHEET) -> dict:
    """Odczytaj obie odłączone kopie i przekaż scalony wynik staremu silnikowi."""
    from gui_magazyn_bom import WarehouseModel
    products = WarehouseModel().produkty
    mappings = load_manual_mappings()
    with _LOCK:
        state = load_dual_state()
        source_errors = []
        diagnostics = {"source_rows": 0, "imported_rows": 0,
                       "skipped_rows": [], "row_warnings": []}
        scope_changed = False
        for label, path, sheet in (("A", source_a, sheet_a), ("B", source_b, sheet_b)):
            target = str(Path(path).expanduser().resolve()) if path else ""
            previous = state["sources"].get(label) or {}
            if (previous.get("path") != target or
                    (previous.get("requested_sheet") or DEFAULT_PLAN_SHEET) != sheet):
                scope_changed = True
                previous = {}
            if not target:
                state["sources"][label] = {"path": "", "rows": [], "status": "Nie wskazano"}
                source_errors.append(f"{label}: nie wskazano pliku")
                continue
            attempted_at = _now()
            try:
                payload = _read_one(target, products, mappings, sheet)
                current = dict(previous)
                current.update({"path": target, "rows": payload["rows"],
                                "status": "OK", "checked_at": _now(),
                                "sheet": sheet, "requested_sheet": sheet,
                                "attempted_at": attempted_at,
                                "source_sha256": payload.get("source_sha256", ""),
                                "source_name": Path(target).name})
                current["diff"] = compare_plan_rows(
                    previous.get("rows") if previous else None, payload["rows"]
                ).get("change_summary", {})
                current["diagnostics"] = payload.get("import_diagnostics") or {}
                state["sources"][label] = current
            except Exception as exc:
                previous["path"] = target
                previous["status"] = f"Błąd: {exc}"
                previous["requested_sheet"] = sheet
                previous["attempted_at"] = attempted_at
                state["sources"][label] = previous
                source_errors.append(f"{label}: {exc}")
            diag = state["sources"][label].get("diagnostics") or {}
            diagnostics["source_rows"] += int(diag.get("source_rows") or 0)
            diagnostics["imported_rows"] += int(diag.get("imported_rows") or 0)
            diagnostics["skipped_rows"].extend(
                {"source": label, **entry} for entry in diag.get("skipped_rows") or []
            )
            diagnostics["row_warnings"].extend(
                {"source": label, **entry} for entry in diag.get("row_warnings") or []
            )
        if not source_errors:
            guard_shared_excel_codes([
                row for source in state["sources"].values() for row in source.get("rows", [])
            ])
        merged = _merge(state, fully_available=not source_errors)
        previous_rows = state.get("merged_rows")
        if scope_changed or state.get("complete_sheet_scope", [DEFAULT_PLAN_SHEET] * 2) != [sheet_a, sheet_b]:
            previous_rows = None
        comparison = compare_plan_rows(previous_rows, merged["rows"])
        if not source_errors:
            state["complete_sheet_scope"] = [sheet_a, sheet_b]
        # Przypisz globalne numery wierszy raportu, aby walidacja synchronizacji
        # odróżniała identyczne numery wierszy pochodzące z różnych plików.
        warnings = []
        for row in merged["rows"]:
            original = row.get("source_row_original")
            for label in row["source_tag"].split("+"):
                for issue in (state["sources"].get(label, {}).get("diagnostics") or {}).get("row_warnings") or []:
                    if issue.get("source_row") == original:
                        warnings.append({"source_row": row["source_row"],
                                         "reasons": issue.get("reasons") or []})
        diagnostics["row_warnings"] = warnings
        if not source_errors:
            state["merged_rows"] = merged["rows"]
        state["history"] = (state.get("history") or [])[-199:] + [{
            "at": _now(), "event": "Kontrola źródeł",
            "changes": comparison.get("change_summary") or {},
            "conflicts": len(merged["conflicts"]),
            "errors": source_errors,
        }]
        _save(state)
    counted, categories = match_summary_for_rows(comparison["rows"])
    return {
        **comparison, "source_name": "Excel A + Excel B",
        "source_path": source_a, "sheet": sheet_a if sheet_a == sheet_b else f"A: {sheet_a} / B: {sheet_b}",
        "match_summary": counted, "match_category_summary": categories,
        "product_catalog_size": len(products),
        "source_sha256": hashlib.sha256(
            "|".join(f"{sheet}:{state['sources'].get(label, {}).get('source_sha256') or ''}"
                     for label, sheet in (("A", sheet_a), ("B", sheet_b))).encode("utf-8")
        ).hexdigest(),
        "import_diagnostics": diagnostics, "dual_source_errors": source_errors,
        "dual_conflicts": merged["conflicts"], "dual_sources": state["sources"],
        "dual_mode": True,
    }


def resolve_dual_conflict(key: str, signature: str, decision: str,
                          values: dict | None = None, user: str = "", *, source_scope=None, sheet_scope=None) -> None:
    if decision not in {"A", "B", "Własne"}:
        raise ValueError("Wybierz Excel A, Excel B lub własne wartości.")
    with _LOCK:
        state = load_dual_state()
        if source_scope is not None and _source_scope(state) != [
            str(Path(value).expanduser().resolve()) if value else "" for value in source_scope
        ]:
            raise ValueError("Źródła zmieniły się podczas edycji. Odśwież porównanie.")
        if sheet_scope is not None and _sheet_scope(state) != list(sheet_scope):
            raise ValueError("Arkusze zmieniły się podczas edycji. Odśwież porównanie.")
        conflict = next((item for item in _merge(state, fully_available=True)["conflicts"]
                         if item["key"] == key and item["signature"] == signature), None)
        if not signature or not conflict:
            raise ValueError("Pozycja zmieniła się lub została już rozstrzygnięta. Odśwież porównanie.")
        state["resolutions"][key] = {
            "signature": signature, "decision": decision,
            "values": dict(values or {}), "user": user, "at": _now(),
            "source_scope": _source_scope(state),
            "sheet_scope": _sheet_scope(state),
            "difference_fields": _difference_fields(conflict["A"][0], conflict["B"][0]),
        }
        state["history"] = (state.get("history") or [])[-199:] + [{
            "at": _now(), "event": "Konflikt rozstrzygnięty", "key": key,
            "decision": decision, "user": user,
        }]
        _save(state)

def accepted_source_for_order(order: dict) -> str:
    """Zwróć aktualnie zaakceptowane źródło A/B dla pozycji powiązanej ze zleceniem WM.

    Decyzję A/B uznajemy tylko wtedy, gdy podpis obu bieżących wersji źródłowych
    nadal odpowiada podpisowi, dla którego użytkownik podjął decyzję.
    """
    if not isinstance(order, dict):
        return ""
    provenance = order.get("planista_excel")
    if not isinstance(provenance, dict):
        return ""
    nr_order = str(provenance.get("nr_zlec") or "").strip()
    wm_symbol = str(provenance.get("wm_symbol") or "").strip()
    if not nr_order or not wm_symbol:
        return ""

    key = _identity({
        "nr_zlec": nr_order,
        "wm_symbol": wm_symbol,
        "match_status": STATUS_FOUND,
    })
    state = load_dual_state()
    sources = state.get("sources") or {}
    a_rows = _group((sources.get("A") or {}).get("rows") or [])
    b_rows = _group((sources.get("B") or {}).get("rows") or [])
    options_a = a_rows.get(key) or []
    options_b = b_rows.get(key) or []
    if len(options_a) > 1 or len(options_b) > 1:
        return "Do decyzji"
    if len(options_a) == 1 and len(options_b) == 1:
        signature = _signature({"A": options_a[0], "B": options_b[0]})
        resolution = (state.get("resolutions") or {}).get(key) or {}
        if resolution.get("signature") == signature and _resolution_in_scope(resolution, state):
            decision = str(resolution.get("decision") or "").strip()
            if decision in {"A", "B", "Własne"}:
                return decision
        if _facts(options_a[0]) != _facts(options_b[0]):
            return "Do decyzji"
        return "A+B"
    if len(options_a) == 1:
        return "A"
    if len(options_b) == 1:
        return "B"

    for row in state.get("merged_rows") or []:
        if not isinstance(row, dict) or _identity(row) != key:
            continue
        source = str(row.get("source_tag") or "").strip()
        if source in {"A", "B", "A+B"}:
            return source
    return ""

def accepted_process_for_order(order: dict) -> str:
    """Zwróć wartość pola „proces” z zaakceptowanego wiersza Excel A/B."""
    if not isinstance(order, dict):
        return ""
    provenance = order.get("planista_excel")
    if not isinstance(provenance, dict):
        return ""
    nr_order = str(provenance.get("nr_zlec") or "").strip()
    wm_symbol = str(provenance.get("wm_symbol") or "").strip()
    if not nr_order or not wm_symbol:
        return ""
    key = _identity({
        "nr_zlec": nr_order,
        "wm_symbol": wm_symbol,
        "match_status": STATUS_FOUND,
    })
    state = load_dual_state()
    sources = state.get("sources") or {}
    a_rows = _group((sources.get("A") or {}).get("rows") or [])
    b_rows = _group((sources.get("B") or {}).get("rows") or [])
    aa, bb = a_rows.get(key) or [], b_rows.get(key) or []
    if len(aa) > 1 or len(bb) > 1:
        return ""
    if len(aa) == 1 and len(bb) == 1:
        signature = _signature({"A": aa[0], "B": bb[0]})
        resolution = (state.get("resolutions") or {}).get(key) or {}
        decision = ""
        if resolution.get("signature") == signature and _resolution_in_scope(resolution, state):
            decision = str(resolution.get("decision") or "").strip()
        if decision == "A":
            return str(aa[0].get("proces") or "").strip()
        if decision == "B":
            return str(bb[0].get("proces") or "").strip()
        if decision == "Własne":
            values = resolution.get("values") or {}
            return str(values.get("proces") or values.get("process") or "").strip()
        if _facts(aa[0]) == _facts(bb[0]):
            return str(aa[0].get("proces") or "").strip()
        return ""
    if len(aa) == 1:
        return str(aa[0].get("proces") or "").strip()
    if len(bb) == 1:
        return str(bb[0].get("proces") or "").strip()
    return ""
