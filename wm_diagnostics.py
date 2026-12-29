"""Read-only, shared WM/WMM diagnostics. Never call repairing data loaders."""

from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re

from dyspozycje_magazyn import material_dispatch_target, material_dispatch_unit_issue
from planista_material_units import conflicting_units, legacy_eye_count, unit_key
from planista_order_parts import validate_parts
from warehouse_material_suggestions import material_suggestions


VERSION = "0.7.0"
AREAS = {
    "sources": "Spójność źródeł WM/WMM",
    "orders": "Zlecenia",
    "batches": "Partie produkcyjne",
    "stock": "Magazyn i jednostki",
    "reservations": "Rezerwacje",
    "duplicates": "Powtarzające się surowce",
    "dispatches": "Dyspozycje materiałowe",
}
EPS = Decimal("0.000001")
ORDER_CONTEXT = re.compile(
    r"(?:zlecenie|anulowanie|przeliczenie|usuniecie|wykonanie|"
    r"rozliczenie-materialu|nadprodukcja(?:-wyrobu)?):([\w.-]+)"
)


NEXT_STEPS = {
    "DISPATCH_UNIT": "Otwórz Materiały zlecenia. Sprawdź jednostkę i normę przed przeliczeniem; nie zmieniaj samej etykiety.",
    "BAR_LENGTH": "Otwórz Planista → Surowce i sprawdź jednostkę oraz rzeczywistą długość materiału. Nie wpisuj domyślnej długości bez pomiaru.",
    "MISSING_FILE": "Sprawdź, czy WM korzysta z właściwego katalogu danych. Nie twórz pustego pliku w miejsce brakującego źródła.",
    "SEMI_CATALOG_UNCHECKED": "Sprawdź katalog polprodukty oraz starszą kartotekę Magazynu w aktywnym folderze danych WM.",
    "CATALOG_UNCHECKED": "Sprawdź, czy kartoteka surowców daje się odczytać i nie ma w niej powtórzonych ID.",
    "ORPHANS_UNCHECKED": "Najpierw sprawdź brakujące lub uszkodzone źródło opisane w tym raporcie, potem powtórz skan.",
    "POSSIBLE_ORPHAN": "Porównaj historię z bieżącym stanem karty i archiwum zleceń. Łączna rezerwacja karty nie potwierdza przypisania do tego zlecenia.",
    "POSSIBLE_DUPLICATE": "Otwórz Magazyn → Sugestie surowców. Porównaj jednostkę, wymiar i materiał przed decyzją.",
    "INVALID_JSON": "Sprawdź wskazany plik lub jego kopię zapasową. Skan nie naprawia ani nie zastępuje plików.",
}


def next_step_for(area, code):
    if code == "UNIT_CONFLICT":
        if area == "reservations":
            return ("Otwórz wskazane zlecenie → Materiały. Sprawdź jednostkę i normę na karcie półproduktu; "
                    "dopiero po ich uzgodnieniu przelicz plan. Nie zamawiaj ilości z konfliktu.")
        return "Porównaj jednostkę na karcie surowca i zapis stanu fizycznego; nie przeliczaj ilości na podstawie samej etykiety."
    return NEXT_STEPS.get(code, "")


def permitted(role):
    return str(role or "").strip().casefold() in {
        "brygadzista", "administrator", "admin",
    }


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).replace(",", "."))
        return number if number.is_finite() and abs(number) <= 10**18 else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _text(value):
    return str(value or "").strip()


class Report:
    def __init__(self):
        self.items = []
        self.checked = Counter()
        self.incomplete = set()

    def add(self, area, severity, code, object_id, message, **details):
        self.items.append(dict(
            area=area, severity=severity, code=code,
            object_id=str(object_id), message=message, **details,
        ))
        step = next_step_for(area, code)
        if step:
            self.items[-1]["next_step"] = step
        if severity == "unchecked":
            self.incomplete.add(area)

    def result(self):
        sections = []
        for key, name in AREAS.items():
            items = [item for item in self.items if item["area"] == key]
            levels = {item["severity"] for item in items}
            status = next(
                (level for level in ("error", "warning", "unchecked")
                 if level in levels),
                "ok" if self.checked[key] and key not in self.incomplete
                else "unchecked",
            )
            sections.append(dict(
                id=key, name=name, status=status,
                checked=self.checked[key], complete=(
                    self.checked[key] > 0 and key not in self.incomplete
                ),
                issues=len(items),
            ))
        count = Counter(item["severity"] for item in self.items)
        return dict(
            version=VERSION,
            scanned_at=datetime.now().astimezone().isoformat(timespec="seconds"),
            mode="read_only",
            summary=dict(
                ok=sum(section["status"] == "ok" for section in sections),
                errors=count["error"], warnings=count["warning"],
                unchecked=sum(not section["complete"] for section in sections),
            ),
            sections=sections, issues=self.items,
        )


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _signature(path):
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size, stat.st_ino, stat.st_ctime_ns
    except FileNotFoundError:
        return None


