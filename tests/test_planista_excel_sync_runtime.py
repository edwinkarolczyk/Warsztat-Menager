# WM-VERSION: 0.1
# Plik: tests/test_planista_excel_sync_runtime.py
# version: 1.4

from __future__ import annotations

from pathlib import Path

import planista_excel_sync_runtime as runtime
from planista_excel_orders import (
    ACTION_CONFLICT,
    ACTION_CREATE,
    ACTION_NONE,
    ACTION_PROTECTED,
    ACTION_REMOVED,
    ACTION_SKIP,
    ACTION_UPDATE,
)


def _item(identity, action, source_row=1):
    return {
        "identity": identity,
        "action": action,
        "source_row": source_row,
        "row": {},
    }


def test_only_create_and_update_are_user_selectable():
    plan = {
        "items": [
            _item("create", ACTION_CREATE),
            _item("update", ACTION_UPDATE),
            _item("same", ACTION_NONE),
            _item("protected", ACTION_PROTECTED),
            _item("conflict", ACTION_CONFLICT),
            _item("skip", ACTION_SKIP),
            _item("removed", ACTION_REMOVED),
        ]
    }

    assert runtime._writable_identities(plan) == {"create", "update"}


def test_confirmation_counts_only_safe_selected_actions():
    plan = {
        "items": [
            _item("create", ACTION_CREATE),
            _item("update", ACTION_UPDATE),
            _item("conflict", ACTION_CONFLICT),
        ]
    }

    counts = runtime._selected_action_counts(plan, {"create", "update", "conflict"})

    assert counts[ACTION_CREATE] == 1
    assert counts[ACTION_UPDATE] == 1
    assert counts.get(ACTION_CONFLICT, 0) == 0


def test_sync_preview_promotes_writable_rows_and_puts_removed_last():
    items = [
        _item("removed", ACTION_REMOVED, 2),
        _item("conflict", ACTION_CONFLICT, 3),
        _item("same", ACTION_NONE, 4),
        _item("update", ACTION_UPDATE, 5),
        _item("create", ACTION_CREATE, 6),
        _item("skip", ACTION_SKIP, 7),
    ]

    ordered = sorted(items, key=runtime._sync_item_sort_key)

    assert [item["identity"] for item in ordered] == [
        "update",
        "create",
        "same",
        "conflict",
        "skip",
        "removed",
    ]


def test_runtime_requires_explicit_selection_and_second_confirmation():
    root_runtime = Path("planista_excel_runtime.py").read_text(encoding="utf-8")
    sync_runtime = Path("planista_excel_sync_runtime.py").read_text(encoding="utf-8")

    manager = Path("planista_excel_dual_ui.py").read_text(encoding="utf-8")
    assert 'text="2. Zatwierdź wybrane…"' in manager
    assert "show_excel_sync_preview(" in root_runtime
    assert "preselect_safe=preselect_safe" in root_runtime
    assert 'text="Wykonaj zaznaczone"' in sync_runtime
    assert "messagebox.askyesno" in sync_runtime
    assert "fresh_plan = build_order_sync_plan(payload)" in sync_runtime
    assert "stale = selected - fresh_writable" in sync_runtime
    assert "apply_order_sync(" in sync_runtime
    assert "owner.refresh()" in sync_runtime


def test_conflict_rows_have_explicit_decision_ui():
    source = Path("planista_excel_sync_runtime.py").read_text(encoding="utf-8")

    assert 'text="Rozstrzygnij konflikt"' in source
    assert 'text="Utwórz osobne zlecenie WM"' in source
    assert 'text="Połącz z istniejącym"' in source
    assert 'text="Pomiń tę pozycję"' in source
    assert "skipped_conflicts" in source
    assert 'ACTION_IGNORED = "Pominięte"' in source
    assert 'item["action"] = ACTION_IGNORED' in source
    assert "resolve_conflict_create(" in source
    assert "resolve_conflict_link(" in source


def test_1900_date_conflict_can_be_corrected_manually_in_sync_dialog():
    source = Path("planista_excel_sync_runtime.py").read_text(encoding="utf-8")

    assert 'text="Zastosuj datę"' in source
    assert "date.fromisoformat(corrected_date.get().strip())" in source
    assert 'target_row["data_wysylki"] = parsed_date.isoformat()' in source
    assert 'diagnostics["row_warnings"]' in source
    assert "refresh_after_conflict_resolution()" in source


def test_sync_preview_marks_automatically_inferred_year():
    source = Path("planista_excel_sync_runtime.py").read_text(encoding="utf-8")

    assert "data_wysylki_rok_domyslny" in source
    assert "Rok w dacie bez roku został zaproponowany automatycznie" in source


def test_context_help_for_sync_controls_stays_short():
    assert runtime._SELECT_HELP.count(".") <= 2
    assert runtime._APPLY_HELP.count(".") <= 2


def test_hidden_year_dialog_prefills_proposed_date_without_saving(tmp_path, monkeypatch):
    import os
    import tkinter as tk
    from tkinter import ttk
    from types import SimpleNamespace
    import pytest
    from config_manager import ConfigManager
    import planista_excel_orders as orders
    from planista_excel_match import STATUS_FOUND
    from planista_excel_sync_runtime import show_excel_sync_preview

    monkeypatch.setattr(ConfigManager, "path_data", lambda self: str(tmp_path))
    monkeypatch.setattr(orders.ZL, "list_zlecenia", lambda: [])
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))

    def children(widget):
        for child in widget.winfo_children():
            yield child
            yield from children(child)

    try:
        row = dict(source_row=2, nr_zlec="99", produkt="Profil", wm_symbol="PR",
                   match_status=STATUS_FOUND, ilosc=40, data_wysylki="2027-01-20",
                   data_wysylki_raw="2026-01-20", data_wysylki_rok_domyslny=True,
                   data_wysylki_rok_do_potwierdzenia="2026-01-20")
        payload = {"rows": [row]}
        show_excel_sync_preview(SimpleNamespace(root=root), payload)
        root.update()
        tree = next(w for w in children(root) if isinstance(w, ttk.Treeview))
        tree.selection_set(tree.get_children()[0])
        root.update()
        next(w for w in children(root) if isinstance(w, ttk.Button)
             and w.cget("text") == "Rozstrzygnij konflikt").invoke()
        root.update()
        dialog = next(w for w in children(root) if isinstance(w, tk.Toplevel)
                      and "popraw datę" in w.title())
        assert next(w for w in children(dialog) if isinstance(w, ttk.Entry)).get() == "2027-01-20"
        next(w for w in children(dialog) if isinstance(w, ttk.Button)
             and w.cget("text") == "Zastosuj datę").invoke()
        root.update()
        assert "data_wysylki_rok_do_potwierdzenia" not in row
        assert row["data_wysylki"] == "2027-01-20"
        assert not list(tmp_path.rglob("*.json"))
    finally:
        root.destroy()
