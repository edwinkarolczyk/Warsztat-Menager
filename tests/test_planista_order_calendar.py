"""Planista: osobne daty terminów i szacowanych startów, bez zmian danych."""
from datetime import date, datetime, timedelta
import os
import tkinter as tk

import pytest

import planista_order_calendar as cal
import planista_production_timing as timing


def _order(order_id, **kwargs):
    return {"id": order_id, "produkt": "R1", "version": "2.0", "ilosc": 20,
            "wykonano": 0, "termin": "2026-04-17", "status": "nowe", **kwargs}


def _histories():
    return [_order(f"h{i}", wykonano=20, status="zakończone", termin="",
                   production_started_at="2026-02-02T08:00:00",
                   production_finished_at="2026-02-04T08:00:00") for i in range(3)]


def test_deadlines_statuses_internal_numbers_and_description():
    overdue = _order("0001", zlec_wew="WE/123", uwagi="Wózek\n  klient W.")
    closed = _order("0002", status="zakończone", wykonano=20)
    rows = [overdue, closed, _order("0003", archiwum=True), _order("0004", status="anulowane"),
            _order("0005", termin=""), _order("0006", termin="1900-01-01"),
            _order("0007", termin="18-04-26"), _order("0008", termin="2026-04-18T00:00:00")]
    result, missing = cal.order_entries(rows, {"R1": "Rama"}, today=date(2026, 4, 18))
    r, c = result[date(2026, 4, 17)]
    assert r.overdue and not c.overdue and c.status == "Zakończone"
    assert (r.internal, r.product, r.description, r.tile, r.quantity) == (
        "WE/123", "Rama", "Wózek klient W.", "WEW WE/123 · Rama", "20",
    )
    assert missing == 2
    assert {row.order_id for row in result[date(2026, 4, 18)]} == {"0007", "0008"}
    assert all(not row.overdue for row in result[date(2026, 4, 18)])


def test_starts_hidden_by_default_and_same_date_as_order_editor():
    idle = _order("0001")
    started = _order("0002", production_started_at="2026-04-01T08:00:00")
    different = _order("0003", version="3.0")
    progressing = _order("0004", historia=[{"kiedy": "2026-04-02T08:00:00", "co": "operacja Cięcie półproduktu P: wykonano -> 1"}])
    matched = [idle, started, different, progressing, _order("0005", status="wstrzymane"), *_histories()]
    closed = _order("0006", status="zakończone", wykonano=20)
    matched.append(closed)
    today = date(2026, 4, 1)
    result, _ = cal.order_entries(matched, {}, today=today)
    assert set(result) == {date(2026, 4, 17)}
    result, _ = cal.order_entries(matched, {}, today=today, include_starts=True)
    stats = timing.samples(matched, "R1", "2.0")
    predicted, _, _ = timing.suggested_start(stats, 20, "2026-04-17")
    assert predicted.strftime("%d.%m.%Y") in timing.recommendation(stats, 20, "2026-04-17", today=today)
    start, = result[predicted]
    assert start.order_id == "0001" and start.kind == "Start (szacunek)" and start.count == 3
    assert start.due == date(2026, 4, 17)
    assert len(result[start.due]) == 6 and all(row.kind == "Termin" for row in result[start.due])
    assert "production_started_at" not in idle and idle["termin"] == "2026-04-17"


def _root():
    try:
        return tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))


