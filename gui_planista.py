# WM-VERSION: 0.1
# Plik: gui_planista.py
# version: 1.7
# Zmiany 1.7:
# - czytelniejszy wymiar detalu i nazwa surowca na karcie A5;
# - graficzny rozkrój sztang według aktualnego planu (rzaz i resztka);
# - pozostałe pola oraz kod QR pozostają bez zmian.
# Zmiany 1.6:
# - doprecyzowano, że kolumna rezerwacji surowca pochodzi z Magazynu i dotyczy bieżącego zlecenia.
# Zmiany 1.5:
# - operacje na karcie do druku mają osobne pola do ręcznego odhaczania;
# - karta używa określenia „Grubość piły/taśmy” zamiast technicznego „rzaz”.
# Zmiany 1.4:
# - karta pokazuje standardową długość sztangi i liczbę sztang potrzebnych do cięcia;
# - wartości liniowe w mm pokazują też metry, a opis rzazu wyjaśnia jego znaczenie.
# Zmiany 1.3:
# - karta zlecenia pokazuje surowiec i normę zużycia na sztukę oraz łączne zapotrzebowanie;
# - wydruk jest archiwizowany w aktywnym WM_ROOT/data/zlecenia/karty zamiast w TEMP.
# Zmiany 1.2:
# - termin zlecenia wybierany z kalendarza zamiast ręcznego wpisywania;
# - pole terminu jest tylko do odczytu i ma zielone oznaczenie;
# - użytkownik widzi DD-MM-RR, a do danych nadal trafia YYYY-MM-DD.
# Zmiany 1.1:
# - dodano małe zlecenie warsztatowe A5 z podglądem w przeglądarce;
# - wydruk zawiera półprodukty: potrzeba / z magazynu / do wykonania i operacje.

from __future__ import annotations

import base64
import calendar
import html
import io
import math
import os
import tkinter as tk
import webbrowser

import qrcode
from datetime import date, datetime
from pathlib import Path
from tkinter import messagebox, ttk

import zlecenia_logika as ZL
from core.root_paths import get_data_root


def _fmt_qty(value):
    try:
        number = float(value or 0)
    except Exception:
        return str(value or "")
    return str(int(number)) if number.is_integer() else f"{number:.3f}".rstrip("0").rstrip(".")


def _fmt_linear(value, unit=""):
    txt = _fmt_qty(value)
    u = str(unit or "").strip()
    if u.lower() in {"mm", "milimetr", "milimetry", "milimetrów"}:
        try:
            meters = float(value or 0) / 1000.0
            return f"{txt} mm ({_fmt_qty(meters)} m)"
        except Exception:
            pass
    return f"{txt} {u}".strip()


def _display_date(value):
    raw = str(value or "").strip()
    if not raw:
        return ""
    for fmt in ("%Y-%m-%d", "%d-%m-%y", "%d-%m-%Y"):
        try:
            return __import__("datetime").datetime.strptime(raw, fmt).strftime("%d-%m-%y")
        except ValueError:
            continue
    return raw


