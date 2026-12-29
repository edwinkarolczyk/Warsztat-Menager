# version: 1.3
# Zmiany 1.3:
# - Zapis Dyspozycji jest atomowy i chroniony wspólną blokadą WM/WMM.
# - Operacje modyfikujące obejmują blokadą cały cykl odczyt -> zmiana -> zapis.
# Zmiany 1.2:
# - Przy rozpoczęciu Dyspozycji zapisywany jest wykonawca i czas rozpoczęcia.
# - Przypisanie pozostaje bez zmian; wykonawca jest osobnym polem rekordu.
# Zmiany 1.1:
# - Dodano kontrolowane przejścia statusów Nowa -> W toku -> Wstrzymana/Zamknięta.
# - Każda zmiana statusu zapisuje użytkownika i czas w meta.historia_statusow.
# - Zamknięcie korzysta ze wspólnego mechanizmu zmiany statusu.
# -*- coding: utf-8 -*-
"""Wspólny store dla modułu Dyspozycje.

Cel:
- jedno źródło danych dla dyspozycji z modułów:
  narzędzia / maszyny / magazyn / zamówienia
- brak GUI w tym etapie
- bez ingerencji w stare moduły; tylko fundament pod dalsze spięcie
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import uuid
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any

from machine_file_guard import file_write_lock

try:
    from config_manager import ConfigManager
except Exception:  # pragma: no cover
    ConfigManager = None  # type: ignore

try:
    from core import root_paths as wm_root_paths
except Exception:  # pragma: no cover
    wm_root_paths = None  # type: ignore


_DYSP_DEBUG_STORE = False


DISP_FILE_NAME = "dyspozycje.json"
DISP_DIR_NAME = "dyspozycje"
DISP_ALLOWED_TYPES = {
    "narzedzie",
    "maszyna",
    "magazyn",
    "zamowienie",
    "zlecenie_wykonania",
    "zlecenie_ogolne",
}
DISP_TYPE_ALIASES = {
    "zamowienie": "zlecenie_wykonania",
}
DISP_ALLOWED_STATUSES = {"nowa", "w_toku", "wstrzymana", "zamknieta"}
DISP_ALLOWED_PRIORITIES = {"niski", "normalny", "wysoki", "krytyczny"}


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _runtime_cfg_manager():
    try:
        start_mod = sys.modules.get("start")
        if start_mod is not None:
            mgr = getattr(start_mod, "CONFIG_MANAGER", None)
            if mgr is not None:
                if _DYSP_DEBUG_STORE:
                    try:
                        print(
                            "[WM-DBG][DYSP][STORE] "
                            "runtime manager=start.CONFIG_MANAGER "
                            f"{type(mgr).__name__}"
                        )
                    except Exception:
                        pass
                return mgr
    except Exception:
        pass
    if ConfigManager is not None:
        try:
            mgr = ConfigManager()
            if _DYSP_DEBUG_STORE:
                try:
                    print(
                        "[WM-DBG][DYSP][STORE] runtime manager=ConfigManager() "
                        f"{type(mgr).__name__}"
                    )
                except Exception:
                    pass
            return mgr
        except Exception:
            pass
    return None


def _data_root() -> Path:
    mgr = _runtime_cfg_manager()
    if mgr is not None:
        try:
            path = Path(mgr.path_data())
            if _DYSP_DEBUG_STORE:
                try:
                    print(f"[WM-DBG][DYSP][STORE] data_root={path}")
                except Exception:
                    pass
            return path
        except Exception:
            pass
    return Path("data")


def _anchor_root() -> Path:
    mgr = _runtime_cfg_manager()
    if mgr is not None:
        for method_name in ("path_anchor", "path_root"):
            method = getattr(mgr, method_name, None)
            if not callable(method):
                continue
            try:
                path = Path(method())
                if _DYSP_DEBUG_STORE:
                    try:
                        print(f"[WM-DBG][DYSP][STORE] anchor_root={path}")
                    except Exception:
                        pass
                return path
            except Exception:
                continue
    return Path.cwd()


def _legacy_dyspozycje_path() -> Path:
    return _data_root() / DISP_FILE_NAME


def _legacy_root_dyspozycje_path() -> Path:
    return _anchor_root() / DISP_DIR_NAME / DISP_FILE_NAME


def _active_dyspozycje_path() -> Path:
    if wm_root_paths is not None:
        try:
            return wm_root_paths.path_dyspozycje()
        except Exception:
            pass
    return _data_root() / DISP_DIR_NAME / DISP_FILE_NAME


def _migrate_legacy_if_needed(target: Path) -> None:
    if target.exists():
        return
    for legacy in (_legacy_root_dyspozycje_path(), _legacy_dyspozycje_path()):
        if legacy.resolve() == target.resolve():
            continue
        try:
            legacy.stat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise DispatchStorageError(legacy) from exc
        with file_write_lock(target, label="Dyspozycji"):
            if not target.exists():
                # Nie inicjuj pustej listy, jeśli starszego pliku nie można odczytać.
                _dispatch_snapshot(legacy, required=True)
                temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
                try:
                    shutil.copyfile(legacy, temp)
                    _dispatch_snapshot(temp, required=True)
                    os.replace(temp, target)
                except (OSError, DispatchStorageError) as exc:
                    raise DispatchStorageError(legacy) from exc
                finally:
                    try:
                        temp.unlink(missing_ok=True)
                    except OSError:
                        pass
        return


def get_dyspozycje_path() -> Path:
    path = _active_dyspozycje_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _migrate_legacy_if_needed(path)
    except OSError as exc:
        raise DispatchStorageError(path) from exc
    if _DYSP_DEBUG_STORE:
        try:
            print(f"[WM-DBG][DYSP][STORE] dyspozycje_path={path}")
        except Exception:
            pass
    return path


def _default_payload() -> dict[str, Any]:
    return {
        "version": 1,
        "items": [],
    }


def _normalize_type(value: Any) -> str:
    raw = str(value or "").strip().lower()
    raw = DISP_TYPE_ALIASES.get(raw, raw)
    return raw if raw in DISP_ALLOWED_TYPES else "narzedzie"


def _normalize_status(value: Any) -> str:
    raw = str(value or "").strip().lower()
    return raw if raw in DISP_ALLOWED_STATUSES else "nowa"


def _normalize_priority(value: Any) -> str:
    raw = str(value or "").strip().lower()
    return raw if raw in DISP_ALLOWED_PRIORITIES else "normalny"


def _normalize_login(value: Any) -> str:
    return str(value or "").strip()


def _normalize_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value or "").strip().lower()
    return text in {"1", "true", "tak", "yes"}


def make_dyspozycja(
    *,
    typ_dyspozycji: str,
    tytul: str,
    opis: str = "",
    autor: str = "",
    przypisane_do: str = "",
    dla_wszystkich: bool = False,
    termin: str = "",
    priorytet: str = "normalny",
    modul_zrodlowy: str = "",
    obiekt_id: str = "",
    status: str = "nowa",
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Tworzy nowy rekord dyspozycji w jednym wspólnym modelu danych."""

    record = {
        "id": f"DYSP-{uuid.uuid4().hex[:10].upper()}",
        "typ_dyspozycji": _normalize_type(typ_dyspozycji),
        "tytul": str(tytul or "").strip(),
        "opis": str(opis or "").strip(),
        "status": _normalize_status(status),
        "priorytet": _normalize_priority(priorytet),
        "termin": str(termin or "").strip(),
        "autor": _normalize_login(autor),
        "przypisane_do": _normalize_login(przypisane_do),
        "dla_wszystkich": _normalize_bool(dla_wszystkich),
        "modul_zrodlowy": str(modul_zrodlowy or "").strip().lower(),
        "obiekt_id": str(obiekt_id or "").strip(),
        "utworzono": _now_iso(),
        "wykonuje": "",
        "rozpoczal_at": "",
        "wykonano": "",
        "zamknieto_at": "",
        "zamkniete_przez": "",
        "uwagi": "",
        "meta": dict(meta or {}),
    }
    return normalize_dyspozycja(record)


