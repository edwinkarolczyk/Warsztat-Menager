from copy import deepcopy

import pytest

import bom
import zlecenia_logika as ZL
from planista_batch_progress import first_incomplete_part
from planista_operation_undo import prepare_undo, recorded_batch_operations, undo_operation
from services.wmm_planista_mobile import _complete_batch


@pytest.fixture
def case(tmp_path, monkeypatch):
    path = tmp_path / "0042.json"
    monkeypatch.setattr(ZL, "_order_path", lambda _id: path)
    monkeypatch.setattr(bom, "compute_bom_for_prd", lambda *a, **k: {})
    order = {"id": "0042", "produkt": "TEST", "ilosc": 24, "pozostalo": 24, "partie": [10, 14], "status": "nowe",
             "plan_polprodukty": {
                 "P1": {"potrzeba": 24, "do_wykonania": 24, "czynnosci": ["Cięcie", "Wiercenie", "Spawanie"]},
                 "P2": {"potrzeba": 24, "do_wykonania": 24, "czynnosci": ["Cięcie"]},
             }}
    ZL._write_json(path, order)
    return path, order


def tick(path, part, code, step):
    return _complete_batch(ZL._read_json(path), path, part, code, step, "test", "")


def done_first(path):
    for step in ("Cięcie", "Wiercenie", "Spawanie"):
        tick(path, 1, "P1", step)
    return tick(path, 1, "P2", "Cięcie")


def test_gate_is_for_the_entire_previous_batch(case):
    path, _ = case
    for step in ("Cięcie", "Wiercenie", "Spawanie"):
        tick(path, 1, "P1", step)
    assert first_incomplete_part(ZL._read_json(path)) == 1
    before = path.read_bytes()
    with pytest.raises(ValueError, match="partii 1"):
        tick(path, 2, "P1", "Cięcie")
    assert path.read_bytes() == before
    tick(path, 1, "P2", "Cięcie")
    assert first_incomplete_part(ZL._read_json(path)) == 2
    tick(path, 2, "P1", "Cięcie")


def test_undo_keeps_other_party_and_relocks_new_checks(case):
    path, _ = case
    done_first(path)
    original = tick(path, 2, "P1", "Cięcie")
    before = deepcopy(original)
    preview, steps = prepare_undo(original, "P1", "Wiercenie", number=1)
    assert original == before
    assert steps == ["Wiercenie", "Spawanie"]
    assert preview["postep_operacji_partii"]["P1"]["checks"] == {"1": ["Cięcie"], "2": ["Cięcie"]}
    assert preview["postep_operacji_polproduktow"]["P1"] == {"Cięcie": 24}
    assert "P1" not in preview["wykonano_polprodukty"]
    assert preview["wykonano_polprodukty"]["P2"] == 10
    saved = undo_operation("0042", "P1", "Wiercenie", number=1, expected=original, who="Edwin")
    assert saved["historia"][-1]["kto"] == "Edwin"
    assert first_incomplete_part(saved) == 1
    with pytest.raises(ValueError, match="partii 1"):
        tick(path, 2, "P1", "Wiercenie")
    tick(path, 1, "P1", "Wiercenie")
    tick(path, 1, "P1", "Spawanie")
    tick(path, 2, "P1", "Wiercenie")


def test_blocked_plan_still_shows_frozen_checks_for_correction(case):
    path, _ = case
    order = tick(path, 1, "P1", "Cięcie")
    order["plan_polprodukty"]["P1"]["czynnosci"] = ["Cięcie nowe", "Wiercenie"]
    assert [row["nazwa"] for row in recorded_batch_operations(order, "P1", 1)] == ["Cięcie"]
    corrected, steps = prepare_undo(order, "P1", "Cięcie", number=1)
    assert steps == ["Cięcie"]
    assert "postep_operacji_partii" not in corrected
    assert "P1" not in corrected["postep_operacji_polproduktow"]


def test_correction_refuses_confirmed_material_and_conflicting_write(case):
    path, _ = case
    original = done_first(path)
    changed = {**original, "materialy_rozliczono_do": 1}
    with pytest.raises(ValueError, match="rozliczono materiał"):
        prepare_undo(changed, "P1", "Wiercenie", number=1)
    with pytest.raises(ValueError, match="zakończone"):
        prepare_undo({**original, "status": "zakończone"}, "P1", "Wiercenie", number=1)
    ZL._write_json(path, {**original, "termin": "2027-01-03"})
    before = path.read_bytes()
    with pytest.raises(ValueError, match="zmieniło się"):
        undo_operation("0042", "P1", "Cięcie", number=1, expected=original, who="Edwin")
    assert path.read_bytes() == before