class Snapshot:
    """Track every source, including absent files; reject changing snapshots."""

    def __init__(self, report):
        self.report = report
        self.signatures = {}
        self.changed = False

    def read(self, area, path, shape, *, required=True):
        try:
            before = self.signatures[path] = _signature(path)
            if before is None:
                if required:
                    self.report.add(area, "unchecked", "MISSING_FILE", path.name,
                                    "Brak źródła danych.")
                return None
            try:
                value = json.loads(path.read_text(encoding="utf-8-sig"),
                                   object_pairs_hook=_unique_pairs)
            finally:
                if _signature(path) != before:
                    self.changed = True
            if not isinstance(value, shape):
                raise ValueError("format")
            return value
        except (json.JSONDecodeError, UnicodeError, ValueError):
            self.report.add(area, "error", "INVALID_JSON", path.name,
                            "Nieprawidłowy JSON lub struktura pliku.")
            self.report.incomplete.add(area)
        except OSError:
            self.report.add(area, "unchecked", "READ_FAILED", path.name,
                            "Nie udało się odczytać źródła danych.")
        return None

    def stable(self):
        try:
            return not self.changed and all(
                _signature(path) == signature
                for path, signature in self.signatures.items()
            )
        except OSError:
            return False


def _order_files(folder):
    # zlecenia.json is the legacy list, not an individual Planista order.
    return sorted(path for path in folder.glob("*.json")
                  if not path.name.startswith("_")
                  and path.name.casefold() != "zlecenia.json")


def _check_order(report, order_id, order):
    report.checked["orders"] += 1
    total = _number(order.get("ilosc"))
    done = _number(order.get("wykonano", 0))
    if total is None or total <= 0 or done is None or done < 0:
        report.add("orders", "error", "ORDER_QUANTITY", order_id,
                   "Nieprawidłowa ilość zlecona lub wykonana.")
    elif done > total and order.get("zezwol_nadprodukcja") is not True:
        report.add("orders", "warning", "OVERPRODUCTION", order_id,
                   "Wykonano więcej niż zlecono, bez zgody na nadprodukcję.")

    report.checked["batches"] += 1
    parts = order.get("partie", [])
    if parts is None:  # older orders can have a null optional split
        parts = []
    try:
        parts = validate_parts(order.get("ilosc"), parts)
    except ValueError as exc:
        report.add("batches", "error", "PART_SUM", order_id, str(exc))
        return
    ledger = order.get("postep_operacji_partii")
    if ledger is None:
        return
    if not isinstance(ledger, dict):
        report.add("batches", "error", "BATCH_LEDGER", order_id,
                   "Zapis operacji partii ma nieprawidłowy format.")
        return
    for code, record in ledger.items():
        try:
            _check_batch(report, order_id, code, record, parts, order)
        except (TypeError, ValueError, KeyError, IndexError, AttributeError):
            report.add("batches", "error", "BATCH_LEDGER",
                       f"{order_id} / {code}", "Nieprawidłowy zapis partii.")


