# Plik: logika_magazyn.py
# version: 1.0
# Zmiany 1.1.0:
# - Dodano słownik typów w meta.item_types (domyślnie: komponent/półprodukt/materiał)
# - API: get_item_types(), add_item_type(), remove_item_type()
# - Walidacja przy usuwaniu typu (nie usuwa, jeśli typ jest w użyciu)
# - Reszta 1.0.1 bez zmian

import json
import os
from datetime import datetime
from threading import RLock
import logging
import re

if not logging.getLogger().handlers:
    logging.basicConfig(
        level=logging.DEBUG if os.getenv("WM_DEBUG") else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )

from config_manager import ConfigManager
from core import root_paths as wm_root_paths
from magazyn_io import append_history
try:
    from tkinter import messagebox
except Exception:  # pragma: no cover - środowiska bez GUI
    messagebox = None
try:
    import fcntl

    def lock_file(f):
        fcntl.flock(f, fcntl.LOCK_EX)

    def unlock_file(f):
        fcntl.flock(f, fcntl.LOCK_UN)
except ImportError:  # pragma: no cover - Windows path
    try:
        import msvcrt

        def lock_file(f):
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)

        def unlock_file(f):
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
    except ImportError:
        try:
            import portalocker

            def lock_file(f):
                portalocker.lock(f, portalocker.LOCK_EX)

            def unlock_file(f):
                portalocker.unlock(f)
        except ImportError:
            import logging

            logging.warning(
                "Brak bibliotek blokowania plików; operacje mogą być niezabezpieczone"
            )

            def lock_file(_):  # pragma: no cover - brak blokady
                return None

            def unlock_file(_):  # pragma: no cover - brak blokady
                return None

try:
    import logger
    _log_info = getattr(logger, "log_akcja", lambda m: logging.info(m))
    _log_mag = getattr(
        logger, "log_magazyn", lambda a, d: logging.info(f"[MAGAZYN] {a}: {d}")
    )
except Exception:
    def _log_info(msg):
        logging.info(msg)

    def _log_mag(akcja, dane):
        logging.info(f"[MAGAZYN] {akcja}: {dane}")


_CFG = ConfigManager()


_DEFAULT_MAGAZYN_PATH = "data/magazyn/magazyn.json"
_DEFAULT_OLD_MAGAZYN_PATH = "data/magazyn.json"
_DEFAULT_SUROWCE_PATH = "data/magazyn/surowce.json"
_DEFAULT_POLPRODUKTY_PATH = "data/magazyn/polprodukty.json"
_DEFAULT_MATERIAL_SEQ_PATH = "data/magazyn/_seq_material.json"

MAGAZYN_PATH = _DEFAULT_MAGAZYN_PATH
OLD_MAGAZYN_PATH = _DEFAULT_OLD_MAGAZYN_PATH
"""Ścieżki do pliku magazynu (nowa i stara lokalizacja)."""

SUROWCE_PATH = _DEFAULT_SUROWCE_PATH
"""Ścieżka do pliku surowców magazynu."""

POLPRODUKTY_PATH = _DEFAULT_POLPRODUKTY_PATH
"""Ścieżka do pliku półproduktów magazynu."""

MATERIAL_SEQ_PATH = _DEFAULT_MATERIAL_SEQ_PATH
"""Ścieżka do licznika identyfikatorów materiałów."""


def _root_data_dir() -> str:
    """Zwraca aktywny katalog danych dla magazynu."""

    try:
        data_root = wm_root_paths.get_data_root()
        if data_root:
            return str(data_root)
    except Exception:
        pass

    try:
        data_root = _CFG.path_data()
        if data_root:
            return str(data_root)
    except Exception:
        pass

    env_data_root = os.environ.get("WM_DATA_ROOT")
    if env_data_root:
        return str(env_data_root)

    return "data"


def _mag_path(*parts: str) -> str:
    if MAGAZYN_PATH != _DEFAULT_MAGAZYN_PATH:
        return os.path.join(os.path.dirname(_warehouse_path()), *parts)
    return os.path.join(_root_data_dir(), "magazyn", *parts)


