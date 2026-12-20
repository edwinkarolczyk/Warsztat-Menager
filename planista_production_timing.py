"""Jawne znaczniki produkcji i odczyt statystyk; bez zmiany terminów i planu."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from math import ceil, isfinite
import re
from statistics import median

from planista_holidays import is_workday, weekday_holidays_between

MIN_SAMPLES = 3
BUFFER_DAYS = 2
_ACTIVE = {"nowe", "w przygotowaniu", "w trakcie", "w_trakcie"}
_DONE = {"zakończone", "zakonczone", "zakończony"}
_REPORT = re.compile(r"wykonano -> (\S+)(?: \((?:bez rozliczenia materiału|z automatycznym rozliczeniem)\))?$", re.I)


def number(value):
    try:
        n = float(str(value).replace(",", "."))
        return n if isfinite(n) and n > 0 else None
    except (ValueError, TypeError):
        return None


def timestamp(value):
    try:
        dt = datetime.fromisoformat(str(value))
        return dt.astimezone() if dt.year >= 1970 else None
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def deadline(value):
    raw = str(value or "").strip()
    try:
        try:
            day = date.fromisoformat(raw)
        except ValueError:
            day = datetime.fromisoformat(raw).date()
    except (ValueError, TypeError):
        for fmt in ("%d-%m-%y", "%d-%m-%Y"):
            try:
                day = datetime.strptime(raw, fmt).date()
                break
            except ValueError:
                continue
        else:
            return None
    return day if day.year >= 1970 else None


def _events(order):
    return [event for event in (order.get("historia") or ()) if isinstance(event, dict)]


def _status(order):
    return str(order.get("status") or "").strip().casefold()


def _is_progress(event):
    co = str(event.get("co") or "")
    text = co.casefold()
    match = _REPORT.fullmatch(co)
    if match:
        return number(match[1]) is not None
    return (
        (text.startswith(("operacja ", "półprodukt ")) and ": wykonano -> " in text
         and number(text.rsplit(": wykonano -> ", 1)[1]) is not None)
        or (text.startswith(("partia ", "odhaczono półprodukt ")) and " — +" in text)
        or (text.startswith("odhaczono półprodukt ") and bool(re.search(r"\+\d", text)))
    )


def first_progress(order):
    times = (timestamp(ev.get("kiedy")) for ev in _events(order) if _is_progress(ev))
    return min((dt for dt in times if dt is not None), default=None)


def creation_time(order):
    return timestamp(order.get("utworzono")) or next(
        (dt for ev in _events(order) if ev.get("co") == "utworzenie"
         and (dt := timestamp(ev.get("kiedy"))) is not None), None,
    )


def finished_time(order):
    qty = number(order.get("ilosc"))
    if (not qty or (number(order.get("wykonano")) or 0) < qty
            or _status(order) in {"anulowane", "anulowany"}):
        return None
    explicit = timestamp(order.get("production_finished_at"))
    if explicit:
        return explicit
    for ev in _events(order):
        match = _REPORT.fullmatch(str(ev.get("co") or ""))
        if match and (number(match[1]) or 0) >= qty:
            if dt := timestamp(ev.get("kiedy")):
                return dt
    return None


def has_operation_progress(order):
    """Odróżnij realne operacje od zarezerwowanego materiału i pustych planów."""
    operations = order.get("postep_operacji_polproduktow") or {}
    if isinstance(operations, dict) and any(
        number(qty) for steps in operations.values() if isinstance(steps, dict)
        for qty in steps.values()
    ):
        return True
    batches = order.get("postep_operacji_partii") or {}
    return isinstance(batches, dict) and any(
        any((item.get("checks") or {}).values()) or any(
            number(qty) for steps in (item.get("progress") or {}).values()
            if isinstance(steps, dict) for qty in steps.values()
        )
        for item in batches.values() if isinstance(item, dict)
        and isinstance(item.get("checks") or {}, dict)
        and isinstance(item.get("progress") or {}, dict)
    )


def production_status(order):
    """Pokaż postęp starszego zlecenia bez zapisu i bez wymyślania daty startu."""
    stored = str(order.get("status") or "").strip()
    if not order.get("archiwum") and _status(order) in {"nowe", "nowa", "w przygotowaniu"} and (
        order.get("production_started_at") or has_operation_progress(order) or number(order.get("wykonano"))
    ):
        return "w trakcie"
    return stored


def advance_on_operation(order, *, who, when):
    """W tym samym zapisie co rzeczywista operacja zmień tylko aktywny status."""
    if not order.get("archiwum") and _status(order) in {"nowe", "nowa", "w przygotowaniu"}:
        order["status"] = "w trakcie"
        order.setdefault("historia", []).append({
            "kiedy": when, "kto": who, "co": "status -> w trakcie (zapis operacji)",
        })


def can_start(order):
    return (
        not order.get("archiwum") and not order.get("production_started_at")
        and _status(order) in _ACTIVE
        and (number(order.get("ilosc")) or 0) > (number(order.get("wykonano")) or 0)
    )


def mark_start_unlocked(order, path, *, who, now=None):
    """Wywołuj wyłącznie pod istniejącą blokadą pliku zlecenia."""
    import zlecenia_logika as ZL

    if order.get("production_started_at"):
        return order
    if not can_start(order):
        raise ValueError("Tego zlecenia nie można teraz rozpocząć.")
    now = (now or datetime.now().astimezone()).astimezone()
    if (created := creation_time(order)) is not None and now < created:
        raise ValueError("Zegar komputera wskazuje czas przed utworzeniem zlecenia.")
    stamp = now.isoformat(timespec="seconds")
    late = bool(first_progress(order) or number(order.get("wykonano")) or any(
        order.get(key) for key in ("postep_operacji_polproduktow", "wykonano_polprodukty",
                                  "postep_operacji_partii")
    ))
    order["status"] = "w trakcie"
    order["production_started_at"] = stamp
    order["production_start_after_progress"] = late
    order.setdefault("historia", []).append({
        "kiedy": stamp, "kto": str(who or "system"), "co": "Rozpoczęto produkcję",
        "typ": "production_start",
    })
    ZL._write_json(path, order)
    return order


def mark_start(order_id, *, who):
    from machine_file_guard import file_write_lock
    import zlecenia_logika as ZL

    path = ZL._order_path(order_id)
    with file_write_lock(path, label="startu produkcji"):
        return mark_start_unlocked(ZL._read_json(path), path, who=who)


def record_finish(order, when=None):
    """Osobny znacznik zgłoszenia ostatniej sztuki, w tej samej transakcji co ilość."""
    if not order.get("production_finished_at"):
        order["production_finished_at"] = (when or datetime.now().astimezone()).isoformat(timespec="seconds")


def _weekday_span(start, finish):
    days = (finish - start).days
    weeks, rest = divmod(days, 7)
    weekdays = weeks * 5 + sum((start.weekday() + i) % 7 < 5 for i in range(rest))
    return max(1, weekdays - weekday_holidays_between(start, finish))


def _sample(order):
    done = finished_time(order)
    start = timestamp(order.get("production_started_at"))
    first = first_progress(order)
    reliable = bool(start and not order.get("production_start_after_progress")
                    and (first is None or start <= first))
    if not reliable:
        start = first
    created = creation_time(order)
    if not start or not done or done < start or (created and start < created):
        return None
    # Przy jednoczesnym, zbiorczym odhaczeniu nie ma mierzalnego przedziału.
    if not reliable and start == done:
        return None
    wait = _weekday_span(created.date(), start.date()) if created and start.date() > created.date() else (
        0 if created else None
    )
    return number(order.get("ilosc")), _weekday_span(start.date(), done.date()), reliable, wait


def uses_catalog_timing(order):
    """Nie mieszaj prób dla lokalnie zmienionego składu z kartotekowym BOM."""
    return "lokalny_sklad" not in order and (number(order.get("rewizja_planu")) or 1) < 2


def samples(orders, code, version):
    code, version = str(code or "").strip(), str(version or "").strip()
    if not code or not version:
        return []
    result = []
    for order in orders:
        if str(order.get("produkt") or "").strip() != code or str(order.get("version") or "").strip() != version:
            continue
        if _status(order) not in _DONE or not uses_catalog_timing(order):
            continue
        row = _sample(order)
        if row:
            result.append(row)
    return result


def product_statistics(rows):
    groups = defaultdict(list)
    for qty, days, reliable, wait in rows:
        groups[qty, reliable].append((days, wait))
    return [
        (qty, reliable, len(values), median([days for days, _ in values]),
         median(waits) if (waits := [wait for _, wait in values if wait is not None]) else None)
        for (qty, reliable), values in sorted(groups.items(), key=lambda row: (row[0][0], not row[0][1]))
    ]


def _subtract_weekdays(day, count):
    while not is_workday(day):
        day -= timedelta(days=1)
    while count:
        day -= timedelta(days=1)
        if is_workday(day):
            count -= 1
    return day


def _similar_durations(rows, quantity):
    confirmed = [(size, days) for size, days, trustworthy, _ in rows if trustworthy]
    exact = [days for size, days in confirmed if size == quantity]
    if len(exact) >= MIN_SAMPLES:
        return exact
    return [days for size, days in confirmed if abs(size - quantity) <= quantity / 4]


def suggested_start(rows, quantity, due):
    """Data sugerowanego startu i jej podstawa; identyczna w edytorze i kalendarzu."""
    qty, day = number(quantity), deadline(due)
    if not qty or not day:
        return None, None, 0
    used = _similar_durations(rows, qty)
    if len(used) < MIN_SAMPLES:
        return None, None, len(used)
    typical = ceil(median(used))
    return _subtract_weekdays(day, typical + BUFFER_DAYS), typical, len(used)


def recommendation(rows, quantity, due, *, today=None):
    if not number(quantity) or not deadline(due):
        return "Uzupełnij ilość i termin."
    latest, typical, count = suggested_start(rows, quantity, due)
    if latest is None:
        return f"Za mało historii z zapisanym startem: {count}/{MIN_SAMPLES} podobnych zleceń."
    warning = " · sugerowana data już minęła" if latest < (today or date.today()) else ""
    duration = "1 dzień" if typical == 1 else f"{typical} dni"
    return (f"Zacznij najpóźniej {latest:%d.%m.%Y} · {duration} + {BUFFER_DAYS} dni zapasu"
            f" · {count} zleceń{warning}\nDni liczone pon.–pt., bez świąt ustawowych; nie uwzględniają grafiku zakładu.")


def milestones(order, print_events):
    first = first_progress(order)
    start = timestamp(order.get("production_started_at"))
    sent = sorted(dt for ev in print_events if ev.get("stan") == "Wysłano"
                  and (dt := timestamp(ev.get("czas"))) is not None)
    label = "Rozpoczęto produkcję"
    if start and order.get("production_start_after_progress"):
        label += " (zapis po pierwszym postępie)"
    entries = [("Utworzono", creation_time(order)), ("Pierwsze wysłanie do druku", sent[0] if sent else None)]
    if len(sent) > 1:
        entries.append(("Ostatnie wysłanie do druku", sent[-1]))
    entries.extend(((label, start), ("Pierwszy zapis postępu", first), ("Zgłoszono wykonanie całości", finished_time(order))))
    return entries


def history_is_relevant(event):
    text = str(event.get("co") or "").casefold()
    return _is_progress(event) or text.startswith(("status -> ", "rozpoczęto produkcję",
                                                     "cofnięto ", "korekta ", "rewizja planu "))
