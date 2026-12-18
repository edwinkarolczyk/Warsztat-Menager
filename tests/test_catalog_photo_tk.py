"""Testy przez rzeczywiste karty Planisty, nie przez atrapę formularza."""
import json
import os
import tkinter as tk
from tkinter import ttk

from PIL import Image
import pytest


@pytest.mark.parametrize("semi", [False, True], ids=["produkt", "polprodukt"])
def test_catalog_photo_actions_from_planista(tmp_path, monkeypatch, semi):
    import gui_planowanie  # noqa: F401 - rejestruje również wersjonowanie produktów
    import gui_magazyn_bom as catalog
    import planista_catalog_photo as media_ui
    import planista_catalog_draft as draft_ui
    import planista_operations_runtime as operations
    from gui_planista_panel import PlanistaPanel

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    root.withdraw()
    try:
        data = tmp_path / "data"
        monkeypatch.setattr(catalog, "_data_dir", lambda: data)
        monkeypatch.setattr(catalog, "get_path", lambda name: None)
        monkeypatch.setattr(operations, "_load_operations", lambda: ["Cięcie", "Wiercenie", "Gwintowanie", "Szlifowanie", "Gratowanie"])
        monkeypatch.setattr(PlanistaPanel, "refresh", lambda self: None)
        monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)
        errors = []
        monkeypatch.setattr(media_ui, "_msg_error", lambda parent, title, text: errors.append(text))
        monkeypatch.setattr(catalog, "_msg_error", lambda parent, title, text: errors.append(text))
        model = catalog.WarehouseModel()
        identity = "POL-001" if semi else "PR-001"
        model.add_or_update_surowiec({"kod": "SUR-001", "nazwa": "Profil", "jednostka": "mm"})
        model.add_or_update_surowiec({"kod": "SUR-002", "nazwa": "Rura", "jednostka": "mm"})
        model.add_or_update_polprodukt(
            {"kod": "POL-010", "nazwa": "Część do BOM", "surowiec": {
                "kod": "SUR-001", "jednostka": "mm", "ilosc_na_szt": 20,
            }}
        )
        if semi:
            model.add_or_update_polprodukt(
                {"kod": identity, "nazwa": "Uchwyt", "surowiec": {
                    "kod": "SUR-001", "jednostka": "mm", "ilosc_na_szt": 20,
                }}
            )
        else:
            model.add_or_update_produkt({"symbol": identity, "nazwa": "Wózek", "BOM": [], "version": "2.0"})
        other = "POL-002" if semi else "PR-002"
        if semi:
            model.add_or_update_polprodukt(
                {"kod": other, "nazwa": "Inna karta", "surowiec": {
                    "kod": "SUR-001", "jednostka": "mm", "ilosc_na_szt": 20,
                }}
            )
        else:
            model.add_or_update_produkt({"symbol": other, "nazwa": "Inna karta", "BOM": []})
        folder = "polprodukty" if semi else "produkty"
        record_path = data / folder / f"{identity}.json"
        read_record = lambda: json.loads(record_path.read_text(encoding="utf-8"))

        planista = PlanistaPanel(root)
        planista._set_modern_layout(False, remember=False)
        planista.pack(fill="both", expand=True)
        root.deiconify()
        root.update()
        label = "Półprodukty" if semi else "Produkty"
        host = planista._catalog_hosts[label]
        planista.nb.select(host)
        root.update()
        assert len(host.winfo_children()) == 1
        editor = host.winfo_children()[0]
        assert isinstance(editor, catalog.MagazynBOM)
        tree = editor.tree_pp if semi else editor.tree_pr
        photo = editor.pp_photo if semi else editor.pr_photo
        draft = editor.pp_draft if semi else editor.pr_draft
        if not semi:
            editor.pr_layout_header(1700)
            assert photo.grid_info()["column"] == 3
            assert editor.pr_version_fields.grid_info()["column"] == 3
            editor.pr_layout_header(700)
        expected_row = 8 if semi else 3
        assert photo.grid_info()["row"] == expected_row
        peers_on_row = [
            child for child in photo.master.grid_slaves(row=expected_row)
            if child is not photo
        ]
        assert peers_on_row == []  # nie przykrywa pól wersji/rewizji ani BOM
        if not semi:
            form = photo.master
            for key, row in (("symbol", 0), ("nazwa", 1)):
                main_entry, = [w for w in form.grid_slaves(row=row) if isinstance(w, ttk.Entry)]
                assert str(main_entry.cget("textvariable")) == str(editor.pr_vars[key])
            versions = next(w for w in form.grid_slaves(row=2) if isinstance(w, ttk.Frame))
            version_entries = [w for w in versions.grid_slaves(row=0) if isinstance(w, ttk.Entry)]
            assert set(str(w.cget("textvariable")) for w in version_entries) == {
                str(editor.pr_vars["version"]), str(editor.pr_vars["revision"]),
            }
            assert editor.pr_semi_unassigned_only.get()
            assert not editor.pr_unassigned_only.get()

        combo = editor.pp_raw_combo if semi else editor.pr_semi_combo
        combo.event_generate("<ButtonPress-1>", x=12, y=8)
        combo.event_generate("<ButtonRelease-1>", x=12, y=8)
        root.update()
        popup = combo.tk.call("ttk::combobox::PopdownWindow", combo._w)
        assert combo.tk.call("winfo", "ismapped", popup)
        combo.tk.call("ttk::combobox::Unpost", combo._w)
        root.update()

        bar = next(child for child in tree.master.winfo_children() if isinstance(child, ttk.Frame))
        save = next(w for w in bar.winfo_children()
                    if isinstance(w, ttk.Button) and w.cget("text") == ("Zapisz" if semi else "Zapisz produkt"))
        new = next(w for w in bar.winfo_children() if isinstance(w, ttk.Button) and w.cget("text") == "Nowy")

        answers = []
        prompts = []

        def confirm(*args, **kwargs):
            prompts.append((args, kwargs))
            return answers.pop(0)

        monkeypatch.setattr(draft_ui.messagebox, "askyesno", confirm)

        def select(card=identity):
            column = -1 if semi else 0
            row = next(row for row in tree.get_children() if tree.item(row, "values")[column] == card)
            tree.selection_set(row)
            root.update()

        files = [tmp_path / "pierwsze.png", tmp_path / "drugie.jpg"]
        Image.new("RGB", (192, 106), "blue").save(files[0])
        Image.new("RGB", (100, 150), "green").save(files[1])
        selection = [str(files[0])]
        monkeypatch.setattr(media_ui.filedialog, "askopenfilename", lambda **kwargs: selection[0])
        select()
        # Nazwa i pola karty reagują niezależnie od zdjęcia, również po cofnięciu.
        style = ttk.Style(root)
        style.theme_use("clam")

        def assert_yellow():
            assert draft.pending
            assert "niezapisane zmiany" in save.cget("text")
            assert save.cget("style") == draft_ui.DIRTY_STYLE
            assert style.lookup(save.cget("style"), "background", ("!active",)) == "#ffeb00"
            assert style.lookup(save.cget("style"), "foreground", ("!disabled",)) == "#111111"

        assert not draft.pending
        fields = editor.pp_vars if semi else editor.pr_vars
        names = {"nazwa": "Nowa nazwa"}
        if semi:
            names.update(sr_ilosc="25", norma_strat="5")
        else:
            names.update(symbol="PR-NOWE", version="3.0", revision="8")

        for key, changed in names.items():
            previous = fields[key].get()
            fields[key].set(changed)
            assert_yellow()
            fields[key].set(previous)
            assert not draft.pending

        if semi:
            previous_raw = editor.pp_raw_choice.get()
            editor.pp_raw_choice.set(editor._raw_id_to_display["SUR-002"])
            assert_yellow()
            editor.pp_raw_choice.set(previous_raw)
            assert not draft.pending
            operations_grid = editor.pp_operation_grid
            # The real click toggles the dirty draft, not a simulated Listbox event.
            drill_check = operations_grid._choices["Wiercenie"][1]
            drill_check.invoke()
            assert_yellow()
            assert operations_grid.selected() == ["Wiercenie"]
            drill_check.invoke()
            assert not draft.pending
            form = operations_grid.master
            add_variant = next(w for w in form.winfo_children() if isinstance(w, ttk.Button)
                               and w.cget("text") == "Dodaj operację z wymiarem…")

            submitted = []
            def fill_variant():
                dialog, = [w for w in form.winfo_children() if isinstance(w, tk.Toplevel)]
                variant_form = dialog.winfo_children()[0]
                try:
                    kind, hole_type = [w for w in variant_form.winfo_children()
                                       if isinstance(w, ttk.Combobox)]
                    assert hole_type.get() == "Nie określono"
                    kind.set("Gwintowanie")
                    assert not hole_type.winfo_manager()
                    kind.set("Wiercenie")
                    assert hole_type.winfo_manager() == "grid"
                    hole_type.set("Nie na wylot")
                    fields = [w for w in variant_form.winfo_children() if isinstance(w, ttk.Entry)
                              and not isinstance(w, ttk.Combobox)]
                    fields[0].insert(0, "6,5")
                    fields[1].insert(0, "4")
                    actions = next(w for w in variant_form.winfo_children() if isinstance(w, ttk.Frame))
                    next(w for w in actions.winfo_children()
                         if w.cget("text") == "Dodaj do półproduktu").invoke()
                    submitted.append(True)
                finally:
                    if dialog.winfo_exists():
                        dialog.destroy()

            add_variant.invoke()
            variant_dialog, = [w for w in form.winfo_children() if isinstance(w, tk.Toplevel)]
            root.after_idle(fill_variant)
            root.wait_window(variant_dialog)
            assert submitted == [True]
            assert_yellow()
            assert not read_record().get("czynnosci")
            sized = "Wiercenie (Ø6,5 mm, 4 otwory, nie na wylot)"
            assert operations_grid.selected() == [sized]
            operations_grid._layout(150)
            assert all(button.cget("text") == text for text, (_, button) in operations_grid._choices.items())
            assert operations_grid.horizontal.winfo_manager() == "pack"
            operations_grid._layout(350)
            assert operations_grid.columns == 1
            operations_grid._layout(1200)
            assert operations_grid.columns == 1
            positions = [(button.grid_info()["row"], button.grid_info()["column"])
                         for _, button in operations_grid._choices.values()]
            assert positions == [(index, 0) for index in range(len(positions))]
            assert operations_grid.selected() == [sized]
            assert_yellow()
        else:
            editor.pr_semi_choice.set(editor._semi_id_to_display["POL-010"])
            editor.pr_semi_qty.set("2")
            editor._add_bom_row()
            assert_yellow()
            row, = editor.pr_bom_tree.get_children()
            editor.pr_bom_tree.selection_set(row)
            editor._remove_bom_row()
            assert not draft.pending

        fields["nazwa"].set("Nazwa do zapisania")
        answers.append(False)
        select(other)
        assert draft.identity == identity and fields["nazwa"].get() == "Nazwa do zapisania"

        photo.choose.invoke()
        assert photo.status.cget("text") == "Nowe zdjęcie · zapisz kartę"
        assert_yellow()
        answers.append(False)
        select(other)
        assert draft.identity == identity and photo.pending
        assert prompts[-1][1]["default"] == "no"

        # Zmiana zakładki nie tworzy od nowa formularza ze szkicem.
        planista.nb.select(planista.orders_tab)
        root.update()
        planista.nb.select(host)
        root.update()
        assert host.winfo_children() == [editor]
        assert photo.pending

        # Wspólny hook nawigacji pozwala wrócić i zapisać kartę.
        answers.append(False)
        assert not planista.confirm_leave_catalog()
        assert photo.pending and not answers
        assert not read_record().get("zdjecie")
        assert list(data.glob("*_media/**/*.*")) == []
        photo.preview.invoke()
        viewer, = [w for w in photo.winfo_children() if isinstance(w, tk.Toplevel)]
        viewer.destroy()
        save.invoke()
        assert not errors
        assert "niezapisane zmiany" not in save.cget("text")
        assert not draft.pending

        first = read_record()
        assert first["nazwa"] == "Nazwa do zapisania"
        original = data / first["zdjecie"]
        assert original.read_bytes() == files[0].read_bytes()
        assert (data / first["zdjecie_miniatura"]).is_file()
        if not semi:
            assert first["version"] == "2.0"
        else:
            assert first["surowiec"]["ilosc_na_szt"] == 20
            assert first["czynnosci"] == ["Wiercenie (Ø6,5 mm, 4 otwory, nie na wylot)"]

        select()
        assert photo.status.cget("text") == "Zdjęcie zapisane"
        selection[0] = str(files[1])
        photo.choose.invoke()
        photo.undo.invoke()
        assert photo.source is None and not photo.removed
        photo.choose.invoke()
        answers.append(False)
        new.invoke()
        assert photo.pending
        answers.append(True)
        new.invoke()
        assert photo.source is None
        assert read_record()["zdjecie"] == first["zdjecie"]

        select()
        photo.choose.invoke()
        with monkeypatch.context() as broken:
            def fail_write(_path, _record):
                raise OSError("zapis zablokowany")

            broken.setattr(catalog, "_save_catalog_record", fail_write)
            save.invoke()
        assert "zapis zablokowany" in errors.pop()
        assert_yellow()
        assert read_record()["zdjecie"] == first["zdjecie"]
        assert len(list(data.glob("*_media/**/*.*"))) == 2
        save.invoke()  # ponowienie pozostaje możliwe
        second = read_record()
        second_path = data / second["zdjecie"]
        assert second_path.read_bytes() == files[1].read_bytes()
        assert original.is_file()

        select()
        photo.detach.invoke()
        assert read_record()["zdjecie"] == second["zdjecie"]
        photo.undo.invoke()
        assert photo.status.cget("text") == "Zdjęcie zapisane"
        photo.detach.invoke()
        save.invoke()
        assert read_record()["zdjecie"] == read_record()["zdjecie_miniatura"] == ""
        assert original.is_file() and second_path.is_file()
        assert not errors
    finally:
        root.destroy()