def _iso_date(value):
    raw = str(value or "").strip()
    if not raw:
        return ""
    for fmt in ("%d-%m-%y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return __import__("datetime").datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError("Wpisz termin w formacie DD-MM-RR albo wybierz go z kalendarza.")


def _open_date_calendar(parent, variable):
    try:
        initial_iso = _iso_date(variable.get())
        initial = date.fromisoformat(initial_iso) if initial_iso else date.today()
    except Exception:
        initial = date.today()

    picker = tk.Toplevel(parent)
    picker.title("Wybierz termin")
    picker.resizable(False, False)
    picker.transient(parent)
    picker.grab_set()

    state = {"year": initial.year, "month": initial.month}
    month_names = [
        "Styczeń", "Luty", "Marzec", "Kwiecień", "Maj", "Czerwiec",
        "Lipiec", "Sierpień", "Wrzesień", "Październik", "Listopad", "Grudzień",
    ]

    top = ttk.Frame(picker, padding=(10, 10, 10, 4))
    top.pack(fill="x")
    title_var = tk.StringVar()
    body = ttk.Frame(picker, padding=(10, 4, 10, 10))
    body.pack(fill="both", expand=True)

    def close_picker():
        try:
            picker.grab_release()
        except Exception:
            pass
        picker.destroy()
        try:
            parent.grab_set()
        except Exception:
            pass

    def pick_day(day):
        chosen = date(state["year"], state["month"], int(day))
        variable.set(chosen.strftime("%d-%m-%y"))
        close_picker()

    def render_month():
        for child in body.winfo_children():
            child.destroy()
        title_var.set(f"{month_names[state['month'] - 1]} {state['year']}")
        for col, label in enumerate(("Pn", "Wt", "Śr", "Cz", "Pt", "So", "Nd")):
            ttk.Label(body, text=label, width=4, anchor="center").grid(
                row=0, column=col, padx=1, pady=(0, 4)
            )
        for row_idx, week in enumerate(
            calendar.monthcalendar(state["year"], state["month"]), start=1
        ):
            for col_idx, day in enumerate(week):
                if day == 0:
                    ttk.Label(body, text="", width=4).grid(row=row_idx, column=col_idx)
                    continue
                ttk.Button(
                    body,
                    text=str(day),
                    width=4,
                    command=lambda d=day: pick_day(d),
                ).grid(row=row_idx, column=col_idx, padx=1, pady=1)

    def move_month(delta):
        month = state["month"] + int(delta)
        year = state["year"]
        if month < 1:
            month = 12
            year -= 1
        elif month > 12:
            month = 1
            year += 1
        state["year"], state["month"] = year, month
        render_month()

    ttk.Button(top, text="◀", width=3, command=lambda: move_month(-1)).pack(side="left")
    ttk.Label(top, textvariable=title_var, width=20, anchor="center").pack(side="left", padx=8)
    ttk.Button(top, text="▶", width=3, command=lambda: move_month(1)).pack(side="left")
    picker.protocol("WM_DELETE_WINDOW", close_picker)
    render_month()


def _work_order_output_path(order):
    """Zwraca trwałą ścieżkę karty w aktywnym ROOT danych WM."""
    raw_id = str(order.get("id") or "bez_id")
    safe_id = "".join(ch for ch in raw_id if ch.isalnum() or ch in ("-", "_")) or "bez_id"
    folder = get_data_root() / "zlecenia" / "karty"
    folder.mkdir(parents=True, exist_ok=True)
    from planista_work_revision import revision_label
    tag = revision_label(order)
    return folder / f"zlecenie_{safe_id}{'_' + tag if tag else ''}.html"


def _work_order_qr_payload(order, *, part_number=None) -> str:
    order_id = str((order or {}).get("id") or "").strip()
    if not order_id:
        return ""
    suffix = f":PART:{part_number}" if part_number is not None else ""
    return f"WM:PLANISTA:ORDER:{order_id}{suffix}"


def _work_order_qr_data_uri(order, *, part_number=None) -> str:
    payload = _work_order_qr_payload(order, part_number=part_number)
    if not payload:
        return ""
    image = qrcode.make(payload)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"



def _cutting_diagrams_html(order, raw_summary, *, part_label=""):
    """Rysunki rozkroju do karty A5, bez zmian stanu magazynu i obliczeń BOM."""
    cuts_by_raw = {}
    try:
        saw = max(0.0, float(order.get("rzaz_mm", 2) or 0))
    except (TypeError, ValueError):
        saw = 0.0

    for semi in (order.get("plan_polprodukty") or {}).values():
        if not isinstance(semi, dict):
            continue
        raw = semi.get("surowiec") or {}
        if not isinstance(raw, dict):
            continue
        code = str(raw.get("kod") or raw.get("id") or "").strip()
        unit = str(raw.get("jednostka") or "").strip().lower()
        if not code or unit not in {"mm", "milimetr", "milimetry", "milimetrów"}:
            continue
        try:
            detail = float(raw.get("ilosc_na_szt") or 0)
            amount = float(semi.get("do_wykonania", semi.get("ilosc", 0)) or 0)
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(detail) and math.isfinite(amount)) or detail <= 0 or amount <= 0:
            continue
        name = str(semi.get("nazwa") or "Detal")
        cuts_by_raw.setdefault(code, []).extend(
            [(detail + saw, detail, name)] * int(math.ceil(amount - 1e-9))
        )

    sections = []
    for code, info in (raw_summary or {}).items():
        if not isinstance(info, dict) or str(info.get("blad_ciecia") or "").strip():
            continue
        cut_list = cuts_by_raw.get(str(code), [])
        try:
            bar_length = float(info.get("dlugosc_sztangi_mm") or 0)
        except (TypeError, ValueError):
            continue
        if not cut_list or not math.isfinite(bar_length) or bar_length <= 0:
            continue
        if any(length > bar_length + 1e-9 for length, _detail, _name in cut_list):
            continue

        # Tak samo jak kalkulator sztang: best-fit decreasing.
        bars = []
        remaining = []
        for segment in sorted(cut_list, key=lambda row: row[0], reverse=True):
            length = segment[0]
            eligible = [idx for idx, free in enumerate(remaining) if free + 1e-9 >= length]
            if eligible:
                idx = min(eligible, key=lambda n: remaining[n] - length)
                bars[idx].append(segment)
                remaining[idx] -= length
            else:
                bars.append([segment])
                remaining.append(bar_length - length)

        grouped = {}
        for bar in bars:
            pattern = tuple((detail, name) for _length, detail, name in bar)
            grouped[pattern] = grouped.get(pattern, 0) + 1

        try:
            required_bars = max(len(bars), int(info.get("sztangi_potrzebne") or 0))
        except (TypeError, ValueError, OverflowError):
            required_bars = len(bars)

        patterns_html = []
        for number, (pattern, multiplier) in enumerate(grouped.items(), 1):
            if number > 12:
                break
            scale = 800.0 / bar_length
            position = 0.0
            segments = []
            descriptions = []
            for detail, name in pattern:
                x = position * scale
                width = detail * scale
                tooltip = html.escape(f"{name}: {_fmt_qty(detail)} mm", quote=True)
                segments.append(
                    f"<rect x='{x:.3f}' y='9' width='{width:.3f}' height='42' "
                    f"fill='#e5e5e5' stroke='#fff'><title>{tooltip}</title></rect>"
                )
                if width >= 100:
                    segments.append(
                        f"<text x='{x + width / 2:.3f}' y='35' text-anchor='middle' "
                        f"font-size='19' font-weight='bold' fill='#000000'>"
                        f"{html.escape(_fmt_qty(detail))} mm</text>"
                    )
                position += detail
                if saw > 0:
                    saw_x = position * scale
                    # Wąski rzaz jest podkreślony wizualnie, opis podaje realną wartość.
                    segments.append(
                        f"<line x1='{saw_x:.3f}' x2='{saw_x:.3f}' y1='9' y2='51' "
                        f"stroke='#111111' stroke-width='3'/>"
                    )
                    position += saw
                descriptions.append(f"{html.escape(_fmt_qty(detail))} mm")

            remainder = max(0.0, bar_length - position)
            remainder_width = remainder * scale
            if remainder_width > 0:
                segments.append(
                    f"<rect x='{position * scale:.3f}' y='9' width='{remainder_width:.3f}' "
                    f"height='42' fill='#b3b3b3'><title>Resztka: "
                    f"{html.escape(_fmt_qty(remainder))} mm</title></rect>"
                )
                if remainder_width >= 100:
                    segments.append(
                        f"<text x='{(position + remainder / 2) * scale:.3f}' y='35' "
                        f"text-anchor='middle' font-size='18' font-weight='bold' "
                        f"fill='#000000'>{html.escape(_fmt_qty(remainder))} mm</text>"
                    )
            diagram = (
                "<svg class='cut-diagram' viewBox='0 0 800 59' "
                "xmlns='http://www.w3.org/2000/svg' role='img' "
                f"aria-label='Rozkrój sztangi {_fmt_qty(bar_length)} mm'>"
                f"{''.join(segments)}"
                "<rect x='0.5' y='8.5' width='799' height='43' "
                "fill='none' stroke='#333' stroke-width='1'/></svg>"
            )
            patterns_html.append(
                "<div class='cut-pattern'>"
                f"<b>Wariant {number} — {multiplier} × sztanga "
                f"{html.escape(_fmt_qty(bar_length))} mm</b>"
                f"{diagram}"
                "<div class='cut-legend'>"
                f"Cięcia: {' + '.join(descriptions)} | "
                f"grubość piły/taśmy: {html.escape(_fmt_qty(saw))} mm na cięcie | "
                f"<b>resztka: {html.escape(_fmt_qty(remainder))} mm / sztangę</b>"
                "</div></div>"
            )

        extra = required_bars - len(bars)
        notes = []
        if extra > 0:
            notes.append(
                f"Dodatkowe sztangi wynikające z normy zapotrzebowania: "
                f"<b>{extra}</b> (bez przypisanego rozkroju)."
            )
        if len(grouped) > 12:
            notes.append(
                f"Pokazano 12 z {len(grouped)} różnych wariantów rozkroju."
            )
        sections.append(
            "<section class='cut-material'>"
            f"<div class='cut-material-head'><b>"
            f"{html.escape(part_label + ' · ') if part_label else ''}SUROWIEC: "
            f"{html.escape(str(info.get('nazwa') or code))}</b>"
            f"<span>Sztangi: {required_bars} × "
            f"{html.escape(_fmt_qty(bar_length))} mm</span></div>"
            f"{''.join(patterns_html)}"
            + "".join("<p class='cut-legend'>" + note + "</p>" for note in notes)
            + "</section>"
        )
    if not sections:
        return ""
    diagrams = "".join(sections)
    if part_label:
        return diagrams
    return (
        "<h2>Plan cięcia sztang</h2>" + diagrams
        + "<p class='cut-legend'>Jasne pola: detale; kreski: rzaz; "
        "ciemne pole: resztka. Resztka nie oznacza automatycznie złomu "
        "ani przyjęcia do Magazynu.</p>"
    )



