# WM-VERSION: 0.1
# Plik: planista_excel_match.py
# version: 1.2
# 1.2: uwzględnienie wymiaru z oznaczenia produktu WM.
# 1.1: bezpieczne dopasowanie po pełnej nazwie/wymiarach i ręczne mapowania.
"""Dopasowanie pozycji zewnętrznego planu Excel do Produktów WM.

Oznaczenie produktu ma pierwszeństwo. Dla opisów bez kodu można
jednoznacznie dopasować pełną nazwę i wymiary (bez wariantu RAL).
Podobne nazwy wymagają ręcznego zatwierdzenia.
"""

from __future__ import annotations

import re
import unicodedata


STATUS_FOUND = "Znaleziony w WM"
STATUS_MISSING = "Brak produktu w WM"
STATUS_AMBIGUOUS = "Niejednoznaczny"
# Status jest zarezerwowany dla zadania 10 (porównanie z poprzednim snapshotem).
STATUS_CHANGED = "Zmieniony w Excelu"

_CODE_RE = re.compile(r"^\s*([A-Za-z0-9]+(?:[.\-/_][A-Za-z0-9]+)*)")


def _normalize_text(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or "").strip().casefold())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def normalize_designation(value) -> str:
    """Normalizuj zapis kodu bez zgadywania innych oznaczeń."""
    text = str(value or "").strip().upper()
    text = text.replace("–", "-").replace("—", "-").replace("−", "-").replace("×", "X")
    return re.sub(r"\s+", "", text)


def extract_product_designation(product_text) -> str:
    """Zwróć jawny kod z początku opisu; nazwy i dodatki RAL nie są kodami."""
    text = str(product_text or "").strip()
    compound = re.match(
        r"^([A-Za-z]{2,8})\s+(\d+(?:[.\-/_]\d+)+)(?=\s|$)", text
    )
    if compound:
        return f"{compound.group(1)} {compound.group(2)}"
    dimensions = re.match(
        r"^(\d+(?:[.,]\d+)?(?:\s*[x×]\s*\d+(?:[.,]\d+)?){1,3})(?=\s|$)",
        text, flags=re.I,
    )
    if dimensions:
        return dimensions.group(1)
    match = _CODE_RE.match(text)
    code = match.group(1).strip() if match else ""
    return code if any(char.isdigit() for char in code) else ""


def _catalog_candidates(products: dict, designation: str) -> list[dict]:
    target = normalize_designation(designation)
    candidates = []
    if not target or not isinstance(products, dict):
        return candidates

    for key, raw in products.items():
        if not isinstance(raw, dict):
            continue
        symbol = str(raw.get("symbol") or raw.get("kod") or key).strip()
        if not symbol or normalize_designation(symbol) != target:
            continue
        candidates.append(
            {
                "key": str(key),
                "symbol": symbol,
                "nazwa": str(raw.get("nazwa") or raw.get("name") or "").strip(),
                "record": raw,
            }
        )
    return candidates


def _name_confirms(product_text: str, name: str) -> bool:
    normalized_name = _normalize_text(name)
    if not normalized_name:
        return False
    normalized_excel = _normalize_text(product_text)
    if not normalized_excel:
        return False
    # Porównanie całych tokenów/zwrotu po normalizacji, nie fuzzy similarity.
    return f" {normalized_name} " in f" {normalized_excel} "



def excel_mapping_key(product_text) -> str:
    """Stabilny klucz zapamiętanego wyboru: zachowuje wariant RAL i wymiary."""
    return _normalize_text(_dimension_spacing(str(product_text or "")))


def _dimension_spacing(text: str) -> str:
    return re.sub(r"(?<=\d)\s*[x×]\s*(?=\d)", " x ", text, flags=re.I)


def _name_key(value) -> str:
    """Do porównania nazw ignoruj wyłącznie końcowy opis koloru RAL."""
    text = re.sub(
        r"(?:\s*[-–—]\s*)?\bRAL\s*\d{3,4}[A-Za-z]{0,3}(?:\b|$).*$",
        "",
        str(value or ""),
        flags=re.I,
    )
    return _normalize_text(_dimension_spacing(text))


def product_dimensions(value) -> tuple[float, ...]:
    """Rozpoznawaj konkretne wymiary, np. 270×100×170 lub 270x100x170."""
    text = str(value or "")
    found = re.search(
        r"(?<!\d)(\d+(?:[.,]\d+)?(?:\s*[x×]\s*\d+(?:[.,]\d+)?){1,3})(?!\d)",
        text,
        flags=re.I,
    )
    if not found:
        return ()
    return tuple(
        float(part.replace(",", "."))
        for part in re.split(r"\s*[x×]\s*", found.group(1), flags=re.I)
    )


