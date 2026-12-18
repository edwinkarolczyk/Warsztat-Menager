"""Regression for variant-specific undo in the actual Excel analysis window."""
import os
from types import SimpleNamespace
import tkinter as tk
from tkinter import ttk

import pytest

import planista_excel_mappings as mappings
import planista_excel_orders as orders
import planista_excel_runtime as ui
from planista_excel_match import (
    MATCH_CATEGORY_UNDONE, STATUS_AMBIGUOUS, STATUS_FOUND, excel_mapping_key,
    match_production_plan,
)

A = "5.W Wózek Kraft 16 - RAL 7035DS"
B = "5.W Wózek Kraft 20 - RAL 7035DS"
CATALOG = {
    "5.W": {"symbol": "5.W", "nazwa": "Wózek Kraft 16"},
    "5.K20": {"symbol": "5.K20", "nazwa": "Wózek Kraft 20"},
}
RAW = {"rows": [{"produkt": A, "source_row": 4}, {"produkt": B, "source_row": 5}]}


@pytest.fixture
def saved_mappings(monkeypatch, tmp_path):
    path = tmp_path / "mappings.json"
    monkeypatch.setattr(mappings, "mapping_path", lambda: path)
    return path


def test_same_code_does_not_assign_distinct_variant():
    a, b = match_production_plan(RAW, CATALOG)["rows"]
    assert a["wm_symbol"] == "5.W"
    assert b["match_status"] == STATUS_AMBIGUOUS and not b["wm_symbol"]


def test_undo_sticks_on_next_analysis_and_can_be_reassigned(saved_mappings):
    first = mappings.remember_manual_mapping(A, "5.W")
    mappings.remember_manual_mapping(B, "5.K20")
    with pytest.raises(ValueError, match="zmieniło"):
        mappings.forget_excel_mapping(A, expected=None)
    mappings.forget_excel_mapping(A, expected=first)
    a, b = match_production_plan(RAW, CATALOG, mappings.load_manual_mappings())["rows"]
    assert a["match_category"] == MATCH_CATEGORY_UNDONE and not a["wm_symbol"]
    assert b["match_status"] == STATUS_FOUND and b["wm_symbol"] == "5.K20"
    mappings.remember_manual_mapping(A, "5.W")
    assert not mappings.load_manual_mappings()[excel_mapping_key(A)].get("blocked")


def test_stale_sync_preview_cannot_apply_undone_match(saved_mappings):
    mappings.forget_excel_mapping(A, expected=None)
    stale = {"items": [{"identity": "old", "action": orders.ACTION_CREATE, "row": {"produkt": A}}]}
    with pytest.raises(orders.ExcelOrderSyncError, match="cofnięte"):
        orders.apply_order_sync({}, stale, approved_identities={"old"})


def _widgets(widget):
    yield widget
    for child in widget.winfo_children():
        yield from _widgets(child)


def test_preview_needs_two_confirmations_and_refreshes_selected_description(
    saved_mappings, monkeypatch,
):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    try:
        first = mappings.remember_manual_mapping(A, "5.W")
        second = mappings.remember_manual_mapping(B, "5.W")
        payload = match_production_plan({**RAW, "dual_mode": True}, CATALOG,
                                        mappings.load_manual_mappings())
        owner = SimpleNamespace(root=root, _excel_plan_import=payload)
        monkeypatch.setattr(ui, "_refresh_auto_pending", lambda _owner: None)
        answers = iter([False, True, False, True, True])
        asked = []
        def ask(title, message, **kwargs):
            asked.append((title, kwargs["default"]))
            return next(answers)
        monkeypatch.setattr(ui.messagebox, "askyesno", ask)
        ui._show_excel_import_preview(owner, payload)
        root.update()
        widgets = list(_widgets(root))
        tree = next(w for w in widgets if isinstance(w, ttk.Treeview))
        undo = next(w for w in widgets if isinstance(w, ttk.Button)
                    and w.cget("text") == "Cofnij dopasowanie…")
        b = next(iid for iid in tree.get_children() if tree.set(iid, "product") == B)
        tree.selection_set(b)
        root.update()
        assert str(undo.cget("state")) == "normal"
        undo.invoke()
        assert len(asked) == 1
        assert mappings.load_manual_mappings()[excel_mapping_key(B)] == second
        undo.invoke()
        assert len(asked) == 3
        assert mappings.load_manual_mappings()[excel_mapping_key(B)] == second
        undo.invoke()
        assert len(asked) == 5 and all(default == "no" for _, default in asked)
        assert mappings.load_manual_mappings()[excel_mapping_key(A)] == first
        values = {row["produkt"]: row for row in payload["rows"]}
        assert values[A]["match_status"] == STATUS_FOUND and values[A]["wm_symbol"] == "5.W"
        assert values[B]["match_category"] == MATCH_CATEGORY_UNDONE and not values[B]["wm_symbol"]
        assert str(undo.cget("state")) == "disabled"
    finally:
        root.destroy()