def test_undo_aggregate_preserves_implicit_earlier_steps(case):
    _, order = case
    order["wykonano_polprodukty"] = {"P1": 10}
    result, steps = prepare_undo(order, "P1", "Wiercenie")
    assert steps == ["Wiercenie", "Spawanie"]
    assert result["postep_operacji_polproduktow"]["P1"] == {"Cięcie": 10}
    assert not result["wykonano_polprodukty"]
    order["nadprodukcja_polproduktow_zaksiegowana"] = {"P1": 2}
    with pytest.raises(ValueError, match="Magazynu"):
        prepare_undo(order, "P1", "Wiercenie")


def test_wm_button_corrects_checked_row_only_after_confirmation(case, monkeypatch):
    import tkinter as tk
    from tkinter import ttk
    import planista_editor_runtime as editor
    import gui_planowanie  # noqa: F401 - install the same editor as WM
    from gui_planista_panel import PlanistaPanel

    path, _ = case
    done_first(path)
    tick(path, 2, "P1", "Cięcie")
    monkeypatch.setattr(PlanistaPanel, "_selected", lambda self: ZL._read_json(path))
    monkeypatch.setattr(PlanistaPanel, "refresh", lambda self: None)
    monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)
    prompts = []
    answers = [False, True]

    def confirm(title, text, **_kw):
        prompts.append((title, text))
        return answers.pop(0)

    monkeypatch.setattr(editor.messagebox, "askyesno", confirm)
    monkeypatch.setattr(editor.messagebox, "showerror", lambda *a, **k: pytest.fail(str(a)))

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))

    def widgets(widget):
        yield widget
        for child in widget.winfo_children():
            yield from widgets(child)

    try:
        panel = PlanistaPanel(root, login="Edwin", rola="brygadzista")
        panel.pack(fill="both", expand=True)
        panel.edit_order()
        root.update()
        window = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
        nodes = list(widgets(window))
        notebook = next(w for w in nodes if isinstance(w, ttk.Notebook)
                        and any(w.tab(tab, "text") == "Półprodukty" for tab in w.tabs()))
        next(w for w in nodes if isinstance(w, ttk.Button) and w.cget("text") == "Półprodukty →").invoke()
        root.update()
        assert notebook.tab(notebook.select(), "text") == "Półprodukty"
        part_mode = next(w for w in nodes if isinstance(w, ttk.Combobox)
                         and "Całe zlecenie" in w.cget("values"))
        part_mode.current(1)
        part_mode.event_generate("<<ComboboxSelected>>")
        root.update()
        tree = next(w for w in nodes if isinstance(w, ttk.Treeview) and "operacja" in w["columns"])
        row = next(iid for iid in tree.get_children() if tree.item(iid, "values")[0] == "Wiercenie")
        tree.selection_set(row)
        root.update()
        button = next(w for w in nodes if isinstance(w, ttk.Button) and w.cget("text") == "Cofnij wykonanie operacji…")
        assert button.instate(["!disabled"])
        before = path.read_bytes()
        button.invoke()
        assert path.read_bytes() == before
        button.invoke()
        result = ZL._read_json(path)
        assert result["postep_operacji_partii"]["P1"]["checks"] == {"1": ["Cięcie"], "2": ["Cięcie"]}
        assert "Spawanie" in prompts[-1][1]
    finally:
        root.destroy()