def normalize_dyspozycja(item: dict[str, Any] | None) -> dict[str, Any]:
    src = dict(item or {})
    normalized = {
        "id": str(src.get("id") or f"DYSP-{uuid.uuid4().hex[:10].upper()}").strip(),
        "typ_dyspozycji": _normalize_type(src.get("typ_dyspozycji")),
        "tytul": str(src.get("tytul") or "").strip(),
        "opis": str(src.get("opis") or "").strip(),
        "status": _normalize_status(src.get("status")),
        "priorytet": _normalize_priority(src.get("priorytet")),
        "termin": str(src.get("termin") or "").strip(),
        "autor": _normalize_login(src.get("autor")),
        "przypisane_do": _normalize_login(src.get("przypisane_do")),
        "dla_wszystkich": _normalize_bool(src.get("dla_wszystkich")),
        "modul_zrodlowy": str(src.get("modul_zrodlowy") or "").strip().lower(),
        "obiekt_id": str(src.get("obiekt_id") or "").strip(),
        "utworzono": str(src.get("utworzono") or _now_iso()).strip(),
        "wykonuje": _normalize_login(src.get("wykonuje")),
        "rozpoczal_at": str(src.get("rozpoczal_at") or "").strip(),
        "wykonano": str(src.get("wykonano") or "").strip(),
        "zamknieto_at": str(src.get("zamknieto_at") or "").strip(),
        "zamkniete_przez": _normalize_login(src.get("zamkniete_przez")),
        "uwagi": str(src.get("uwagi") or "").strip(),
        "meta": dict(src.get("meta") or {}),
    }
    return normalized