def test_calendar_fills_tab_clicks_to_exact_order_and_preserves_filters(monkeypatch, tmp_path):
    import gui_planowanie  # noqa: F401
    import gui_planista_panel as panel
    import planista_modern_ui
    import zlecenia_logika as ZL
    from config_manager import ConfigManager

    data = tmp_path / "data"
    monkeypatch.setattr(ConfigManager, "path_data", lambda self: str(data))
    monkeypatch.setattr(planista_modern_ui, "_preference_file", lambda: tmp_path / "view.json")
    monkeypatch.setattr(panel.PlanistaPanel, "_update_clock", lambda self: None)
    root = _root()
    try:
        root.geometry("1420x900")
        today = date.today()
        due = (today + timedelta(days=14)).isoformat()
        def real_order(i, **kwargs):
            return _order(f"000{i}", **kwargs)
        rows = [real_order(1, termin=due, zlec_wew="ABC-1", uwagi="Pilne"), real_order(2, termin=today.isoformat(), zlec_wew="ABC-2")]
        assert rows[0]["id"] != rows[1]["id"]
        for row in [*rows, *_histories()]:
            ZL._write_json(ZL._order_path(row["id"]), row)
        path = ZL._order_path("0001")
        before = path.read_bytes()
        p = panel.PlanistaPanel(root)
        p.pack(fill="both", expand=True)
        root.update()
        assert p._order_calendar is None
        p._order_search_var.set("zupełnie inne zlecenie")
        assert not p.tree.get_children()
        p._calendar_nav.invoke()
        root.update()
        view = p._order_calendar
        assert p.nb.tab(p.nb.select(), "text") == "Kalendarz"
        assert view.selected == today and view.canvas.find_withtag("today")
        assert not view.start_var.get()
        assert "ABC-2" in view.tree.item(view.tree.get_children()[0], "values")
        assert view.canvas.winfo_width() >= p.calendar_tab.winfo_width() - 8
        assert view.canvas.winfo_height() > p.calendar_tab.winfo_height() * .63
        original = view._tile_sizes

        root.geometry("840x640")
        root.update()
        assert view._tile_sizes[0] < original[0] and view._tile_sizes[1] < original[1]
        assert view.canvas.winfo_width() >= p.calendar_tab.winfo_width() - 8
        view.start_var.set(True)
        view.rebuild_entries()
        predicted, _, _ = timing.suggested_start(timing.samples(_histories(), "R1", "2.0"), 20, due)
        view.select(predicted)
        root.update()
        start = next(item for item in view.tree.get_children() if view.tree.set(item, "id") == "0001")
        assert view.tree.set(start, "kind") == "Start (szacunek)"
        x, y, w, h = view.tree.bbox(start)
        view.tree.event_generate("<ButtonPress-1>", x=x+6, y=y+h//2)
        view.tree.event_generate("<ButtonRelease-1>", x=x+6, y=y+h//2)
        root.update()
        from tkinter import ttk
        popup = next(child for child in p.winfo_children() if isinstance(child, tk.Toplevel))
        assert popup.title() == "Postęp zlecenia 0001"
        assert not any(isinstance(child, tk.Toplevel) for child in root.winfo_children())
        body = popup.winfo_children()[0]
        assert any(isinstance(child, ttk.Label) and "Gotowe wyroby: 0 / 20"
                   in child.cget("text") for child in body.winfo_children())
        bar = next(child for child in body.winfo_children() if isinstance(child, ttk.Frame))
        next(child for child in bar.winfo_children() if child.cget("text") == "Edytuj zlecenie").invoke()
        root.update()
        dlg = next(child for child in root.winfo_children() if isinstance(child, tk.Toplevel))
        assert dlg.title() == "Edycja zlecenia 0001"
        assert p.nb.select() == str(p.calendar_tab)
        assert p._order_search_var.get() == "zupełnie inne zlecenie"
        dlg.destroy()
        root.update()
        assert view.selected == predicted and path.read_bytes() == before

        hit = next(link for link in view._tile_links if link[4] == predicted and link[5].order_id == "0001")
        x0, y0, x1, y1 = hit[:4]
        view.canvas.event_generate("<Motion>", x=int((x0 + x1) / 2), y=int((y0 + y1) / 2))
        root.update()
        assert not any(isinstance(child, tk.Toplevel) for child in p.winfo_children())
        view.canvas.event_generate("<Button-1>", x=int((x0 + x1) / 2), y=int((y0 + y1) / 2))
        root.update()
        again = next(child for child in p.winfo_children() if isinstance(child, tk.Toplevel))
        assert again.title() == "Postęp zlecenia 0001"
        again.destroy()

        p._set_modern_layout(False, remember=False)
        root.update()
        assert view.winfo_ismapped() and view is p._order_calendar
        assert p.nb.tab(p.nb.select(), "text") == "Kalendarz"
        p._set_modern_layout(True, remember=False)
        p._orders_nav.invoke()
        root.update()
        assert p.nb.tab(p.nb.select(), "text") == "Zlecenia"
        p._calendar_nav.invoke()
        root.update()
        assert view.winfo_ismapped() and view.start_var.get()
    finally:
        root.destroy()


def test_today_outline_tracks_day_and_overdue_text_only(monkeypatch):
    root = _root()
    try:
        root.geometry("1050x720")
        view = cal.OrderCalendar(root, open_order=lambda _: None)
        view.pack(fill="both", expand=True)
        chosen = date(2026, 4, 17)
        now = datetime(2026, 4, 18, 8)
        monkeypatch.setattr(cal, "read_orders", lambda: ([_order("001", zlec_wew="A")], {}))
        view.tick(now)
        view.select(chosen)
        view.refresh()
        root.update()
        overdue_items = [obj for obj in view.canvas.find_withtag("date_2026-04-17")
                         if view.canvas.type(obj) == "text" and view.canvas.itemcget(obj, "text").startswith("WEW")]
        assert len(overdue_items) == 1
        assert view.canvas.itemcget(overdue_items[0], "fill") == cal.presentation.ROW_COLORS["error"]
        rectangle = next(obj for obj in view.canvas.find_withtag("date_2026-04-17")
                         if view.canvas.type(obj) == "rectangle")
        assert view.canvas.itemcget(rectangle, "fill") != cal.presentation.ROW_COLORS["error"]
        assert view.canvas.find_withtag("today")
        item, = view.tree.get_children()
        assert view.tree.item(item, "tags") == ("overdue",)
    finally:
        root.destroy()


def test_polish_holidays_across_years():
    from planista_holidays import holiday_name

    assert not holiday_name(date(2024, 12, 24))
    assert holiday_name(date(2025, 12, 24)) == "Wigilia Bożego Narodzenia"
    assert holiday_name(date(2026, 12, 26)) == "Drugi dzień Bożego Narodzenia"
    assert holiday_name(date(2027, 3, 28)) == "Wielkanoc"
    assert holiday_name(date(2027, 3, 29)) == "Poniedziałek Wielkanocny"
    assert holiday_name(date(2027, 5, 16)) == "Zielone Świątki"
    assert holiday_name(date(2027, 5, 27)) == "Boże Ciało"
    assert holiday_name(date(2028, 6, 15)) == "Boże Ciało"
    assert holiday_name(date(2030, 12, 24)) == "Wigilia Bożego Narodzenia"
    assert not holiday_name(date(2027, 12, 23))


@pytest.mark.parametrize("light", [False, True])
def test_calendar_colors_holiday_name_and_preserves_order_click(monkeypatch, light):
    colors = ({"bg": "#ffffff", "bg_alt": "#f0f0f0", "fg": "#171717", "fg_dim": "#565656",
               "border": "#c0c0c0", "selection": "#ffe0e0"} if light else
              {"bg": "#18191a", "bg_alt": "#28292a", "fg": "#eeeeee", "fg_dim": "#acacac",
               "border": "#444444", "selection": "#671f26"})
    monkeypatch.setattr(cal, "get_theme_color", colors.__getitem__)
    root = _root()
    try:
        root.geometry("1000x720")
        opened = []
        view = cal.OrderCalendar(root, open_order=opened.append)
        view.pack(fill="both", expand=True)
        view.today = date(2026, 12, 24)
        view.records = [{"id": "42", "produkt": "R1", "termin": "2026-12-26", "ilosc": 2, "status": "nowe"}]
        view.rebuild_entries()
        view.select(view.today)
        root.update()
        canvas = view.canvas
        def number(day):
            tagged = canvas.find_withtag(f"date_2026-12-{day:02d}")
            return next(i for i in tagged if "date_number" in canvas.gettags(i))
        red = "#9d112a" if light else "#ff9ba8"
        blue = "#0755a4" if light else "#80beff"
        assert canvas.itemcget(number(19), "fill") == blue  # Saturday
        assert canvas.itemcget(number(20), "fill") == red   # Sunday
        assert canvas.itemcget(number(23), "fill") == colors["fg"]
        assert canvas.itemcget(number(24), "fill") == red   # Christmas Eve
        assert canvas.itemcget(number(26), "fill") == red   # holiday wins over Saturday
        assert canvas.itemcget(canvas.find_withtag("today")[0], "outline") == "#40b973"
        assert "Wigilia" in view.day_label.cget("text")

        x0, y0, x1, _ = view._cells[date(2026, 12, 26)]
        canvas.event_generate("<Motion>", x=int((x0 + x1) / 2), y=int(y0 + 8))
        tooltip = canvas.find_withtag("holiday_tooltip")
        assert "Drugi dzień Bożego Narodzenia" == canvas.itemcget(tooltip[-1], "text")
        canvas.event_generate("<Leave>")
        assert not canvas.find_withtag("holiday_tooltip")
        x0, y0, x1, y1, _, _ = view._tile_links[0]
        canvas.event_generate("<Motion>", x=int((x0 + x1) / 2), y=int((y0 + y1) / 2))
        assert not canvas.find_withtag("holiday_tooltip") and canvas.cget("cursor") == "hand2"
        canvas.event_generate("<Button-1>", x=int((x0 + x1) / 2), y=int((y0 + y1) / 2))
        assert opened == ["42"]
        assert view.entries[date(2026, 12, 26)][0].kind == "Termin"
    finally:
        root.destroy()



def test_calendar_does_not_show_catalog_suggestion_for_a_local_revision():
    ordinary = _order("0001")
    local = _order("0002", rewizja_planu=2, lokalny_sklad={"X": {}})
    result, _ = cal.order_entries([ordinary, local, *_histories()], {}, today=date(2026, 4, 1), include_starts=True)
    assert sorted(row.order_id for entries in result.values() for row in entries if row.kind == "Termin") == ["0001", "0002"]
    assert [row.order_id for entries in result.values() for row in entries if row.kind.startswith("Start")] == ["0001"]
