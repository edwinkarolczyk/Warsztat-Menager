"""Pełnowymiarowy kalendarz zleceń; podpowiedzi startu nigdy nie zapisują dat."""
from __future__ import annotations

import calendar
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from tkinter import font, ttk
import tkinter as tk

import planista_modern_ui as presentation
import planista_production_timing as timing
from ui_theme import get_theme_color
from planista_holidays import holiday_name

WEEKDAYS = ("Pon", "Wt", "Śr", "Czw", "Pt", "Sob", "Nie")
MONTHS = ("Styczeń", "Luty", "Marzec", "Kwiecień", "Maj", "Czerwiec",
          "Lipiec", "Sierpień", "Wrzesień", "Październik", "Listopad", "Grudzień")
_DONE = {"zakończone", "zakonczone", "zakończony"}
_CANCELED = {"anulowane", "anulowany"}


def month_weeks(day):
    return calendar.Calendar(firstweekday=0).monthdatescalendar(day.year, day.month)


def _line(value):
    return " ".join(str(value if value is not None else "").split())


def _product_key(row):
    return _line(row.get("produkt")), _line(row.get("version"))


@dataclass(frozen=True)
class CalendarEntry:
    order_id: str
    internal: str
    product: str
    description: str
    quantity: str
    status: str
    due: date
    kind: str = "Termin"
    overdue: bool = False
    count: int = 0

    @property
    def tile(self):
        code = f"WEW {self.internal}" if self.internal else f"ZL {self.order_id}"
        return f"{code} · {self.product}"


def order_entries(orders, products, *, today, include_starts=False):
    """Tylko jawne terminy i obliczone podpowiedzi, bez wymyślania brakujących dat."""
    entries, grouped, history = defaultdict(list), defaultdict(list), {}
    missing = 0
    if include_starts:
        for old in orders:
            if _line(old.get("status")).casefold() in _DONE:
                grouped[_product_key(old)].append(old)
    for row in orders:
        status = timing.production_status(row)
        normalized = status.casefold()
        oid = _line(row.get("id"))
        if not oid or row.get("archiwum") or normalized in _CANCELED:
            continue
        qty, done = timing.number(row.get("ilosc")), timing.number(row.get("wykonano"))
        finished = normalized in _DONE or (qty and done and done >= qty)
        due = timing.deadline(row.get("termin"))
        if not due:
            if not finished:
                missing += 1
            continue
        code, version = _product_key(row)
        params = dict(
            order_id=oid, internal=_line(row.get("zlec_wew")),
            product=products.get(code) or _line(row.get("nazwa_produktu")) or code or "—",
            description=_line(row.get("uwagi")) or _line(row.get("opis")),
            quantity=f"{qty:g}" if qty else "—",
            status="Zakończone" if finished else status or "—", due=due,
        )
        entries[due].append(CalendarEntry(**params, overdue=due < today and not finished))
        if (include_starts and not finished and not done and timing.can_start(row)
                and normalized in {"nowe", "w przygotowaniu"} and not timing.first_progress(row)
                and timing.uses_catalog_timing(row)):
            key = code, version
            if key not in history:
                history[key] = timing.samples(grouped[key], *key)
            start, _, count = timing.suggested_start(history[key], qty, due.isoformat())
            if start:
                entries[start].append(CalendarEntry(**params, kind="Start (szacunek)", count=count))
    for day in entries:
        entries[day].sort(key=lambda row: (row.kind != "Termin", not row.overdue, row.internal.casefold(), row.order_id))
    return entries, missing


def read_orders():
    import zlecenia_logika as ZL

    return [row for row in ZL.list_zlecenia() if isinstance(row, dict)], {
        _line(row.get("kod")): _line(row.get("nazwa"))
        for row in ZL.list_produkty() if isinstance(row, dict) and row.get("kod")
    }