def _check_batch(report, order_id, code, record, parts, order):
    object_id = f"{order_id} / {code}"
    frozen, quantities, operations = record["plan"]
    checks, progress = record["checks"], record.get("progress", {})
    targets = [_number(qty) for qty in quantities]
    if (not parts or frozen != parts or len(targets) != len(parts)
            or any(qty is None or qty < 0 for qty in targets)
            or not isinstance(operations, list)
            or any(not isinstance(op, str) or not op for op in operations)
            or len(set(operations)) != len(operations)
            or not isinstance(checks, dict) or not isinstance(progress, dict)):
        raise ValueError("plan")
    keys = {str(n) for n in range(1, len(parts) + 1)}
    if not set(checks) <= keys or not set(progress) <= keys:
        raise ValueError("batch key")
    operation_totals = defaultdict(Decimal)
    earlier_incomplete = False
    for n, target in enumerate(targets, 1):
        checked, partial = checks.get(str(n), []), progress.get(str(n), {})
        if (not isinstance(checked, list) or not isinstance(partial, dict)
                or not set(checked) <= set(operations)
                or not set(partial) <= set(operations)
                or set(checked) & set(partial)
                or len(set(checked)) != len(checked)):
            raise ValueError("operations")
        counts = []
        for op in operations:
            qty = target if op in checked else _number(partial.get(op, 0))
            if qty is None or qty < 0 or qty > target:
                raise ValueError("progress")
            if op in partial and not 0 < qty < target:
                raise ValueError("partial")
            counts.append(qty)
            operation_totals[op] += qty
        if earlier_incomplete and any(qty > EPS for qty in counts):
            report.add("batches", "warning", "BATCH_SEQUENCE", object_id,
                       f"Partia {n}: postęp przed zakończeniem wcześniejszej.")
        if target > EPS and any(qty < target - EPS for qty in counts):
            earlier_incomplete = True
        if any(b > a + EPS for a, b in zip(counts, counts[1:])):
            report.add("batches", "error", "OPERATION_SEQUENCE", object_id,
                       f"Partia {n}: operacja wyprzedza poprzednią.")
    totals = (order.get("postep_operacji_polproduktow") or {}).get(code, {})
    made = _number((order.get("wykonano_polprodukty") or {}).get(code, 0))
    for op, expected in operation_totals.items():
        recorded = _number(totals.get(op, 0))
        if recorded is None or made is None:
            raise ValueError("aggregate")
        # Same aggregate rule as planista_batch_progress.batch_state.
        if abs(max(made, recorded) - expected) > EPS:
            report.add("batches", "warning", "BATCH_TOTAL", object_id,
                       f"{op}: partie {expected:g}, zapis zbiorczy "
                       f"{max(made, recorded):g}. Sprawdź przypisanie postępu.")


def _catalog(report, raw, filename):
    rows = raw.items() if isinstance(raw, dict) else enumerate(raw)
    result = {}
    for key, row in rows:
        code = (_text(row.get("id") or row.get("kod"))
                if isinstance(row, dict) else "")
        if isinstance(raw, dict) and isinstance(row, dict):
            if code and code != str(key):
                report.add("stock", "error", "CARD_ID", str(key),
                           f"ID karty nie odpowiada kluczowi w {filename}.")
                report.incomplete.add("stock")
            code = str(key)
        if not code or not isinstance(row, dict):
            report.add("stock", "error", "CARD_FORMAT", filename,
                       "Karta bez identyfikatora lub nieprawidłowy rekord.")
            report.incomplete.add("stock")
            continue
        if code in result:
            report.add("stock", "error", "DUPLICATE_ID", code,
                       f"Powtórzony identyfikator w {filename}.")
            report.incomplete.add("stock")
        result[code] = row
    return result


def _read_catalog(snap, path, *, required=True):
    before = len(snap.report.items)
    value = snap.read("stock", path, (list, dict), required=required)
    if value is None:
        return {}, False
    rows = _catalog(snap.report, value, path.name)
    return rows, len(snap.report.items) == before


def _semi_files(folder):
    return sorted(path for path in folder.iterdir()
                  if path.suffix.casefold() == ".json"
                  and not path.name.startswith("_")
                  and path.name.casefold() != "polprodukty.json")


