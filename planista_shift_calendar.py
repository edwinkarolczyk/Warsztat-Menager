"""Kalendarz obsady Planisty. Odczytuje Grafik i Dni pracy, nie ewidencję obecności."""
from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from tkinter import font, ttk
import tkinter as tk

import planista_modern_ui as presentation
from ui_theme import get_theme_color

WEEKDAYS = ("Pon", "Wt", "Śr", "Czw", "Pt", "Sob", "Nie")
MONTHS = ("Styczeń", "Luty", "Marzec", "Kwiecień", "Maj", "Czerwiec",
          "Lipiec", "Sierpień", "Wrzesień", "Październik", "Listopad", "Grudzień")
SHIFT_LABELS = {"RANO": "Poranna", "POPO": "Popołudniowa"}
DEFAULT_TIMES = {"RANO": ("06:00", "14:00"), "POPO": ("14:00", "22:00")}


def month_weeks(day):
    return calendar.Calendar(firstweekday=0).monthdatescalendar(day.year, day.month)


def _build_roster(days, users, shifts):
    """Stosuj tę samą rotację i granice zatrudnienia co Kalendarz Profilu.

    workdays_for rozróżnia brak konfiguracji od jawnej pustej listy.
    Nie wczytujemy urlopów, nieobecności, ewidencji ani danych płacowych.
    """
    from profile_calendar_team_runtime import _planned_slot_from_user
    from services.workforce_profile_service import display_name, workdays_for

    people = []
    used = set()
    for user in users:
        if not isinstance(user, dict):
            continue
        login = str(user.get("login") or "").strip().casefold()
        identity = str(user.get("user_id") or user.get("id") or login).strip().casefold()
        role = str(user.get("rola") or user.get("role") or "").strip().casefold()
        status = str(user.get("status") or "").strip().casefold()
        if (not login or role in {"guest", "gość", "gosc"} or identity in used
                or user.get("active", True) is False
                or status in {"nieaktywny", "zablokowany", "dezaktywowany"}):
            continue
        used.add(identity)
        people.append((user, display_name(user), workdays_for(user)))
    people.sort(key=lambda row: row[1].casefold())

    result = {}
    for day in days:
        groups = defaultdict(list)
        for user, name, weekdays in people:
            if day.weekday() not in weekdays:
                continue
            shift = _planned_slot_from_user(user, day, shifts)
            if shift in SHIFT_LABELS:
                groups[shift].append(name)
        result[day] = {slot: tuple(groups[slot]) for slot in SHIFT_LABELS}
    return result


def read_month(day):
    from config_manager import ConfigManager
    from grafiki import shifts_schedule
    from profiles_store import load_profiles_users

    cfg = ConfigManager()
    try:
        users = load_profiles_users(cfg)
    except FileNotFoundError:
        users = []
    settings = shifts_schedule._load_modes()
    try:
        raw = shifts_schedule._shift_times()
        times = {slot: (raw[prefix + "_START"].strftime("%H:%M"),
                        raw[prefix + "_END"].strftime("%H:%M"))
                 for slot, prefix in (("RANO", "R"), ("POPO", "P"))}
    except (ValueError, KeyError, TypeError):
        times = None  # Nie pokazuj domyślnej godziny jako skonfigurowanej.
    days = [d for week in month_weeks(day) for d in week]
    return _build_roster(days, users, settings), times


def _current_shift(now, times):
    if not times:
        return None
    for slot, (a, b) in times.items():
        begin, end = time.fromisoformat(a), time.fromisoformat(b)
        if begin <= now.time() < end:
            return slot
    return None


