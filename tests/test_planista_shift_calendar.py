"""Planista czyta Grafik bez mnożenia odczytów i bez zapisywania profili."""
from datetime import date, datetime
import os
import tkinter as tk

import pytest

import planista_shift_calendar as shifts


def _user(login, **kwargs):
    return {"login": login, "user_id": f"USR-{login}", "display_name": login, **kwargs}


def test_calendar_uses_modes_individual_anchors_employment_and_configured_weekends():
    people = [
        _user("Ada", workdays=[0, 5], rotacja_start="2026-04-06"),
        _user("Beata", tryb_zmian="22"),
        _user("Celina", workdays=[]),
        _user("Daria", zatrudniony_do="2026-04-05"),
        _user("Ewa", zatrudniony_od="2026-04-13"),
        _user("Filip", active=False),
        _user("Grzegorz", rola="guest"),
        _user("Hubert", workdays=[6]),
    ]
    first, sat, sun, following = [date(2026, 4, d) for d in (6, 11, 12, 13)]
    result = shifts._build_roster(
        [first, sat, sun, following], people,
        {"modes": {"USR-Ada": "12", "Ada": "22"},
         "user_anchor": {"USR-Ada": "2026-04-06", "Ada": "2026-04-13"}},
    )
    assert result[first] == {"RANO": ("Ada",), "POPO": ("Beata",)}
    assert result[sat] == {"RANO": ("Ada",), "POPO": ()}
    assert result[sun] == {"RANO": ("Hubert",), "POPO": ()}
    assert result[following] == {"RANO": ("Ewa",), "POPO": ("Ada", "Beata")}


def test_month_uses_configured_hours_and_does_not_read_attendance(monkeypatch, tmp_path):
    import json
    from config_manager import ConfigManager
    from grafiki import shifts_schedule
    import profiles_store
    from services import attendance_service, leave_workflow_service

    path = tmp_path / "profiles.json"
    app_cfg = ConfigManager
    path.write_text(json.dumps({"users": [_user("Ada", tryb_zmian="22")]}), encoding="utf-8")
    before = path.read_bytes()
    source = profiles_store.load_profiles_users
    calls = []
    def load(cfg):
        assert isinstance(cfg, app_cfg)
        calls.append(cfg)
        return source(cfg, path=path)
    def denied(*_args, **_kwargs):
        pytest.fail("Kalendarz planu nie może odczytywać Obecności/Urlopów")
    monkeypatch.setattr(profiles_store, "load_profiles_users", load)
    monkeypatch.setattr(shifts_schedule, "_load_modes", lambda: {})
    monkeypatch.setattr(attendance_service, "_read", denied)
    monkeypatch.setattr(leave_workflow_service, "read_leaves", denied)
    values = {"zmiana_rano_start": "05:30", "zmiana_rano_end": "13:30",
              "zmiana_pop_start": "13:30", "zmiana_pop_end": "21:30"}
    config_get = app_cfg.get
    monkeypatch.setattr(app_cfg, "get", lambda self, key, *args, **kwargs:
                        values[key] if key in values else config_get(self, key, *args, **kwargs))
    selected = date(2026, 4, 6)
    result, times = shifts.read_month(selected)
    assert len(calls) == 1
    assert path.read_bytes() == before
    assert result[selected]["POPO"] == ("Ada",)
    assert times == {"RANO": ("05:30", "13:30"), "POPO": ("13:30", "21:30")}
    assert shifts._current_shift(datetime(2026, 4, 6, 13, 30), times) == "POPO"
    assert shifts._current_shift(datetime(2026, 4, 6, 21, 30), times) is None


def _root():
    try:
        return tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))


def test_calendar_tab_expands_clicks_and_survives_modern_classic_toggle(monkeypatch, tmp_path):
    import gui_planowanie  # noqa: F401
    import gui_planista_panel as panel
    import planista_modern_ui
    from config_manager import ConfigManager

    data = tmp_path / "data"
    monkeypatch.setattr(ConfigManager, "path_data", lambda self: str(data))
    monkeypatch.setattr(planista_modern_ui, "_preference_file", lambda: tmp_path / "view.json")
    monkeypatch.setattr(panel.PlanistaPanel, "_update_clock", lambda self: None)
    nav = []
    def read(day):
        nav.append(day)
        return {day: {"RANO": ("Ada Kowalska", "Jan Lis"), "POPO": ("Ola Nowak",)}}, shifts.DEFAULT_TIMES
    monkeypatch.setattr(shifts, "read_month", read)
    root = _root()
    try:
        root.geometry("1420x900")
        widget = panel.PlanistaPanel(root)
        widget.pack(fill="both", expand=True)
        root.update()
        assert widget._shift_calendar is None and not nav
        widget._calendar_nav.invoke()
        root.update()
        view = widget._shift_calendar
        assert widget.nb.tab(widget.nb.select(), "text") == "Kalendarz"
        today = date.today()
        assert view.selected == today and view.canvas.find_withtag("today")
        assert view.shift_lists["RANO"].get(0, "end") == ("Ada Kowalska", "Jan Lis")
        assert view.shift_lists["POPO"].get(0, "end") == ("Ola Nowak",)
        assert view.canvas.winfo_width() >= widget.calendar_tab.winfo_width() - 8
        assert view.canvas.winfo_height() > widget.calendar_tab.winfo_height() * .63
        assert len(view.canvas.find_withtag("weekday")) == 7
        original = view._tile_sizes

        root.geometry("840x640")
        root.update()
        assert view._tile_sizes[0] < original[0] and view._tile_sizes[1] < original[1]
        assert view.canvas.winfo_width() >= widget.calendar_tab.winfo_width() - 8
        other = today.replace(day=2 if today.day == 1 else 1)
        x0, y0, x1, y1 = view._cells[other]
        view.canvas.event_generate("<Button-1>", x=int((x0+x1)/2), y=int((y0+y1)/2))
        root.update()
        assert view.selected == other and len(nav) == 1
        assert view.canvas.find_withtag("today")
        view.change_month(-1)
        root.update()
        assert view.selected.month != today.month and nav[-1] == view.selected
        view.go_today()
        root.update()
        assert view.selected == today
        calls = len(nav)
        widget._refresh_visible_tab()
        assert len(nav) == calls + 1

        widget._set_modern_layout(False, remember=False)
        root.update()
        assert view.winfo_ismapped() and view is widget._shift_calendar
        assert widget.nb.tab(widget.nb.select(), "text") == "Kalendarz"
        widget._set_modern_layout(True, remember=False)
        widget._orders_nav.invoke()
        root.update()
        assert widget.nb.tab(widget.nb.select(), "text") == "Zlecenia"
        widget._calendar_nav.invoke()
        root.update()
        assert view.winfo_ismapped() and view is widget._shift_calendar
    finally:
        root.destroy()


def test_read_failure_is_not_displayed_as_empty_staffing(monkeypatch):
    root = _root()
    try:
        view = shifts.ShiftCalendar(root)
        def fail(_date):
            raise ValueError("Invalid profiles file structure")
        monkeypatch.setattr(shifts, "read_month", fail)
        view.refresh()
        assert view.source.cget("text") == "Nie można odczytać Grafiku"
        assert view.shift_lists["RANO"].get(0, "end") == ("Brak danych Grafiku",)
    finally:
        root.destroy()