def test_raw_details_expand_above_footer_without_losing_edits(tmp_path, monkeypatch):
    import gui_planowanie  # noqa: F401
    import gui_magazyn_bom as catalog
    import planista_stock_runtime as stock_ui
    from gui_planista_panel import PlanistaPanel

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))
    root.withdraw()
    try:
        data = tmp_path / "data"
        monkeypatch.setattr(catalog, "_data_dir", lambda: data)
        monkeypatch.setattr(catalog, "get_path", lambda name: None)
        monkeypatch.setattr(stock_ui, "sync_raw_material_cards", lambda: None)
        monkeypatch.setattr(stock_ui, "physical_raw_states", lambda: {})
        monkeypatch.setattr(PlanistaPanel, "refresh", lambda self: None)
        monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)
        panel = PlanistaPanel(root)
        panel.pack(fill="both", expand=True)
        root.deiconify()
        root.update()
        host = panel._catalog_hosts["Surowce"]
        panel.nb.select(host)
        root.update()
        editor = host.winfo_children()[0]
        details = editor.raw_details_panel
        toggle = editor.raw_details_toggle
        assert not details.winfo_ismapped()
        assert editor.s_kind_combo.winfo_ismapped()

        toggle.invoke()
        root.update()
        assert details.winfo_ismapped()
        assert details.winfo_rooty() > editor.s_kind_combo.winfo_rooty()
        entries = {
            str(w.cget("textvariable")): w
            for w in details.winfo_children() if isinstance(w, ttk.Entry)
        }
        assert len(entries) == 8
        alert = entries[str(editor.s_vars["prog_alertu"])]
        assert alert.instate(["!readonly"])
        assert entries[str(editor.s_vars["dostepne"])].instate(["readonly"])
        alert.delete(0, tk.END)
        alert.insert(0, "17")
        toggle.invoke()
        root.update()
        assert not details.winfo_ismapped()
        toggle.invoke()
        root.update()
        assert alert.get() == "17"

        saved = []
        editor.s_vars["rodzaj"].set("Testowy pręt")
        editor.s_vars["rozmiar"].set("12")
        from planista_catalog_draft import DIRTY_STYLE, confirm_planista_exit
        assert editor.raw_draft.button.cget("style") == DIRTY_STYLE
        monkeypatch.setattr(catalog.messagebox, "askyesno", lambda *args, **kwargs: False)
        panel.nb.select(panel.orders_tab)
        root.update()
        assert not confirm_planista_exit(root, content=root)
        root.update()
        assert panel.nb.select() == str(host)
        assert host.winfo_children()[0] is editor and alert.get() == "17"
        # Re-entering the tab refreshes the model, not the dirty widgets.
        monkeypatch.setattr(editor.model, "add_or_update_surowiec", saved.append)
        editor.raw_draft.button.invoke()
        assert saved and saved[0]["prog_alertu"] == 17
        assert not editor.raw_draft.pending
    finally:
        root.destroy()


