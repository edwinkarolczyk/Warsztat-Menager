"""Przypomnienia Planisty wyliczane z danych zlecenia i historii wysłania."""
from datetime import date, datetime, time, timedelta, timezone

from planista_print_history import (
    PRINT_CHANGED, PRINT_ERROR, PRINT_NEW, PRINT_SENT, PRINT_UNCONFIRMED,
    print_events, print_status,
)

SETTINGS_KEY = "planista.reminders"
DEFAULTS = {"no_print_hours": 24, "before_due_hours": 48}
MAX_HOURS = 24 * 365


def parse_hours(value):
    try:
        hours = int(str(value).strip())
        if 0 <= hours <= MAX_HOURS:
            return hours
    except ValueError:
        pass
    raise ValueError(f"Wpisz od 0 do {MAX_HOURS} pełnych godzin.")


def read_options(cfg):
    raw = cfg.get(SETTINGS_KEY, {})
    if not isinstance(raw, dict):
        raw = {}
    values = {}
    for key, default in DEFAULTS.items():
        try:
            values[key] = parse_hours(raw.get(key, default))
        except (ValueError, TypeError):
            values[key] = default
    return values


def _timestamp(value):
    try:
        # Dane bez strefy pochodzą z lokalnego zegara WM.
        return datetime.fromisoformat(str(value)).astimezone(timezone.utc)
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def _deadline(value):
    try:
        day = date.fromisoformat(str(value)[:10])
        if day.year < 1970:
            return None
        # Data bez godziny obowiązuje do końca dnia w strefie komputera.
        return datetime.combine(day + timedelta(days=1), time.min).astimezone(timezone.utc)
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def _duration(delta):
    hours = max(0, int(delta.total_seconds() // 3600))
    if not hours:
        return "<1 h"
    days, rest = divmod(hours, 24)
    return f"{days} d {rest} h" if days else f"{rest} h"


def collect_reminders(orders, registry, options, *, now=None):
    from planista_order_parts import saved_parts

    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    alerts = []
    for order in orders:
        oid = str(order.get("id") or "").strip()
        status = str(order.get("status") or "").strip().casefold()
        if not oid or order.get("archiwum") or status in {
            "anulowane", "zakończone", "zakonczone", "do akceptacji",
        }:
            continue
        try:
            qty, done = float(order.get("ilosc") or 0), float(order.get("wykonano") or 0)
        except (ValueError, TypeError):
            continue
        if qty <= 0 or done >= qty:
            continue

        state = print_status(order, registry, now=now)
        deadline = _deadline(order.get("termin"))
        events = print_events(oid, registry)
        created = _timestamp(order.get("utworzono"))
        if created is None:
            created = next(
                (_timestamp(row.get("kiedy")) for row in order.get("historia") or []
                 if isinstance(row, dict) and row.get("co") == "utworzenie"),
                None,
            )
        sent = next(
            (_timestamp(event.get("czas")) for event in reversed(events)
             if event.get("stan") == PRINT_SENT),
            None,
        )
        prefix = f"{oid} · {order.get('produkt') or '—'}"
        no_print = int(options["no_print_hours"])
        due_window = int(options["before_due_hours"])
        elapsed = now - created if created else None
        left = deadline - now if deadline else None
        due_text = (
            f" · termin minął {_duration(-left)} temu" if left is not None and left <= timedelta()
            else f" · do terminu {_duration(left)}" if left is not None else ""
        )
        if state == PRINT_UNCONFIRMED:
            label = "nie potwierdzono wysłania · sprawdź drukarkę lub kolejkę Windows"
        elif no_print and state == PRINT_ERROR:
            label = "błąd wysłania do druku"
        elif no_print and state == PRINT_CHANGED:
            label = "zmieniono po wysłaniu · wyślij aktualną kartę"
        elif no_print and state == PRINT_NEW and elapsed is not None and elapsed >= timedelta(hours=no_print):
            label = f"nie wysłano do druku od {_duration(elapsed)}"
        elif (
            due_window and state == PRINT_SENT and sent is not None and sent <= now
            and left is not None and left <= timedelta(hours=due_window)
        ):
            label = f"od wysłania do druku {_duration(now - sent)}"
            if deadline > sent:
                label += f" (z {_duration(deadline - sent)} do terminu)"
        else:
            continue
        priority = (0 if deadline is not None and deadline <= now else 1,
                    deadline or datetime.max.replace(tzinfo=timezone.utc), oid)
        parts = saved_parts(order)
        part_text = ""
        if parts:
            amounts = " + ".join(str(qty) for qty in parts[:4])
            if len(parts) > 4:
                amounts += " + …"
            part_text = f" · partie ({len(parts)}): {amounts} szt."
        severity = "urgent" if priority[0] == 0 or state in {PRINT_ERROR, PRINT_UNCONFIRMED} else "warning"
        alerts.append((priority, {
            "id": oid, "severity": severity, "text": f"{prefix}: {label}{due_text}{part_text}",
        }))
    return [row for _, row in sorted(alerts, key=lambda item: item[0])]


def login_reminders(*, read_only=False):
    from config_manager import ConfigManager
    from planista_print_history import ensure_print_registry, load_print_history
    from zlecenia_logika import list_zlecenia

    options = read_options(ConfigManager())
    orders = list_zlecenia()
    if not orders:
        return []
    registry = load_print_history() if read_only else ensure_print_registry(orders)
    return collect_reminders(orders, registry, options)


def mount_settings(parent, cfg):
    import tkinter as tk
    from tkinter import messagebox, ttk

    options = read_options(cfg)
    box = ttk.LabelFrame(parent, text="Przypomnienia po zalogowaniu", padding=12)
    box.pack(fill="x", padx=12, pady=12)
    fields = {
        "no_print_hours": "Brak wysłania do druku po utworzeniu [h]",
        "before_due_hours": "Ostrzegaj przed terminem wysłanego zlecenia [h]",
    }
    inputs = {}
    for row, (key, label) in enumerate(fields.items()):
        value = tk.StringVar(master=box, value=str(options[key]))
        ttk.Label(box, text=label).grid(row=row, column=0, sticky="w", pady=5)
        ttk.Spinbox(box, from_=0, to=MAX_HOURS, textvariable=value, width=8).grid(
            row=row, column=1, sticky="w", padx=12,
        )
        inputs[key] = value
    ttk.Label(
        box, text="0 wyłącza daną regułę. Liczymy godziny kalendarzowe.\n"
        "Pierwsza reguła pokazuje też błędy wysłania i zmianę karty po wysłaniu.\n"
        "Wysyłka bez potwierdzenia po 15 min pojawia się niezależnie od tych ustawień.",
    ).grid(row=2, column=0, columnspan=2, sticky="w", pady=8)
    feedback = ttk.Label(box, text="")
    feedback.grid(row=3, column=1, sticky="w")

    def save():
        try:
            values = {key: parse_hours(value.get()) for key, value in inputs.items()}
            cfg.set(SETTINGS_KEY, values)
            if not cfg.save():
                raise RuntimeError("Nie można zapisać ustawień.")
        except Exception as exc:
            messagebox.showerror("Ustawienia Planisty", str(exc), parent=parent)
            return
        feedback.configure(text="Zapisano")

    ttk.Button(box, text="Zapisz przypomnienia", command=save).grid(row=3, column=0, sticky="w")

    from planista_order_parts import PRINT_DIAGRAMS_KEY, part_diagrams_enabled

    print_box = ttk.LabelFrame(parent, text="Wydruki kart A4", padding=12)
    print_box.pack(fill="x", padx=12, pady=(0, 12))
    diagrams = tk.BooleanVar(master=print_box, value=part_diagrams_enabled(cfg))

    def save_diagrams():
        previous = part_diagrams_enabled(cfg)
        try:
            cfg.set(PRINT_DIAGRAMS_KEY, diagrams.get())
            if not cfg.save():
                raise RuntimeError("Nie można zapisać ustawienia.")
        except Exception as exc:
            cfg.set(PRINT_DIAGRAMS_KEY, previous)
            diagrams.set(previous)
            messagebox.showerror("Wydruki kart A4", str(exc), parent=parent)

    ttk.Checkbutton(print_box, text="Drukuj rysunki rozkroju profili",
                    variable=diagrams, command=save_diagrams).pack(anchor="w")
    ttk.Label(print_box, text="Bez rysunków karta nadal pokazuje ilości, długości odcinków i rzaz.").pack(
        anchor="w", pady=(4, 0),
    )
