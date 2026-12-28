"""Exercise the actual Excel source picker and its yellow Save state."""
import os
from types import SimpleNamespace
import tkinter as tk
from tkinter import ttk
import pytest
import ui_theme
from planista_catalog_draft import DIRTY_STYLE
import planista_excel_dual_ui as ui

def widgets(w):
    yield w
    for c in w.winfo_children():
        yield from widgets(c)

@pytest.mark.parametrize("modern", [True,False])
@pytest.mark.parametrize("scheme", ["default","warm","christmas"])
def test_source_save_color(monkeypatch, tmp_path, modern, scheme):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    try:
        root._wm_planista_modern=modern
        monkeypatch.setattr(ui_theme, "_ACTIVE_THEME_NAME", ui_theme._ACTIVE_THEME_NAME)
        monkeypatch.setattr(ui_theme, "_ACTIVE_PALETTE", ui_theme._ACTIVE_PALETTE)
        monkeypatch.setattr(ui_theme, "_THEME_STYLES_CONFIGURED", None)
        ui_theme.apply_theme(root,scheme=scheme)
        owner=SimpleNamespace(root=root)
        saved={}
        monkeypatch.setattr(ui,"load_auto_state",lambda: saved.copy())
        monkeypatch.setattr(ui,"save_auto_state",lambda **options:saved.update(options))
        monkeypatch.setattr(ui,"saved_dual_conflicts",lambda *a: [])
        f=tmp_path/"test.xlsx"
        f.touch()
        monkeypatch.setattr(ui.filedialog,"askopenfilename",lambda **opts:str(f))
        ui.show_excel_sources_window(owner)
        win=root._wm_excel_sources_window
        root.update()
        buttons=[w for w in widgets(win) if isinstance(w,ttk.Button)]
        save=next(w for w in buttons if w.cget("text")=="Zapisz źródła")
        pick=next(w for w in buttons if w.cget("text")=="Wybierz plik…")
        pick.invoke()
        assert save.cget("style")==DIRTY_STYLE
        assert ttk.Style(root).lookup(DIRTY_STYLE,"background")== "#ffeb00"
        assert not saved
        save.invoke()
        assert saved["source_path"] == str(f)
        assert save.cget("style")!=DIRTY_STYLE
    finally:
        root.destroy()


def test_pick_named_sheet_without_reading_orders(monkeypatch, tmp_path):
    from openpyxl import Workbook

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    try:
        path = tmp_path / "Plan.xlsx"
        book = Workbook()
        book.active.title = "PLAN 2026"
        book.create_sheet("PLAN 2027")
        book.save(path)
        options = {"source_path": str(path)}
        monkeypatch.setattr(ui, "load_auto_state", lambda: options.copy())
        monkeypatch.setattr(ui, "save_auto_state", lambda **changes: options.update(changes))
        monkeypatch.setattr(ui, "load_dual_state", lambda: {})
        monkeypatch.setattr(ui, "saved_dual_conflicts", lambda *args: [])
        ui.show_excel_sources_window(SimpleNamespace(root=root))
        window = root._wm_excel_sources_window
        controls = list(widgets(window))
        combo = next(w for w in controls if isinstance(w, ttk.Combobox))
        list_button = next(w for w in controls if isinstance(w, ttk.Button)
                           and w.cget("text") == "Pobierz listę arkuszy")
        save = next(w for w in controls if isinstance(w, ttk.Button) and w.cget("text") == "Zapisz źródła")
        list_button.invoke()
        assert tuple(combo.cget("values")) == ("PLAN 2026", "PLAN 2027")
        assert combo.get() == "PLAN 2026"
        combo.set("PLAN 2027")
        assert save.cget("style") == DIRTY_STYLE
        assert "source_sheet" not in options
        save.invoke()
        assert options["source_sheet"] == "PLAN 2027"
        assert save.cget("style") != DIRTY_STYLE
    finally:
        root.destroy()