def test_dictionary_drafts_keep_tab_state_and_block_module_exit(tmp_path, monkeypatch):
    import gui_planowanie  # noqa: F401
    import gui_magazyn_bom as catalog
    import planista_operations_runtime as operations
    from gui_planista_panel import PlanistaPanel
    from planista_catalog_draft import DIRTY_STYLE, confirm_planista_exit

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))
    root.withdraw()
    try:
        data = tmp_path / "data"
        monkeypatch.setattr(catalog, "_data_dir", lambda: data)
        monkeypatch.setattr(catalog, "get_path", lambda name: None)
        monkeypatch.setattr(operations, "_ops_path", lambda: data / "operacje.json")
        monkeypatch.setattr(PlanistaPanel, "refresh", lambda self: None)
        monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)
        prompts = []
        monkeypatch.setattr(catalog.messagebox, "askyesno",
                            lambda *args, **kwargs: prompts.append(kwargs) and False)
        panel = PlanistaPanel(root)
        panel.pack(fill="both", expand=True)
        root.deiconify()
        root.update()
        first = panel._catalog_hosts["Operacje technologiczne"]
        second = panel._catalog_hosts["Rodzaje surowców"]
        panel.nb.select(first)
        root.update()
        operation = first.winfo_children()[0]
        operation.operation_name.set("Nowa próbna operacja")
        assert operation.operation_draft.button.cget("style") == DIRTY_STYLE
        panel.nb.select(second)
        root.update()
        kind = second.winfo_children()[0]
        kind.raw_kind_name.set("Rodzaj testowy")
        assert kind.raw_kind_draft.button.cget("style") == DIRTY_STYLE
        assert not prompts
        assert not confirm_planista_exit(root, content=root)
        root.update()
        assert len(prompts) == 1 and prompts[0]["default"] == "no"

        panel.nb.select(first)
        root.update()
        assert first.winfo_children()[0] is operation
        assert operation.operation_name.get() == "Nowa próbna operacja"
        operation.operation_draft.button.invoke()
        assert "Nowa próbna operacja" in operations._load_operations()
        assert not operation.operation_draft.pending

        panel.nb.select(second)
        root.update()
        assert second.winfo_children()[0] is kind
        assert kind.raw_kind_name.get() == "Rodzaj testowy"
        kind.raw_kind_draft.button.invoke()
        assert not kind.raw_kind_draft.pending
        assert confirm_planista_exit(root, content=root)
    finally:
        root.destroy()