def _semiproduct_thumbnail_data_uri(code):
    """Zwraca osadzoną miniaturę półproduktu do samodzielnego wydruku HTML."""
    try:
        import bom

        record = bom.get_polprodukt(str(code))
        # Starsze karty mogą mieć tylko oryginalne zdjęcie bez miniatury.
        relative = str(record.get("zdjecie_miniatura") or record.get("zdjecie") or "").strip()
        if not relative:
            return ""
        root = get_data_root().resolve()
        image_path = (root / relative).resolve()
        image_path.relative_to(root)
        if not image_path.is_file():
            return ""
        suffix = image_path.suffix.lower()
        mime = "image/png" if suffix == ".png" else "image/jpeg"
        encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{encoded}"
    except Exception:
        return ""


def _product_print_name(order):
    """Nazwa produktu z kartoteki; kod pozostaje widoczny jako identyfikator."""
    code = str(order.get("produkt") or order.get("product_code") or "").strip()
    name = str(order.get("produkt_nazwa") or order.get("nazwa_produktu") or "").strip()
    if not name and code:
        try:
            import bom

            product = bom.get_produkt(code, version=order.get("version") or None)
            name = str(product.get("nazwa") or product.get("name") or "").strip()
        except Exception:
            try:
                name = next(
                    (str(item.get("nazwa") or "").strip()
                     for item in ZL.list_produkty()
                     if str(item.get("kod") or "") == code),
                    "",
                )
            except Exception:
                name = ""
    return name or code or "—"


