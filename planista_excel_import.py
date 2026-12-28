# WM-VERSION: 0.1
# Plik: planista_excel_import.py
# version: 1.3
# 1.3: rozpoznaje nagłówek „Status” jako kolumnę procesu/statusu z Excela.
# 1.2: rozpoznaje także liczbowe zapisy DD,MM, które Excel inaczej odczytuje jako serial 1900.
# 1.1: rozpoznaje zapisy dat bez roku i proponuje bieżący lub następny rok.
"""Odczyt zewnętrznego planu produkcji XLSX dla Planisty.

Moduł otwiera plik wyłącznie do odczytu. Nie zapisuje zmian ani do źródłowego
Excela, ani do zleceń WM; synchronizacja należy do kolejnych etapów.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
import posixpath
import re
import unicodedata
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile


_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_NS = {"m": _MAIN_NS, "r": _REL_NS, "p": _PKG_REL_NS}
_CELL_REF_RE = re.compile(r"^([A-Z]+)")
DEFAULT_PLAN_SHEET = "PLAN 2026"


class PlanExcelError(ValueError):
    """Czytelny dla użytkownika błąd struktury/importu planu Excel."""


def _normalize_header(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or "").strip().casefold())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _column_index(cell_ref: str) -> int:
    match = _CELL_REF_RE.match(str(cell_ref or "").upper())
    if not match:
        return -1
    value = 0
    for char in match.group(1):
        value = value * 26 + (ord(char) - 64)
    return value - 1


def _shared_strings(archive: ZipFile) -> list[str]:
    try:
        root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    except KeyError:
        return []
    values = []
    for item in root.findall("m:si", _NS):
        values.append("".join(node.text or "" for node in item.findall(".//m:t", _NS)))
    return values


def list_workbook_sheets(path) -> list[str]:
    """Zwróć nazwy zakładek; nie analizuj zleceń."""
    try:
        with ZipFile(path, "r") as archive:
            root = ET.fromstring(archive.read("xl/workbook.xml"))
        return [name for sheet in root.findall("m:sheets/m:sheet", _NS)
                if (name := sheet.get("name"))]
    except (OSError, BadZipFile, KeyError, ET.ParseError) as exc:
        raise PlanExcelError(f"Nie można odczytać listy arkuszy Excel: {exc}") from exc


def _sheet_xml_path(archive: ZipFile, sheet_name: str) -> str:
    workbook = ET.fromstring(archive.read("xl/workbook.xml"))
    rel_id = None
    for sheet in workbook.findall("m:sheets/m:sheet", _NS):
        if str(sheet.attrib.get("name") or "") == sheet_name:
            rel_id = sheet.attrib.get(f"{{{_REL_NS}}}id")
            break
    if not rel_id:
        raise PlanExcelError(f"Brak arkusza „{sheet_name}” w wybranym pliku Excel.")

    rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    target = None
    for rel in rels.findall("p:Relationship", _NS):
        if rel.attrib.get("Id") == rel_id:
            target = rel.attrib.get("Target")
            break
    if not target:
        raise PlanExcelError(f"Nie można odczytać arkusza „{sheet_name}”.")

    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join("xl", target))


def _cell_value(cell: ET.Element, shared: list[str]):
    cell_type = cell.attrib.get("t")
    if cell_type == "inlineStr":
        return "".join(node.text or "" for node in cell.findall(".//m:t", _NS))

    value_node = cell.find("m:v", _NS)
    raw = value_node.text if value_node is not None else None
    if raw is None:
        return ""
    if cell_type == "s":
        try:
            return shared[int(raw)]
        except (ValueError, IndexError):
            return ""
    if cell_type in {"str", "e"}:
        return raw
    if cell_type == "b":
        return raw == "1"
    if cell_type == "d":
        try:
            return datetime.fromisoformat(raw).date().isoformat()
        except ValueError:
            return raw
    try:
        return float(raw)
    except ValueError:
        return raw


def _yearless_day_month_styles(archive: ZipFile) -> set[int]:
    """Indices of styles displaying a date as day/month but hiding the year."""
    try:
        root = ET.fromstring(archive.read("xl/styles.xml"))
    except KeyError:
        return set()
    formats = {node.get("numFmtId"): node.get("formatCode", "") for node in root.findall("m:numFmts/m:numFmt", _NS)}
    result = set()
    for style, node in enumerate(root.findall("m:cellXfs/m:xf", _NS)):
        fmt_id = node.get("numFmtId")
        if fmt_id == "16":  # built-in d-mmm
            result.add(style)
            continue
        fmt = formats.get(fmt_id, "")
        # Strip Excel literals, locale tags and escaped characters. Do not
        # treat a clock format or an unrecognised format as a yearless date.
        clean = re.sub(r'"(?:[^"]|"")*"|\[[^\]]*\]|\\.|_.|\*.', "", fmt).casefold()
        section = clean.split(";", 1)[0]
        if (re.search(r"(?<!d)d{1,2}(?!d)", section)
                and "m" in section and not re.search(r"[yhsg]", section)):
            result.add(style)
    return result


def _rollover_suggestion(iso: str, reference: date) -> str:
    """A date stored almost a year ago, printed as day/month near New Year."""
    try:
        original = date.fromisoformat(iso)
        proposed = original.replace(year=original.year + 1)
    except ValueError:
        return ""
    if (reference.month in {11, 12, 1} and original.month == 1
            and 0 <= (proposed - reference).days <= 75 and original < reference):
        return proposed.isoformat()
    return ""


def _sheet_rows(archive: ZipFile, sheet_path: str, shared: list[str], *,
                yearless_cells=None) -> list[tuple[int, dict[int, object]]]:
    root = ET.fromstring(archive.read(sheet_path))
    yearless_styles = {str(i) for i in _yearless_day_month_styles(archive)} if yearless_cells is not None else set()
    rows = []
    for row_node in root.findall(".//m:sheetData/m:row", _NS):
        try:
            row_no = int(row_node.attrib.get("r") or 0)
        except ValueError:
            row_no = 0
        cells: dict[int, object] = {}
        for cell in row_node.findall("m:c", _NS):
            col = _column_index(cell.attrib.get("r") or "")
            if col >= 0:
                value = _cell_value(cell, shared)
                cells[col] = value
                if (cell.get("s", "0") in yearless_styles and
                        (cell.get("t") == "d" or isinstance(value, float) and value >= 367)):
                    yearless_cells.add((row_no, col))
        rows.append((row_no, cells))
    return rows


def _header_columns(rows: list[tuple[int, dict[int, object]]]) -> tuple[int, dict[str, int]]:
    aliases = {
        "order": {"nr zlec", "nr zlecenia", "zlecenie", "zlec"},
        "product": {"produkt", "nazwa produktu", "oznaczenie", "wyrob", "wyrób"},
        "qty": {"ilosc", "ilość", "qty"},
        "date": {"data wysylki", "data wysyłki", "wysylka", "wysyłka"},
        "process": {"proces", "status procesu", "status"},
    }
    normalized_aliases = {
        key: {_normalize_header(alias) for alias in values}
        for key, values in aliases.items()
    }

    best = None
    for row_no, cells in rows[:30]:
        found: dict[str, int] = {}
        for col, value in cells.items():
            normalized = _normalize_header(value)
            for key, values in normalized_aliases.items():
                if normalized in values:
                    found.setdefault(key, col)
        score = sum(key in found for key in ("order", "qty", "date", "process"))
        if "order" in found and "qty" in found and (best is None or score > best[0]):
            best = (score, row_no, found)

    if best is None:
        raise PlanExcelError(
            "Nie znaleziono nagłówków planu. Wymagane są co najmniej „Nr zlec.” i „Ilość”."
        )

    _score, header_row, columns = best
    if "product" not in columns:
        order_col = columns["order"]
        qty_col = columns["qty"]
        if order_col + 1 < qty_col:
            columns["product"] = order_col + 1
        else:
            raise PlanExcelError("Nie można ustalić kolumny produktu/oznaczenia w planie Excel.")

    missing = [key for key in ("order", "product", "qty", "date", "process") if key not in columns]
    if missing:
        labels = {
            "order": "Nr zlec.",
            "product": "Produkt",
            "qty": "Ilość",
            "date": "Data wysyłki",
            "process": "Proces",
        }
        raise PlanExcelError(
            "Brakuje wymaganych kolumn: " + ", ".join(labels[key] for key in missing) + "."
        )
    return header_row, columns


def _as_order_number(value) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _as_quantity(value):
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    try:
        return float(str(value).strip().replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def _parse_excel_date(value, *, today=None) -> tuple[str, bool]:
    """Zwróć datę ISO i informację, czy rok został zaproponowany automatycznie."""
    if value in (None, ""):
        return "", False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        numeric = float(value)
        if not numeric.is_integer():
            # W polskim Excelu zapis DD,MM może trafić do XLSX jako liczba,
            # np. 22,02 -> 22.02. Nie wolno wtedy czytać jej jako serialu z 1900 r.
            day_text, month_text = f"{numeric:.2f}".split(".")
            day, month = int(day_text), int(month_text)
            if 1 <= day <= 31 and 1 <= month <= 12:
                reference = today or datetime.now().date()
                year = reference.year
                for _ in range(8):
                    try:
                        candidate = datetime(year, month, day).date()
                    except ValueError:
                        year += 1
                        continue
                    if candidate >= reference:
                        return candidate.isoformat(), True
                    year += 1
        try:
            parsed = (datetime(1899, 12, 30) + timedelta(days=numeric)).date()
            return parsed.isoformat(), False
        except (OverflowError, ValueError):
            return str(value), False

    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat(), False
        except ValueError:
            continue

    # Excelowe zapisy bez roku: 22,02 / 22.02 / 22 lis / 22 listopada.
    normalized = unicodedata.normalize("NFKD", text.casefold())
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    normalized = normalized.rstrip(".")
    match = re.fullmatch(r"(\d{1,2})[\s.,/\-]+([a-z]+|\d{1,2})", normalized)
    if not match:
        return text, False

    day = int(match.group(1))
    month_token = match.group(2)
    month_aliases = {
        "sty": 1, "stycz": 1, "stycznia": 1, "styczen": 1,
        "lut": 2, "luty": 2, "lutego": 2,
        "mar": 3, "marca": 3, "marzec": 3,
        "kwi": 4, "kwietnia": 4, "kwiecien": 4,
        "maj": 5, "maja": 5,
        "cze": 6, "czerwca": 6, "czerwiec": 6,
        "lip": 7, "lipca": 7, "lipiec": 7,
        "sie": 8, "sierp": 8, "sierpnia": 8, "sierpien": 8,
        "wrz": 9, "wrzes": 9, "wrzesnia": 9, "wrzesien": 9,
        "paz": 10, "pazdz": 10, "pazdziernika": 10, "pazdziernik": 10,
        "lis": 11, "listopada": 11, "listopad": 11,
        "gru": 12, "grudnia": 12, "grudzien": 12,
    }
    try:
        month = int(month_token) if month_token.isdigit() else month_aliases[month_token]
    except (ValueError, KeyError):
        return text, False
    if not 1 <= month <= 12:
        return text, False

    reference = today or datetime.now().date()
    year = reference.year
    # Jeśli termin w bieżącym roku już minął, proponuj kolejny rok.
    # Pętla obsługuje też 29 lutego w najbliższym prawidłowym roku.
    for _ in range(8):
        try:
            candidate = datetime(year, month, day).date()
        except ValueError:
            year += 1
            continue
        if candidate >= reference:
            return candidate.isoformat(), True
        year += 1
    return text, False


def _as_excel_date(value, *, today=None) -> str:
    """Znormalizuj datę Excel; dla zapisu bez roku zaproponuj rok względem dzisiaj."""
    return _parse_excel_date(value, today=today)[0]

def load_production_plan(path, sheet_name: str = DEFAULT_PLAN_SHEET, *, today=None) -> dict:
    """Wczytaj linie planu produkcji bez modyfikowania źródłowego pliku XLSX."""
    source = Path(path)
    if source.suffix.casefold() != ".xlsx":
        raise PlanExcelError("Wybierz plik Excel w formacie .xlsx.")
    if not source.is_file():
        raise PlanExcelError("Wybrany plik Excel nie istnieje.")

    try:
        with ZipFile(source, "r") as archive:
            shared = _shared_strings(archive)
            sheet_path = _sheet_xml_path(archive, sheet_name)
            yearless_cells = set()
            rows = _sheet_rows(archive, sheet_path, shared, yearless_cells=yearless_cells)
    except PlanExcelError:
        raise
    except (BadZipFile, KeyError, ET.ParseError) as exc:
        raise PlanExcelError(f"Nie można odczytać pliku Excel: {exc}") from exc

    header_row, columns = _header_columns(rows)
    result_rows = []
    skipped_rows = []
    row_warnings = []
    source_rows = 0
    current_order = ""
    current_date = ""
    current_date_raw = ""
    current_date_year_inferred = False
    current_date_rollover_source = ""
    reference_date = today or datetime.now().date()
    named_year = re.fullmatch(r"PLAN\s+((?:19|20)\d{2})", sheet_name.strip(), re.IGNORECASE)
    # Starsze instalacje zachowują dotychczasową propozycję daty w PLAN 2026.
    sheet_year = int(named_year.group(1)) if named_year and sheet_name != DEFAULT_PLAN_SHEET else None

    def in_sheet_year(iso: str) -> str:
        try:
            return date.fromisoformat(iso).replace(year=sheet_year).isoformat()
        except (TypeError, ValueError):
            return ""

    for row_no, cells in rows:
        if row_no <= header_row:
            continue

        # Nie licz pustych, jedynie sformatowanych wierszy jako pozycji planu.
        has_content = any(str(cells.get(columns[key], "") or "").strip()
                          for key in ("order", "product", "qty", "date", "process"))
        if not has_content:
            continue
        source_rows += 1
        explicit_order = _as_order_number(cells.get(columns["order"], ""))
        raw_date_value = cells.get(columns["date"], "")
        explicit_date, explicit_date_year_inferred = _parse_excel_date(raw_date_value, today=reference_date)
        rollover_source = ""
        if explicit_date_year_inferred:
            # Zapis bez roku wymaga potwierdzenia także po 1 stycznia.
            rollover_source = str(raw_date_value).strip()
            if sheet_year is not None:
                explicit_date = in_sheet_year(explicit_date) or explicit_date
        elif (row_no, columns["date"]) in yearless_cells:
            proposed = (in_sheet_year(explicit_date) if sheet_year is not None
                        else _rollover_suggestion(explicit_date, reference_date))
            if proposed and proposed != explicit_date:
                rollover_source, explicit_date = explicit_date, proposed
                explicit_date_year_inferred = True
        invalid_1900_date = False
        if explicit_date:
            try:
                invalid_1900_date = datetime.strptime(explicit_date, "%Y-%m-%d").year <= 1900
            except ValueError:
                pass
        if explicit_order:
            current_order = explicit_order
            current_date = "" if invalid_1900_date else explicit_date
            current_date_raw = "" if invalid_1900_date else rollover_source or str(raw_date_value or "").strip()
            current_date_rollover_source = rollover_source
            current_date_year_inferred = bool(explicit_date_year_inferred and not invalid_1900_date)
        elif explicit_date:
            # Odrzucona data nie może przejść na kolejne wiersze kontynuacji zlecenia.
            current_date = "" if invalid_1900_date else explicit_date
            current_date_raw = "" if invalid_1900_date else rollover_source or str(raw_date_value or "").strip()
            current_date_rollover_source = rollover_source
            current_date_year_inferred = bool(explicit_date_year_inferred and not invalid_1900_date)

        product = str(cells.get(columns["product"], "") or "").strip()
        if not product:
            skipped_rows.append({"source_row": row_no, "reason": "Brak opisu produktu (kolumna B)."})
            continue

        raw_qty = cells.get(columns["qty"], "")
        quantity = _as_quantity(raw_qty)
        issues = []
        if quantity is None:
            issues.append("Brak ilości lub nieprawidłowa wartość ilości.")
        elif quantity <= 0:
            issues.append("Ilość musi być większa od zera.")
        if not current_order:
            issues.append("Brak numeru zlecenia.")
        if invalid_1900_date:
            issues.append(
                f"Data wysyłki z wiersza {row_no} wskazuje rok 1900 lub wcześniejszy; "
                "wartość odrzucono i wymaga ręcznej korekty w Excelu."
            )
        elif not current_date:
            issues.append("Brak daty wysyłki.")
        else:
            try:
                datetime.strptime(current_date, "%Y-%m-%d")
            except ValueError:
                issues.append(f"Nierozpoznana data wysyłki: {current_date}.")
        if issues:
            row_warnings.append({"source_row": row_no, "reasons": issues})
        process = str(cells.get(columns["process"], "") or "").strip()
        result_row = {
            "source_row": row_no,
            "nr_zlec": current_order,
            "produkt": product,
            "ilosc": quantity,
            "data_wysylki": current_date,
            "proces": process,
        }
        if current_date_rollover_source:
            result_row["data_wysylki_rok_do_potwierdzenia"] = current_date_rollover_source
        if current_date_year_inferred:
            result_row["data_wysylki_raw"] = current_date_raw
            result_row["data_wysylki_rok_domyslny"] = True
        elif invalid_1900_date:
            result_row["data_wysylki_raw"] = str(raw_date_value or "").strip()
        result_rows.append(result_row)

    if not result_rows:
        raise PlanExcelError(f"Arkusz „{sheet_name}” nie zawiera pozycji produkcyjnych.")

    return {
        "source_path": str(source.resolve()),
        "source_name": source.name,
        "sheet": sheet_name,
        "header_row": header_row,
        "rows": result_rows,
        "import_diagnostics": {
            "source_rows": source_rows,
            "imported_rows": len(result_rows),
            "skipped_rows": skipped_rows,
            "row_warnings": row_warnings,
        },
    }