def _read_semis(snap, data, legacy_path):
    """Use the current cards for identity; only warehouse files supply stock."""
    folder = data / "polprodukty"
    legacy, legacy_ok = _read_catalog(snap, legacy_path, required=False)
    # Track even an absent directory so a concurrent creation invalidates the scan.
    modern_exists = False
    modern_failed = False
    try:
        snap.signatures[folder] = _signature(folder)
        modern_exists = folder.is_dir()
        paths = _semi_files(folder) if modern_exists else []
        modern_ok = modern_exists
    except OSError:
        paths, modern_ok, modern_failed = [], False, True
        snap.report.add("stock", "unchecked", "READ_FAILED", "polprodukty",
                        "Nie można odczytać katalogu półproduktów Planisty.")
    modern = {}
    for path in paths:
        row = snap.read("stock", path, dict)
        if row is None:
            modern_ok = False
            continue
        code = _text(row.get("kod") or row.get("symbol") or row.get("id")) or path.stem
        if code != path.stem or code in modern:
            snap.report.add("stock", "error", "CARD_ID", path.name,
                            "Niespójne lub powtórzone ID półproduktu w katalogu Planisty.")
            modern_ok = False
            continue
        modern[code] = row
    if not legacy_ok and not modern_ok:
        snap.report.add("stock", "unchecked", "SEMI_CATALOG_UNCHECKED", "polprodukty",
                        "Nie udało się potwierdzić kartoteki półproduktów ani jej starszego pliku.")
    legacy_exists = snap.signatures.get(legacy_path) is not None
    # A broken source that actually exists is never silently treated as missing.
    complete = ((modern_ok or legacy_ok) and not modern_failed
                and (not modern_exists or modern_ok) and (not legacy_exists or legacy_ok))
    return {**modern, **legacy}, set(modern) - set(legacy), complete


def _unit_warning(report, area, code, saved, current, *, plan_qty=None, booked=None,
                  order_id=None, material_id=None):
    if not conflicting_units(saved, current):
        return
    level = "warning" if legacy_eye_count(saved, current) else "error"
    detail = ""
    if plan_qty is not None:
        detail += f" Zapisane zapotrzebowanie: {plan_qty:g} {unit_key(saved)}."
    if booked is not None:
        detail += f" Liczba zapisana jako rezerwacja: {booked:g} (bez wnioskowania o jej jednostce)."
    target = {}
    if order_id and material_id:
        target = {
            "order_id": order_id, "material_id": material_id,
            "edit_help": (
                f"Pole: jednostka i norma surowca {material_id} w zleceniu {order_id}. "
                f"Plan zapisano w {unit_key(saved)}, a kartoteka używa {unit_key(current)}. "
                "Zmiana etykiety nie przelicza ilości. Sprawdź normę na karcie półproduktu "
                "i przelicz plan dopiero po uzgodnieniu jednostek."
            ),
        }
    report.add(area, level, "UNIT_CONFLICT", code,
               f"Niezgodne jednostki: {unit_key(saved)} i {unit_key(current)}."
               f"{detail} Nie przeliczano ani nie zmieniano ilości.", **target)


def _check_stock(report, canonical, raw, semis, states, semi_definitions_only):
    # WM gives priority to the canonical card; external definitions are
    # fallback cards, not additional physical stock.
    cards = {**semis, **raw, **canonical}
    for code, card in cards.items():
        if code in semi_definitions_only and code not in canonical and code not in raw:
            # Presence in Planista is useful for references, but a BOM is not
            # a physical stock record and must not invent stock or reservations.
            continue
        report.checked["stock"] += 1
        physical = _number(card.get("stan", card.get("ilosc", 0)))
        booked = _number(card.get("rezerwacje", 0))
        if physical is None or physical < 0 or booked is None or booked < 0:
            report.add("stock", "error", "STOCK_QUANTITY", code,
                       "Ujemny lub nieprawidłowy stan/rezerwacja.")
        elif booked > physical + EPS:
            report.add("reservations", "warning", "STOCK_SHORTAGE", code,
                       "Rezerwacje przekraczają zapisany stan kartoteki.")
        definition = raw.get(code, {})
        _unit_warning(report, "stock", code, definition.get("jednostka"),
                      card.get("jednostka"))
        if unit_key(definition.get("jednostka")) == "mm":
            length = _number(definition.get("dlugosc_sztangi_mm",
                                            definition.get("dlugosc")))
            if length is None or length <= 0:
                report.add("stock", "warning", "BAR_LENGTH", code,
                           f"{_text(definition.get('nazwa')) or code}: "
                           "brak prawidłowej długości sztangi w kartotece.")
        state = states.get(code)
        if isinstance(state, dict):
            _unit_warning(report, "stock", code, state.get("jednostka"),
                          card.get("jednostka"))
            if "stan" in state or "ilosc" in state:
                quantity = _number(state.get("stan", state.get("ilosc")))
                if quantity is None or quantity < 0:
                    report.add("stock", "error", "STATE_QUANTITY", code,
                               "Nieprawidłowy stan faktyczny w stany.json.")
        elif state is not None:
            quantity = _number(state)
            if quantity is None or quantity < 0:
                report.add("stock", "error", "STATE_QUANTITY", code,
                           "Nieprawidłowy stan faktyczny w stany.json.")
    # A missing snapshot row alone is allowed on older installations.
    return cards