def test_product_semi_picker_opens_from_field_and_explains_empty_filter(tmp_path, monkeypatch):
    import os
    import gui_magazyn_bom as catalog
    from gui_planista_panel import PlanistaPanel

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    root.geometry("1200x820")
    try:
        monkeypatch.setattr(catalog, "_data_dir", lambda: tmp_path / "data")
        monkeypatch.setattr(catalog, "get_path", lambda name: None)
        monkeypatch.setattr(PlanistaPanel, "refresh", lambda self: None)
        monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)
        model = catalog.WarehouseModel()
        model.add_or_update_surowiec({"kod": "SUR-001", "nazwa": "Drut", "jednostka": "mm"})
        for code in ("POL-010", "POL-011"):
            model.add_or_update_polprodukt({
                "kod": code, "nazwa": f"Drut {code}",
                "surowiec": {"kod": "SUR-001", "jednostka": "mm", "ilosc_na_szt": 535},
            })
        model.add_or_update_produkt({
            "symbol": "G550", "nazwa": "Gaśnicówka",
            "BOM": [{"kod": "POL-010", "ilosc_na_sztuke": 1}],
        })
        panel = PlanistaPanel(root)
        panel.pack(fill="both", expand=True)
        host = panel._catalog_hosts["Produkty"]
        panel.nb.select(host)
        root.update()
        editor = host.winfo_children()[0]
        editor.tree_pr.selection_set(editor.tree_pr.get_children()[0])
        root.update()
        combo = editor.pr_semi_combo

        def click_field(x):
            y = combo.winfo_height() // 2
            combo.event_generate("<ButtonPress-1>", x=x, y=y)
            combo.event_generate("<ButtonRelease-1>", x=x, y=y)
            root.update()

        popup = combo.tk.call("ttk::combobox::PopdownWindow", combo._w)
        assert editor.pr_semi_unassigned_only.get()
        assert len(combo.cget("values")) == 1
        for x in (8, combo.winfo_width() // 2):
            click_field(x)
            assert combo.tk.call("winfo", "ismapped", popup)
            combo.tk.call("ttk::combobox::Unpost", combo._w)
            root.update()

        # Jeden pozostały półprodukt trafia do kolejnego produktu: filtr daje zero.
        editor.model.add_or_update_produkt({
            "symbol": "G580", "nazwa": "Gaśnicówka",
            "BOM": [{"kod": "POL-011", "ilosc_na_sztuke": 1}],
        })
        editor._refresh_semi_selector()
        root.update()
        click_field(combo.winfo_width() // 2)
        assert not combo.cget("values")
        assert not combo.tk.call("winfo", "ismapped", popup)
        assert editor.pr_semi_filter_hint.cget("text") == "Brak nieprzypisanych półproduktów."
        assert editor.pr_semi_show_all.winfo_ismapped()
        editor.pr_semi_show_all.invoke()
        root.update()
        assert not editor.pr_semi_unassigned_only.get()
        assert len(combo.cget("values")) == 2
        assert combo.tk.call("winfo", "ismapped", popup)
        assert not editor.pr_draft.pending
    finally:
        root.destroy()


def test_edit_assigned_semiproduct_quantity_keeps_filter_and_old_version(tmp_path, monkeypatch):
    import os
    from types import SimpleNamespace
    import gui_magazyn_bom as catalog
    from config_manager import ConfigManager

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    root.geometry("1250x830")
    try:
        import gui_planowanie  # rejestruje ochronę wersji kartoteki
        from gui_planista_panel import PlanistaPanel
        import planista_catalog_photo as media
        import zlecenia_logika as orders

        data = tmp_path / "data"
        monkeypatch.setattr(catalog, "_data_dir", lambda: data)
        monkeypatch.setattr(catalog, "get_path", lambda name: None)
        monkeypatch.setattr(ConfigManager, "path_data", lambda self: str(data))
        monkeypatch.setattr(PlanistaPanel, "refresh", lambda self: None)
        monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)
        errors = []
        monkeypatch.setattr(catalog, "_msg_error", lambda parent, title, text: errors.append(str(text)))
        monkeypatch.setattr(media, "_msg_error", lambda parent, title, text: errors.append(str(text)))
        model = catalog.WarehouseModel()
        model.add_or_update_surowiec({"kod": "SUR-001", "nazwa": "Profil", "jednostka": "mm"})
        for code in ("POL-010", "POL-011"):
            model.add_or_update_polprodukt({
                "kod": code, "nazwa": f"Uchwyt {code}",
                "surowiec": {"kod": "SUR-001", "jednostka": "mm", "ilosc_na_szt": 50},
            })
        model.add_or_update_produkt({
            "symbol": "PR-55", "nazwa": "Wózek", "version": "1.0", "revision": "1",
            "BOM": [{"kod": "POL-010", "ilosc_na_sztuke": 2}],
        })
        order_path = orders._order_path("0042")
        orders._write_json(order_path, {"id": "0042", "produkt": "PR-55", "version": "1.0",
                                        "plan_polprodukty": {"POL-010": {"potrzeba": 20}}})
        order_before = order_path.read_bytes()
        card_path = data / "produkty" / "PR-55.json"
        previous_card = card_path.read_bytes()

        panel = PlanistaPanel(root)
        panel.pack(fill="both", expand=True)
        host = panel._catalog_hosts["Produkty"]
        panel.nb.select(host)
        root.update()
        editor = host.winfo_children()[0]
        editor.tree_pr.selection_set(editor.tree_pr.get_children()[0])
        root.update()
        assert editor.pr_bom_edit_qty.instate(["disabled"])
        assert editor.pr_semi_unassigned_only.get()
        assert len(editor.pr_semi_combo.cget("values")) == 1
        assert "POL-011" in str(editor.pr_semi_combo.cget("values"))
        tree = editor.pr_bom_tree
        tree.selection_set(tree.get_children()[0])
        root.update()
        assert not editor.pr_bom_edit_qty.instate(["disabled"])

        answers = iter([None, "nan", "3,5", "1.1"])
        initial = []
        def ask(title, prompt, **kw):
            initial.append(kw["initialvalue"])
            return next(answers)
        monkeypatch.setattr(catalog.simpledialog, "askstring", ask)
        editor.pr_bom_edit_qty.invoke()
        assert not editor.pr_draft.pending
        editor.pr_bom_edit_qty.invoke()
        assert "większą od zera" in errors[-1]
        assert not editor.pr_draft.pending
        x, y, w, h = tree.bbox(tree.selection()[0], "ilosc")
        assert editor._edit_bom_qty_cell(SimpleNamespace(x=x + w // 2, y=y + h // 2)) == "break"
        assert initial == ["2.0", "2.0", "2.0"]
        assert editor.pr_draft.pending
        assert str(tree.item(tree.selection()[0], "values")[2]) == "3.5"
        assert editor.pr_semi_unassigned_only.get()
        assert "POL-010" not in str(editor.pr_semi_combo.cget("values"))
        assert card_path.read_bytes() == previous_card
        editor._save_produkt()
        assert "Nowa wersja" in errors[-1]
        assert card_path.read_bytes() == previous_card

        bar = next(
            widget for widget in editor.tree_pr.master.winfo_children()
            if isinstance(widget, ttk.Frame)
            and any(isinstance(c, ttk.Button) and c.cget("text") == "Nowa wersja" for c in widget.winfo_children())
        )
        next(c for c in bar.winfo_children() if isinstance(c, ttk.Button) and c.cget("text") == "Nowa wersja").invoke()
        editor._save_produkt()
        saved = json.loads(card_path.read_text(encoding="utf-8"))
        archived = json.loads(card_path.with_name("PR-55__v1.0.json").read_text(encoding="utf-8"))
        assert saved["version"] == "1.1" and saved["BOM"][0]["ilosc_na_sztuke"] == 3.5
        assert archived["BOM"][0]["ilosc_na_sztuke"] == 2
        assert order_path.read_bytes() == order_before
    finally:
        root.destroy()


def test_product_editor_preserves_selected_symbol_and_explicit_new(tmp_path, monkeypatch):
    """Use Planista's live button so the versioned save override is exercised."""
    import os
    import gui_magazyn_bom as catalog
    import gui_planowanie  # Registers Planista's versioned card.
    from config_manager import ConfigManager
    from gui_planista_panel import PlanistaPanel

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
        errors = []
        monkeypatch.setattr(catalog, "_msg_error", lambda parent, title, text: errors.append(text))
        model = catalog.WarehouseModel()
        model.add_or_update_produkt({"symbol": "5.W", "nazwa": "Kraft 16", "BOM": []})
        original = data / "produkty" / "5.W.json"
        original_bytes = original.read_bytes()
        new_card = original.with_name("5.W-20.json")

        panel = PlanistaPanel(root)
        panel.pack(fill="both", expand=True)
        host = panel._catalog_hosts["Produkty"]
        panel.nb.select(host)
        root.update()
        editor = host.winfo_children()[0]
        editor.tree_pr.selection_set(editor.tree_pr.get_children()[0])
        root.update()
        assert editor.pr_symbol_entry.instate(["readonly"])
        editor.pr_symbol_entry.insert("end", "-20")
        assert editor.pr_vars["symbol"].get() == "5.W"

        # Even a programmatic change must not bypass the save guard.
        editor.pr_vars["symbol"].set("5.W-20")
        editor.pr_vars["nazwa"].set("Kraft 16 poprawiony")
        editor.pr_draft.button.invoke()
        assert errors and "Przywrócono 5.W" in errors[-1]
        assert original.read_bytes() == original_bytes and not new_card.exists()
        assert editor.pr_vars["nazwa"].get() == "Kraft 16 poprawiony"
        editor.pr_draft.button.invoke()
        assert json.loads(original.read_text(encoding="utf-8"))["nazwa"] == "Kraft 16 poprawiony"
        assert not new_card.exists()
        root.update()
        assert not editor.pr_symbol_entry.instate(["readonly"])

        editor.pr_vars["symbol"].set("5.w")
        editor.pr_vars["nazwa"].set("Kraft 20")
        editor.pr_draft.button.invoke()
        assert "już istnieje" in errors[-1]
        editor.pr_vars["symbol"].set("5.W-20")
        editor.pr_draft.button.invoke()
        assert json.loads(new_card.read_text(encoding="utf-8"))["nazwa"] == "Kraft 20"
        assert json.loads(original.read_text(encoding="utf-8"))["nazwa"] == "Kraft 16 poprawiony"
    finally:
        root.destroy()
