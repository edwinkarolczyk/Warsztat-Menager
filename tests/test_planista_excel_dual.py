# WM-VERSION: 0.1
# Plik: tests/test_planista_excel_dual.py
"""Regresje A–E dla dwóch niezależnych źródeł Planisty."""
from __future__ import annotations

from pathlib import Path

from planista_excel_match import STATUS_AMBIGUOUS, STATUS_FOUND
import planista_excel_dual_runtime as dual


def _row(qty=100, *, order="740", code="1.327.50", date="2026-10-22",
         source_row=4, process="zgrzane"):
    return {
        "nr_zlec": order,
        "wm_symbol": code,
        "wm_nazwa": "NW",
        "produkt": code + " NW - RAL 5003",
        "match_status": STATUS_FOUND,
        "ilosc": float(qty),
        "data_wysylki": date,
        "source_row": source_row,
        "proces": process,
    }


def _state(rows_a, rows_b, resolutions=None):
    return {
        "sources": {
            "A": {"rows": rows_a, "status": "OK"},
            "B": {"rows": rows_b, "status": "OK"},
        },
        "resolutions": resolutions or {},
    }


def test_same_order_in_two_sources_does_not_double_quantity():
    merged = dual._merge(_state([_row(100)], [_row(100)]), fully_available=True)
    assert len(merged["rows"]) == 1
    assert merged["rows"][0]["ilosc"] == 100
    assert merged["rows"][0]["source_tag"] == "A+B"
    assert merged["conflicts"] == []


def test_two_sources_can_add_different_orders_independently():
    merged = dual._merge(
        _state([_row(100, order="740")], [_row(50, order="741")]),
        fully_available=True,
    )
    assert len(merged["rows"]) == 2
    assert {r["nr_zlec"] for r in merged["rows"]} == {"740", "741"}
    assert all(r["match_status"] == STATUS_FOUND for r in merged["rows"])


def test_different_quantities_are_conflict_not_automatic_choice():
    merged = dual._merge(_state([_row(100)], [_row(200)]), fully_available=True)
    assert len(merged["rows"]) == 1
    assert merged["rows"][0]["match_status"] == STATUS_AMBIGUOUS
    assert merged["rows"][0]["wm_symbol"] == ""
    assert len(merged["conflicts"]) == 1


def test_decision_b_is_persistent_for_same_pair_of_values():
    state = _state([_row(100)], [_row(200)])
    first = dual._merge(state, fully_available=True)
    problem = first["conflicts"][0]
    state["resolutions"] = {
        problem["key"]: {"signature": problem["signature"], "decision": "B"}
    }
    merged = dual._merge(state, fully_available=True)
    assert merged["conflicts"] == []
    assert merged["rows"][0]["ilosc"] == 200
    assert merged["rows"][0]["match_status"] == STATUS_FOUND

    state["sources"]["A"]["rows"][0]["ilosc"] = 300
    changed = dual._merge(state, fully_available=True)
    assert len(changed["conflicts"]) == 1


def test_missing_source_blocks_automatic_sync_without_losing_rows():
    merged = dual._merge(_state([_row(100)], [_row(100)]), fully_available=False)
    assert len(merged["rows"]) == 1
    assert merged["rows"][0]["match_status"] == STATUS_AMBIGUOUS
    assert merged["rows"][0]["wm_symbol"] == ""


def test_duplicate_batches_with_same_code_require_decision():
    state = _state([_row(100, source_row=4), _row(50, source_row=5)], [])
    merged = dual._merge(state, fully_available=True)
    assert len(merged["rows"]) == 2
    assert all(item["match_status"] == STATUS_FOUND for item in merged["rows"])
    assert all(item["dual_conflict_type"] == "duplicate" for item in merged["rows"])
    assert {item["ilosc"] for item in merged["rows"]} == {50, 100}
    assert len(merged["conflicts"]) == 1


def test_source_state_and_resolution_survive_restart(tmp_path, monkeypatch):
    storage = tmp_path / "planista" / "excel_dual_state.json"
    monkeypatch.setattr(dual, "_path", lambda: storage)
    state = dual._empty()
    state["sources"]["A"] = {"path": str(tmp_path / "A.xlsx"), "rows": [_row()]}
    state["resolutions"]["740|wm:1.327.50"] = {
        "signature": "abc", "decision": "B", "user": "brygadzista"
    }
    dual._save(state)
    restored = dual.load_dual_state()
    assert restored["sources"]["A"]["rows"][0]["ilosc"] == 100
    assert restored["resolutions"]["740|wm:1.327.50"]["decision"] == "B"


def test_visible_workflow_keeps_both_source_parsing_and_disables_auto_writes():
    source = Path("planista_excel_runtime.py").read_text(encoding="utf-8")
    assert "inspect_dual_plans(source, second, first_sheet," in source
    assert "def start_global_excel_watcher(_root)" in source
    assert '_open_excel_control(self)' in source
    assert "_queue_unaccepted_new_prints" not in source
    assert "_auto_apply_safe" not in source