def _reservation_comparison(order_id, code, totals, persisted_row):
    reserved, released, count = totals
    current = None
    if persisted_row is not None:
        physical = _number(persisted_row.get("stan", persisted_row.get("ilosc")))
        booked = _number(persisted_row.get("rezerwacje"))
        unit = unit_key(persisted_row.get("jednostka"))
        if unit and physical is not None and physical >= 0 and booked is not None and booked >= 0:
            current = {
                "physical": str(physical), "reserved_all": str(booked),
                "available": str(max(Decimal(0), physical - booked)), "unit": unit,
            }
    return {
        "order_id": order_id, "material_id": code,
        "history": {"reserved": str(reserved), "released": str(released),
                    "balance": str(reserved - released), "events": count},
        "current": current,
        "order_link_confirmed": False,
    }


def _check_reservations(report, orders, cards, raw, history, *, canonical, orders_complete,
                        cards_complete):
    for order_id, order in orders.items():
        if order.get("archiwum") or _text(order.get("status")).casefold() in {
            "anulowane", "zakończone", "zakonczone", "do akceptacji",
        }:
            # Closed orders retain their historical reservation quantities.
            continue
        report.checked["reservations"] += 1
        for field in ("rezerwacje_surowce", "rezerwacje_polprodukty"):
            mapping = order.get(field) or {}
            if not isinstance(mapping, dict):
                report.add("reservations", "error", "RESERVATION_FORMAT",
                           order_id, f"Nieprawidłowa struktura {field}.")
                continue
            for code, quantity in mapping.items():
                qty = _number(quantity)
                if qty is None or qty < 0:
                    report.add("reservations", "error", "RESERVATION_QUANTITY",
                               f"{order_id} / {code}", "Błędna ilość rezerwacji.")
                elif qty > 0 and cards_complete and code not in cards:
                    report.add("reservations", "error", "MISSING_CARD",
                               f"{order_id} / {code}",
                               "Rezerwacja wskazuje nieistniejącą kartę.")
        needs = order.get("zapotrzebowanie_surowce") or {}
        booked_raw = order.get("rezerwacje_surowce")
        booked_raw = booked_raw if isinstance(booked_raw, dict) else {}
        if isinstance(needs, dict):
            for code, need in needs.items():
                if isinstance(need, dict) and code in cards:
                    planned = need.get("jednostka")
                    catalog_unit = raw.get(code, {}).get("jednostka")
                    stock_unit = cards[code].get("jednostka")
                    current = catalog_unit if conflicting_units(planned, catalog_unit) else stock_unit
                    _unit_warning(report, "reservations", f"{order_id} / {code}",
                                  planned, current, plan_qty=_number(need.get("ilosc")),
                                  booked=_number(booked_raw.get(code)), order_id=order_id,
                                  material_id=code)

    if history is None or not orders_complete or not cards_complete:
        report.add("reservations", "unchecked", "ORPHANS_UNCHECKED", "",
                   "Brak pełnych źródeł do kontroli osieroconych rezerwacji.")
        return
    report.checked["reservations"] += 1
    movements = defaultdict(lambda: [Decimal(0), Decimal(0), 0])
    for row in history:
        if not isinstance(row, dict):
            continue
        op = _text(row.get("op")).upper()
        context = ORDER_CONTEXT.fullmatch(_text(row.get("comment")))
        code = _text(row.get("item_id"))
        qty = _number(row.get("qty"))
        if (op in {"RESERVE", "UNRESERVE"} and context and code
                and qty is not None and qty > 0):
            totals = movements[(context[1], code)]
            totals[0 if op == "RESERVE" else 1] += qty
            totals[2] += 1
    for (order_id, code), totals in movements.items():
        balance = totals[0] - totals[1]
        booked = _number(cards.get(code, {}).get("rezerwacje", 0))
        if order_id not in orders and balance > EPS and booked and booked > 0:
            # Neither a positive historical balance nor the card's aggregate
            # identifies an active reservation for this particular order.
            report.add("reservations", "warning", "POSSIBLE_ORPHAN",
                       f"{order_id} / {code}",
                       "Historia ma dodatnie saldo rezerwacji dla zlecenia "
                       "nieodnalezionego w zapisanych danych. Sprawdź ręcznie.",
                       edit_help=(
                           "Pole „Zarezerwowane” nie jest edytowane na karcie. "
                           "Historia nie wskazuje pewnej ilości do zwolnienia dla tego zlecenia. "
                           "Najpierw porównaj zapisy z Archiwum i aktualną rezerwacją."
                       ),
                       reservation_comparison=_reservation_comparison(
                           order_id, code, totals, canonical.get(code)),
                       **({"warehouse_item_id": code} if code in canonical or code in raw else {}))