def test_safe_suffix_can_be_resized_without_touching_started_prefix(case, monkeypatch):
    import zlecenia_progress as ZP

    path, _ = case
    existing = done_first(path)
    monkeypatch.setattr(ZL, "_sync_execution_disposition", lambda *a, **k: None)
    monkeypatch.setattr(ZP, "_sync_material_dispositions", lambda *a, **k: None)
    shuffled = ZP.update_zlecenie("0042", partie=[10, 7, 7], kto="Edwin")
    assert shuffled["partie"] == [10, 7, 7]
    assert shuffled["postep_operacji_partii"]["P1"]["plan"][1] == [10, 7, 7]
    assert shuffled["postep_operacji_partii"]["P1"]["checks"] == existing["postep_operacji_partii"]["P1"]["checks"]
    assert shuffled["wykonano_polprodukty"] == existing["wykonano_polprodukty"]
    with pytest.raises(ValueError, match="rozpoczętych partii"):
        ZP.update_zlecenie("0042", partie=[11, 6, 7])
    assert ZL._read_json(path) == shuffled

    monkeypatch.setattr(ZL, "_release_reservations", lambda *a, **k: None)
    monkeypatch.setattr(ZL, "_reserve_semis", lambda *a, **k: {})
    monkeypatch.setattr(ZL, "reserve_materials", lambda *a, **k: ({}, {}))
    monkeypatch.setattr(ZL, "check_materials", lambda *a, **k: {})
    monkeypatch.setattr(ZL, "build_production_plan", lambda _, count, **kw: ({
        code: {**part, "potrzeba": count, "do_wykonania": count}
        for code, part in existing["plan_polprodukty"].items()
    }, {}))
    # Symulujemy oryginalny BOM rozszerzany o liczbę wyrobów, a nie stary plan reszty.
    monkeypatch.setattr(bom, "compute_bom_for_prd", lambda _, count, **kw: {
        code: {"ilosc": count, "czynnosci": part["czynnosci"]}
        for code, part in existing["plan_polprodukty"].items()
    })
    ZP.report_wykonano("0042", 10, kto="Edwin")
    saved = ZP.update_zlecenie("0042", ilosc=30, partie=[10, 10, 10], kto="Edwin")
    assert saved["ilosc"] == 30
    assert saved["wykonano"] == 10
    assert saved["pozostalo"] == 20
    assert saved["postep_operacji_partii"]["P1"]["plan"][1] == [10, 10, 10]
    assert first_incomplete_part(saved) == 2
    tick(path, 2, "P1", "Cięcie")


def test_metadata_does_not_validate_or_replan_damaged_part_layout(case, monkeypatch):
    import zlecenia_progress as ZP

    path, _ = case
    order = done_first(path)
    order["partie"] = [10, 13]  # Stary błąd zapisanego podziału nie blokuje notatki.
    order["nadprodukcja_polproduktow_zaksiegowana"] = {"P1": 2}
    ZL._write_json(path, order)
    monkeypatch.setattr(ZL, "_sync_execution_disposition", lambda *a, **k: None)
    monkeypatch.setattr(ZP, "_sync_material_dispositions", lambda *a, **k: None)
    monkeypatch.setattr(ZP, "_replan_remaining", lambda *a, **k: pytest.fail("Nie przeliczaj planu"))
    saved = ZP.update_zlecenie("0042", termin="2027-01-03", zlec_wew="D-17", uwagi="Kontrola",
                              allow_overproduction=False, expected_fields={"uwagi": None})
    assert saved["partie"] == [10, 13]
    assert saved["uwagi"] == "Kontrola"
    assert saved["termin"] == "2027-01-03"
    assert saved["postep_operacji_partii"] == order["postep_operacji_partii"]
    with pytest.raises(ValueError, match="Inny użytkownik"):
        ZP.update_zlecenie("0042", uwagi="Stara notatka", expected_fields={"uwagi": None})
    assert ZL._read_json(path)["uwagi"] == "Kontrola"