def test_global_watcher_starts_from_main_panel():
    source = Path("gui_panel.py").read_text(encoding="utf-8")
    assert "start_global_excel_watcher(root)" in source
    assert "start_global_excel_watcher(root)" in source.split("_build_sidebar(initial=True)", 1)[1]


def test_approval_and_print_are_separate_actions():
    sync = Path("planista_excel_sync_runtime.py").read_text(encoding="utf-8")
    runtime = Path("planista_excel_runtime.py").read_text(encoding="utf-8")
    assert "_queue_created_prints" not in sync
    assert "dispatch_batch_print" not in sync
    assert "show_excel_print_picker" in runtime
    assert "_approved_excel_order" in runtime


def test_two_independent_snapshots_and_unavailable_copy(monkeypatch, tmp_path):
    import sys
    import types

    monkeypatch.setattr(dual, "_path", lambda: tmp_path / "planista" / "excel_dual_state.json")
    fake_module = types.ModuleType("gui_magazyn_bom")
    class FakeWarehouse:
        def __init__(self):
            self.produkty = {"1.327.50": _row()}
    fake_module.WarehouseModel = FakeWarehouse
    monkeypatch.setitem(sys.modules, "gui_magazyn_bom", fake_module)
    monkeypatch.setattr(dual, "load_manual_mappings", lambda: {})
    rows_by_file = {
        "A.xlsx": [_row(100)],
        "B.xlsx": [_row(100)],
    }
    def fake_reader(source, products, mappings, sheet):
        filename = Path(source).name
        if filename not in rows_by_file:
            raise FileNotFoundError(filename)
        return {
            "rows": [dict(item) for item in rows_by_file[filename]],
            "import_diagnostics": {
                "source_rows": len(rows_by_file[filename]),
                "imported_rows": len(rows_by_file[filename]),
                "skipped_rows": [], "row_warnings": [],
            },
        }
    monkeypatch.setattr(dual, "_read_one", fake_reader)
    a, b = str(tmp_path / "A.xlsx"), str(tmp_path / "B.xlsx")
    first = dual.inspect_dual_plans(a, b)
    assert first["dual_source_errors"] == []
    assert len(first["rows"]) == 1
    assert first["match_summary"][STATUS_FOUND] == 1
    assert dual.load_dual_state()["sources"]["A"]["path"] == a
    assert dual.load_dual_state()["sources"]["B"]["path"] == b

    rows_by_file["A.xlsx"] = [_row(150)]
    second = dual.inspect_dual_plans(a, b)
    assert len(second["dual_conflicts"]) == 1
    assert second["match_summary"][STATUS_FOUND] == 0

    del rows_by_file["B.xlsx"]
    third = dual.inspect_dual_plans(a, b)
    assert third["dual_source_errors"]
    assert len(third["rows"]) == 1
    assert all(row["match_status"] == STATUS_AMBIGUOUS for row in third["rows"])
    assert dual.load_dual_state()["sources"]["B"]["rows"][0]["ilosc"] == 100


def test_today_conflicts_survive_restart_and_only_same_scope_gets_a_hint(tmp_path, monkeypatch):
    cfg = tmp_path / "excel_dual_state.json"
    monkeypatch.setattr(dual, "_path", lambda: cfg)
    a, b = str(tmp_path / "A.xlsx"), str(tmp_path / "B.xlsx")
    orders = ["740", "741", "742"]
    state = dual._empty()
    state["sources"] = {
        "A": {"path": a, "status": "OK", "rows": [_row(100, order=key) for key in orders]},
        "B": {"path": b, "status": "OK", "rows": [_row(120, order=key) for key in orders]},
    }
    dual._save(state)
    pending = dual.saved_dual_conflicts(a, b)
    assert len(pending) == 3 and not pending[2]["hint"]
    for row in pending[:2]:
        dual.resolve_dual_conflict(row["key"], row["signature"], "B", user="operator")
    left = dual.saved_dual_conflicts(a, b)
    assert len(left) == 1
    assert left[0]["key"].startswith("742|")
    assert left[0]["hint"] == {"source": "B", "count": 2}
    assert not dual.saved_dual_conflicts(b, a)
    assert dual._merge(dual.load_dual_state(), fully_available=True)["rows"][2]["match_status"] == STATUS_AMBIGUOUS

    import pytest
    with pytest.raises(ValueError, match="zmieniła"):
        dual.resolve_dual_conflict(left[0]["key"], "old-signature", "A", user="operator")


def test_login_conflicts_trigger_summary_and_keep_exact_link():
    import login_summary_runtime as summary

    state = _state([_row(100)], [_row(120)])
    conflict = dual._merge(state, fully_available=True)["conflicts"][0]
    snapshot = {"previous": object(), "planista_excel_conflicts": [conflict]}
    assert summary._should_show_summary(snapshot)
    rows = summary.summary_sections(snapshot)[0][1]
    assert rows[0]["target"][0] == "excel_work"
    assert rows[1]["target"] == ("excel_conflict", conflict["key"])
    assert "100.0 szt." in rows[1]["text"] and "120.0 szt." in rows[1]["text"]