def _check_material_dispatch_units(snap, path, orders, cards, raw, *, sources_complete):
    report = snap.report
    area = "dispatches"
    payload = snap.read(area, path, (list, dict), required=False)
    if payload is None and snap.signatures.get(path) is None and area not in report.incomplete:
        # Brak aktywnego pliku i brak źródeł, które WM mógłby migrować.
        legacy = snap.read(area, path.parent.parent / path.name, (list, dict), required=False)
        if legacy is not None:
            payload = legacy
        elif area not in report.incomplete:
            report.checked[area] += 1
            return
    if payload is None:
        return
    from dyspozycje_store import parse_dispatch_payload

    try:
        _, _, payload = parse_dispatch_payload(payload)
    except (ValueError, TypeError):
        report.add(area, "error", "INVALID_JSON", path.name,
                   "Nieprawidłowa lista lub rekord dyspozycji. Nie zmieniono pliku.")
        report.incomplete.add(area)
        return
    report.checked[area] += 1
    if not sources_complete:
        report.add(area, "unchecked", "DISPATCH_SOURCES_UNCHECKED", path.name,
                   "Niepełne źródła zleceń lub kartotek. Nie potwierdzono jednostek wszystkich dyspozycji.")
    for row in payload:
        target = material_dispatch_target(row)
        if not target:
            continue
        order_id, code = target
        plans = orders.get(order_id, {}).get("zapotrzebowanie_surowce")
        requirement = plans.get(code) if isinstance(plans, dict) else None
        card = cards.get(code)
        if not isinstance(requirement, dict) or not isinstance(card, dict):
            continue
        required_qty = _number(requirement.get("ilosc"))
        if required_qty is None or required_qty <= 0:
            continue
        report.checked[area] += 1
        issue = material_dispatch_unit_issue(requirement.get("jednostka"), card.get("jednostka"),
                                             raw.get(code, {}).get("jednostka"))
        if issue:
            report.add(area, "warning", "DISPATCH_UNIT", _text(row.get("id")) or f"{order_id} / {code}",
                       f"{order_id} / {code}: {issue} Nie można automatycznie zamknąć dyspozycji.",
                       order_id=order_id, material_id=code)