_DIMENSIONS_RE = re.compile(
    r"(?<!\d)\d+(?:[.,]\d+)?(?:\s*[x×]\s*\d+(?:[.,]\d+)?){1,3}(?!\d)",
    flags=re.I,
)


def catalog_product_dimensions(name: str, symbol: str = "") -> tuple[float, ...]:
    """W WM wymiar może być wpisany w oznaczeniu, mimo ogólnej nazwy."""
    return product_dimensions(name) or product_dimensions(symbol)


def _dimension_conflict(excel_text: str, name: str, symbol: str = "") -> bool:
    excel_dims = product_dimensions(excel_text)
    name_dims = product_dimensions(name)
    symbol_dims = product_dimensions(symbol)
    if name_dims and symbol_dims and name_dims != symbol_dims:
        return True
    wm_dims = name_dims or symbol_dims
    return bool(excel_dims and wm_dims and excel_dims != wm_dims)


def _base_name_key(value: str) -> str:
    """Porównaj nazwę bez wymiarów i końcowego opisu RAL."""
    return _name_key(_DIMENSIONS_RE.sub(" ", str(value or "")))


def _name_candidates(products: dict, excel_text: str) -> tuple[list[dict], bool]:
    """Dopasuj nazwę oraz wymiar z nazwy lub oznaczenia Produktu WM."""
    base_name = _base_name_key(excel_text)
    excel_dims = product_dimensions(excel_text)
    if not base_name or not isinstance(products, dict):
        return [], False
    candidates = []
    for ident, record in products.items():
        if not isinstance(record, dict):
            continue
        name = str(record.get("nazwa") or record.get("name") or "").strip()
        symbol = str(record.get("symbol") or record.get("kod") or ident).strip()
        if not name or not symbol or _dimension_conflict(excel_text, name, symbol):
            continue
        candidates.append({
            "symbol": symbol, "nazwa": name, "key": str(ident),
            "dimensions": catalog_product_dimensions(name, symbol),
        })

    named = [item for item in candidates if _base_name_key(item["nazwa"]) == base_name]
    if excel_dims:
        sized = [item for item in named if item["dimensions"] == excel_dims]
        if sized:
            return sized, True
        generic = [item for item in named if not item["dimensions"]]
        if generic:
            return generic, False
    elif named:
        generic = [item for item in named if not item["dimensions"]]
        if generic:
            return generic, True
        return named, False

    # Luźniejsze podobieństwo tylko podpowiada kandydatów do ręcznego wyboru.
    tokens = base_name.split()
    if len(tokens) < 2:
        return [], False
    prefix = " ".join(tokens[:2])
    proposed = [
        item for item in candidates
        if _base_name_key(item["nazwa"]).startswith(prefix + " ")
        or _base_name_key(item["nazwa"]) == prefix
    ]
    return proposed, False


def _dimension_conflict_candidates(products: dict, excel_text: str) -> list[str]:
    """Wskazuj konflikt wymiarów tylko przy porównywalnej nazwie, bez zgadywania kodu."""
    base_name = _base_name_key(excel_text)
    if not base_name or not product_dimensions(excel_text):
        return []
    symbols = []
    for key, raw in products.items():
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("nazwa") or raw.get("name") or "").strip()
        symbol = str(raw.get("symbol") or raw.get("kod") or key).strip()
        named = _base_name_key(name)
        if named and named == base_name and _dimension_conflict(excel_text, name, symbol):
            symbols.append(symbol)
    return list(dict.fromkeys(symbols))


def _candidate_match(designation: str, candidate: dict, note: str, *, method: str) -> dict:
    return {
        "excel_oznaczenie": designation,
        "match_status": STATUS_FOUND,
        "wm_symbol": candidate["symbol"],
        "wm_nazwa": candidate["nazwa"],
        "match_note": note,
        "candidate_symbols": [candidate["symbol"]],
        "match_method": method,
    }


def _manual_candidate(products: dict, symbol: str) -> dict | None:
    if not symbol or not isinstance(products, dict):
        return None
    matches = [
        {
            "symbol": str(record.get("symbol") or record.get("kod") or ident).strip(),
            "nazwa": str(record.get("nazwa") or record.get("name") or "").strip(),
        }
        for ident, record in products.items()
        if isinstance(record, dict)
        and normalize_designation(record.get("symbol") or record.get("kod") or ident)
        == normalize_designation(symbol)
    ]
    return matches[0] if len(matches) == 1 else None


