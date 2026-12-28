import json

import pytest

import logika_magazyn as LM
import warehouse_legacy_removal as legacy


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def store(tmp_path, monkeypatch):
    root = tmp_path / "data"
    stock = root / "magazyn" / "magazyn.json"
    card = {"typ": "surowiec", "nazwa": "Stary drut", "stan": 0, "rezerwacje": 0}
    put(stock, {"pozycje": {"SUR-009": card}, "items": {"SUR-009": card},
                "meta": {"order": ["SUR-009"]}, "historia": [{"operacja": "PZ"}]})
    monkeypatch.setattr(LM, "MAGAZYN_PATH", str(stock))
    monkeypatch.setattr(LM, "_root_data_dir", lambda: str(root))
    monkeypatch.setattr(legacy, "get_path", lambda name: None)
    return stock, root


def remove(path, record, role="brygadzista"):
    legacy.remove_standalone_material("SUR-009", role=role, author="Próba",
                                      expected_path=path, expected_record=record)


def test_removing_standalone_preserves_history_catalog_and_other_rows(store):
    path, _ = store
    catalog = put(path.parent / "surowce.json", [{"kod": "SUR-002"}])
    history = put(path.parent / "stany.json", {"SUR-009": {"stan": 0, "historia": ["test"]}})
    before = [file.read_bytes() for file in (catalog, history)]
    remove(*legacy.removal_preview("SUR-009"))
    result = json.loads(path.read_text())
    assert result["pozycje"] == result["items"] == {}
    assert result["historia"] == [{"operacja": "PZ"}]
    assert result["meta"]["order"] == []
    assert result["meta"]["removed_standalone_materials"][0]["wpis"]["nazwa"] == "Stary drut"
    assert result["meta"]["removed_standalone_materials"][0]["kto"] == "Próba"
    assert legacy.removed_material_ids() == {"SUR-009"}
    assert "SUR-009" not in LM.load_magazyn()["items"]
    assert [file.read_bytes() for file in (catalog, history)] == before
    from gui_magazyn_bom import _next_code
    from gui_magazyn_edit import _next_item_id
    assert _next_code([], "SUR") == _next_item_id({}, "Surowce") == "SUR-010"


@pytest.mark.parametrize("file, content, match", [
    ("magazyn/surowce.json", [{"kod": "SUR-009"}], "Planista"),
    ("magazyn/stany.json", {"sur-009": {"stan": 5}}, "muszą wynosić 0"),
    ("polprodukty/POL-A.json", {"surowiec": "SUR-009"}, "POL-A"),
    ("zlecenia/0001.json", {"zapotrzebowanie_surowce": {"SUR-009": 12}}, "0001"),
    ("magazyn.json", [{"id": "SUR-009"}], "starszym pliku"),
    ("zamowienia_oczekujace.json", [{"id": "SUR-009"}], "oczekujace"),
])
def test_blocks_references_and_other_sources(store, file, content, match):
    path, base = store
    before = path.read_bytes()
    put(base / file, content)
    with pytest.raises(ValueError, match=match):
        legacy.removal_preview("SUR-009")
    assert path.read_bytes() == before


def test_rechecks_stock_after_confirmation_and_role(store):
    path, _ = store
    checked = legacy.removal_preview("SUR-009")
    with pytest.raises(ValueError, match="Brygadzisty"):
        remove(*checked, role="pracownik")
    payload = json.loads(path.read_text())
    for name in ("items", "pozycje"):
        payload[name]["SUR-009"]["rezerwacje"] = 1
    put(path, payload)
    with pytest.raises(ValueError, match="rezerwacje"):
        remove(*checked)
    assert path.exists()
    assert "SUR-009" in LM.load_magazyn()["items"]


def test_status_is_distinct_from_catalog_entry(store):
    path, _ = store
    put(path.parent / "surowce.json", [{"kod": "SUR-042"}])
    assert "brak osobnego" in legacy.planner_stock_status("SUR-042")
    assert "jest osobny" in legacy.planner_stock_status("SUR-009")
    assert "SUR-042" in LM.load_magazyn()["items"]