def scan(data_dir, *, peer_data_dir=None, warehouse_path=None,
         raw_path=None, semi_path=None):
    """Scan saved production data only; no files are created or renamed."""
    report = Report()
    data = Path(data_dir).resolve()
    expected_warehouse = data / "magazyn" / "magazyn.json"
    if (not data.is_dir() or peer_data_dir is None or warehouse_path is None):
        report.add("sources", "unchecked", "ROOT_UNKNOWN", "",
                   "Nie można potwierdzić wspólnego katalogu danych WM/WMM.")
        return report.result()
    report.checked["sources"] += 1
    if (Path(peer_data_dir).resolve() != data
            or Path(warehouse_path).resolve() != expected_warehouse.resolve()
            or (raw_path is not None and Path(raw_path).resolve() !=
                (expected_warehouse.parent / "surowce.json").resolve())
            or (semi_path is not None and Path(semi_path).resolve() !=
                (expected_warehouse.parent / "polprodukty.json").resolve())):
        report.add("sources", "error", "ROOT_MISMATCH", "",
                   "WM, WMM lub Magazyn wskazują różne źródła danych. "
                   "Pozostałe kontrole pominięto.")
        return report.result()

    snap = Snapshot(report)
    orders = {}
    folder = data / "zlecenia"
    orders_complete = folder.is_dir()
    try:
        paths = _order_files(folder)
    except OSError:
        paths, orders_complete = [], False
    if not orders_complete:
        report.add("orders", "unchecked", "ORDERS_MISSING", "",
                   "Brak dostępu do katalogu zleceń.")
    else:
        report.checked["orders"] += 1
        report.checked["batches"] += 1
    for path in paths:
        order = snap.read("orders", path, dict)
        if order is None:
            orders_complete = False
            continue
        order_id = _text(order.get("id")) or path.stem
        if order_id != path.stem or order_id in orders:
            report.add("orders", "error", "ORDER_ID", path.name,
                       "ID zlecenia nie odpowiada plikowi lub jest powtórzone.")
            orders_complete = False
        orders[order_id] = order
        _check_order(report, order_id, order)
    if not orders_complete:
        report.incomplete.update({"orders", "batches"})

    mag = expected_warehouse.parent
    raw, raw_complete = _read_catalog(snap, mag / "surowce.json")
    semis, semi_definitions_only, semis_complete = _read_semis(snap, data, mag / "polprodukty.json")
    canonical_data = snap.read("stock", expected_warehouse, dict)
    states = snap.read("stock", mag / "stany.json", dict)
    history = snap.read("reservations", mag / "magazyn_history.json", list)
    if canonical_data is not None:
        canonical_data = canonical_data.get("pozycje", canonical_data.get("items"))
        if not isinstance(canonical_data, dict):
            report.add("stock", "error", "CARD_SCHEMA", "magazyn.json",
                       "Brak prawidłowej kartoteki pozycji.")
            canonical_data = None
    before_canonical = len(report.items)
    canonical = _catalog(report, canonical_data or {}, "magazyn.json")
    canonical_complete = canonical_data is not None and len(report.items) == before_canonical
    cards_complete = raw_complete and semis_complete and canonical_complete
    if cards_complete and states is not None:
        report.checked["stock"] += 1
    cards = _check_stock(report, canonical, raw, semis, states or {}, semi_definitions_only)
    if not cards_complete or states is None:
        report.incomplete.add("stock")
    if raw_complete:
        report.checked["duplicates"] += len(raw) + 1
        for hint, a, _, b, _, reason in material_suggestions(raw.items()):
            if hint == "Możliwy duplikat":
                report.add("duplicates", "warning", "POSSIBLE_DUPLICATE",
                           f"{a} / {b}", reason)
    else:
        report.add("duplicates", "unchecked", "CATALOG_UNCHECKED", "",
                   "Niepełna kartoteka surowców.")
    _check_reservations(report, orders, cards, raw, history, canonical=canonical,
                        orders_complete=orders_complete,
                        cards_complete=cards_complete)
    _check_material_dispatch_units(
        snap, data / "dyspozycje" / "dyspozycje.json", orders, cards, raw,
        sources_complete=orders_complete and canonical_complete and raw_complete,
    )
    try:
        stable = snap.stable() and paths == _order_files(folder)
    except OSError:
        stable = False
    if not stable:
        # Never publish apparent corruption from a concurrent write.
        report = Report()
        report.add("sources", "unchecked", "DATA_CHANGED", "",
                   "Dane zmieniły się podczas skanowania. Uruchom je ponownie.")
    return report.result()


def scan_runtime():
    """Use the same runtime roots as the real WM and WMM modules."""
    import logika_magazyn as warehouse
    import zlecenia_logika as orders
    from services import wmm_api

    try:
        return scan(orders._data_dir(), peer_data_dir=wmm_api._data_dir(),
                    warehouse_path=warehouse._warehouse_path(),
                    raw_path=warehouse._surowce_path(),
                    semi_path=warehouse._polprodukty_path())
    except (OSError, RuntimeError, ValueError):
        report = Report()
        report.add("sources", "unchecked", "ROOT_UNKNOWN", "",
                   "Nie można potwierdzić źródeł danych WM/WMM.")
        return report.result()