def test_one_save_from_all_tabs_keeps_invalid_plan_and_saves_valid_changes(case, monkeypatch):
    import tkinter as tk
    from tkinter import ttk

    import gui_planowanie  # noqa: F401
    from gui_planista_panel import PlanistaPanel
    import planista_editor_runtime as editor
    import zlecenia_progress as ZP

    path, _ = case
    existing = done_first(path)
    monkeypatch.setattr(PlanistaPanel, "_selected", lambda self: ZL._read_json(path))
    monkeypatch.setattr(PlanistaPanel, "refresh", lambda self: None)
    monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)
    monkeypatch.setattr(ZL, "_sync_execution_disposition", lambda *a, **k: None)
    monkeypatch.setattr(ZP, "_sync_material_dispositions", lambda *a, **k: None)
    monkeypatch.setattr(editor.messagebox, "showerror", lambda *a, **k: pytest.fail(str(a)))
    decisions = [False, True]
    warnings = []

    def choose(_title, message, **_kwargs):
        warnings.append(message)
        return decisions.pop(0)

    monkeypatch.setattr(editor.messagebox, "askyesno", choose)

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))

    def widgets(widget):
        yield widget
        for child in widget.winfo_children():
            yield from widgets(child)

    try:
        panel = PlanistaPanel(root, login="Edwin", rola="brygadzista")
        panel.pack(fill="both", expand=True)
        panel.edit_order()
        root.update()
        window = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
        nodes = list(widgets(window))
        notebook = next(w for w in nodes if isinstance(w, ttk.Notebook)
                        and any(w.tab(tab, "text") == "Ogólne" for tab in w.tabs()))
        tab = root.nametowidget(next(tab for tab in notebook.tabs()
                                     if notebook.tab(tab, "text") == "Ogólne"))
        details = next(w for w in nodes if isinstance(w, ttk.Notebook)
                       and any(w.tab(page, "text") == "Plan i partie" for page in w.tabs()))
        plan_tab = root.nametowidget(next(page for page in details.tabs()
                                          if details.tab(page, "text") == "Plan i partie"))
        quantity, = [w for w in plan_tab.grid_slaves(row=0, column=1) if isinstance(w, ttk.Entry)]
        term, = [w for w in tab.grid_slaves(row=5, column=1) if isinstance(w, tk.Entry)]
        note, = [w for w in tab.grid_slaves(row=7, column=1) if isinstance(w, ttk.Entry)]
        button, = [w for w in nodes if isinstance(w, ttk.Button) and w.cget("text") == "Zapisz zmiany"]
        assert button.instate(["disabled"])
        quantity.delete(0, "end")
        quantity.insert(0, "błędna ilość")
        term.delete(0, "end")
        term.insert(0, "15-01-2027")
        note.insert(0, "Zmieniony termin")
        assert "CatalogDirty" in button.cget("style")
        before = path.read_bytes()
        button.invoke()
        assert path.read_bytes() == before  # nie ma częściowego zapisu bez zgody
        button.invoke()
        saved = ZL._read_json(path)
        assert saved["uwagi"] == "Zmieniony termin"
        assert saved["termin"] == "2027-01-15"
        assert saved["partie"] == existing["partie"]
        assert quantity.get() == "błędna ilość"
        assert saved["postep_operacji_partii"] == existing["postep_operacji_partii"]
        assert "Plan i partie pozostaną niezapisane" in warnings[-1]
        assert "CatalogDirty" in button.cget("style")

        note.delete(0, "end")
        note.insert(0, "Wspólny zapis")
        next(w for w in nodes if isinstance(w, ttk.Button) and w.cget("text") == "Plan i partie →").invoke()
        root.update()
        assert notebook.tab(notebook.select(), "text") == "Szczegóły"
        assert details.tab(details.select(), "text") == "Plan i partie"
        quantity.delete(0, "end")
        quantity.insert(0, "24")
        grouping = next(w for w in plan_tab.winfo_children() if isinstance(w, ttk.LabelFrame))
        entry = next(w for w in grouping.winfo_children() if isinstance(w, ttk.Entry))
        entry.delete(0, "end")
        entry.insert(0, "10;7;7")
        button.invoke()
        combined = ZL._read_json(path)
        assert combined["partie"] == [10, 7, 7]
        assert combined["uwagi"] == "Wspólny zapis"
        assert "podział na partie" in combined["historia"][-1]["co"]
        assert "uwagi" in combined["historia"][-1]["co"]
        assert button.instate(["disabled"])

        next(w for w in nodes if isinstance(w, ttk.Button) and w.cget("text") == "Półprodukty →").invoke()
        root.update()
        next(w for w in nodes if isinstance(w, ttk.Button) and w.cget("text") == "Korekty półproduktu ▾").invoke()
        target_label = next(w for w in nodes if isinstance(w, ttk.Label) and w.cget("text") == "Plan półproduktu (całe zlecenie):")
        target = next(w for w in target_label.master.winfo_children() if isinstance(w, ttk.Entry))
        assert not any(isinstance(w, ttk.Button) and w.cget("text") == "Zastosuj korektę planu" for w in nodes)
        original_target = target.get()
        target.delete(0, "end")
        target.insert(0, "31")
        assert "CatalogDirty" in button.cget("style")
        semi_tree = next(w for w in nodes if isinstance(w, ttk.Treeview) and "nazwa" in w["columns"])
        initial = semi_tree.selection()[0]
        other = next(code for code in semi_tree.get_children() if code != initial)
        semi_tree.selection_set(other)
        root.update()
        assert "CatalogDirty" in button.cget("style")
        semi_tree.selection_set(initial)
        root.update()
        assert target.get() == "31"
        decisions.append(False)
        next(w for w in nodes if isinstance(w, ttk.Button) and w.cget("text") == "Zamknij okno").invoke()
        assert window.winfo_exists()
        assert "Odrzucić niezapisane zmiany" in warnings[-1]
        target.delete(0, "end")
        target.insert(0, original_target)
        assert "CatalogDirty" not in button.cget("style")
    finally:
        root.destroy()