def _match_excel_product_core(product_text, products: dict, manual_mappings: dict | None = None) -> dict:
    """Dopasuj jedną linię Excel do Produktu WM bez zapisu danych."""
    excel_text = str(product_text or "").strip()
    designation = extract_product_designation(excel_text)
    candidates = _catalog_candidates(products, designation)
    mapping = (manual_mappings or {}).get(excel_mapping_key(excel_text))
    if isinstance(mapping, dict) and mapping.get("blocked") is True:
        return unmatched_after_undo(excel_text, [candidate["symbol"] for candidate in candidates])
    manual_symbol = (
        str(mapping.get("wm_symbol") or "").strip()
        if isinstance(mapping, dict)
        else str(mapping or "").strip()
    )
    confirmed = _manual_candidate(products, manual_symbol)
    if confirmed and not _dimension_conflict(excel_text, confirmed["nazwa"], confirmed["symbol"]):
        return _candidate_match(
            designation, confirmed,
            "Ręcznie zatwierdzone powiązanie Excel → Produkt WM (zapamiętane).",
            method="manual",
        )

    if not candidates:
        # Kod jawny (np. 1.327.50 lub HP14) nie może być zastąpiony
        # podobną nazwą produktu o innym oznaczeniu.
        explicit_code = bool(
            re.search(r"\d", designation)
            or any(char in designation for char in ".-/_")
        )
        if not explicit_code:
            named, exact = _name_candidates(products, excel_text)
            if exact and len(named) == 1:
                return _candidate_match(
                    designation, named[0],
                    "Zgodność pełnej nazwy i wymiarów (pominięto wariant RAL).",
                    method="name",
                )
            if named:
                return {
                    "excel_oznaczenie": designation,
                    "match_status": STATUS_AMBIGUOUS,
                    "wm_symbol": "",
                    "wm_nazwa": "",
                    "match_note": (
                        "Podobne nazwy lub kilka Produktów WM; wybierz produkt ręcznie."
                    ),
                    "candidate_symbols": list(dict.fromkeys(
                        candidate["symbol"] for candidate in named
                    )),
                }
            conflicting = _dimension_conflict_candidates(products, excel_text)
            if conflicting:
                return {
                    "excel_oznaczenie": designation,
                    "match_status": STATUS_AMBIGUOUS,
                    "wm_symbol": "",
                    "wm_nazwa": "",
                    "match_note": "Niezgodne wymiary Produktu WM i opisu Excel; wybierz właściwy wariant.",
                    "candidate_symbols": conflicting,
                }
        return {
            "excel_oznaczenie": designation,
            "match_status": STATUS_MISSING,
            "wm_symbol": "",
            "wm_nazwa": "",
            "match_note": "Brak produktu w WM o bezpiecznym dopasowaniu kodu lub nazwy.",
            "candidate_symbols": [],
        }

    if len(candidates) == 1:
        candidate = candidates[0]
        if _dimension_conflict(excel_text, candidate["nazwa"], candidate["symbol"]):
            return {
                "excel_oznaczenie": designation,
                "match_status": STATUS_AMBIGUOUS,
                "wm_symbol": "",
                "wm_nazwa": "",
                "match_note": "Oznaczenie zgodne, ale wymiary w Excelu i WM są różne. Wymaga decyzji.",
                "candidate_symbols": [candidate["symbol"]],
            }
        confirmed = _name_confirms(excel_text, candidate["nazwa"])
        note = "Oznaczenie zgodne."
        if candidate["nazwa"]:
            note = (
                "Oznaczenie i nazwa/wariant potwierdzone."
                if confirmed
                else "Oznaczenie zgodne; nazwa/wariant z Excel nie potwierdza nazwy WM."
            )
        return {
            "excel_oznaczenie": designation,
            "match_status": STATUS_FOUND,
            "wm_symbol": candidate["symbol"],
            "wm_nazwa": candidate["nazwa"],
            "match_note": note,
            "candidate_symbols": [candidate["symbol"]],
        }

    confirmed = [
        item for item in candidates
        if not _dimension_conflict(excel_text, item["nazwa"], item["symbol"])
        and _name_confirms(excel_text, item["nazwa"])
    ]
    if len(confirmed) == 1:
        candidate = confirmed[0]
        return {
            "excel_oznaczenie": designation,
            "match_status": STATUS_FOUND,
            "wm_symbol": candidate["symbol"],
            "wm_nazwa": candidate["nazwa"],
            "match_note": "Kilka rekordów miało to oznaczenie; nazwa/wariant jednoznacznie wskazały Produkt WM.",
            "candidate_symbols": [item["symbol"] for item in candidates],
        }

    return {
        "excel_oznaczenie": designation,
        "match_status": STATUS_AMBIGUOUS,
        "wm_symbol": "",
        "wm_nazwa": "",
        "match_note": "Więcej niż jeden Produkt WM pasuje do oznaczenia i nazwa/wariant nie rozstrzygają wyboru.",
        "candidate_symbols": [item["symbol"] for item in candidates],
    }


MATCH_CATEGORY_MISSING = "Nie ma produktu w WM"
MATCH_CATEGORY_POSSIBLE = "Możliwy produkt — potwierdź"
MATCH_CATEGORY_DIMENSIONS = "Niezgodne wymiary"