def _warehouse_path() -> str:
    if MAGAZYN_PATH != _DEFAULT_MAGAZYN_PATH:
        return MAGAZYN_PATH

    try:
        path = wm_root_paths.path_warehouse()
        if path:
            return str(path)
    except Exception:
        pass

    return _mag_path("magazyn.json")


def _legacy_warehouse_path() -> str:
    if OLD_MAGAZYN_PATH != _DEFAULT_OLD_MAGAZYN_PATH:
        return OLD_MAGAZYN_PATH
    return os.path.join(_root_data_dir(), "magazyn.json")


def _surowce_path() -> str:
    if SUROWCE_PATH != _DEFAULT_SUROWCE_PATH:
        return SUROWCE_PATH
    return _mag_path("surowce.json")


def _polprodukty_path() -> str:
    if POLPRODUKTY_PATH != _DEFAULT_POLPRODUKTY_PATH:
        return POLPRODUKTY_PATH
    return _mag_path("polprodukty.json")


def _material_seq_path() -> str:
    if MATERIAL_SEQ_PATH != _DEFAULT_MATERIAL_SEQ_PATH:
        return MATERIAL_SEQ_PATH
    return _mag_path("_seq_material.json")


def _migrate_legacy_path() -> None:
    """Przenosi stary plik magazynu do nowej lokalizacji, jeśli istnieje."""
    old_path = _legacy_warehouse_path()
    new_path = _warehouse_path()
    if os.path.exists(old_path) and not os.path.exists(new_path):
        os.makedirs(os.path.dirname(new_path), exist_ok=True)
        try:
            os.replace(old_path, new_path)
        except OSError:
            pass


_migrate_legacy_path()