def _date_ink(widget, surface, ordinary, weekday, *, holiday=False):
    if not holiday and weekday < 5:
        return ordinary
    rgb = [value / 65535 for value in widget.winfo_rgb(surface)]
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in rgb]
    light_surface = sum(v * w for v, w in zip(linear, (.2126, .7152, .0722))) > .22
    if holiday or weekday == 6:
        return "#9d112a" if light_surface else "#ff9ba8"
    return "#0755a4" if light_surface else "#80beff"


class OrderCalendar(ttk.Frame):
    """Miesiąc rozciąga się na całą zakładkę, a kliknięty dzień ma listę zleceń."""
    def __init__(self, parent, *, open_order):
        super().__init__(parent, padding=(3, 0, 3, 1))
        self.today = date.today()
        self.selected = self.today
        self.open_order = open_order
        self.records, self.names, self.entries, self._cells = [], {}, {}, {}
        self._entry_by_item = {}
        self._tile_links = []
        self.missing = 0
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
        self.start_var = tk.BooleanVar(self, value=False)
        ttk.Checkbutton(toolbar, text="Pokaż sugerowane starty", variable=self.start_var,
                        command=self.rebuild_entries).grid(row=0, column=4, sticky="e", padx=5)

        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0, width=1, height=1, takefocus=True)
        self.canvas.grid(row=1, column=0, sticky="nsew")
        self.canvas.bind("<Configure>", self._queue_draw)
        self.canvas.bind("<Button-1>", self._pick)
        self.canvas.bind("<Motion>", self._hover_tile)
        self.canvas.bind("<Leave>", self._clear_hover)
        for key, step in (("Left", -1), ("Right", 1), ("Up", -7), ("Down", 7)):
            self.canvas.bind(f"<{key}>", lambda _event, delta=step: self._step_day(delta))
        self.canvas.bind("<Prior>", lambda _event: (self.change_month(-1), "break")[1])
        self.canvas.bind("<Next>", lambda _event: (self.change_month(1), "break")[1])
        self.canvas.bind("<Home>", lambda _event: (self.go_today(), "break")[1])

        details = ttk.Frame(self)
        details.grid(row=2, column=0, sticky="ew", pady=(7, 0))
        details.columnconfigure(0, weight=1)
        self.day_label = ttk.Label(details, font=("Segoe UI", 10, "bold"))
        self.day_label.grid(row=0, column=0, sticky="w", pady=(0, 3))
        self.help = ttk.Label(details)
        self.help.grid(row=0, column=1, columnspan=2, sticky="e", padx=(6, 2))
        columns = (
            ("kind", "Data dotyczy", 126), ("internal", "Nr wew.", 100), ("id", "Nr WM", 61),
            ("product", "Produkt", 145), ("qty", "Szt.", 52), ("status", "Status", 125),
            ("description", "Opis / uwagi", 260),
        )
        self.tree = ttk.Treeview(details, columns=[key for key, _, _ in columns], show="headings",
                                 selectmode="browse", height=3)
        self.tree.grid(row=1, column=0, columnspan=2, sticky="ew")
        vertical = ttk.Scrollbar(details, orient="vertical", command=self.tree.yview)
        vertical.grid(row=1, column=2, sticky="ns")
        horizontal = ttk.Scrollbar(details, orient="horizontal", command=self.tree.xview)
        horizontal.grid(row=2, column=0, columnspan=2, sticky="ew")
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        for key, label, width in columns:
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, minwidth=min(52, width), stretch=key in {"product", "description"})
        self.tree.bind("<ButtonRelease-1>", self._open_selected)
        self.tree.bind("<Return>", self._open_selected)
        self.bind("<Destroy>", self._destroyed, add="+")

    def set_presentation(self, modern):
        presentation.apply_styles(self, modern)
        presentation.apply_row_colors(self.tree, {"overdue": "error", "start": "neutral"}, modern=modern)
        self._present()

    def _open_selected(self, event):
        item = self.tree.identify_row(event.y) if event.type == tk.EventType.ButtonRelease else self.tree.focus()
        entry = self._entry_by_item.get(item)
        if entry:
            self.open_order(entry.order_id)
            return "break"
        return None

    def _destroyed(self, event):
        if event.widget is self and self._redraw_job is not None:
            self.after_cancel(self._redraw_job)
            self._redraw_job = None

    def _queue_draw(self, _event=None):
        if self._redraw_job is None:
            self._redraw_job = self.after_idle(self._draw)

    def refresh(self):
        try:
            self.records, self.names = read_orders()
            self._load_failed = False
        except (OSError, ValueError, RuntimeError, TypeError):
            self.records, self.names = [], {}
            self._load_failed = True
        self.rebuild_entries()

    def rebuild_entries(self):
        self.entries, self.missing = order_entries(
            self.records, self.names, today=self.today, include_starts=self.start_var.get(),
        )
        self._present()

    def tick(self, now):
        today = now.date()
        if today != self.today:
            self.today = today
            self.rebuild_entries()

    def go_today(self):
        self.today = date.today()
        self.select(self.today)

    def change_month(self, offset):
        y, m = divmod(self.selected.year * 12 + self.selected.month - 1 + offset, 12)
        if 1900 <= y <= 2200:
            limit = calendar.monthrange(y, m + 1)[1]
            self.select(date(y, m + 1, min(self.selected.day, limit)))

    def select(self, day):
        self.selected = day
        self._present()

    def _step_day(self, delta):
        self.select(self.selected + timedelta(days=delta))
        return "break"

    def _tile_at(self, x, y):
        return next(((day, entry) for x0, y0, x1, y1, day, entry in self._tile_links
                     if x0 <= x < x1 and y0 <= y < y1), None)

    def _day_at(self, x, y):
        return next((day for day, (x0, y0, x1, y1) in self._cells.items()
                     if x0 <= x < x1 and y0 <= y < y1), None)

    def _clear_hover(self, _event=None):
        self.canvas.delete("holiday_tooltip")
        self.canvas.configure(cursor="")

    def _hover_tile(self, event):
        c = self.canvas
        c.delete("holiday_tooltip")
        is_link = self._tile_at(event.x, event.y)
        c.configure(cursor="hand2" if is_link else "")
        day = self._day_at(event.x, event.y) if not is_link else None
        name = holiday_name(day) if day else ""
        if not name:
            return
        w, h = c.winfo_width(), c.winfo_height()
        text = self._clip(name, w - 24)
        if not text:
            return
        tip_w = self._text_font.measure(text) + 12
        tip_h = self._text_font.metrics("linespace") + 8
        x = max(1, min(event.x + 12, w - tip_w - 3))
        y = event.y + 16 if event.y + 16 + tip_h < h else max(1, event.y - tip_h - 5)
        c.create_rectangle(x, y, x + tip_w, y + tip_h, fill=get_theme_color("bg_alt"),
                           outline=get_theme_color("border"), tags=("holiday_tooltip",))
        c.create_text(x + 6, y + 4, text=text, anchor="nw", font=self._text_font,
                      fill=get_theme_color("fg"), tags=("holiday_tooltip",))

    def _pick(self, event):
        self.canvas.focus_set()
        if hit := self._tile_at(event.x, event.y):
            chosen, entry = hit
            self.select(chosen)
            self.open_order(entry.order_id)
            return
        chosen = self._day_at(event.x, event.y)
        if chosen:
            self.select(chosen)

    def _present(self):
        chosen = self.selected
        self.month_label.configure(text=f"{MONTHS[chosen.month-1]} {chosen.year}")
        today = "  ·  DZIŚ" if chosen == self.today else ""
        rows = self.entries.get(chosen, ())
        n_due = sum(entry.kind == "Termin" for entry in rows)
        n_start = len(rows) - n_due
        counts = f"Terminy: {n_due}" + (f"  ·  Starty: {n_start}" if self.start_var.get() else "")
        name = holiday_name(chosen)
        holiday = f"  ·  {name}" if name else ""
        self.day_label.configure(text=f"{WEEKDAYS[chosen.weekday()]}  {chosen:%d.%m.%Y}{today}{holiday}   ·   {counts}")
        self.help.configure(text="Nie udało się odczytać zleceń" if self._load_failed else
                            "Starty: pon.–pt. · bez świąt ustawowych" if self.start_var.get() else
                            f"Aktywne bez terminu: {self.missing}" if self.missing else "")
        self.tree.delete(*self.tree.get_children())
        self._entry_by_item.clear()
        for entry in rows:
            start = entry.kind != "Termin"
            description = entry.description or "—"
            if start:
                description = f"Termin {entry.due:%d.%m} · próba: {entry.count}  |  {description}"
            iid = self.tree.insert("", "end",
                values=(entry.kind, entry.internal or "—", entry.order_id, entry.product,
                        entry.quantity, entry.status, description),
                tags=("overdue" if entry.overdue else "start" if start else "order",))
            self._entry_by_item[iid] = entry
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
        red = presentation.ROW_COLORS["error"]
        start_color = presentation.ROW_COLORS["neutral"]
        today_line = "#40b973"
        c.configure(background=bg)
        c.delete("all")
        self._cells = {}
        self._tile_links = []
        weeks = month_weeks(self.selected)
        head = max(23, self._strong_font.metrics("linespace") + 6)
        gap = 2 if w < 650 else 4
        cell_w, cell_h = w / 7, (h - head) / len(weeks)
        self._tile_sizes = (cell_w, cell_h)
        for index, name in enumerate(WEEKDAYS):
            c.create_text((index + .5) * cell_w, head / 2, text=name, font=self._strong_font,
                          fill=_date_ink(self, bg, ink, index), tags=("weekday",))
        for row_index, week in enumerate(weeks):
            for col, day in enumerate(week):
                left, top = col * cell_w, head + row_index * cell_h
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
                color = _date_ink(self, fill, ink if this_month or is_today else dim, col,
                                  holiday=bool(holiday_name(day)))
                c.create_text(ox + 5, oy + 2, anchor="nw", text=day.day, font=self._day_font,
                              fill=color, tags=(tag, "date_number"))
                if is_today and cell_w >= 56:
                    c.create_text(right - gap - 5, oy + 4, anchor="ne", text="DZIŚ",
                                  font=self._strong_font, fill=ink, tags=(tag,))
                rows = self.entries.get(day, ())
                y = oy + self._day_font.metrics("linespace") + 4
                line_h = self._text_font.metrics("linespace") + 2
                fits = min(3, int((bottom - gap - y) / line_h))
                if not rows or fits <= 0 or not this_month:
                    continue
                shown = min(len(rows), fits if len(rows) <= fits else fits - 1)
                for k, entry in enumerate(rows[:shown]):
                    is_start = entry.kind != "Termin"
                    caption = ("Start · " if is_start else "") + entry.tile
                    color = red if entry.overdue else start_color if is_start else ink
                    ty = y + k * line_h
                    self._tile_links.append((ox, ty, right - gap, ty + line_h, day, entry))
                    c.create_text(ox + 5, y + k * line_h, anchor="nw",
                                  text=self._clip(caption, cell_w - 2*gap - 10),
                                  fill=color, font=self._text_font, tags=(tag,))
                if shown < len(rows):
                    text = f"+{len(rows) - shown} kolejne" if shown else f"Zlecenia: {len(rows)}"
                    c.create_text(ox + 5, y + shown * line_h, anchor="nw",
                                  text=self._clip(text, cell_w - 2*gap - 10),
                                  fill=dim, font=self._text_font, tags=(tag,))