class ShiftCalendar(ttk.Frame):
    """Siatka rozciąga się na całą zakładkę, a obsada dnia ma własne przewijanie."""
    def __init__(self, parent):
        super().__init__(parent, padding=(3, 0, 3, 1))
        self.today = date.today()
        self.selected = self.today
        self.roster, self.times, self._cells = {}, None, {}
        self._active_shift = None
        self._load_failed = False
        self._redraw_job = None
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self._day_font = font.Font(self, family="Segoe UI", size=13, weight="bold")
        self._strong_font = font.Font(self, family="Segoe UI", size=9, weight="bold")
        self._text_font = font.Font(self, family="Segoe UI", size=9)

        toolbar = ttk.Frame(self)
        toolbar.grid(row=0, column=0, sticky="ew", pady=(1, 7))
        toolbar.columnconfigure(3, weight=1)
        ttk.Button(toolbar, text="‹", width=4, command=lambda: self.change_month(-1)).grid(row=0, column=0)
        ttk.Button(toolbar, text="Dziś", width=7, command=self.go_today).grid(row=0, column=1, padx=4)
        ttk.Button(toolbar, text="›", width=4, command=lambda: self.change_month(1)).grid(row=0, column=2)
        self.month_label = ttk.Label(toolbar, style="WM.H1.TLabel")
        self.month_label.grid(row=0, column=3, sticky="w", padx=12)
        self.source = ttk.Label(toolbar, text="Obsada z Grafiku")
        self.source.grid(row=0, column=4, sticky="e", padx=5)

        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0, width=1, height=1, takefocus=True)
        self.canvas.grid(row=1, column=0, sticky="nsew")
        self.canvas.bind("<Configure>", self._queue_draw)
        self.canvas.bind("<Button-1>", self._pick)
        for key, step in (("Left", -1), ("Right", 1), ("Up", -7), ("Down", 7)):
            self.canvas.bind(f"<{key}>", lambda _event, delta=step: self._step_day(delta))
        self.canvas.bind("<Prior>", lambda _event: (self.change_month(-1), "break")[1])
        self.canvas.bind("<Next>", lambda _event: (self.change_month(1), "break")[1])
        self.canvas.bind("<Home>", lambda _event: (self.go_today(), "break")[1])

        details = ttk.Frame(self)
        details.grid(row=2, column=0, sticky="ew", pady=(7, 0))
        details.columnconfigure((0, 1), weight=1, uniform="shift")
        self.day_label = ttk.Label(details, font=("Segoe UI", 10, "bold"))
        self.day_label.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self.shift_titles, self.shift_lists = {}, {}
        for col, slot in enumerate(SHIFT_LABELS):
            block = ttk.Frame(details)
            block.grid(row=1, column=col, sticky="nsew", padx=(0, 7) if col == 0 else (7, 0))
            block.columnconfigure(0, weight=1)
            label = self.shift_titles[slot] = ttk.Label(block, font=("Segoe UI", 9, "bold"))
            label.grid(row=0, column=0, columnspan=2, sticky="w")
            names = self.shift_lists[slot] = tk.Listbox(
                block, height=3, borderwidth=0, highlightthickness=0, activestyle="none",
                font=self._text_font, exportselection=False,
            )
            names.grid(row=1, column=0, sticky="ew")
            scroll = ttk.Scrollbar(block, orient="vertical", command=names.yview)
            scroll.grid(row=1, column=1, sticky="ns")
            names.configure(yscrollcommand=scroll.set)
        self.bind("<Destroy>", self._destroyed, add="+")

    def _destroyed(self, event):
        if event.widget is self and self._redraw_job is not None:
            self.after_cancel(self._redraw_job)
            self._redraw_job = None

    def _queue_draw(self, _event=None):
        if self._redraw_job is None:
            self._redraw_job = self.after_idle(self._draw)

    def refresh(self):
        try:
            self.roster, self.times = read_month(self.selected)
            self._load_failed = False
        except (OSError, ValueError, RuntimeError, TypeError):
            self.roster, self.times = {}, None
            self._load_failed = True
        self._present()

    def tick(self, now):
        today = now.date()
        shift = _current_shift(now, self.times)
        if today != self.today or shift != self._active_shift:
            self.today, self._active_shift = today, shift
            self._present()

    def go_today(self):
        self.today = date.today()
        self.select(self.today, reload=True)

    def change_month(self, offset):
        y, m = divmod(self.selected.year * 12 + self.selected.month - 1 + offset, 12)
        if 1900 <= y <= 2200:
            limit = calendar.monthrange(y, m + 1)[1]
            self.select(date(y, m + 1, min(self.selected.day, limit)), reload=True)

    def select(self, day, *, reload=False):
        changed = (day.year, day.month) != (self.selected.year, self.selected.month)
        self.selected = day
        if changed or reload:
            self.refresh()
        else:
            self._present()

    def _step_day(self, delta):
        self.select(self.selected + timedelta(days=delta))
        return "break"

    def _pick(self, event):
        self.canvas.focus_set()
        for chosen, (x0, y0, x1, y1) in self._cells.items():
            if x0 <= event.x < x1 and y0 <= event.y < y1:
                self.select(chosen)
                break

    def _present(self):
        now = datetime.now()
        self.today = now.date()
        self._active_shift = _current_shift(now, self.times)
        chosen = self.selected
        self.month_label.configure(text=f"{MONTHS[chosen.month-1]} {chosen.year}")
        self.source.configure(text=("Nie można odczytać Grafiku" if self._load_failed
                                    else "Grafik · plan, nie obecność"))
        suffix = "  ·  DZIŚ" if chosen == self.today else ""
        self.day_label.configure(text=f"{WEEKDAYS[chosen.weekday()]}  {chosen:%d.%m.%Y}{suffix}   ·   Obsada wg Grafiku")
        groups = self.roster.get(chosen, {})
        for slot, title in SHIFT_LABELS.items():
            names = groups.get(slot, ())
            hours = "–".join(self.times[slot]) if self.times else "godziny nieustalone"
            active = "  ·  TRWA WG GRAFIKU" if chosen == self.today and slot == self._active_shift else ""
            self.shift_titles[slot].configure(text=f"{title}  {hours}  ·  {len(names)}{active}")
            box = self.shift_lists[slot]
            box.configure(background=get_theme_color("bg_alt"), foreground=get_theme_color("fg"),
                          selectbackground=get_theme_color("selection"), selectforeground=get_theme_color("fg"))
            box.delete(0, "end")
            box.insert("end", *(names or ("Brak danych Grafiku" if self._load_failed else "— Brak zaplanowanej obsady",)))
        self._queue_draw()

    def _clip(self, text, width):
        if width <= 0:
            return ""
        if self._text_font.measure(text) <= width:
            return text
        while text and self._text_font.measure(text + "…") > width:
            text = text[:-1]
        return text + "…" if text else ""

    def _draw(self):
        self._redraw_job = None
        if not self.winfo_exists():
            return
        c = self.canvas
        w, h = c.winfo_width(), c.winfo_height()
        if w < 40 or h < 40:
            return
        bg, panel, ink, dim, line, selected = (
            get_theme_color(key) for key in ("bg", "bg_alt", "fg", "fg_dim", "border", "selection")
        )
        today_line = "#40b973"
        c.configure(background=bg)
        c.delete("all")
        self._cells = {}
        weeks = month_weeks(self.selected)
        head = max(23, self._strong_font.metrics("linespace") + 6)
        gap = 2 if w < 650 else 4
        cell_w, cell_h = w / 7, (h - head) / len(weeks)
        self._tile_sizes = (cell_w, cell_h)
        for index, name in enumerate(WEEKDAYS):
            c.create_text((index + .5) * cell_w, head / 2, text=name, font=self._strong_font,
                          fill=ink if index < 5 else dim, tags=("weekday",))
        for row, week in enumerate(weeks):
            for col, day in enumerate(week):
                left, top = col * cell_w, head + row * cell_h
                right, bottom = (col + 1) * cell_w, top + cell_h
                self._cells[day] = (left, top, right, bottom)
                this_month = day.month == self.selected.month
                is_today, is_selected = day == self.today, day == self.selected
                fill = presentation._mix(panel, selected, self, .25) if is_selected else (
                    panel if this_month and col < 5 else presentation._mix(bg, panel, self, .55)
                )
                stroke = today_line if is_today else selected if is_selected else line
                ox, oy = left + gap, top + gap
                tag = "date_" + day.isoformat()
                c.create_rectangle(ox, oy, right - gap, bottom - gap, fill=fill, outline=stroke,
                                   width=2 if is_today or is_selected else 1,
                                   tags=(tag, "today" if is_today else "calendar_day"))
                c.create_text(ox + 5, oy + 2, anchor="nw", text=day.day, font=self._day_font,
                              fill=ink if this_month or is_today else dim, tags=(tag,))
                if is_today and cell_w >= 56:
                    c.create_text(right - gap - 5, oy + 4, anchor="ne", text="DZIŚ",
                                  font=self._strong_font, fill=ink, tags=(tag,))
                roster = self.roster.get(day, {})
                n0, n1 = (len(roster.get(slot, ())) for slot in SHIFT_LABELS)
                margin = 5
                y = oy + self._day_font.metrics("linespace") + 4
                line_h = self._text_font.metrics("linespace") + 2
                if y + line_h > bottom - gap or not this_month or not (n0 or n1):
                    continue
                count = f"R: {n0}   P: {n1}"
                if y + line_h * 2 > bottom - gap or cell_w < 104:
                    c.create_text(ox + margin, y, anchor="nw",
                                  text=self._clip(count, cell_w - 2*gap - 2*margin),
                                  fill=dim, font=self._text_font, tags=(tag,))
                    continue
                for index, slot in enumerate(SHIFT_LABELS):
                    names = roster.get(slot, ())
                    short = f"{slot[0]} {len(names)}" + (": " + ", ".join(names) if names else "")
                    c.create_text(ox + margin, y + index * line_h, anchor="nw",
                                  text=self._clip(short, cell_w - 2*gap - 2*margin),
                                  fill=ink if names else dim, font=self._text_font, tags=(tag,))
