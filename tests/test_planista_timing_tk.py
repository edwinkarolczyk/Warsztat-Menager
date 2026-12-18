"""Oś realizacji i statystyki produktu przez rzeczywiste widoki Planisty."""
import os
import tkinter as tk
from tkinter import ttk

import pytest


def test_product_card_and_order_history(tmp_path, monkeypatch):
    import gui_planowanie  # noqa: F401
    import gui_magazyn_bom as catalog
    import gui_planista_panel as ui
    import planista_production_timing_ui as timing_ui
    import planista_modern_ui as presentation
    import zlecenia_logika as ZL
    from config_manager import ConfigManager

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    try:
        root.geometry("1320x820")
        data = tmp_path / "data"
        monkeypatch.setattr(ConfigManager, "path_data", lambda self: str(data))
        monkeypatch.setattr(presentation, "_preference_file", lambda: tmp_path / "view.json")
        monkeypatch.setattr(catalog, "_data_dir", lambda: data)
        monkeypatch.setattr(catalog, "get_path", lambda name: None)
        monkeypatch.setattr(ui.PlanistaPanel, "_update_clock", lambda self: None)
        monkeypatch.setattr(timing_ui.messagebox, "askyesno", lambda *a, **k: True)
        catalog.WarehouseModel().add_or_update_produkt({
            "symbol": "PR-001", "nazwa": "Rama", "version": "2.0", "BOM": [],
        })
        for i in range(1, 5):
            oid = str(i).zfill(4)
            ZL._write_json(ZL._order_path(oid), {
                "id": oid, "produkt": "PR-001", "version": "2.0", "ilosc": 20,
                "wykonano": 20 if i < 4 else 0, "termin": "2027-01-15",
                "status": "zakończone" if i < 4 else "nowe", "historia": [],
                "production_started_at": "2026-04-06T08:00:00" if i < 4 else "",
                "production_finished_at": "2026-04-08T08:00:00" if i < 4 else "",
            })
        path = ZL._order_path("0004")
        before = path.read_bytes()
        panel = ui.PlanistaPanel(root, root=root, login="Edwin")
        panel.pack(fill="both", expand=True)
        host = panel._catalog_hosts["Produkty"]
        panel.nb.select(host)
        root.update()
        card = host.winfo_children()[0]
        card.tree_pr.selection_set(card.tree_pr.get_children()[0])
        root.update()
        assert "20 szt. · 1 dni · próba: 3" == card.pr_timing_text.get()
        assert not card.pr_draft.pending
        card.pr_timing_button.invoke()
        root.update()
        stats = next(child for child in card.winfo_children() if isinstance(child, tk.Toplevel))
        assert stats.title().startswith("Statystyki realizacji")
        stats.destroy()
        assert path.read_bytes() == before

        from ui_context_help import SearchableCombobox
        panel.add_order()
        root.update()
        wizard = next(child for child in root.winfo_children() if isinstance(child, tk.Toplevel))
        form = wizard.winfo_children()[0]
        picker = next(widget for widget in form.winfo_children() if isinstance(widget, SearchableCombobox))
        picker.set("Rama  [PR-001]")
        quantity = next(widget for widget in form.grid_slaves(row=1) if isinstance(widget, ttk.Entry))
        quantity.delete(0, "end")
        quantity.insert(0, "20")
        term = next(widget for widget in form.grid_slaves(row=2) if isinstance(widget, tk.Entry))
        wizard.setvar(term.cget("textvariable"), "15-01-27")
        root.update()
        hint = next(widget for widget in form.grid_slaves(row=9) if isinstance(widget, ttk.Label))
        assert "12.01.2027" in hint.getvar(hint.cget("textvariable"))
        wizard.destroy()
        assert path.read_bytes() == before

        def walk(widget):
            yield widget
            for child in widget.winfo_children():
                yield from walk(child)

        old_progress = dict(ZL._read_json(path), postep_operacji_polproduktow={"P1": {"Cięcie": 100}})
        old_path = ZL._order_path("0005")
        ZL._write_json(old_path, dict(old_progress, id="0005"))
        panel.edit_order(order=ZL._read_json(old_path))
        root.update()
        editor = next(child for child in root.winfo_children() if isinstance(child, tk.Toplevel))
        nodes = list(walk(editor))
        history_button = next(w for w in nodes if isinstance(w, ttk.Button)
                              and w.cget("text") == "Historia realizacji…")
        assert history_button.winfo_ismapped()
        heading = next(w for w in nodes if isinstance(w, ttk.Label) and w.cget("text") == "Przejdź do szczegółów")
        assert history_button.winfo_rooty() + history_button.winfo_height() <= heading.winfo_rooty()
        statuses = [w.getvar(w.cget("textvariable")) for w in nodes if isinstance(w, ttk.Label)
                    and w.cget("textvariable")]
        assert "w trakcie" in statuses
        assert ZL._read_json(old_path)["status"] == "nowe"
        editor.destroy()

        panel.edit_order(order=ZL._read_json(path))
        root.update()
        editor = next(child for child in root.winfo_children() if isinstance(child, tk.Toplevel))
        start_button = next(w for w in walk(editor) if isinstance(w, ttk.Button)
                            and w.cget("text") == "Rozpocznij produkcję…")
        assert start_button.winfo_ismapped()
        editor.destroy()

        timing_ui.show_order_history(panel, order_id="0004", parent=root)
        root.update()
        history = next(child for child in root.winfo_children() if isinstance(child, tk.Toplevel))
        body = history.winfo_children()[0]
        start = next(child for child in body.winfo_children()
                     if isinstance(child, ttk.Button) and child.cget("text") == "Rozpocznij produkcję")
        start.invoke()
        root.update()
        assert ZL._read_json(path)["production_started_at"]
        assert ZL._read_json(path)["status"] == "w trakcie"
        again = next(child for child in root.winfo_children() if isinstance(child, tk.Toplevel))
        assert not any(isinstance(child, ttk.Button) and child.cget("text") == "Rozpocznij produkcję"
                       for child in again.winfo_children()[0].winfo_children())
        assert ZL._read_json(path)["termin"] == "2027-01-15"
    finally:
        root.destroy()