def _safe_load(path, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        legacy_path = _legacy_warehouse_path()
        if path == _warehouse_path() and os.path.exists(legacy_path):
            return _safe_load(legacy_path, default)
        return default
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[WM-DBG][MAG] Nie można odczytać {path}: {exc}")
        return default


def _normalize_item(rec, typ):
    if not isinstance(rec, dict):
        return None, None
    iid = str(rec.get("id") or rec.get("kod") or "").strip()
    if not iid:
        return None, None
    item = rec.copy()
    item["id"] = iid
    item.setdefault("nazwa", iid)
    item.setdefault("jednostka", "")
    item.setdefault("stan", float(item.get("stan", item.get("ilosc", 0)) or 0))
    item["typ"] = typ
    return iid, item


def _merge_list_into(target: dict, source, typ: str) -> None:
    if not source:
        return
    if isinstance(source, dict):
        items = []
        for key, val in source.items():
            if isinstance(val, dict):
                rec = val.copy()
                rec.setdefault("id", key)
                items.append(rec)
        source = items
    for raw in source:
        iid, item = _normalize_item(raw, typ)
        if iid and iid not in target:
            target[iid] = item


_LOCK = RLock()

DEFAULT_ITEM_TYPES = ["komponent", "półprodukt", "materiał"]


def _magazyn_dir() -> str:
    """Zwraca katalog zawierający plik magazynu."""
    return os.path.dirname(_warehouse_path())


def _ensure_dirs():
    """Tworzy wymagane katalogi dla pliku magazynu."""
    os.makedirs(_magazyn_dir(), exist_ok=True)


def _history_path():
    return os.path.join(_magazyn_dir(), "magazyn_history.json")

def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def _default_magazyn():
    return {
        "wersja": "1.1.0",
        "items": {},
        "meta": {"updated": _now(), "item_types": list(DEFAULT_ITEM_TYPES)}
    }

def load_magazyn(include_external: bool = True):
    """Wczytuje stan magazynu, opcjonalnie dołączając surowce i półprodukty."""

    print(
        "[WM-DBG][MAG] Ładuję magazyn (z dołączeniem surowców/półproduktów = %s)."
        % include_external
    )

    magazyn_path = _warehouse_path()
    base = _safe_load(magazyn_path, {"pozycje": {}, "historia": []})
    if not isinstance(base, dict):
        base = {"pozycje": {}, "historia": []}

    pozycje = {}
    if isinstance(base.get("pozycje"), dict):
        pozycje.update(base["pozycje"])
    elif isinstance(base.get("items"), dict):
        pozycje.update(base["items"])
    historia = list(base.get("historia") or [])
    meta = base.get("meta") if isinstance(base.get("meta"), dict) else {}

    if include_external:
        _merge_list_into(pozycje, _safe_load(_surowce_path(), []), "surowiec")
        _merge_list_into(pozycje, _safe_load(_polprodukty_path(), []), "półprodukt")

    result = {"pozycje": pozycje, "historia": historia, "meta": meta}
    result["items"] = pozycje  # kompatybilność
    meta.setdefault("updated", _now())
    meta.setdefault("item_types", list(DEFAULT_ITEM_TYPES))
    order = meta.get("order")
    if not isinstance(order, list):
        order = list(pozycje.keys())
    else:
        order = [i for i in order if i in pozycje]
        for iid in pozycje:
            if iid not in order:
                order.append(iid)
    meta["order"] = order
    print(f"[WM-DBG][MAG] Załadowano {len(pozycje)} pozycji")
    return result

def save_magazyn(data):
    """Zapisuje magazyn na dysku.

    Operacja korzysta z blokady międzyprocesowej opartej na pliku
    ``.lock`` aby zserializować równoległe zapisy. Blokada jest zawsze
    zwalniana w bloku ``finally``.
    """
    _ensure_dirs()
    data.setdefault("meta", {})["updated"] = _now()
    # sanity: item_types zawsze lista
    if not isinstance(data["meta"].get("item_types"), list):
        data["meta"]["item_types"] = list(DEFAULT_ITEM_TYPES)
    # sanitize order list
    items_keys = list((data.get("items") or {}).keys())
    order = data["meta"].get("order")
    if not isinstance(order, list):
        data["meta"]["order"] = items_keys
    else:
        new_order = [i for i in order if i in items_keys]
        for iid in items_keys:
            if iid not in new_order:
                new_order.append(iid)
        data["meta"]["order"] = new_order
    magazyn_path = _warehouse_path()
    lock_path = magazyn_path + ".lock"
    lock_f = open(lock_path, "w")
    try:
        lock_file(lock_f)
        tmp = magazyn_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            try:
                json.dump(data, f, ensure_ascii=False, indent=2)
            except Exception as e:
                _log_info(f"save_magazyn dump error: {e}")
                try:
                    os.remove(tmp)
                except Exception:
                    pass
                raise
        try:
            os.replace(tmp, magazyn_path)
        except Exception as e:
            _log_info(f"save_magazyn replace error: {e}")
            try:
                if os.path.exists(magazyn_path):
                    os.remove(magazyn_path)
                os.rename(tmp, magazyn_path)
            except Exception as e2:
                _log_info(f"save_magazyn rename error: {e2}")
                try:
                    os.remove(tmp)
                except Exception:
                    pass
                raise
    finally:
        unlock_file(lock_f)
        lock_f.close()
        try:
            os.remove(lock_path)
        except Exception:
            pass

def _append_history(*args, **kwargs):
    """Append a history entry with backward-compatible schema.

    Supports both the new API ``(items, item_id, user, op, qty, ctx)`` and a
    legacy single-event dict. Returns the stored/received event with keys
    ``operacja`` and ``ilosc``.
    """

    if len(args) == 1 and isinstance(args[0], dict):
        # Legacy direct-event call used in tests
        return args[0]

    items, item_id, uzytkownik, op, ilosc, *rest = args
    kontekst = rest[0] if rest else kwargs.get("kontekst")

    append_history(
        items,
        item_id,
        user=uzytkownik,
        op=op,
        qty=ilosc,
        comment=kontekst or "",
        stock_change=kwargs.get("stock_change"),
    )

    mapping = {
        "RESERVE": "rezerwacja",
        "UNRESERVE": "zwolnienie",
        "ZW": "zwrot",
        "RW": "zuzycie",
        "PZ": "przyjecie",
        "DEL": "usun",
        "CREATE": "utworz",
    }
    entry = {
        "operacja": mapping.get(op, op.lower()),
        "ilosc": float(ilosc),
    }

    try:
        items[item_id]["historia"][-1] = entry
    except Exception:
        pass
    return entry


def save_polprodukt(record: dict) -> bool:
    """Zapisuje nowy półprodukt do pliku ``POLPRODUKTY_PATH``.

    Tworzy plik, jeśli nie istnieje. Zwraca ``True`` po udanym zapisie,
    ``False`` gdy w pliku znajduje się już rekord o tym samym kodzie/ID.
    Zapis wykonywany jest atomowo przez plik tymczasowy i ``os.replace``.
    """

    kod = str(record.get("kod") or record.get("id") or "").strip()
    if not kod:
        raise ValueError("Record must contain 'kod' or 'id'.")

    data_rec = record.copy()
    data_rec.pop("kod", None)
    data_rec.pop("id", None)
    if "stan" in data_rec:
        data_rec["stan"] = float(data_rec["stan"])

    with _LOCK:
        polprodukty_path = _polprodukty_path()
        os.makedirs(os.path.dirname(polprodukty_path), exist_ok=True)
        try:
            with open(polprodukty_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
                if not isinstance(data, dict):
                    data = {}
        except FileNotFoundError:
            data = {}
        except Exception:
            data = {}
        if kod in data:
            return False
        data[kod] = data_rec
        tmp = polprodukty_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, polprodukty_path)
        _log_mag("polprodukt_zapisany", {"kod": kod})
        return True


def zapisz_stan_magazynu(mag=None):
    """Zapisuje uproszczone stany magazynu do pliku ``stany.json``.

    ``mag`` może być już wczytanym słownikiem magazynu. Jeśli jest ``None``,
    funkcja sama wczyta dane z dysku. Zapis obejmuje identyfikator, nazwę,
    bieżący stan oraz minimalny poziom (jako ``prog_alert``).
    """

    _ensure_dirs()
    if mag is None:
        mag = load_magazyn()
    # Zachowaj historię i metadane pozycji przy zwykłym ruchu magazynowym.
    from pathlib import Path
    from magazyn_stock_adjustment import _read_json, _write_json_atomic

    path = Path(_magazyn_dir()) / "stany.json"
    previous = _read_json(path, {})
    if not isinstance(previous, dict):
        raise RuntimeError("Nieprawidłowy plik stany.json.")
    out = {}
    for it in (mag.get("items") or {}).values():
        key = it["id"]
        old = previous.get(key)
        record = dict(old) if isinstance(old, dict) else {}
        record.update(
            nazwa=it.get("nazwa", key),
            stan=float(it.get("stan", 0)),
            prog_alert=float(it.get("min_poziom", 0)),
        )
        if "ilosc" in record:
            record["ilosc"] = record["stan"]
        out[key] = record
    _write_json_atomic(path, out)


def get_item(item_id):
    with _LOCK:
        m = load_magazyn()
        return (m.get("items") or {}).get(item_id)

def get_item_types():
    with _LOCK:
        m = load_magazyn()
        t = (m.get("meta") or {}).get("item_types") or []
        # porządek bez duplikatów (case-insensitive)
        seen = set(); out = []
        for x in t:
            k = str(x).strip().lower()
            if k and k not in seen:
                seen.add(k); out.append(str(x).strip())
        if not out:
            out = list(DEFAULT_ITEM_TYPES)
        return out


def normalize_type(nazwa: str) -> str:
    """Zwraca kanoniczną nazwę typu (case-insensitive)."""
    nm = str(nazwa or "").strip()
    if not nm:
        return ""
    for typ in get_item_types():
        if nm.lower() == typ.lower():
            return typ
    return nm

def add_item_type(nazwa: str, uzytkownik: str = "system") -> bool:
    """
    Dodaje nowy typ do meta.item_types. Zwraca True, gdy dodano; False, gdy już był.
    """
    nm = str(nazwa or "").strip()
    if not nm:
        raise ValueError("Nazwa typu nie może być pusta.")
    with _LOCK:
        m = load_magazyn()
        arr = (m.get("meta") or {}).get("item_types") or []
        if any(str(x).strip().lower() == nm.lower() for x in arr):
            return False
        arr.append(nm)
        m["meta"]["item_types"] = arr
        save_magazyn(m)
        _log_info(f"[MAGAZYN] Dodano typ: {nm}")
        _log_mag("typ_dodany", {"typ": nm, "by": uzytkownik})
        return True

def remove_item_type(nazwa: str, uzytkownik: str = "system") -> bool:
    """
    Usuwa typ z meta.item_types. Nie usuwa, jeśli typ jest w użyciu przez jakikolwiek item.
    Zwraca True, gdy usunięto; False, gdy nie było lub w użyciu.
    """
    nm = str(nazwa or "").strip()
    if not nm:
        return False
    with _LOCK:
        m = load_magazyn()
        # blokada: typ w użyciu
        for it in (m.get("items") or {}).values():
            if str(it.get("typ","")).strip().lower() == nm.lower():
                # w użyciu – nie ruszamy
                return False
        arr = (m.get("meta") or {}).get("item_types") or []
        new_arr = [x for x in arr if str(x).strip().lower() != nm.lower()]
        if len(new_arr) == len(arr):
            return False
        m["meta"]["item_types"] = new_arr
        save_magazyn(m)
        _log_info(f"[MAGAZYN] Usunięto typ: {nm}")
        _log_mag("typ_usuniety", {"typ": nm, "by": uzytkownik})
        return True


def _load_material_seq() -> dict:
    try:
        with open(_material_seq_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return {str(k): int(v) for k, v in data.items()}
    except Exception:
        pass
    return {}


def _save_material_seq(data: dict) -> None:
    _ensure_dirs()
    with open(_material_seq_path(), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def peek_next_material_id(typ: str) -> str:
    typ = normalize_type(typ)
    if typ != "materiał":
        return ""
    prefix = "MAT"
    with _LOCK:
        seq = _load_material_seq()
        next_num = seq.get(prefix, 0) + 1
        pat = re.compile(rf"^{prefix}[-_]?(\d+)$", re.IGNORECASE)
        items = (load_magazyn().get("items") or {}).keys()
        for iid in items:
            mm = pat.match(str(iid))
            if mm:
                n = int(mm.group(1))
                if n >= next_num:
                    next_num = n + 1
        return f"{prefix}-{next_num:03d}"


def bump_material_seq_if_matches(item_id: str) -> None:
    iid = str(item_id or "").strip().upper()
    m = re.match(r"^MAT[-_]?(\d+)$", iid)
    if not m:
        return
    num = int(m.group(1))
    with _LOCK:
        seq = _load_material_seq()
        if seq.get("MAT", 0) < num:
            seq["MAT"] = num
            _save_material_seq(seq)


def upsert_item(item):
    """item: {id, nazwa, typ, jednostka, stan, min_poziom} + opcjonalnie rezerwacje, historia"""
    with _LOCK:
        m = load_magazyn()
        items = m.setdefault("items", {})
        it = items.setdefault(item["id"], {})
        it.update({
            "id": item["id"],
            "nazwa": item.get("nazwa", it.get("nazwa", "")),
            "typ": item.get("typ", it.get("typ", "komponent")),
            "jednostka": item.get("jednostka", it.get("jednostka", "szt")),
            "stan": float(item.get("stan", it.get("stan", 0))),
            "min_poziom": float(item.get("min_poziom", it.get("min_poziom", 0))),
            "rezerwacje": float(item.get("rezerwacje", it.get("rezerwacje", 0))),
            "progi_alertow_pct": list(
                item.get(
                    "progi_alertow_pct",
                    it.get(
                        "progi_alertow_pct",
                        _CFG.get("progi_alertow_pct", [100]),
                    ),
                )
            ),
            "historia": it.get("historia", [])
        })
        order = m.setdefault("meta", {}).setdefault("order", list(items.keys()))
        if item["id"] not in order:
            order.append(item["id"])
        save_magazyn(m)
        zapisz_stan_magazynu(m)
        _log_info(f"Upsert item {item['id']} ({it['nazwa']})")
        return it


def delete_item(item_id: str, uzytkownik: str = "system", kontekst=None) -> bool:
    """Usuwa element z magazynu.

    Po usunięciu aktualizuje listę ``meta.order`` oraz zapisuje stan
    magazynu. Operacja jest logowana i dopisywana do historii globalnej.

    Args:
        item_id: Identyfikator elementu do usunięcia.
        uzytkownik: Nazwa użytkownika wykonującego operację.
        kontekst: Opcjonalny kontekst operacji.

    Returns:
        ``True`` gdy element usunięto.

    Raises:
        KeyError: Gdy element o podanym identyfikatorze nie istnieje.
    """

    with _LOCK:
        m = load_magazyn()
        items = m.get("items") or {}
        if item_id not in items:
            raise KeyError(f"Brak pozycji {item_id} w magazynie")
        _append_history({"operacja": "usun", "item_id": item_id, "ilosc": 1})
        del items[item_id]
        order = (m.setdefault("meta", {}).get("order") or [])
        m["meta"]["order"] = [iid for iid in order if iid != item_id]
        save_magazyn(m)
        zapisz_stan_magazynu(m)
        _log_mag("usun", {"item_id": item_id, "by": uzytkownik, "ctx": kontekst})
        return True

def zuzyj(item_id, ilosc, uzytkownik, kontekst=None):
    if ilosc <= 0:
        raise ValueError("Ilość zużycia musi być > 0")
    with _LOCK:
        m = load_magazyn()
        it = (m.get("items") or {}).get(item_id)
        if not it:
            raise KeyError(f"Brak pozycji {item_id} w magazynie")
        dok = float(ilosc)
        if it["stan"] < dok:
            raise ValueError(
                f"Niewystarczający stan {item_id}: {it['stan']} < {dok}"
            )
        before = it["stan"]
        it["stan"] -= dok
        _append_history(
            m["items"], item_id, uzytkownik, "RW", dok, kontekst=kontekst,
            stock_change=(before, it["stan"]),
        )
        save_magazyn(m)
        zapisz_stan_magazynu(m)
        _log_mag(
            "zuzycie",
            {"item_id": item_id, "ilosc": dok, "by": uzytkownik, "ctx": kontekst},
        )
        res = it
    for al in filter(lambda a: a["item_id"] == item_id, sprawdz_progi()):
        _log_mag("prog_alert", al)
    return res

def zwrot(item_id, ilosc, uzytkownik, kontekst=None):
    if ilosc <= 0:
        raise ValueError("Ilość zwrotu musi być > 0")
    with _LOCK:
        m = load_magazyn()
        it = (m.get("items") or {}).get(item_id)
        if not it:
            raise KeyError(f"Brak pozycji {item_id} w magazynie")
        dok = float(ilosc)
        before = it["stan"]
        it["stan"] += dok
        _append_history(
            m["items"], item_id, uzytkownik, "ZW", dok, kontekst=kontekst,
            stock_change=(before, it["stan"]),
        )
        save_magazyn(m)
        zapisz_stan_magazynu(m)
        _log_mag(
            "zwrot",
            {"item_id": item_id, "ilosc": dok, "by": uzytkownik, "ctx": kontekst},
        )
        res = it
    for al in filter(lambda a: a["item_id"] == item_id, sprawdz_progi()):
        _log_mag("prog_alert", al)
    return res

def rezerwuj(item_id, ilosc, uzytkownik, kontekst=None):
    if not _CFG.get("magazyn_rezerwacje", True):
        raise RuntimeError("Rezerwacje są wyłączone w konfiguracji")
    if ilosc <= 0:
        raise ValueError("Ilość rezerwacji musi być > 0")
    with _LOCK:
        m = load_magazyn()
        it = (m.get("items") or {}).get(item_id)
        if not it:
            raise KeyError(f"Brak pozycji {item_id} w magazynie")
        dok = float(ilosc)
        wolne = float(it.get("stan", 0)) - float(it.get("rezerwacje", 0.0))
        wolne = max(0.0, wolne)
        faktyczne = min(dok, wolne)
        if faktyczne <= 0:
            return 0.0
        it["rezerwacje"] = float(it.get("rezerwacje", 0.0)) + faktyczne
        _append_history(
            m["items"], item_id, uzytkownik, "RESERVE", faktyczne, kontekst=kontekst
        )
        save_magazyn(m)
        zapisz_stan_magazynu(m)
        _log_mag(
            "rezerwacja",
            {"item_id": item_id, "ilosc": faktyczne, "by": uzytkownik, "ctx": kontekst},
        )
        return faktyczne

def zwolnij_rezerwacje(item_id, ilosc, uzytkownik, kontekst=None):
    if not _CFG.get("magazyn_rezerwacje", True):
        raise RuntimeError("Rezerwacje są wyłączone w konfiguracji")
    if ilosc <= 0:
        raise ValueError("Ilość zwolnienia musi być > 0")
    with _LOCK:
        m = load_magazyn()
        it = (m.get("items") or {}).get(item_id)
        if not it:
            raise KeyError(f"Brak pozycji {item_id} w magazynie")
        dok = float(ilosc)
        if float(it.get("rezerwacje", 0.0)) < dok:
            raise ValueError(f"Nie można zwolnić {dok}, rezerwacje={it.get('rezerwacje',0.0)}")
        it["rezerwacje"] = float(it.get("rezerwacje", 0.0)) - dok
        _append_history(
            m["items"], item_id, uzytkownik, "UNRESERVE", dok, kontekst=kontekst
        )
        save_magazyn(m)
        zapisz_stan_magazynu(m)
        _log_mag(
            "zwolnienie_rezerwacji",
            {"item_id": item_id, "ilosc": dok, "by": uzytkownik, "ctx": kontekst},
        )
        return it


def rezerwuj_materialy(bom, ilosc):
    """Dekrementuje stany magazynu według BOM.

    Zwraca tuple ``(ok, braki, zlecenie)`` gdzie ``ok`` to bool informujący,
    czy wszystkie materiały były dostępne, ``braki`` to lista słowników
    ``{kod, nazwa, ilosc_potrzebna}``, a ``zlecenie`` zawiera dane
    utworzonego zlecenia zakupów (``{nr, sciezka}``) lub ``None``.
    """

    braki = []
    with _LOCK:
        m = load_magazyn()
        items = m.get("items") or {}
        for kod, info in (bom or {}).items():
            req = float(info.get("ilosc", 0)) * float(ilosc)
            it = items.get(kod)
            if not it:
                braki.append({"kod": kod, "nazwa": kod, "ilosc_potrzebna": req})
                continue
            stan = float(it.get("stan", 0))
            if stan < req:
                braki.append(
                    {
                        "kod": kod,
                        "nazwa": it.get("nazwa", kod),
                        "ilosc_potrzebna": req - stan,
                    }
                )
                zuzyte = stan
                it["stan"] = 0.0
            else:
                zuzyte = req
                it["stan"] = stan - req
            _append_history(
                items,
                kod,
                "system",
                "RESERVE",
                zuzyte,
                kontekst="rezerwuj_materialy",
            )
            _log_mag("rezerwacja_materialu", {"item_id": kod, "ilosc": zuzyte})
        save_magazyn(m)
        zapisz_stan_magazynu(m)

    zlec_info = None
    for brak in braki:
        _log_mag(
            "brak_materialu",
            {
                "item_id": brak["kod"],
                "brakuje": float(brak["ilosc_potrzebna"]),
                "zamowiono": True,
            },
        )

    if braki:
        try:
            from logika_zakupy import utworz_zlecenie_zakupow

            nr, sciezka = utworz_zlecenie_zakupow(braki)
            _log_mag("utworzono_zlecenie_zakupow", {"nr": nr})
            zlec_info = {"nr": nr, "sciezka": sciezka}
        except Exception as e:
            _log_mag("blad_zlecenia_zakupow", {"err": str(e)})

    ok = not braki
    return ok, braki, zlec_info

def set_order(order_ids):
    """Ustawia kolejność elementów magazynu zgodnie z listą identyfikatorów."""
    with _LOCK:
        m = load_magazyn()
        items = m.get("items") or {}
        new_order = [iid for iid in order_ids if iid in items]
        for iid in items.keys():
            if iid not in new_order:
                new_order.append(iid)
        m.setdefault("meta", {})["order"] = new_order
        save_magazyn(m)
        return new_order

def lista_items():
    with _LOCK:
        m = load_magazyn()
        items = m.get("items") or {}
        order = (m.get("meta") or {}).get("order") or list(items.keys())
        return [items[i] for i in order if i in items]

def sprawdz_progi():
    """Zwraca listę alertów dla progów procentowych."""
    al = []
    global_progi = _CFG.get("progi_alertow_pct", [100])
    with _LOCK:
        m = load_magazyn()
        for it in (m.get("items") or {}).values():
            stan = float(it.get("stan", 0))
            min_poziom = float(it.get("min_poziom", 0))
            progi = it.get("progi_alertow_pct", global_progi)
            for pct in sorted(set(progi), reverse=True):
                threshold = min_poziom * pct / 100.0
                if stan <= threshold:
                    al.append({
                        "item_id": it["id"],
                        "nazwa": it["nazwa"],
                        "stan": stan,
                        "min_poziom": min_poziom,
                        "prog_pct": pct,
                        "prog_alert": threshold,
                    })
                    break
    return al

def historia_item(item_id, limit=100):
    with _LOCK:
        m = load_magazyn()
        it = (m.get("items") or {}).get(item_id)
        if not it:
            return []
        h = it.get("historia", [])
        return h[-limit:]


def performance_table(limit=None):
    """Zwraca zestawienie operacji magazynu.

    Funkcja agreguje wpisy z pliku historii magazynu i zwraca listę
    słowników zawierających ``item_id``, ``operacja``, sumę ilości oraz
    liczbę wystąpień. Wyniki są posortowane malejąco po sumarycznej
    ilości, co ułatwia analizę najbardziej obciążonych pozycji.

    Args:
        limit: Maksymalna liczba ostatnich wpisów historii do
            uwzględnienia. ``None`` oznacza analizę całej historii.

    Returns:
        list[dict]: Każdy słownik ma klucze ``item_id``, ``operacja``,
        ``ilosc`` i ``liczba``.
    """

    hp = _history_path()
    try:
        with open(hp, "r", encoding="utf-8") as f:
            hist = json.load(f)
    except Exception:
        return []

    if not isinstance(hist, list):
        return []

    if limit is not None:
        hist = hist[-limit:]

    stats = {}
    for rec in hist:
        item = rec.get("item_id")
        op = rec.get("operacja")
        qty = float(rec.get("ilosc", 0) or 0)
        if not item or not op:
            continue
        key = (item, op)
        if key not in stats:
            stats[key] = {"item_id": item, "operacja": op, "ilosc": 0.0, "liczba": 0}
        stats[key]["ilosc"] += qty
        stats[key]["liczba"] += 1

    return sorted(
        stats.values(),
        key=lambda d: (-d["ilosc"], d["item_id"], d["operacja"]),
    )