MATCH_CATEGORY_UNDONE = "Dopasowanie cofnięte"


def unmatched_after_undo(excel_text: str, candidates=()) -> dict:
    return {
        "excel_oznaczenie": extract_product_designation(excel_text),
        "match_status": STATUS_AMBIGUOUS,
        "match_category": MATCH_CATEGORY_UNDONE,
        "wm_symbol": "",
        "wm_nazwa": "",
        "wm_brak_bom": False,
        "match_note": "Ponowne dopasowanie automatyczne wyłączone. Przypisz Produkt WM ręcznie.",
        "candidate_symbols": list(candidates),
        "match_method": "blocked",
    }


def guard_shared_excel_codes(rows: list[dict]) -> None:
    """Ten sam kod opisujący różne wyroby nie wystarcza do automatycznego zapisu."""
    variants: dict[str, set[str]] = {}
    for row in rows:
        code = normalize_designation(row.get("excel_oznaczenie"))
        if code:
            variants.setdefault(code, set()).add(_name_key(row.get("produkt")))
    for row in rows:
        code = normalize_designation(row.get("excel_oznaczenie"))
        if (len(variants.get(code, ())) < 2 or row.get("match_status") != STATUS_FOUND
                or row.get("match_method") == "manual"):
            continue
        description = str(row.get("produkt") or "").strip()
        match = _CODE_RE.match(description)
        suffix = description[match.end():] if match else ""
        name = _name_key(row.get("wm_nazwa"))
        if name and _name_key(suffix) == name:
            continue
        row.update(match_status=STATUS_AMBIGUOUS, match_category=MATCH_CATEGORY_POSSIBLE,
                   wm_symbol="", wm_nazwa="", wm_brak_bom=False, match_method="",
                   match_note="Ten kod Excel opisuje różne produkty. Wybierz właściwy wariant ręcznie.")


def match_summary_for_rows(rows: list[dict]) -> tuple[dict, dict]:
    counts = dict.fromkeys((STATUS_FOUND, STATUS_MISSING, STATUS_AMBIGUOUS), 0)
    categories = dict.fromkeys((
        MATCH_CATEGORY_MISSING, MATCH_CATEGORY_POSSIBLE, MATCH_CATEGORY_DIMENSIONS,
        MATCH_CATEGORY_UNDONE,
    ), 0)
    for row in rows:
        status = row.get("match_status")
        category = row.get("match_category")
        if status in counts:
            counts[status] += 1
        if category in categories:
            categories[category] += 1
    return counts, categories


def match_excel_product(product_text, products: dict, manual_mappings: dict | None = None) -> dict:
    """Zachowaj istniejące statusy i dodaj czytelną przyczynę braku powiązania."""
    result = _match_excel_product_core(product_text, products, manual_mappings)
    if result.get("match_category") == MATCH_CATEGORY_UNDONE:
        return result
    if result["match_status"] == STATUS_FOUND:
        result["match_category"] = STATUS_FOUND
    elif "wymiar" in str(result.get("match_note") or "").casefold() and (
        "różn" in str(result.get("match_note") or "").casefold()
        or "niezgodn" in str(result.get("match_note") or "").casefold()
    ):
        result["match_category"] = MATCH_CATEGORY_DIMENSIONS
    elif result.get("candidate_symbols"):
        result["match_category"] = MATCH_CATEGORY_POSSIBLE
    else:
        result["match_category"] = MATCH_CATEGORY_MISSING
    return result


def match_production_plan(payload: dict, products: dict, manual_mappings: dict | None = None) -> dict:
    """Dodaj wynik dopasowania do każdej pozycji planu, nie mutując wejścia."""
    matched_rows = []
    catalog_bom = {}
    for key, record in (products or {}).items():
        if isinstance(record, dict):
            symbol = str(record.get("symbol") or record.get("kod") or key).strip()
            components = record.get("polprodukty")
            if components is None:
                components = record.get("BOM") or record.get("bom") or []
            catalog_bom[symbol] = bool(components)
    for raw_row in list(payload.get("rows") or []):
        row = dict(raw_row) if isinstance(raw_row, dict) else {}
        match = match_excel_product(row.get("produkt"), products, manual_mappings=manual_mappings)
        row.update(match)
        symbol = str(row.get("wm_symbol") or "")
        row["wm_brak_bom"] = bool(symbol in catalog_bom and not catalog_bom[symbol])
        matched_rows.append(row)
    guard_shared_excel_codes(matched_rows)
    counts, categories = match_summary_for_rows(matched_rows)

    result = dict(payload)
    result["rows"] = matched_rows
    result["match_summary"] = counts
    result["match_category_summary"] = categories
    result["product_catalog_size"] = len(products) if isinstance(products, dict) else 0
    return result