class DispatchStorageError(RuntimeError, ValueError):
    """Nie można bezpiecznie odczytać i zmienić istniejącego pliku."""

    user_message = ("Nie można odczytać pliku Dyspozycji. Zapis zablokowany; "
                    "istniejącego pliku nie nadpisano. Sprawdź plik w WM Diagnostics i zweryfikuj kopię zapasową.")

    def __init__(self, path):
        self.path = path
        super().__init__(self.user_message)


def _unique_json_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Powtórzony klucz w pliku dyspozycji.")
        result[key] = value
    return result


def _dispatch_snapshot(path: Path, *, required=False):
    """Wczytaj oryginalną strukturę i widok znormalizowany bez zapisu."""
    try:
        try:
            with path.open("r", encoding="utf-8-sig") as handle:
                raw = json.load(handle, object_pairs_hook=_unique_json_keys)
        except FileNotFoundError:
            if required or path.is_symlink():
                raise
            raw = _default_payload()
        return parse_dispatch_payload(raw)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise DispatchStorageError(path) from exc


def parse_dispatch_payload(raw):
    """Rozpoznaj starszą listę i bieżący format bez zapisu (także dla Diagnostics)."""
    payload = raw if isinstance(raw, dict) else _default_payload()
    rows = raw.get("items") if isinstance(raw, dict) else raw
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Nieprawidłowa lista dyspozycji.")
    ids = set()
    normalized = []
    for row in rows:
        key = row.get("id")
        meta = row.get("meta")
        if (not isinstance(key, (str, int)) or isinstance(key, bool)
                or not str(key).strip() or str(key).strip() in ids
                or (meta is not None and not isinstance(meta, dict))):
            raise ValueError("Nieprawidłowy lub powtórzony rekord dyspozycji.")
        ids.add(str(key).strip())
        normalized.append(normalize_dyspozycja(row))
    return payload, rows, normalized

def load_dyspozycje(*, strict=False) -> list[dict[str, Any]]:
    try:
        return _dispatch_snapshot(get_dyspozycje_path())[2]
    except DispatchStorageError:
        if strict:
            raise
        # Historyczni czytelnicy bez interfejsu nadal mogą nie wyświetlić
        # listy. Ścieżki zapisujące nigdy nie używają tego fallbacku.
        return []


def validate_dyspozycje_for_write() -> None:
    load_dyspozycje(strict=True)


def _write_rows(path, payload, rows):
    return _replace_payload(path, {**payload, "items": rows})


def _replace_payload(path: Path, payload: dict[str, Any]) -> Path:
    temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temp_path.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(temp_path, path)
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
    return path


