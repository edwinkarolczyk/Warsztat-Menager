# WM-VERSION: 0.1
# Plik: planista_print_history.py
# version: 1.0
"""Historia poleceń drukowania kart Planisty w aktywnych danych WM.

Stan 'Wysłano' nie potwierdza fizycznego wyjścia papieru z drukarki.
Dla zleceń starszych niż rejestr zachowujemy 'Brak informacji'.
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

from config_manager import ConfigManager
from machine_file_guard import file_write_lock


PRINT_UNKNOWN = "Brak informacji"
PRINT_NEW = "Nie drukowano"
PRINT_PENDING = "W kolejce"
PRINT_UNCONFIRMED = "Nie potwierdzono wysłania"
PRINT_PENDING_TIMEOUT = timedelta(minutes=15)
PRINT_SENT = "Wysłano"
PRINT_CHANGED = "Zmieniono"
PRINT_ERROR = "Błąd"

PRINT_STATES = (
    PRINT_UNKNOWN, PRINT_NEW, PRINT_PENDING, PRINT_UNCONFIRMED,
    PRINT_SENT, PRINT_CHANGED, PRINT_ERROR,
)
_FINGERPRINT_FIELDS = (
    "id", "zlec_wew", "produkt", "ilosc", "wykonano", "termin",
    "version", "rzaz_mm", "uwagi", "zezwol_nadprodukcja",
    "plan_polprodukty", "zapotrzebowanie_surowce",
    "rezerwacje_surowce", "braki",
)


def print_history_path() -> Path:
    return Path(ConfigManager().path_data()) / "planista" / "zlecenia_wydruki.json"


def order_print_fingerprint(order: dict) -> str:
    """Odcisk danych widocznych na karcie, niezależny od historii wydruków."""
    view = {field: order.get(field) for field in _FINGERPRINT_FIELDS}
    if order.get("rewizja_planu"):
        view["rewizja_planu"] = order["rewizja_planu"]
    # Bez podziału zachowujemy odcisk dotychczasowych wydruków.
    if order.get("partie"):
        view["partie"] = order["partie"]
        view["zakres_planu_partii"] = order.get("pozostalo")
        view["wydruk_partii_format"] = 5
    payload = json.dumps(view, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# Only in an in-memory render snapshot; never written to an order file.
A4_DIAGRAMS_SNAPSHOT = "__wm_a4_diagrams"
_A4_PART_CONTENT_FIELDS = (
    "postep_operacji_partii", "postep_operacji_polproduktow",
    "wykonano_polprodukty", "polprodukty_z_magazynu_baza", "korekty_polproduktow",
    "lokalny_sklad",
)


def _a4_diagrams_enabled() -> bool:
    from planista_order_parts import part_diagrams_enabled
    return part_diagrams_enabled(ConfigManager())


def snapshot_a4_cards(orders):
    """Freeze the order payload and the shared render setting for one print job."""
    diagrams = _a4_diagrams_enabled()
    return [dict(deepcopy(order), **{A4_DIAGRAMS_SNAPSHOT: diagrams}) for order in orders]


def a4_content_fingerprint(order: dict, *, diagrams=None) -> str:
    """Compare visible order content/settings rather than delivery time or log fields."""
    from planista_order_parts import saved_parts

    if diagrams is None:
        diagrams = order.get(A4_DIAGRAMS_SNAPSHOT)
        if diagrams is None:
            diagrams = _a4_diagrams_enabled()
    view = {
        "zamowienie": order_print_fingerprint(order),
        "rysunki": bool(diagrams) and not (order.get("partie") and not saved_parts(order)),
        "nazwa_produktu": str(order.get("produkt_nazwa") or order.get("nazwa_produktu") or "").strip(),
        "kod_produktu": str(order.get("produkt") or order.get("product_code") or "").strip(),
    }
    # Operation checkmarks/amounts are rendered on part sheets only.
    if saved_parts(order):
        view["postep_partii"] = {field: order.get(field) or {} for field in _A4_PART_CONTENT_FIELDS}
    payload = json.dumps(view, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@contextmanager
def _check_a4_cards(orders, *, source):
    """Ensure queued cards match the latest saved data; share locks with revisions."""
    import zlecenia_logika as ZL

    with ExitStack() as locks:
        if source != "Excel przed akceptacją":
            diagrams = _a4_diagrams_enabled()
            for order in sorted(orders, key=lambda row: str(row["id"])):
                key = str(order["id"]).strip()
                if A4_DIAGRAMS_SNAPSHOT in order and order[A4_DIAGRAMS_SNAPSHOT] != diagrams:
                    raise ValueError("Ustawienie rysunków rozkroju zmieniło się. Przygotuj kartę A4 ponownie.")
                if not key.isascii() or not key.isdigit():
                    continue
                opath = ZL._order_path(key)
                if opath.is_file():
                    locks.enter_context(file_write_lock(opath, label="treści drukowanego zlecenia"))
                    saved = ZL._read_json(opath)
                    if saved.get("rewizja_planu") != order.get("rewizja_planu"):
                        raise ValueError(f"{key}: zmieniła się rewizja karty. Odśwież i przygotuj PDF ponownie.")
                    if a4_content_fingerprint(saved, diagrams=diagrams) != a4_content_fingerprint(order, diagrams=diagrams):
                        raise ValueError(f"{key}: zmieniła się treść karty A4. Odśwież i przygotuj PDF ponownie.")
        yield


@contextmanager
def verified_a4_dispatch(orders, *, source):
    """Trzymaj blokady zleceń od końcowej kontroli do przekazania zadania."""
    with _check_a4_cards(orders, source=source):
        yield


def recheck_a4_cards(orders, *, source):
    """Also reject an obsolete card if a save happened during PDF/HTML generation."""
    with _check_a4_cards(orders, source=source):
        pass


def _load(path: Path) -> dict:
    if not path.is_file():
        return {"schema": 1, "legacy_ids": [], "orders": {}}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Nie można odczytać historii wydruków: {exc}") from exc
    if (
        not isinstance(value, dict)
        or value.get("schema") != 1
        or not isinstance(value.get("legacy_ids"), list)
        or not isinstance(value.get("orders"), dict)
    ):
        raise RuntimeError("Nieprawidłowy format historii wydruków.")
    return value


def load_print_history() -> dict:
    return _load(print_history_path())


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def ensure_print_registry(orders: list[dict]) -> dict:
    """Pierwsze uruchomienie: oznacz wcześniejsze zlecenia jako historyczne."""
    path = print_history_path()
    if path.exists():
        return _load(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with file_write_lock(path, label="historii wydruków zleceń"):
        if path.exists():
            return _load(path)
        data = _load(path)
        data["legacy_ids"] = sorted({
            str(order.get("id") or "").strip()
            for order in orders if isinstance(order, dict) and order.get("id")
        })
        _save(path, data)
        return data


def record_print_event(
    order: dict, state: str, *, user: str = "system",
    source: str = "Planista", details: str = "",
) -> dict:
    """Zapisz jedno zdarzenie pod blokadą, bez nadpisywania starej historii."""
    if state not in {PRINT_PENDING, PRINT_SENT, PRINT_ERROR}:
        raise ValueError(f"Nieprawidłowy status wydruku: {state}")
    order_id = str(order.get("id") or "").strip()
    if not order_id:
        raise ValueError("Brak numeru zlecenia do rejestracji wydruku.")

    path = print_history_path()
    if not path.exists():
        # Automat może drukować zanim brygadzista otworzy widok zleceń.
        import zlecenia_logika as ZL
        ensure_print_registry(ZL.list_zlecenia())

    with file_write_lock(path, label="historii wydruków zleceń"):
        data = _load(path)
        # Przed zaakceptowaniem Excela numer zewnętrzny nie jest numerem
        # warsztatowym. Nie może oznaczyć przypadkowego zlecenia jako wysłane.
        record_id = (
            f"excel:{order_id}" if source == "Excel przed akceptacją"
            else order_id
        )
        events = data["orders"].setdefault(record_id, [])
        if not isinstance(events, list):
            raise RuntimeError(f"Historia wydruków zlecenia {order_id} jest uszkodzona.")
        event = {
            "czas": datetime.now().astimezone().isoformat(timespec="seconds"),
            "stan": state,
            "uzytkownik": str(user or "system"),
            "zrodlo": str(source or "Planista"),
            "wersja": order_print_fingerprint(order),
            "wersja_karty_a4": a4_content_fingerprint(order),
            "szczegoly": str(details or ""),
        }
        events.append(event)
        _save(path, data)
        return event


def _event_state(event: dict, *, now=None) -> str:
    state = event.get("stan")
    if state == PRINT_PENDING:
        try:
            when = datetime.fromisoformat(str(event.get("czas") or "").replace("Z", "+00:00"))
            age = ((now or datetime.now(timezone.utc)).astimezone(timezone.utc)
                   - when.astimezone(timezone.utc))
        except (ValueError, OverflowError, OSError):
            return PRINT_UNCONFIRMED
        if age >= PRINT_PENDING_TIMEOUT:
            return PRINT_UNCONFIRMED
    return state


def _attempt_key(order: dict, source: str) -> str:
    oid = str(order.get("id") or "").strip()
    if not oid:
        raise ValueError("Brak numeru zlecenia do rejestracji wydruku.")
    return f"excel:{oid}" if source == "Excel przed akceptacją" else oid


def _attempt_event(order, state, *, user, source, details, token):
    return {
        "czas": datetime.now().astimezone().isoformat(timespec="seconds"),
        "stan": state, "uzytkownik": str(user or "system"),
        "zrodlo": str(source or "Planista"), "wersja": order_print_fingerprint(order),
        "wersja_karty_a4": a4_content_fingerprint(order),
        "szczegoly": str(details or ""), "proba": token,
    }


def begin_print_attempts(orders, *, user, source, confirmed_retry_ids=()) -> str:
    """Atomowo zarejestruj całą paczkę. Nie ponawiaj niepewnego wydruku w tle."""
    rows = list(orders)
    keys = [_attempt_key(order, source) for order in rows]
    if not keys or len(set(keys)) != len(keys):
        raise ValueError("Brak zleceń lub powtórzone numery w zlecaniu wydruku.")
    confirmed = set(map(str, confirmed_retry_ids))
    token = uuid4().hex
    path = print_history_path()
    if not path.exists():
        from zlecenia_logika import list_zlecenia
        ensure_print_registry(list_zlecenia())
    # Ta sama kolejność blokad co przy rewizji: zlecenie, potem historia.
    with _check_a4_cards(rows, source=source):
        with file_write_lock(path, label="historii wydruków zleceń"):
            data = _load(path)
            for key in keys:
                events = data["orders"].setdefault(key, [])
                if not isinstance(events, list):
                    raise RuntimeError(f"Historia wydruków {key} jest uszkodzona.")
                if not events:
                    continue
                state = _event_state(events[-1])
                if state == PRINT_PENDING:
                    raise RuntimeError(f"{key}: trwa poprzednia próba wysłania. Nie wysłano ponownie.")
                if state == PRINT_UNCONFIRMED and key not in confirmed:
                    raise RuntimeError(
                        f"{key}: nie potwierdzono wysłania. "
                        "Sprawdź drukarkę i kolejkę Windows; ponów ręcznie."
                    )
            for order, key in zip(rows, keys):
                data["orders"][key].append(_attempt_event(
                    order, PRINT_PENDING, user=user, source=source, details="", token=token,
                ))
            _save(path, data)
    return token


def finish_print_attempts(orders, state, *, user, source, details="", token):
    """Nie nadpisuj wyniku nowszej próby, jeśli spóźnił się poprzedni proces."""
    if state not in {PRINT_SENT, PRINT_ERROR}:
        raise ValueError("Nieprawidłowy wynik próby wysłania.")
    path = print_history_path()
    with file_write_lock(path, label="historii wydruków zleceń"):
        data = _load(path)
        changed = False
        for order in orders:
            events = data["orders"].get(_attempt_key(order, source))
            if not events or events[-1].get("proba") != token or events[-1].get("stan") != PRINT_PENDING:
                continue
            event = _attempt_event(
                order, state, user=user, source=source, details=details, token=token,
            )
            # Result describes what was queued, never a later control/config state.
            for field in ("wersja", "wersja_karty_a4"):
                if field in events[-1]:
                    event[field] = events[-1][field]
            events.append(event)
            changed = True
        if changed:
            _save(path, data)


def print_status(order: dict, registry: dict | None = None, *, now=None) -> str:
    data = registry if registry is not None else load_print_history()
    oid = str(order.get("id") or "").strip()
    events = data.get("orders", {}).get(oid) or []
    if not events:
        return PRINT_UNKNOWN if oid in data.get("legacy_ids", []) else PRINT_NEW
    last = events[-1]
    state = _event_state(last, now=now)
    if state == PRINT_SENT:
        recorded = last.get("wersja_karty_a4")
        fresh = a4_content_fingerprint(order) if recorded else order_print_fingerprint(order)
        if (recorded or last.get("wersja")) != fresh:
            return PRINT_CHANGED
    if state in {PRINT_SENT, PRINT_PENDING, PRINT_UNCONFIRMED, PRINT_ERROR}:
        return state
    return PRINT_UNKNOWN


def print_events(order_id: str, registry: dict | None = None) -> list[dict]:
    data = registry if registry is not None else load_print_history()
    return list(data.get("orders", {}).get(str(order_id or ""), []) or [])