def _single(path, part, code, operation, qty=1):
    from planista_unit_progress import add_units

    order = ZL._read_json(path)
    return add_units(order["id"], code, operation, qty, number=part, who="Edwin", expected=order)


def test_one_piece_reaches_finished_semiproduct_only_after_last_step(case):
    from planista_unit_progress import unit_options

    path, _ = case
    first = _single(path, 1, "P1", "Cięcie")
    assert not first["wykonano_polprodukty"].get("P1")
    assert first["postep_operacji_partii"]["P1"]["progress"] == {"1": {"Cięcie": 1}}
    assert unit_options(first, "P1", 1)[1]["mozna_dodac"] == 1
    before = path.read_bytes()
    with pytest.raises(ValueError, match="najwyżej 1"):
        _single(path, 1, "P1", "Wiercenie", qty=2)
    assert path.read_bytes() == before
    _single(path, 1, "P1", "Wiercenie")
    final = _single(path, 1, "P1", "Spawanie")
    assert final["wykonano_polprodukty"]["P1"] == 1
    assert final.get("wykonano", 0) == 0
    assert not final.get("materialy_rozliczono_do")
    with pytest.raises(ValueError, match="partii 1"):
        _single(path, 2, "P1", "Cięcie")


def test_wmm_bulk_records_only_the_remainder_after_desktop_entry(case):
    path, _ = case
    _single(path, 1, "P1", "Cięcie", qty=2)
    complete = tick(path, 1, "P1", "Cięcie")
    assert not complete["postep_operacji_partii"]["P1"].get("progress")
    assert complete["postep_operacji_polproduktow"]["P1"]["Cięcie"] == 10
    assert "+8 szt." in complete["historia"][-1]["co"]
    _single(path, 1, "P1", "Wiercenie")
    _single(path, 1, "P1", "Spawanie")
    with pytest.raises(ValueError, match="poprzedniej operacji"):
        tick(path, 1, "P1", "Spawanie")
    tick(path, 1, "P1", "Wiercenie")
    complete = tick(path, 1, "P1", "Spawanie")
    assert complete["wykonano_polprodukty"]["P1"] == 10
    assert sum(ev["co"].startswith("Partia ") for ev in complete["historia"]) == 6
    assert sum(ev["co"].startswith("status -> w trakcie") for ev in complete["historia"]) == 1


def test_unit_undo_only_subtracts_partially_recorded_steps(case):
    path, _ = case
    original = _single(path, 1, "P1", "Cięcie", qty=4)
    original = _single(path, 1, "P1", "Wiercenie", qty=2)
    original = _single(path, 1, "P1", "Spawanie")
    candidate, removed = prepare_undo(original, "P1", "Wiercenie", number=1)
    assert removed == ["Wiercenie", "Spawanie"]
    assert original["wykonano_polprodukty"]["P1"] == 1
    assert not candidate["wykonano_polprodukty"]
    assert candidate["postep_operacji_partii"]["P1"]["progress"] == {"1": {"Cięcie": 4}}
    assert candidate["postep_operacji_polproduktow"]["P1"] == {"Cięcie": 4}
    assert [row["wykonano"] for row in recorded_batch_operations(candidate, "P1", 1)] == [4]


def test_can_count_single_semiproduct_without_defined_operations(case):
    from planista_batch_progress import MANUAL_STEP, protected_part_prefix

    path, order = case
    order["plan_polprodukty"]["P2"]["czynnosci"] = []
    ZL._write_json(path, order)
    order = _single(path, 1, "P2", MANUAL_STEP)
    assert order["postep_operacji_partii"]["P2"]["manual"]
    assert order["wykonano_polprodukty"]["P2"] == 1
    assert protected_part_prefix(order) == 1
    corrected, _ = prepare_undo(order, "P2", MANUAL_STEP, number=1)
    assert not corrected.get("postep_operacji_partii")


