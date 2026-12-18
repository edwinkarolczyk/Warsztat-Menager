"""Read-only product usage, including precise imports and the live Planista card."""
import json
import os
import tkinter as tk
from tkinter import ttk

import pytest

import planista_product_usage as usage
from planista_excel_match import STATUS_AMBIGUOUS, STATUS_FOUND, excel_mapping_key


def test_usage_does_not_confuse_variants_or_revoked_excel_matches():
    rows = [{"produkt": name, "wm_symbol": symbol, "match_status": status}
            for name, symbol, status in (
                ("Kraft 16", "5.W", STATUS_FOUND),
                ("Kraft 20", "5.W", STATUS_FOUND),
                ("Cofnięte", "5.W", STATUS_FOUND),
                ("Wątpliwe", "5.W", STATUS_AMBIGUOUS),
                ("Inny wariant", "5.W-20", STATUS_FOUND),
            )]
    mapping = {
        excel_mapping_key("Kraft 16"): {"excel_opis": "Kraft 16", "wm_symbol": "5.W"},
        excel_mapping_key("Kraft 20"): {"excel_opis": "Kraft 20", "wm_symbol": "5.W-20"},
        excel_mapping_key("Cofnięte"): {"excel_opis": "Cofnięte", "blocked": True},
    }
    orders = [{"id": "1", "produkt": "5.W", "version": "1.0", "archiwum": {"kiedy": "2026-01-03"}},
              {"id": "2", "produkt": "5.W-20"},
              {"id": "3", "produkt": "5.W", "version": "2.0"}]
    matching, manual, analyzed = usage.collect_usage("5.W", orders, mapping, rows)
    assert [row["id"] for row in matching] == ["3", "1"]
    assert manual == [("Kraft 16", "")]
    assert [row["produkt"] for row in analyzed] == ["Kraft 16"]


def test_saved_sources_respect_scope_and_available_reads(tmp_path, monkeypatch):
    import planista_excel_auto_runtime as auto
    import planista_excel_changes as changes
    import planista_excel_dual_runtime as dual

    path_a, path_b = str(tmp_path / "A.xlsx"), str(tmp_path / "B.xlsx")
    state = {"source_path": path_a, "source_path_b": ""}
    monkeypatch.setattr(auto, "load_auto_state", lambda: state)
    monkeypatch.setattr(changes, "load_plan_snapshot",
                        lambda: {"rows": [{"one": 1}], "source_name": "A.xlsx"})
    assert usage._saved_excel_analysis() == ([{"one": 1}], "Ostatni zapisany odczyt: A.xlsx")
    state["source_path_b"] = path_b
    sources = {"A": {"path": path_a, "status": "OK"},
               "B": {"path": path_b, "status": "OK"}}
    payload = {"sources": sources, "merged_rows": [{"both": True}]}
    monkeypatch.setattr(dual, "load_dual_state", lambda: payload)
    assert usage._saved_excel_analysis()[0] == [{"both": True}]
    sources["B"]["status"] = "Błąd"
    assert usage._saved_excel_analysis() == ([], "Ostatni odczyt A+B jest niepełny.")
    sources["B"]["path"] = path_a
    assert "aktualnie ustawionych" in usage._saved_excel_analysis()[1]


def _widgets(parent):
    yield parent
    for child in parent.winfo_children():
        yield from _widgets(child)


def test_open_usage_from_planista_preserves_draft_orders_and_mapping(tmp_path, monkeypatch):
    import gui_magazyn_bom as catalog
    import gui_planowanie  # Registers versioned Planista products.
    from config_manager import ConfigManager
    from gui_planista_panel import PlanistaPanel
    import planista_excel_mappings as mappings

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    root.geometry("1250x830")
    try:
        data = tmp_path / "data"
        monkeypatch.setattr(catalog, "_data_dir", lambda: data)
        monkeypatch.setattr(catalog, "get_path", lambda name: None)
        monkeypatch.setattr(ConfigManager, "path_data", lambda self: str(data))
        monkeypatch.setattr(PlanistaPanel, "refresh", lambda self: None)
        monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)
        model = catalog.WarehouseModel()
        model.add_or_update_produkt({"symbol": "5.W", "nazwa": "Kraft 16", "BOM": []})
        (data / "zlecenia").mkdir(exist_ok=True)
        for i, symbol in enumerate(("5.W", "5.W-20"), 1):
            order_path = data / "zlecenia" / f"{i}.json"
            order_path.write_text(json.dumps({"id": str(i), "zlec_wew": f"WEW-{i}", "produkt": symbol}),
                                  encoding="utf-8")
        mappings.remember_manual_mapping("Kraft 16", "5.W")
        excel = {"produkt": "Kraft 16", "wm_symbol": "5.W", "match_status": STATUS_FOUND}
        monkeypatch.setattr(usage, "_saved_excel_analysis", lambda: ([excel], "Zapisany odczyt"))
        before = {p: p.read_bytes() for p in data.rglob("*.json")}
        panel = PlanistaPanel(root)
        panel.pack(fill="both", expand=True)
        host = panel._catalog_hosts["Produkty"]
        panel.nb.select(host)
        root.update()
        editor = host.winfo_children()[0]
        assert editor.pr_usage_button.instate(["disabled"])
        editor.tree_pr.selection_set(editor.tree_pr.get_children()[0])
        root.update()
        assert editor.pr_usage_button.instate(["!disabled"])
        editor.pr_vars["nazwa"].set("Niezapisany szkic")
        editor.pr_usage_button.invoke()
        root.update()
        win = editor._wm_product_usage
        assert win.title() == "Gdzie użyto? • 5.W"
        tables = [w for w in _widgets(win) if isinstance(w, ttk.Treeview)]
        assert len(tables) == 3
        assert [tables[0].set(iid, "Nr wew.") for iid in tables[0].get_children()] == ["WEW-1"]
        assert [tables[1].set(iid, "Pełny opis w Excelu") for iid in tables[1].get_children()] == ["Kraft 16"]
        assert [tables[2].set(iid, "Opis w Excelu") for iid in tables[2].get_children()] == ["Kraft 16"]
        win.destroy()
        assert editor.pr_draft.pending and editor.pr_vars["nazwa"].get() == "Niezapisany szkic"
        assert {p: p.read_bytes() for p in data.rglob("*.json")} == before
    finally:
        root.destroy()