def test_toolbar_wraps_and_card_delete_confirms_source(store, monkeypatch):
    import tkinter as tk
    from tkinter import ttk
    from types import SimpleNamespace
    import gui_magazyn
    import gui_magazyn_edit

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))
    path, data_root = store
    sets = data_root / "zlecenia" / "sets.json"
    sets.parent.mkdir()
    sets.write_text('{"id":"one"}\n{"id":"two"}\n', encoding="utf-8-sig")
    root.geometry("1200x600")
    toolbar = ttk.Frame(root)
    toolbar.pack(fill="x")
    calls = []
    owner = SimpleNamespace(
        user_role="brygadzista", _filter_section=tk.StringVar(root, "(wszystkie)"),
        _filter_typ=tk.StringVar(root, "(wszystkie)"), _filter_query=tk.StringVar(root, ""),
    )
    for name in ("_apply_filters", "_clear_filters", "refresh", "_adjust_selected_stock",
                 "_add_item", "_edit_selected_item", "_rez_do_polproduktu", "_rez_release",
                 "_quick_add_to_orders"):
        setattr(owner, name, lambda key=name: calls.append(key))
    try:
        gui_magazyn.build_magazyn_toolbar(toolbar, owner)
        root.update()
        filters, actions = toolbar.winfo_children()
        assert int(actions.grid_info()["row"]) == 0, (toolbar.winfo_width(), filters.winfo_reqwidth(), actions.winfo_reqwidth())
        root.geometry("570x600")
        root.update()
        assert int(actions.grid_info()["row"]) == 1
        for button in actions.winfo_children():
            assert button.winfo_ismapped()
            assert button.winfo_rootx() + button.winfo_width() <= toolbar.winfo_rootx() + toolbar.winfo_width()
        more = actions.winfo_children()[-1]
        menu = root.nametowidget(more["menu"])
        assert [menu.entrycget(i, "label") for i in (0, 1, 3, 4, 6, 7)] == [
            "Nowa pozycja", "Edytuj pozycję", "Rezerwuj", "Zwolnij rezerwację",
            "Kreator zleceń", "Zamów brakujące",
        ]
        menu.invoke(6)
        assert calls == ["_quick_add_to_orders"]
        search = filters.winfo_children()[1]
        assert int(search.grid_info()["row"]) == 1
        clear = [w for w in search.winfo_children() if isinstance(w, ttk.Button)][0]
        assert not clear.winfo_ismapped()
        owner._filter_query.set("drut")
        root.update()
        assert clear.winfo_ismapped()
        clear.invoke()
        assert calls[-1] == "_clear_filters"

        root.user_role = "brygadzista"
        root.user_login = "test"
        monkeypatch.setattr(gui_magazyn_edit.tk.Toplevel, "wait_window", lambda *a: None)
        messages = []
        answers = iter([False, True])
        monkeypatch.setattr(gui_magazyn_edit.messagebox, "askyesno",
                            lambda title, message, **kw: messages.append(message) or next(answers))
        dlg = gui_magazyn_edit.MagazynEditDialog(root, "SUR-009", on_saved=calls.append)
        remove_button = next(w for w in dlg.win.winfo_children()[0].winfo_children()
                             if isinstance(w, ttk.Button) and w["text"].startswith("Usuń"))
        remove_button.invoke()
        assert dlg.win.winfo_exists() and "SUR-009" in LM.load_magazyn()["items"]
        assert str(path) in messages[-1] and "Katalog Planisty" in messages[-1]
        remove_button.invoke()
        assert not dlg.win.winfo_exists() and calls[-1] == "SUR-009"
        assert "SUR-009" not in LM.load_magazyn()["items"]
    finally:
        root.destroy()


