"""Regresje odczytu dwóch plików i przejścia na plan nowego roku."""
from datetime import date

from openpyxl import Workbook
import pytest

from login_summary_runtime import _saved_excel_scan_status, summary_sections
import planista_excel_auto_runtime as auto
import planista_excel_dual_runtime as dual
from planista_excel_import import PlanExcelError, list_workbook_sheets, load_production_plan
import planista_excel_orders as orders
import planista_excel_runtime as runtime


def workbook(path, *, qty=33):
    book = Workbook()
    old = book.active
    old.title = "PLAN 2026"
    new = book.create_sheet("PLAN 2027")
    for sheet in (old, new):
        sheet.append(("Nr zlec.", "Produkt", "Ilość", "Data wysyłki", "Proces"))
    old.append(("17", "WM-1", 10, "2026-01-20", "cięcie"))
    new.append(("17", "WM-1", qty, "20 sty", "cięcie"))
    new.append(("18", "WM-2", 4, date(2026, 1, 21), "cięcie"))
    new["D3"].number_format = "d-mmm"
    new.append(("19", "WM-3", 5, "2026-01-22", "cięcie"))
    book.save(path)


@pytest.mark.parametrize("today", [date(2026, 12, 31), date(2027, 1, 1), date(2027, 1, 28)])
def test_yearless_rows_always_need_approval_in_new_sheet(tmp_path, today):
    path = tmp_path / "Plan.xlsx"
    workbook(path)
    original = path.read_bytes()
    assert list_workbook_sheets(path) == ["PLAN 2026", "PLAN 2027"]
    payload = load_production_plan(path, "PLAN 2027", today=today)
    rows = payload["rows"]
    assert [row["data_wysylki"] for row in rows] == ["2027-01-20", "2027-01-21", "2026-01-22"]
    assert rows[0]["data_wysylki_rok_do_potwierdzenia"] == "20 sty"
    assert rows[1]["data_wysylki_rok_do_potwierdzenia"] == "2026-01-21"
    assert "data_wysylki_rok_do_potwierdzenia" not in rows[2]
    items = orders.build_order_sync_plan(payload, orders=[])["items"]
    assert all(item["action"] == orders.ACTION_CONFLICT for item in items[:2])
    assert path.read_bytes() == original


def test_single_uses_selected_sheet_and_reports_failed_attempt(monkeypatch, tmp_path):
    path = tmp_path / "Plan.xlsx"
    workbook(path)
    monkeypatch.setattr(auto, "auto_state_path", lambda: tmp_path / "auto.json")
    monkeypatch.setattr(runtime, "_match_with_current_catalog", lambda payload: payload)
    from planista_excel_changes import analyze_and_store_plan_changes
    monkeypatch.setattr(runtime, "analyze_and_store_plan_changes",
                        lambda payload: analyze_and_store_plan_changes(payload, root=tmp_path))
    auto.save_auto_state(source_path=str(path), source_sheet="PLAN 2027")
    payload = runtime._load_auto_payload(None, str(path))
    assert payload["sheet"] == "PLAN 2027" and payload["rows"][0]["ilosc"] == 33
    checked = auto.load_auto_state()["scan_checked_at"]
    path.unlink()
    with pytest.raises(FileNotFoundError):
        runtime._load_auto_payload(None, str(path))
    status = auto.load_auto_state()
    assert status["scan_checked_at"] == checked
    assert status["scan_attempted_at"] and status["scan_status"].startswith("Błąd:")
    rows = _saved_excel_scan_status(status)
    readable = summary_sections({"planista_excel_scan_status": rows})
    assert "Błąd odczytu" in readable[0][1][0]["text"]
    assert "wynik z" in readable[0][1][0]["text"]

    workbook(path)
    auto.save_auto_state(source_sheet="PLAN 2028")
    assert "Jeszcze nie sprawdzono" in _saved_excel_scan_status(auto.load_auto_state())[0][1][0]
    with pytest.raises(PlanExcelError, match="PLAN 2028"):
        runtime._load_auto_payload(None, str(path))
    assert not auto.load_auto_state()["scan_checked_at"]


def test_dual_sources_can_select_different_sheets_and_never_fallback(monkeypatch, tmp_path):
    import gui_magazyn_bom
    from types import SimpleNamespace
    a, b = tmp_path / "A.xlsx", tmp_path / "B.xlsx"
    workbook(a)
    workbook(b)
    monkeypatch.setattr(auto, "auto_state_path", lambda: tmp_path / "auto.json")
    monkeypatch.setattr(dual, "_path", lambda: tmp_path / "dual.json")
    monkeypatch.setattr(dual, "load_manual_mappings", lambda: {})
    monkeypatch.setattr(gui_magazyn_bom, "WarehouseModel", lambda: SimpleNamespace(produkty={}))
    auto.save_auto_state(source_path=str(a), source_path_b=str(b),
                         source_sheet="PLAN 2027", source_sheet_b="PLAN 2026")
    first = runtime._load_auto_payload(None, str(a))
    assert not first["dual_source_errors"]
    assert first["dual_sources"]["A"]["rows"][0]["ilosc"] == 33
    assert first["dual_sources"]["B"]["rows"][0]["ilosc"] == 10
    assert dual.saved_dual_conflicts(str(a), str(b), "PLAN 2027", "PLAN 2026")
    assert not dual.saved_dual_conflicts(str(a), str(b))

    auto.save_auto_state(source_sheet_b="PLAN 2028")
    result = runtime._load_auto_payload(None, str(a))
    assert "PLAN 2028" in result["dual_source_errors"][0]
    assert not result["dual_sources"]["B"].get("rows")
    assert result["dual_sources"]["B"]["attempted_at"]
    assert "brak wyniku" in dict(_saved_excel_scan_status(auto.load_auto_state()))["B"][0]