def test_wm_adds_default_one_from_semiproduct_screen(case, monkeypatch):
    import tkinter as tk
    from tkinter import ttk
    import gui_planowanie  # noqa: F401
    from gui_planista_panel import PlanistaPanel
    import planista_editor_runtime as editor

    path, _ = case
    monkeypatch.setattr(PlanistaPanel, "_selected", lambda self: ZL._read_json(path))
    monkeypatch.setattr(PlanistaPanel, "refresh", lambda self: None)
    monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)
    monkeypatch.setattr(editor.messagebox, "showerror", lambda *a, **k: pytest.fail(str(a)))
    confirmations = []

    def accept(title, message, **_kwargs):
        confirmations.append((title, message))
        return True

    monkeypatch.setattr(editor.messagebox, "askyesno", accept)

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))

    def widgets(widget):
        yield widget
        for child in widget.winfo_children():
            yield from widgets(child)

    try:
        panel = PlanistaPanel(root, login="Edwin", rola="brygadzista")
        panel.pack(fill="both", expand=True)
        panel.edit_order()
        root.update()
        window = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
        nodes = list(widgets(window))
        notebook = next(w for w in nodes if isinstance(w, ttk.Notebook)
                        and any(w.tab(tab, "text") == "Półprodukty" for tab in w.tabs()))
        next(w for w in nodes if isinstance(w, ttk.Button) and w.cget("text") == "Półprodukty →").invoke()
        root.update()
        assert notebook.tab(notebook.select(), "text") == "Półprodukty"
        semi_tree = next(w for w in nodes if isinstance(w, ttk.Treeview) and "nazwa" in w["columns"])
        semi_tree.selection_set("P1")
        root.update()
        button = next(w for w in nodes if isinstance(w, ttk.Button) and w.cget("text") == "Dopisz sztuki…")
        button.invoke()
        root.update()
        report = next(w for w in widgets(window) if isinstance(w, tk.Toplevel)
                      and w.title() == "Dopisz sztuki półproduktu")
        amount = next(w for w in widgets(report) if isinstance(w, ttk.Entry) and not isinstance(w, ttk.Combobox))
        assert amount.get() == "1"
        next(w for w in widgets(report) if isinstance(w, ttk.Button) and w.cget("text") == "Zapisz sztuki").invoke()
        root.update()
        order = ZL._read_json(path)
        assert order["postep_operacji_partii"]["P1"]["progress"] == {"1": {"Cięcie": 1}}
        assert not order["wykonano_polprodukty"]
        steps = next(w for w in nodes if isinstance(w, ttk.Treeview) and "operacja" in w["columns"])
        cut = next(iid for iid in steps.get_children() if steps.item(iid, "values")[0] == "Cięcie")
        assert str(steps.item(cut, "values")[2]) == "1"
        bulk = next(w for w in nodes if isinstance(w, ttk.Button) and w.cget("text") == "Odhacz półprodukt…")
        bulk.invoke()
        completed = ZL._read_json(path)
        assert completed["wykonano_polprodukty"] == {"P1": 10}
        assert completed.get("wykonano", 0) == 0
        assert completed["postep_operacji_partii"]["P1"]["checks"] == {"1": ["Cięcie", "Wiercenie", "Spawanie"]}
        assert "Cięcie: +9 szt." in confirmations[-1][1]
    finally:
        root.destroy()