def save_dyspozycje(items: list[dict[str, Any]]) -> Path:
    path = get_dyspozycje_path()
    with file_write_lock(path, label="Dyspozycji"):
        payload, _, _ = _dispatch_snapshot(path)
        normalized = [{**item, **normalize_dyspozycja(item)} for item in items]
        if len({item["id"] for item in normalized}) != len(normalized):
            raise ValueError("Identyfikatory dyspozycji nie są unikalne.")
        return _write_rows(path, payload, normalized)


def add_dyspozycja(item: dict[str, Any]) -> dict[str, Any]:
    path = get_dyspozycje_path()
    record = normalize_dyspozycja(item)
    from dyspozycje_exact_source import source_key

    with file_write_lock(path, label="Dyspozycji"):
        payload, rows, items = _dispatch_snapshot(path)
        key = source_key(record)
        if key is not None:
            existing = next((row for row in items if source_key(row) == key), None)
            if existing is not None:
                return deepcopy(existing)
        if any(row["id"] == record["id"] for row in items):
            raise ValueError("Identyfikator dyspozycji już istnieje.")
        _write_rows(path, payload, [*rows, record])
    return deepcopy(record)


class DispatchBatchConflict(ValueError):
    """Przynajmniej jedno powiązanie ma już dyspozycję."""