def _product_thumbnail_data_uri(order):
    """Osadza w wydruku odpowiednio duże zdjęcie z wersji produktu na zleceniu."""
    code = str(order.get("produkt") or order.get("product_code") or "").strip()
    if not code:
        return ""
    try:
        import bom
        from PIL import Image
        from planista_product_media_runtime import order_product_preview

        product = bom.get_produkt(code, version=order.get("version") or None)
        image = order_product_preview(get_data_root(), product, (600, 540), original=True)
        if image is None:
            return ""
        background = Image.new("RGB", image.size, "white")
        background.paste(image, mask=image.getchannel("A"))
        output = io.BytesIO()
        background.save(output, "JPEG", quality=88, optimize=True)
        encoded = base64.b64encode(output.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{encoded}"
    except Exception:
        return ""


def _print_timestamp(value):
    raw = str(value or "").strip()
    if not raw:
        return "brak danych"
    try:
        return datetime.fromisoformat(raw).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return raw


def _work_order_dates(order):
    """Data BOM dotyczy wersji zlecenia, a nie aktualnej kartoteki."""
    bom_date = ""
    outdated = ""
    code = str(order.get("produkt") or order.get("product_code") or "").strip()
    version = str(order.get("version") or "").strip()
    if code and version:
        try:
            import bom

            selected = bom.get_produkt(code, version=version)
            bom_date = selected.get("bom_updated_at") or ""
        except Exception:
            pass
        try:
            import bom

            current = bom.get_produkt(code)
            current_version = str(current.get("version") or "").strip()
            if current_version and current_version != version:
                outdated = (
                    f"UWAGA: aktualny BOM {current_version}; "
                    f"zmiana: {_print_timestamp(current.get('bom_updated_at'))}. "
                    "Karta dotyczy wersji zapisanej w zleceniu."
                )
        except Exception:
            pass
    changes = [
        str(event.get("kiedy") or "")
        for event in (order.get("historia") or [])
        if isinstance(event, dict) and event.get("kiedy")
        and str(event.get("co") or "").strip().lower() != "utworzenie"
    ]
    return _print_timestamp(bom_date), _print_timestamp(changes[-1] if changes else ""), outdated


def _print_material_group(rec):
    raw = rec.get("surowiec") or {}
    if not isinstance(raw, dict):
        raw = {}
    code = str(raw.get("kod") or raw.get("id") or "").strip()
    if code:
        return (0, code)
    name = str(raw.get("nazwa") or "").strip()
    return (1, name)


def _sorted_work_order_items(order, raw_summary):
    """Sortuj kopię listy do wydruku; nie zmieniaj planu produkcji."""
    def sort_key(item):
        code, rec = item
        raw = rec.get("surowiec") or {}
        if not isinstance(raw, dict):
            raw = {}
        group = _print_material_group(rec)
        info = raw_summary.get(group[1], {}) if isinstance(raw_summary, dict) and group[0] == 0 else {}
        unit = str(info.get("jednostka") or raw.get("jednostka") or "").strip().lower()
        length = None
        if unit in {"mm", "milimetr", "milimetry", "milimetrów"}:
            try:
                value = float(raw.get("ilosc_na_szt"))
                if math.isfinite(value) and value >= 0:
                    length = value
            except (TypeError, ValueError, OverflowError):
                pass
        name = str(rec.get("nazwa") or code)
        return (group[0], group[1].casefold(), group[1],
                length is None, -(length or 0), name.casefold(), str(code))

    items = [(code, rec) for code, rec in (order.get("plan_polprodukty") or {}).items()
             if isinstance(rec, dict)]
    return sorted(items, key=sort_key)


def _work_order_html(order):
    from config_manager import ConfigManager
    from planista_order_parts import cutting_parts, part_diagrams_enabled, saved_parts

    from planista_print_history import A4_DIAGRAMS_SNAPSHOT

    diagrams = order.get(A4_DIAGRAMS_SNAPSHOT)
    if diagrams is None:
        diagrams = part_diagrams_enabled(ConfigManager())
    parts = saved_parts(order)
    if not parts:
        return _work_order_html_single(order, show_part_diagrams=diagrams)
    try:
        raw = ZL.material_bar_summary(order, pack_bars=False)
    except Exception:
        raw = {
            str(code): dict(record)
            for code, record in (order.get("zapotrzebowanie_surowce") or {}).items()
            if isinstance(record, dict)
        }

    # Jeden dokument, ale wyłącznie samodzielne karty robocze partii.
    # Nie doklejamy starej karty dla całości ani nie tworzymy nowych zleceń.
    head = ""
    sheets = []
    from planista_batch_progress import batch_progress_rows

    progress = batch_progress_rows(order)
    for part in cutting_parts(order, raw, parts):
        part["progress"] = progress.get(part["number"], {})
        document = _work_order_html_single(
            order, part=part, part_count=len(parts), show_part_diagrams=diagrams,
        )
        current_head, _, body = document.partition("<body>")
        if not head:
            head = current_head
        body, _, _ = body.partition("<script>")
        sheets.append(
            f"<section class='part-sheet' data-part='{part['number']}'>{body}</section>"
        )
    return (head + "<body>" + "".join(sheets)
            + "<script>window.addEventListener('load',()=>setTimeout(()=>window.print(),250));</script>"
            + "</body></html>")


def _work_order_html_single(order, *, part=None, part_count=0, show_part_diagrams=False):
    from planista_order_parts import parts_html

    invalid_parts = part is None and bool(order.get("partie"))
    show_bars_col = not invalid_parts and (part is None or show_part_diagrams)
    order_has_material_shortage = bool(order.get("braki"))
    if part is not None:
        raw_summary = part["raw"]
        order = {**order, "plan_polprodukty": part["plan"], "braki": []}
    else:
        try:
            raw_summary = ZL.material_bar_summary(order, pack_bars=not invalid_parts)
        except Exception:
            raw_summary = {
                str(code): dict(rec)
                for code, rec in (order.get("zapotrzebowanie_surowce") or {}).items()
                if isinstance(rec, dict)
            }

    from planista_work_revision import revision_label
    tag = revision_label(order)
    revision_meta = (f"<div><b>Rewizja karty:</b> {tag} · zastępuje wcześniejszy wydruk</div>" if tag else "")
    rows = []
    previous_group = None
    for position, (code, rec) in enumerate(_sorted_work_order_items(order, raw_summary), 1):
        operation_names = [
            str(x).strip()
            for x in (rec.get("czynnosci") or [])
            if str(x).strip()
        ]
        recorded = (part.get("progress") or {}).get(str(code), {}) if part else {}
        by_name = {row["nazwa"]: row for row in recorded.get("operacje") or []}
        operations = (
            "".join(
                f"<div class='operation'><span class='check-box'>"
                f"{'✓' if by_name.get(name, {}).get('wykonana') else ''}</span>"
                f"{html.escape(name)}"
                + (f" · {_fmt_qty(by_name[name]['wykonano'])}/{_fmt_qty(by_name[name]['do_wykonania'])} szt."
                   if name in by_name else "")
                + "</div>"
                for name in operation_names
            )
            or "—"
        )
        if recorded.get("blokada_operacji"):
            operations += "<div class='small'>Postęp nieprzypisany do partii. Sprawdź w WM.</div>"
        raw = rec.get("surowiec") or {}
        if not isinstance(raw, dict):
            raw = {}
        raw_code = str(raw.get("kod") or raw.get("id") or "—")
        raw_info = raw_summary.get(raw_code, {}) if isinstance(raw_summary, dict) else {}
        raw_name = str(raw.get("nazwa") or raw_info.get("nazwa") or raw_code)
        group = _print_material_group(rec)
        if group != previous_group:
            if group[0] == 0:
                group_name = str(raw_info.get("nazwa") or raw_name)
                label = group[1] if group_name == group[1] else f"{group[1]} — {group_name}"
            else:
                label = group[1] or "Brak przypisanego surowca"
            rows.append(f"<tr class='material-group'><td colspan='4'>{html.escape(label)}</td></tr>")
            previous_group = group
        raw_unit = str(raw_info.get("jednostka") or raw.get("jednostka") or "")
        per_piece_value = raw.get("ilosc_na_szt")
        if per_piece_value in (None, ""):
            per_piece_text = "—"
        else:
            is_linear = raw_unit.strip().lower() in {"mm", "milimetr", "milimetry", "milimetrów"}
            measure_label = "Długość detalu" if is_linear else "Ilość na półprodukt"
            per_piece_text = (
                f"<span class='cut-major'>{html.escape(_fmt_qty(per_piece_value))} "
                f"{html.escape(raw_unit)}</span>"
                + ("" if is_linear else f"{measure_label}: {_fmt_linear(per_piece_value, raw_unit)}")
            )
            if is_linear:
                try:
                    with_cut = float(per_piece_value or 0) + max(0.0, float(order.get("rzaz_mm", 2) or 0))
                    per_piece_text += (
                        f"Zużycie z rzazem: <b>{_fmt_qty(with_cut)} mm / szt.</b>"
                    )
                except Exception:
                    pass
        qty_text = (
            f"Potrzeba: {_fmt_qty(rec.get('potrzeba', rec.get('ilosc', 0)))}<br>"
            f"Z magazynu: {_fmt_qty(rec.get('z_magazynu', 0))}<br>"
            f"Do wykonania: <b class='qty-major'>{_fmt_qty(rec.get('do_wykonania', rec.get('ilosc', 0)))}</b>"
        )
        thumb_uri = _semiproduct_thumbnail_data_uri(code)
        thumb_html = (
            f"<img class='semi-thumb' alt='Zdjęcie {html.escape(str(rec.get('nazwa') or code))}' src='{thumb_uri}'>"
            if thumb_uri else "<div class='semi-thumb semi-thumb-empty' aria-label='Brak zdjęcia'></div>"
        )
        rows.append(
            "<tr>"
            f"<td><div class='semi-cell'>{thumb_html}<div><span class='small'>Poz. {position:02d}</span><br><b>{html.escape(str(rec.get('nazwa') or code).replace('_', ' '))}</b><br><span class='small'>{html.escape(str(code))}</span></div></div></td>"
            f"<td>{qty_text}</td>"
            f"<td><b class='cut-raw-name'>{html.escape(raw_name)}</b><br><span class='small'>{html.escape(raw_code)}</span><br>"
            f"{per_piece_text}</td>"
            f"<td>{operations}</td>"
            "</tr>"
        )

    raw_total_rows = []
    reservations = order.get("rezerwacje_surowce") or {}
    for code, rec in (raw_summary or {}).items():
        if not isinstance(rec, dict):
            continue
        unit = str(rec.get("jednostka") or "")
        reserved = reservations.get(code, 0) if isinstance(reservations, dict) else 0
        bar_length = float(rec.get("dlugosc_sztangi_mm", 0) or 0)
        bars = rec.get("sztangi_potrzebne")
        bars_text = "—" if bars is None else ("wg rozkroju" if part is not None else _fmt_qty(bars))
        error = str(rec.get("blad_ciecia") or "").strip()
        warning = f"<br><span class='warn-inline'>{html.escape(error)}</span>" if error else ""
        if show_bars_col:
            bars_text += warning
        raw_total_rows.append(
            "<tr>"
            f"<td><b>{html.escape(str(rec.get('nazwa') or code))}</b><br><span class='small'>{html.escape(str(code))}</span>"
            f"{'' if show_bars_col else warning}</td>"
            f"<td><b>{html.escape(_fmt_linear(rec.get('ilosc', 0), unit))}</b></td>"
            f"<td>{html.escape(_fmt_linear(bar_length, 'mm')) if bar_length > 0 else '—'}</td>"
            + (f"<td><b>{bars_text}</b></td>" if show_bars_col else "")
            + f"<td>{'Wspólna' if part is not None else html.escape(_fmt_linear(reserved, unit))}</td>"
            "</tr>"
        )
    raw_total_block = ""
    if raw_total_rows:
        heading = "Surowiec liniowy dla partii" if part is not None else "Surowiec do pobrania i cięcia"
        bars_header = "" if not show_bars_col else (
            "<th>Sztangi (patrz rozkrój)</th>" if part is not None else "<th>Potrzeba sztang</th>"
        )
        stock_note = ("Rezerwacja surowca pozostaje wspólna dla zlecenia."
                      if part is not None else
                      "<b>Zarezerwowano z magazynu</b> = ilość surowca już zablokowana w Magazynie dla tego zlecenia.")
        raw_total_block = (
            f"<h2>{heading}</h2>"
            "<table><thead><tr><th>Surowiec</th><th>Razem</th>"
            f"<th>Standardowa sztanga</th>{bars_header}<th>Zarezerwowano z magazynu</th></tr></thead>"
            f"<tbody>{''.join(raw_total_rows)}</tbody></table>"
            f"<p class='small stock-note'>{stock_note}</p>"
        )

    if part is not None:
        cutting_diagrams_block = ""
        if show_part_diagrams:
            cutting_diagrams_block = _cutting_diagrams_html(
                {**order, "plan_polprodukty": part["semis"]}, raw_summary,
                part_label=f"Partia {part['number']}/{part_count}",
            ) or "<p class='small'>Brak rozkroju sztang do pokazania dla tej partii.</p>"
    elif invalid_parts:
        cutting_diagrams_block = "<div class='bom-warning'>Plan cięcia wstrzymany do korekty partii.</div>"
    else:
        cutting_diagrams_block = _cutting_diagrams_html(order, raw_summary) if show_part_diagrams else ""

    shortage_rows = []
    for rec in order.get("braki") or []:
        shortage_raw = raw_summary.get(str(rec.get("kod") or ""), {})
        shortage_unit = shortage_raw.get("jednostka") or rec.get("jednostka") or ""
        shortage_rows.append(
            f"<li>{html.escape(str(rec.get('nazwa') or rec.get('kod') or ''))}: "
            f"brakuje <b>{html.escape(_fmt_qty(rec.get('brakuje', 0)))} {html.escape(str(shortage_unit))}</b></li>"
        )
    shortage_block = ""
    if shortage_rows:
        shortage_block = "<div class='warn'><b>Braki surowca / do zamówienia</b><ul>" + "".join(shortage_rows) + "</ul></div>"
    elif part is not None and order_has_material_shortage:
        shortage_block = ("<p class='small'><b>Zlecenie ma braki surowca.</b> "
                          "Sprawdź dostępność w Planiscie przed rozpoczęciem partii.</p>")

    try:
        ordered = float(order.get("ilosc", 0) or 0)
        done = float(order.get("wykonano", 0) or 0)
        remaining = max(0.0, ordered - done)
    except Exception:
        remaining = 0.0

    qr_kwargs = {"part_number": part["number"]} if part is not None else {}
    qr_payload = _work_order_qr_payload(order, **qr_kwargs)
    qr_data_uri = _work_order_qr_data_uri(order, **qr_kwargs)
    product_name = _product_print_name(order)
    product_code = str(order.get("produkt") or order.get("product_code") or "—")
    product_image_uri = _product_thumbnail_data_uri(order)
    product_image_html = (
        f"<img class='product-thumb' alt='Zdjęcie produktu {html.escape(product_name)}' src='{product_image_uri}'>"
        if product_image_uri else ""
    )
    product_block_class = "product-block has-photo" if product_image_uri else "product-block"

    bom_date, order_date, outdated = _work_order_dates(order)
    warning_html = f"<div class='bom-warning'>{html.escape(outdated)}</div>" if outdated else ""
    notes = str(order.get("uwagi") or "").strip()
    notes_html = f"<div class='notes'><b>Uwagi:</b> {html.escape(notes)}</div>" if notes else ""
    printed_at = datetime.now().strftime("%d.%m.%Y %H:%M")
    banner = ""
    part_plan_note = ""
    if part is not None:
        banner = (
            f"<header class='part-sheet-banner'><b>PARTIA {part['number']} / {part_count}</b>"
            f"<span>{part['quantity']} szt. wyrobu</span></header>"
        )
        scope = _fmt_qty(part["scope"])
        if part["scope"] != part["quantity"]:
            banner += f"<p class='small'>W aktualnym planie tej partii: {scope} szt. wyrobu.</p>"
        quant_meta = f"<div><b>Plan partii:</b> {part['quantity']} szt.</div>"
        part_plan_note = (
            "<p class='small'>Otwórz tę partię kodem QR w WMM 0.5.41 lub nowszym. "
            "Ilości przy operacjach pokazują stan w chwili wydruku. "
            + ("Rozkrój bez przekładania resztek między partiami." if show_part_diagrams else "")
            + "</p>"
        )
        history = []
        for code, record in (part.get("progress") or {}).items():
            if code in part["plan"]:
                continue
            ops = record.get("operacje") or []
            if not ops:
                continue
            summary = "; ".join(
                f"{html.escape(row['nazwa'])}: {_fmt_qty(row['wykonano'])}/{_fmt_qty(row['do_wykonania'])} szt."
                for row in ops
            )
            history.append(f"<li>{html.escape(code)} · {summary}</li>")
        if history:
            part_plan_note += (
                "<div class='small'><b>Postęp pozycji poza aktualnym planem materiałowym:</b>"
                "<ul>" + "".join(history) + "</ul></div>"
            )
    else:
        quant_meta = (
            f"<div><b>Zamówienie:</b> {html.escape(_fmt_qty(order.get('ilosc', 0)))}</div>"
            f"<div><b>Wykonano:</b> {html.escape(_fmt_qty(order.get('wykonano', 0)))}</div>"
            f"<div><b>Pozostało:</b> {html.escape(_fmt_qty(remaining))}</div>"
        )
    return f"""<!doctype html>
<html lang='pl'><head><meta charset='utf-8'><title>Zlecenie {html.escape(str(order.get('id') or ''))}</title>
<style>
@page {{ size: A4 portrait; margin: 8mm; @bottom-right {{ content: 'Strona ' counter(page) ' / ' counter(pages); font-size: 7pt; }} }}
body {{ font-family: Arial, sans-serif; font-size: 9.5pt; color:#111; margin:0; }}
h1 {{ font-size:15pt; margin:0; }}
h2 {{ font-size:11pt; margin:4mm 0 2mm; }}
.header {{ display:flex; justify-content:space-between; align-items:flex-start; gap:2mm; margin-bottom:1mm; }}
.header-title {{ flex:1 1 auto; min-width:0; }}
.product-block {{ flex:0 1 61mm; display:flex; align-items:center; gap:2mm; min-width:0; font-size:8pt; }}
.product-block.has-photo {{ flex:0 1 82mm; }}
.product-thumb {{ display:block; width:40mm; height:36mm; object-fit:contain; flex:0 0 40mm; border:none; }}
.product-info {{ min-width:0; flex:1 1 auto; overflow-wrap:anywhere; }}
.product-name {{ display:block; font-size:11.5pt; font-weight:800; line-height:1.15; }}
.product-code {{ display:block; font-size:8pt; overflow-wrap:anywhere; }}
.semi-thumb-empty {{ box-sizing:border-box; background:#fff; }}
.qr-block {{ flex:0 0 26mm; text-align:center; font-size:6.7pt; line-height:1.15; color:#333; }}
.qr-block img {{ width:24mm; height:24mm; display:block; margin:0 auto 1mm; image-rendering:pixelated; }}
.meta {{ display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:0.6mm 2mm; margin-bottom:2mm; font-size:8pt; }}
.wide {{ grid-column:1 / -1; }}
.warn-inline {{ color:#111; font-size:7.5pt; font-weight:bold; }}
table {{ width:100%; border-collapse:collapse; font-size:8.5pt; page-break-inside:auto; }}
tr {{ page-break-inside:avoid; }}
th,td {{ border:1px solid #555; padding:0.8mm 1mm; vertical-align:middle; overflow-wrap:anywhere; }}
th {{ background:#eee; }}
.warn {{ margin-top:4mm; border:2px solid #111; padding:2mm; }}
.notes {{ margin-top:2mm; border:1px solid #777; padding:1mm; }}
.small {{ font-size:7.5pt; color:#555; }}
.semi-cell {{ display:flex; align-items:center; gap:1.2mm; }}
.semi-cell > div:last-child {{ min-width:0; }}
.semi-thumb {{ display:block; width:15mm; height:15mm; flex:0 0 15mm; object-fit:contain; margin:0; border:0.25mm solid #bbb; }}
.qty-major {{ display:block; font-size:18pt; line-height:1; }}
h3 {{ font-size:10pt; margin:3mm 0 1mm; break-after:avoid; }}
/* Separacja dotyczy także podglądu w przeglądarce. */
.part-sheet + .part-sheet {{ break-before:page; page-break-before:always; }}
.part-sheet-banner {{ border:2px solid #111; display:flex; justify-content:space-between;
    align-items:center; padding:3mm 4mm; font-size:16pt; break-after:avoid; }}
.part-sheet-banner b {{ font-size:22pt; }}

.part-title {{ padding:1mm 0; break-after:avoid; font-size:9pt; }}
.part-grid {{ display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:1mm; margin-bottom:2mm; }}
.part-card {{ display:flex; align-items:center; gap:1mm; border:1px solid #777; padding:1mm; break-inside:avoid; font-size:8pt; }}
.bom-warning {{ border:1px solid #333; padding:1mm; margin-bottom:1.5mm; font-weight:bold; font-size:8pt; }}
thead {{ display:table-header-group; }}
.semi-table {{ table-layout:fixed; }}
.material-group {{ break-after:avoid; page-break-after:avoid; }}
.material-group td {{ background:#ededed; color:#000; font-size:8pt; font-weight:bold; padding:0.6mm 1mm; border-top:1.5px solid #111; }}
@media print {{ .material-group td {{ print-color-adjust:exact; -webkit-print-color-adjust:exact; }} }}
.product-thumb, .semi-thumb {{ filter:grayscale(100%); }}
.operation {{ display:flex; align-items:center; gap:1mm; margin:0.4mm 0; }}
.check-box {{ display:inline-block; width:3.2mm; height:3.2mm; border:1.2px solid #111; flex:0 0 3.2mm; }}
.operations-note {{ margin-top:1mm; padding:1mm 1.5mm; border:1px solid #777; font-weight:bold; }}
.stock-note {{ margin:1.5mm 0 0; }}
.cut-major {{ display:block; font-size:16pt; font-weight:800; line-height:1.05; margin:0.3mm 0; }}
.cut-raw-name {{ font-size:9pt; line-height:1.1; }}
.cut-material {{ border:1px solid #777; padding:2mm; margin:2.5mm 0; break-inside:avoid; }}
.cut-material-head {{ display:flex; justify-content:space-between; gap:2mm; align-items:center; font-size:9.5pt; }}
.cut-material-head span {{ font-weight:bold; }}
.cut-pattern {{ margin-top:2mm; break-inside:avoid; }}
.cut-diagram {{ width:100%; height:auto; display:block; margin:1mm 0 0.4mm; }}
.cut-legend {{ font-size:8pt; line-height:1.3; margin:1mm 0; }}
</style></head><body>
{banner}
<div class='header'>
  <div class='header-title'>
    <h1>{'PARTIA DO WYKONANIA' if part is not None else 'ZLECENIE DO WYKONANIA'}</h1>
    <div class='small'>{"Skanuj QR w WMM, aby otworzyć tę partię." if part is not None
        else "Skanuj QR w WMM, aby otworzyć to zlecenie w Planista."}</div>
  </div>
  <div class='{product_block_class}'>
    {product_image_html}
    <div class='product-info'><span class='product-name'>{html.escape(product_name)}</span><span class='product-code'>Kod / symbol: {html.escape(product_code)}</span></div>
  </div>
  <div class='qr-block'>
    {f"<img alt='QR zlecenia {html.escape(str(order.get('id') or ''))}' src='{qr_data_uri}'>" if qr_data_uri else ""}
    <b>{html.escape(str(order.get('id') or ''))}</b><br>
    <span>{html.escape(qr_payload)}</span>
  </div>
</div>
<div class='meta'>
<div><b>Zlecenie warsztatowe:</b> {html.escape(str(order.get('id') or ''))}</div>
<div><b>Zlecenie wew:</b> {html.escape(str(order.get('zlec_wew') or '—'))}</div>
{revision_meta}
<div><b>Termin:</b> {html.escape(_display_date(order.get('termin')) or '—')}</div>
{quant_meta}
<div><b>Wersja BOM:</b> {html.escape(str(order.get('version') or '—'))}</div>
<div><b>Grubość piły/taśmy:</b> {html.escape(_fmt_qty(order.get('rzaz_mm', 2)))} mm</div>
<div><b>Nadprodukcja:</b> {'TAK' if order.get('zezwol_nadprodukcja') else 'NIE'}</div>
<div><b>Zmiana BOM:</b> {html.escape(bom_date)}</div>
<div><b>Zmiana zlecenia:</b> {html.escape(order_date)}</div>
<div><b>Wydruk:</b> {printed_at}</div>
</div>
{part_plan_note}
{parts_html(order) if part is None else ""}
{warning_html}
<table class='semi-table'><colgroup><col style='width:32%'><col style='width:18%'><col style='width:31%'><col style='width:19%'></colgroup><thead><tr><th>Półprodukt · {html.escape(str(order.get('id') or ''))}</th><th>Ilości</th><th>Surowiec / długość cięcia</th><th>Operacje</th></tr></thead>
<tbody>{''.join(rows) or '<tr><td colspan="4">Brak półproduktów</td></tr>'}</tbody></table>
<div class='operations-note'>{"Operacje odhaczaj w tej partii w WMM. Całe zlecenie zamknij w WM dopiero po wykonaniu wszystkich partii." if part is not None
    else "Po wykonaniu wszystkich operacji oznacz zlecenie jako wykonane w WM."}</div>
{raw_total_block}
{cutting_diagrams_block}
{shortage_block}
{notes_html}
<p class='small'>Warsztat Menager — karta robocza A4. Kopia została zapisana w aktywnym ROOT WM.</p>
<script>window.addEventListener('load',()=>setTimeout(()=>window.print(),250));</script>
</body></html>"""

class PlanistaWindow:
    def __init__(self, root, login=None, rola=None):
        self.root = root
        self.login = str(login or "")
        self.rola = str(rola or "")
        self.win = tk.Toplevel(root)
        self.win.title("Planista")
        self.win.geometry("1050x640")
        self.win.minsize(850, 480)
        self._orders = {}
        self._build()
        self.refresh()

    def _build(self):
        top = ttk.Frame(self.win, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text="PLANISTA", font=("Arial", 15, "bold")).pack(side="left")
        ttk.Label(top, text="Ustawia tylko termin realizacji. Zlecenie określa co i ile wykonać.").pack(side="left", padx=18)
        ttk.Button(top, text="Odśwież", command=self.refresh).pack(side="right")
        cols = ("id", "produkt", "ilosc", "wykonano", "pozostalo", "termin", "status")
        self.tree = ttk.Treeview(self.win, columns=cols, show="headings", height=18)
        labels = {"id": "Zlecenie", "produkt": "Produkt", "ilosc": "Ilość", "wykonano": "Wykonano", "pozostalo": "Pozostało", "termin": "Termin", "status": "Status"}
        widths = {"id": 110, "produkt": 240, "ilosc": 80, "wykonano": 90, "pozostalo": 90, "termin": 120, "status": 120}
        for col in cols:
            self.tree.heading(col, text=labels[col])
            self.tree.column(col, width=widths[col], anchor="w")
        self.tree.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        self.tree.bind("<Double-1>", lambda _e: self.edit_term())
        bottom = ttk.Frame(self.win, padding=(10, 4, 10, 10))
        bottom.pack(fill="x")
        ttk.Button(bottom, text="Ustaw / zmień termin", command=self.edit_term).pack(side="left")
        ttk.Button(bottom, text="Wykonano…", command=self.report_done).pack(side="left", padx=6)
        ttk.Button(bottom, text="Pokaż zapotrzebowanie", command=self.show_requirements).pack(side="left")
        ttk.Button(bottom, text="Drukuj A4", command=self.print_work_order).pack(side="left", padx=6)
        ttk.Button(bottom, text="Zamknij", command=self.win.destroy).pack(side="right")

    def _selected(self):
        sel = self.tree.selection()
        return self._orders.get(sel[0]) if sel else None

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        self._orders = {}
        for order in ZL.list_zlecenia():
            oid = str(order.get("id") or "")
            if not oid:
                continue
            qty, done = float(order.get("ilosc", 0) or 0), float(order.get("wykonano", 0) or 0)
            left = max(0.0, qty - min(qty, done))
            self._orders[oid] = order
            self.tree.insert("", "end", iid=oid, values=(oid, order.get("produkt", ""), _fmt_qty(qty), _fmt_qty(done), _fmt_qty(left), _display_date(order.get("termin", "")), order.get("status", "")))

    def edit_term(self):
        order = self._selected()
        if not order:
            messagebox.showinfo("Planista", "Wybierz zlecenie.", parent=self.win)
            return
        dlg = tk.Toplevel(self.win)
        dlg.title("Termin zlecenia")
        dlg.transient(self.win)
        dlg.grab_set()
        frm = ttk.Frame(dlg, padding=12)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text=f"Zlecenie: {order.get('id')} | Produkt: {order.get('produkt')}").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
        ttk.Label(frm, text="Termin:").grid(row=1, column=0, sticky="w")
        var = tk.StringVar(value=_display_date(order.get("termin")) or date.today().strftime("%d-%m-%y"))
        ent = tk.Entry(
            frm,
            textvariable=var,
            width=16,
            state="readonly",
            readonlybackground="#2e7d32",
            fg="white",
            relief="solid",
            bd=1,
            justify="center",
        )
        ent.grid(row=1, column=1, sticky="w", padx=(8, 0))
        ttk.Button(
            frm,
            text="📅 Kalendarz",
            command=lambda: _open_date_calendar(dlg, var),
        ).grid(row=1, column=2, sticky="w", padx=(8, 0))

        def save():
            try:
                ZL.update_zlecenie(
                    order["id"],
                    termin=_iso_date(var.get()),
                    kto=self.login or "system",
                )
            except Exception as exc:
                messagebox.showerror("Planista", str(exc), parent=dlg)
                return
            dlg.destroy()
            self.refresh()

        ttk.Button(frm, text="Zapisz", command=save).grid(row=2, column=2, sticky="e", pady=(10, 0))

    def report_done(self):
        order = self._selected()
        if not order:
            messagebox.showinfo("Planista", "Wybierz zlecenie.", parent=self.win); return
        dlg = tk.Toplevel(self.win); dlg.title("Rozlicz wykonanie"); dlg.transient(self.win); dlg.grab_set()
        frm = ttk.Frame(dlg, padding=12); frm.pack(fill="both", expand=True)
        current = float(order.get("wykonano", 0) or 0)
        ttk.Label(frm, text=f"Dotychczas wykonano: {_fmt_qty(current)}").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(frm, text="Nowa łączna ilość wykonana:").grid(row=1, column=0, sticky="w", pady=(8, 0))
        var = tk.StringVar(value=_fmt_qty(current)); ttk.Entry(frm, textvariable=var, width=16).grid(row=1, column=1, padx=(8, 0), pady=(8, 0))
        def save():
            try: saved = ZL.report_wykonano(order["id"], float(var.get().replace(",", ".")), kto=self.login or "system")
            except Exception as exc: messagebox.showerror("Rozliczenie", str(exc), parent=dlg); return
            from planista_stock_view import automatic_settlement_message
            info = automatic_settlement_message(order, saved)
            if info:
                messagebox.showinfo("Rozliczenie materiału", info, parent=dlg)
            dlg.destroy(); self.refresh()
        ttk.Button(frm, text="Zapisz", command=save).grid(row=2, column=1, sticky="e", pady=(10, 0))

    def show_requirements(self):
        order = self._selected()
        if not order:
            messagebox.showinfo("Planista", "Wybierz zlecenie.", parent=self.win); return
        lines = []
        for code, rec in (order.get("plan_polprodukty") or {}).items():
            if isinstance(rec, dict):
                lines.append(f"{rec.get('nazwa') or code}: potrzeba {_fmt_qty(rec.get('potrzeba', rec.get('ilosc', 0)))} | z magazynu {_fmt_qty(rec.get('z_magazynu', 0))} | do wykonania {_fmt_qty(rec.get('do_wykonania', rec.get('ilosc', 0)))}")
        from planista_stock_view import order_availability
        from gui_planista_panel import _fmt_amount as _display_availability_amount

        availability = order_availability(order)
        if availability:
            lines += ["", "DOSTĘPNOŚĆ SUROWCÓW (według zapisanego planu):"]
            lines.extend(
                f"{label}: {_display_availability_amount(amount, unit)}" if amount is not None else label
                for label, unit, amount in availability
            )
        if order.get("braki"):
            lines += ["", "BRAKI SUROWCA:"]
            for rec in order["braki"]:
                lines.append(f"{rec.get('nazwa') or rec.get('kod')}: brakuje {_fmt_qty(rec.get('brakuje', 0))} {rec.get('jednostka', '')}")
        messagebox.showinfo("Zapotrzebowanie", "\n".join(lines) if lines else "Brak danych.", parent=self.win)

    def print_work_order(self):
        order = self._selected()
        if not order:
            messagebox.showinfo("Planista", "Wybierz zlecenie.", parent=self.win); return
        try:
            from planista_auto_print_runtime import dispatch_work_order_print
            from planista_print_history import PRINT_PENDING, PRINT_UNCONFIRMED, print_status

            retries = ()
            status = print_status(order)
            if status == PRINT_PENDING:
                messagebox.showinfo("Drukowanie", "Poprzednie polecenie jest jeszcze w kolejce.", parent=self.win)
                return
            if status == PRINT_UNCONFIRMED:
                if not messagebox.askyesno(
                    "Nie potwierdzono wysłania",
                    "Poprzedni wydruk mógł już trafić na papier. Sprawdź drukarkę i kolejkę Windows. "
                    "Wysłać ponownie?",
                    parent=self.win, default=messagebox.NO,
                ):
                    return
                retries = (str(order["id"]),)
            dispatch_work_order_print(
                order, user=self.login or "system", source="Planista – okno", confirmed_retry_ids=retries,
            )
        except Exception as exc:
            messagebox.showerror(
                "Wydruk A4", f"Nie udało się wysłać wydruku:\n{exc}",
                parent=self.win,
            )
            return
        messagebox.showinfo(
            "Wydruk A4",
            "Zlecenie wysłano do domyślnej drukarki Windows. "
            "Nie jest to jeszcze potwierdzenie fizycznego wydrukowania.",
            parent=self.win,
        )


def open_planista(root, login=None, rola=None):
    return PlanistaWindow(root, login=login, rola=rola)