@pytest.mark.parametrize("linked", [False, True])
def test_legacy_named_row_with_windows_utf8_bom_in_manifest(store, linked):
    path, root = store
    old_id = "drut f8"
    payload = json.loads(path.read_text())
    for name in ("items", "pozycje"):
        payload[name][old_id] = payload[name].pop("SUR-009")
    payload["meta"]["order"] = [old_id]
    put(path, payload)
    manifest = root / "zlecenia" / "archiwum" / "manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"material_id": old_id} if linked else {"revisions": []}),
                        encoding="utf-8-sig")
    before = manifest.read_bytes()
    if linked:
        with pytest.raises(ValueError, match="wpis jest używany|Wpis jest używany"):
            legacy.removal_preview(old_id)
        assert old_id in LM.load_magazyn()["items"]
    else:
        source, entry = legacy.removal_preview(old_id)
        legacy.remove_standalone_material(old_id, role="brygadzista", author="Test",
                                          expected_path=source, expected_record=entry)
        assert old_id not in LM.load_magazyn()["items"]
    assert before == manifest.read_bytes()


def test_utf8_bom_does_not_make_invalid_json_pass_the_guard(store):
    path, root = store
    bad = root / "zlecenia" / "manifest.json"
    bad.parent.mkdir()
    bad.write_text("{", encoding="utf-8-sig")
    before = path.read_bytes()
    with pytest.raises(RuntimeError, match="Nie można odczytać manifest.json"):
        legacy.removal_preview("SUR-009")
    assert path.read_bytes() == before


def test_unrelated_switch_list_never_blocks_removal_and_is_not_edited(store):
    path, root = store
    switch_file = root / "zlecenia" / "import" / "smart_switch_list.json"
    switch_file.parent.mkdir(parents=True)
    switch_file.write_bytes(b'["unrelated", ]')
    remove(*legacy.removal_preview("SUR-009"))
    assert "SUR-009" not in LM.load_magazyn()["items"]
    assert switch_file.read_bytes() == b'["unrelated", ]'


def test_unreadable_real_order_still_blocks_removal(store):
    path, root = store
    order = root / "zlecenia" / "0001.json"
    order.parent.mkdir(parents=True)
    order.write_text('{"zapotrzebowanie_surowce":', encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(RuntimeError, match="0001.json"):
        legacy.removal_preview("SUR-009")
    assert path.read_bytes() == before


def test_explicit_configured_bom_is_not_excluded_by_filename(store, monkeypatch):
    path, root = store
    configured = put(root / "produkty" / "smart_switch_list.json", {"material": "SUR-009"})
    monkeypatch.setattr(legacy, "get_path", lambda name: str(configured))
    with pytest.raises(ValueError, match="Wpis jest używany"):
        legacy.removal_preview("SUR-009")


@pytest.mark.parametrize("linked", [False, True])
def test_legacy_sets_json_checks_all_complete_records(store, linked):
    path, root = store
    sets = root / "zlecenia" / "archiwum" / "sets.json"
    sets.parent.mkdir(parents=True)
    records = [{"id": "set-a"}, {"id": "set-b", "materials": ["SUR-009"] if linked else []}]
    sets.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8-sig")
    before = sets.read_bytes()
    if linked:
        with pytest.raises(ValueError, match="Wpis jest używany w pliku sets.json"):
            legacy.removal_preview("SUR-009")
        assert "SUR-009" in LM.load_magazyn()["items"]
    else:
        remove(*legacy.removal_preview("SUR-009"))
        assert "SUR-009" not in LM.load_magazyn()["items"]
    assert sets.read_bytes() == before


def test_damaged_tail_is_not_ignored_and_shows_exact_file(store):
    path, root = store
    tail = root / "zlecenia" / "sets.json"
    tail.parent.mkdir()
    tail.write_text('{"id":"one"}\n{"material":', encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(RuntimeError, match=r"Nie można odczytać sets.json") as error:
        legacy.removal_preview("SUR-009")
    assert str(tail) in str(error.value)
    assert path.read_bytes() == before


def test_configured_single_json_source_rejects_extra_records(store, monkeypatch):
    _, root = store
    configured = root / "produkty" / "sets.json"
    configured.parent.mkdir()
    configured.write_text('{}\n{}', encoding="utf-8")
    monkeypatch.setattr(legacy, "get_path", lambda name: str(configured))
    with pytest.raises(RuntimeError, match="Extra data"):
        legacy.removal_preview("SUR-009")