def add_dyspozycje_batch(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Zapisz wszystkie nowe dyspozycje na raz albo żadnej."""
    from dyspozycje_exact_source import source_key

    if not records:
        return []
    path = get_dyspozycje_path()
    pending = [normalize_dyspozycja(record) for record in records]
    with file_write_lock(path, label="Dyspozycji"):
        payload, items_raw, items = _dispatch_snapshot(path)
        by_source = {key: row for row in items if (key := source_key(row)) is not None}
        ids = {row["id"] for row in items}
        for record in pending:
            key = source_key(record)
            if key is not None and key in by_source:
                raise DispatchBatchConflict(
                    f'{record["tytul"]}: wpis ma już dyspozycję {by_source[key]["id"]}.'
                )
            if record["id"] in ids:
                raise ValueError("Identyfikatory nowych dyspozycji nie są unikalne.")
            ids.add(record["id"])
            if key is not None:
                by_source[key] = record
        _write_rows(path, payload, [*items_raw, *pending])
    return deepcopy(pending)


def sync_order_material_shortages(order_id, shortages, *, actor, fresh_plan=False, suspend_missing=False):
    """Jedna dyspozycja na zlecenie i surowiec; zapis wraz z historią pod blokadą."""
    path = get_dyspozycje_path()
    with file_write_lock(path, label="Dyspozycji"):
        payload, rows, items = _dispatch_snapshot(path)
        matches = {}
        for idx, item in enumerate(items):
            meta = item["meta"]
            code = str(meta.get("surowiec") or "").strip()
            if (code and item["typ_dyspozycji"] == "magazyn" and item["modul_zrodlowy"] == "zlecenia"
                    and str(meta.get("zlecenie_id") or "").strip() == order_id
                    and item["obiekt_id"] == f"zlecenie:{order_id}:surowiec:{code}"):
                # Przy historycznym duplikacie nie otwieraj kolejnego wpisu obok aktywnego.
                previous = matches.get(code)
                if previous is None or (items[previous]["status"] == "zamknieta"
                                        and item["status"] != "zamknieta"):
                    matches[code] = idx

        result = []
        changed = False
        for code, update in shortages.items():
            idx = matches.get(code)
            if idx is None:
                new = make_dyspozycja(typ_dyspozycji="magazyn", autor=actor,
                    modul_zrodlowy="zlecenia", obiekt_id=f"zlecenie:{order_id}:surowiec:{code}", **update)
                rows.append(new)
                result.append(new)
                changed = True
                continue
            current = items[idx]
            status = current["status"]
            meta = dict(current["meta"])
            system_paused = (meta.get("brak_wygasl_automatycznie") is True
                or current["opis"] == f"Brak surowca dla zlecenia {order_id} już nie występuje.")
            if status == "zamknieta" or (status == "wstrzymana" and system_paused):
                if not fresh_plan:
                    continue
                note = "Brak pojawił się ponownie"
                event = {
                    "z": status, "na": "nowa", "kto": _normalize_login(actor),
                    "kiedy": _now_iso(), "powod": note,
                    "poprzednie_zamkniecie": {k: current[k] for k in (
                        "wykonano", "zamknieto_at", "zamkniete_przez", "uwagi")
                        if current.get(k)},
                }
                history = meta.get("historia_statusow")
                meta["historia_statusow"] = [*(history if isinstance(history, list) else []), event]
                # Nie ukrywaj nowego zgłoszenia; zachowaj poprzednie ukrycie w historii.
                event["poprzednie_ukrycie"] = {k: meta.pop(k) for k in (
                    "ukryta", "hidden", "ukryta_przez", "ukryta_at") if k in meta}
                meta.pop("brak_wygasl_automatycznie", None)
                current = {**current, "status": "nowa", "wykonuje": "", "rozpoczal_at": "",
                           "wykonano": "", "zamknieto_at": "", "zamkniete_przez": "", "uwagi": ""}
            merged = {**current, **update, "meta": {**meta, **update["meta"]}}
            if merged != items[idx]:
                rows[idx] = {**rows[idx], **merged}
                changed = True
            result.append(merged)

        if fresh_plan and suspend_missing:
            for code, idx in matches.items():
                current = items[idx]
                if code in shortages or current["status"] not in {"nowa", "w_toku"}:
                    continue
                meta = {**current["meta"], "brak_wygasl_automatycznie": True}
                history = meta.get("historia_statusow")
                meta["historia_statusow"] = [*(history if isinstance(history, list) else []), {
                    "z": current["status"], "na": "wstrzymana", "kto": _normalize_login(actor),
                    "kiedy": _now_iso(), "powod": "Brak nie występuje po przeliczeniu",
                }]
                rows[idx] = {**rows[idx], "status": "wstrzymana", "meta": meta,
                             "opis": f"Brak surowca dla zlecenia {order_id} już nie występuje."}
                changed = True
        if changed:
            _write_rows(path, payload, rows)
        return deepcopy(result)


def get_dyspozycja(dyspozycja_id: str) -> dict[str, Any] | None:
    needle = str(dyspozycja_id or "").strip()
    if not needle:
        return None
    for item in load_dyspozycje():
        if str(item.get("id") or "").strip() == needle:
            return deepcopy(item)
    return None


def update_dyspozycja(
    dyspozycja_id: str,
    updates: dict[str, Any],
) -> dict[str, Any] | None:
    needle = str(dyspozycja_id or "").strip()
    if not needle:
        return None

    path = get_dyspozycje_path()
    with file_write_lock(path, label="Dyspozycji"):
        payload, rows, items = _dispatch_snapshot(path)
        changed: dict[str, Any] | None = None
        for idx, item in enumerate(items):
            if str(item.get("id") or "").strip() != needle:
                continue
            merged = dict(item)
            merged.update(dict(updates or {}))
            merged["id"] = item["id"]
            normalized = normalize_dyspozycja(merged)
            rows[idx] = {**rows[idx], **normalized}
            changed = normalized
            break

        if changed is None:
            return None
        _write_rows(path, payload, rows)
        return deepcopy(changed)


def set_dyspozycja_status(
    dyspozycja_id: str,
    new_status: str,
    *,
    changed_by: str = "",
    uwagi: str = "",
    expected_status: str | None = None,
) -> dict[str, Any] | None:
    """Zmień status zgodnie z obiegiem i dopisz historię kto/kiedy."""

    target = str(new_status or "").strip().lower()
    if target not in DISP_ALLOWED_STATUSES:
        return None

    needle = str(dyspozycja_id or "").strip()
    if not needle:
        return None

    path = get_dyspozycje_path()
    with file_write_lock(path, label="Dyspozycji"):
        payload, rows, items = _dispatch_snapshot(path)
        item_index = next(
            (
                idx
                for idx, item in enumerate(items)
                if str(item.get("id") or "").strip() == needle
            ),
            None,
        )
        if item_index is None:
            return None

        current_item = items[item_index]
        current = _normalize_status(current_item.get("status"))
        if expected_status is not None and current != expected_status:
            return None
        if target == current:
            return deepcopy(current_item)

        allowed_transitions = {
            "nowa": {"w_toku"},
            "w_toku": {"wstrzymana", "zamknieta"},
            "wstrzymana": {"w_toku", "zamknieta"},
            "zamknieta": set(),
        }
        if target not in allowed_transitions.get(current, set()):
            return None

        now = _now_iso()
        who = _normalize_login(changed_by)
        meta = dict(current_item.get("meta") or {})
        history_raw = meta.get("historia_statusow")
        history = list(history_raw) if isinstance(history_raw, list) else []
        history.append(
            {
                "z": current,
                "na": target,
                "kto": who,
                "kiedy": now,
            }
        )
        meta["historia_statusow"] = history

        updates: dict[str, Any] = {
            "status": target,
            "meta": meta,
        }
        if current == "nowa" and target == "w_toku":
            updates["wykonuje"] = who
            updates["rozpoczal_at"] = now
        if target == "zamknieta":
            updates.update(
                {
                    "wykonano": now,
                    "zamknieto_at": now,
                    "zamkniete_przez": who,
                }
            )
            if str(uwagi or "").strip():
                updates["uwagi"] = str(uwagi).strip()

        merged = dict(current_item)
        merged.update(updates)
        changed = normalize_dyspozycja(merged)
        rows[item_index] = {**rows[item_index], **changed}
        _write_rows(path, payload, rows)
        return deepcopy(changed)


def close_dyspozycja(
    dyspozycja_id: str,
    *,
    uwagi: str = "",
    closed_by: str = "",
) -> dict[str, Any] | None:
    return set_dyspozycja_status(
        dyspozycja_id,
        "zamknieta",
        changed_by=closed_by,
        uwagi=uwagi,
    )


def delete_dyspozycja(dyspozycja_id: str) -> bool:
    needle = str(dyspozycja_id or "").strip()
    if not needle:
        return False

    path = get_dyspozycje_path()
    with file_write_lock(path, label="Dyspozycji"):
        payload, rows, items = _dispatch_snapshot(path)
        filtered = [
            raw
            for raw, item in zip(rows, items)
            if str(item.get("id") or "").strip() != needle
        ]
        if len(filtered) == len(items):
            return False
        _write_rows(path, payload, filtered)
        return True


def visible_for_login(login: str) -> list[dict[str, Any]]:
    login_norm = _normalize_login(login).lower()
    out: list[dict[str, Any]] = []
    for item in load_dyspozycje():
        assigned = _normalize_login(item.get("przypisane_do")).lower()
        if item.get("dla_wszystkich") is True:
            out.append(item)
            continue
        if login_norm and assigned == login_norm:
            out.append(item)
    return out


def assigned_to_login(login: str) -> list[dict[str, Any]]:
    login_norm = _normalize_login(login).lower()
    if not login_norm:
        return []
    out: list[dict[str, Any]] = []
    for item in load_dyspozycje():
        assigned = _normalize_login(item.get("przypisane_do")).lower()
        if assigned == login_norm:
            out.append(item)
    return out


def filter_dyspozycje(
    *,
    typ_dyspozycji: str | None = None,
    modul_zrodlowy: str | None = None,
    obiekt_id: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    items = load_dyspozycje()
    out: list[dict[str, Any]] = []
    for item in items:
        if typ_dyspozycji and str(item.get("typ_dyspozycji") or "") != str(typ_dyspozycji):
            continue
        if modul_zrodlowy and str(item.get("modul_zrodlowy") or "") != str(modul_zrodlowy):
            continue
        if obiekt_id and str(item.get("obiekt_id") or "") != str(obiekt_id):
            continue
        if status and str(item.get("status") or "") != str(status):
            continue
        out.append(item)
    return out


__all__ = [
    "DISP_ALLOWED_PRIORITIES",
    "DISP_ALLOWED_STATUSES",
    "DISP_ALLOWED_TYPES",
    "add_dyspozycja",
    "assigned_to_login",
    "close_dyspozycja",
    "delete_dyspozycja",
    "filter_dyspozycje",
    "get_dyspozycja",
    "get_dyspozycje_path",
    "load_dyspozycje",
    "make_dyspozycja",
    "normalize_dyspozycja",
    "save_dyspozycje",
    "set_dyspozycja_status",
    "update_dyspozycja",
    "visible_for_login",
]