def test_editor_defaults_to_current_party_and_uses_same_scope_for_both_tables(case, monkeypatch):
    import tkinter as tk
    from tkinter import ttk

    import gui_planowanie  # noqa: F401
    from gui_planista_panel import PlanistaPanel

    path, _ = case
    done_first(path)
    _single(path, 2, "P1", "Cięcie")
    before = path.read_bytes()
    monkeypatch.setattr(PlanistaPanel, "_selected", lambda self: ZL._read_json(path))
    monkeypatch.setattr(PlanistaPanel, "refresh", lambda self: None)
    monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))

    def widgets(widget):
        yield widget
        for child in widget.winfo_children():
            yield from widgets(child)

    try:
        panel = PlanistaPanel(root, login="Edwin", rola="brygadzista")
        panel.pack(fill="both", expand=True)
        panel.edit_order()
        root.update()
        window = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
        nodes = list(widgets(window))
        outer = next(w for w in nodes if isinstance(w, ttk.Notebook)
                     and any(w.tab(tab, "text") == "Ogólne" for tab in w.tabs()))
        assert [outer.tab(page, "text") for page in outer.tabs()] == ["Ogólne", "Szczegóły"]
        assert outer.tab(outer.select(), "text") == "Ogólne"
        notebook = next(w for w in nodes if isinstance(w, ttk.Notebook)
                        and any(w.tab(tab, "text") == "Półprodukty" for tab in w.tabs()))
        next(w for w in nodes if isinstance(w, ttk.Button) and w.cget("text") == "Półprodukty →").invoke()
        root.update()
        assert outer.tab(outer.select(), "text") == "Szczegóły"
        assert [notebook.tab(page, "text") for page in notebook.tabs()] == [
            "Półprodukty", "Gotowy produkt", "Plan i partie", "Materiały",
        ]
        assert notebook.tab(notebook.select(), "text") == "Półprodukty"
        chooser = next(w for w in nodes if isinstance(w, ttk.Combobox)
                       and "Całe zlecenie" in w.cget("values"))
        assert chooser.current() == 2
        upper = next(w for w in nodes if isinstance(w, ttk.Treeview) and "nazwa" in w["columns"])
        assert upper.cget("displaycolumns") == ("nazwa", "do_wyk", "wykonano", "pozostalo")
        assert upper.column("#3", "id") == "wykonano"
        assert upper.set("P1", "do_wyk") == "14"
        assert upper.set("P1", "wykonano") == "0"
        steps = next(w for w in nodes if isinstance(w, ttk.Treeview) and "operacja" in w["columns"])
        assert steps.set("0", "wykonano") == "1"
        chooser.current(0)
        chooser.event_generate("<<ComboboxSelected>>")
        root.update()
        assert upper.set("P1", "do_wyk") == "24"
        assert upper.set("P1", "wykonano") == "10"
        assert steps.set("0", "wykonano") == "11"
        chooser.current(1)
        chooser.event_generate("<<ComboboxSelected>>")
        root.update()
        assert upper.set("P1", "do_wyk") == "10"
        assert upper.set("P1", "wykonano") == "10"
        more = next(w for w in nodes if isinstance(w, ttk.Menubutton) and w.cget("text") == "Więcej")
        menu = root.nametowidget(str(more.cget("menu")))
        assert menu.entrycget(0, "label") == "Przelicz wg BOM…"
        assert menu.entrycget(2, "label") == "Usuń zlecenie…"
        assert path.read_bytes() == before
    finally:
        root.destroy()


def test_complete_semiproduct_marks_only_selected_scope_in_one_write(case, monkeypatch):
    from planista_unit_progress import complete_semiproduct

    path, _ = case
    existing = _single(path, 1, "P1", "Cięcie", qty=2)
    real_write = ZL._write_json
    writes = []

    def write_spy(target, record):
        writes.append(target)
        return real_write(target, record)

    monkeypatch.setattr(ZL, "_write_json", write_spy)
    with pytest.raises(ValueError, match="partii 1"):
        complete_semiproduct("0042", "P1", number=2, who="Edwin", expected=existing)
    assert writes == [] and ZL._read_json(path) == existing
    result = complete_semiproduct("0042", "P1", number=1, who="Edwin", expected=existing)
    assert writes == [path]
    assert result["wykonano_polprodukty"] == {"P1": 10}
    assert result.get("wykonano", 0) == 0
    assert "materialy_rozliczono_do" not in result
    assert result["postep_operacji_partii"]["P1"]["checks"] == {"1": ["Cięcie", "Wiercenie", "Spawanie"]}
    assert first_incomplete_part(result) == 1  # P2 jest nadal niedokończony.


def test_complete_semiproduct_rejects_stale_confirmation(case):
    from planista_unit_progress import complete_semiproduct

    path, previous = case
    current = _single(path, 1, "P1", "Cięcie")
    with pytest.raises(ValueError, match="zmieniło"):
        complete_semiproduct("0042", "P1", number=1, who="Edwin", expected=previous)
    assert ZL._read_json(path) == current