def test_login_opens_exact_cached_excel_conflict_without_reading_workbooks(monkeypatch, tmp_path):
    import os
    from types import SimpleNamespace
    import tkinter as tk
    from tkinter import ttk
    import pytest
    import login_summary_runtime as summary
    import planista_excel_auto_runtime as auto
    import planista_excel_runtime as runtime
    import planista_reminders

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    root.active_login = "Edwin"
    state_path = tmp_path / "excel_dual_state.json"
    monkeypatch.setattr(dual, "_path", lambda: state_path)
    monkeypatch.setattr(auto, "_planista_dir", lambda: tmp_path)
    monkeypatch.setattr(planista_reminders, "login_reminders", lambda: [])
    monkeypatch.setattr(summary, "build_login_summary", lambda _: {
        "previous": object(), "unread_pm": [], "active_dysp": [], "tool_tasks": [], "activity": [],
    })
    a, b = str(tmp_path / "A.xlsx"), str(tmp_path / "B.xlsx")
    auto.save_auto_state(source_path=a, source_path_b=b, enabled=True, auto_accept=True, auto_print=True)
    state = dual._empty()
    state["sources"] = {
        "A": {"path": a, "status": "OK", "rows": [_row(100, order=k) for k in ("740", "741")]},
        "B": {"path": b, "status": "OK", "rows": [_row(120, order=k) for k in ("740", "741")]},
    }
    dual._save(state)
    reads = []
    monkeypatch.setattr(runtime, "_load_auto_payload", lambda *a: reads.append(a))

    def open_wm(module):
        assert module == "planowanie"
        root._wm_planista_excel_panel = SimpleNamespace(
            root=root, login="Edwin", winfo_exists=lambda: True, refresh=lambda: None,
        )
        return True

    def widgets(widget):
        yield widget
        for child in widget.winfo_children():
            yield from widgets(child)

    root._wm_open_module = open_wm
    root._wm_planista_reminders_allowed = lambda: True
    try:
        runtime.start_global_excel_watcher(root)
        assert summary.show_login_summary(root, "Edwin")
        root.update_idletasks()
        link = next(w for w in widgets(root) if isinstance(w, tk.Button)
                    and w.cget("text").startswith("Konflikt 741"))
        link.invoke()
        root.update()
        window = root._wm_excel_sources_window
        nb = next(w for w in widgets(window) if isinstance(w, ttk.Notebook))
        assert nb.tab(nb.select(), "text") == "Konflikty A ↔ B"
        conflict_tree = next(w for w in widgets(nb.nametowidget(nb.select()))
                             if isinstance(w, ttk.Treeview))
        selected = conflict_tree.selection()[0]
        assert conflict_tree.item(selected, "values")[0] == "741"
        assert conflict_tree.item(selected, "values")[2:] == ("Ilość", "100 szt.", "120 szt.")
        window.geometry("720x500")
        root.update()
        left, _, width, _ = conflict_tree.bbox(selected, "b")
        assert left + width <= conflict_tree.winfo_width()
        panel_widgets = list(widgets(nb.nametowidget(nb.select())))
        panels = [w for w in panel_widgets if isinstance(w, tk.Text)]
        assert len(panels) == 2 and all(w.cget("wrap") == "word" and not w.winfo_ismapped() for w in panels)
        toggle = next(w for w in panel_widgets if isinstance(w, ttk.Button) and w.cget("text") == "Szczegóły A/B ▸")
        toggle.invoke()
        root.update()
        assert all(w.winfo_ismapped() for w in panels)
        assert "Ilość: 100 szt." in panels[0].get("1.0", "end")
        assert "Ilość: 120 szt." in panels[1].get("1.0", "end")
        assert not reads  # nawet gdy poprzednia wersja miała aktywne automaty
        assert auto.load_auto_state()["source_path"] == a
        assert len(dual.saved_dual_conflicts(a, b)) == 2
    finally:
        root.destroy()


def test_compact_conflict_keeps_amounts_and_full_long_names_in_details():
    label = "Szafa hydrantowa z bardzo długim opisem technicznym " * 4
    a = {**_row(80, source_row=104), "produkt": label}
    b = {**_row(100, source_row=122), "produkt": label}
    conflict = {"A": [a], "B": [b]}
    assert dual.compact_conflict_fields(conflict) == ("Ilość", "80 szt.", "100 szt.")
    details = dual.conflict_side_details([b])
    assert label.strip() in details
    assert "Wiersz: 122" in details and "Ilość: 100 szt." in details
    duplicate = {"A": [a, b], "B": []}
    assert dual.compact_conflict_fields(duplicate) == ("Partie", "Wiersze: 2", "Brak")
    assert "Wiersz: 104" in dual.conflict_side_details(duplicate["A"])
    assert "Wiersz: 122" in dual.conflict_side_details(duplicate["A"])
