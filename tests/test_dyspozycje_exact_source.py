from concurrent.futures import ThreadPoolExecutor
from datetime import date
import threading
import tkinter as tk
from tkinter import ttk

import pytest

import dyspozycje_exact_source as source
import dyspozycje_store as store


@pytest.fixture
def store_path(tmp_path, monkeypatch):
    path = tmp_path / "dyspozycje.json"
    monkeypatch.setattr(store, "_active_dyspozycje_path", lambda: path)
    monkeypatch.setattr(store, "_migrate_legacy_if_needed", lambda _path: None)
    return path


def test_tool_entries_distinguish_same_title_and_do_not_guess_ambiguous():
    common = {"tytul": "Wymień wkładkę", "date_added": "2026-12-14"}
    first, second = source.tool_entries({"zadania": [
        {**common, "id": "T-1"}, {**common, "id": "T-2"},
        common, common,
    ]})
    assert {first.id, second.id} == {"T-1", "T-2"}
    assert len(source.entry_choices([first, second])) == 2


def test_machine_review_and_current_or_historical_failure_have_distinct_keys():
    today = date.today().isoformat()
    row = {
        "id": "42", "status_current": {"status": "warn", "started_at": "2026-12-12 08:00", "note": "Wyciek oleju"},
        "status_history": [{"status": "awaria", "started_at": "2025-11-02 07:10",
                            "ended_at": "2025-11-02 07:40", "note": "Pompa"}],
        "reviews": [{"id": "REV-1", "date": today, "type": "Kontrola", "status": "planned"}],
    }
    by_kind = {(entry.kind, entry.id): entry for entry in source.machine_entries(row)}
    assert by_kind["machine_review", "REV-1"].active
    assert by_kind["machine_failure", "2026-12-12 08:00"].active
    assert not by_kind["machine_failure", "2025-11-02 07:10"].active


def make_ref(typ, kind, object_id, id_):
    return store.make_dyspozycja(
        typ_dyspozycji=typ, tytul="Test", obiekt_id=object_id,
        meta={"source_entry": {"kind": kind, "id": id_, "label": "Wpis testowy"}},
    )


def test_dedup_inside_write_lock_keeps_original_assignment(store_path):
    barrier = threading.Barrier(6)

    def save(index):
        record = make_ref("narzedzie", "tool_task", "012", "T1")
        record["przypisane_do"] = f"Pracownik {index}"
        barrier.wait(timeout=5)
        return store.add_dyspozycja(record)

    with ThreadPoolExecutor(max_workers=6) as pool:
        items = list(pool.map(save, range(6)))
    assert len({row["id"] for row in items}) == 1
    assert len(store.load_dyspozycje()) == 1
    assert all(row["przypisane_do"] == items[0]["przypisane_do"] for row in items)
    assert store.add_dyspozycja(make_ref("narzedzie", "tool_task", "13", "T1"))["id"] != items[0]["id"]


def test_old_auto_cycle_and_new_link_share_one_disposition(store_path):
    from _maszyny_dyspozycje_core import _build_cycle_spec

    auto = store.make_dyspozycja(**_build_cycle_spec({"id": "042"}, planned=date(2026, 12, 21)))
    first = store.add_dyspozycja(auto)
    second = store.add_dyspozycja(make_ref("maszyna", "machine_cycle", "42", "2026-12"))
    assert first["id"] == second["id"]
    assert store.add_dyspozycja(make_ref("maszyna", "machine_review", "42", "2026-12"))["id"] != first["id"]


@pytest.mark.parametrize("kind,typ", [
    ("tool_task", "narzedzie"),
    ("machine_review", "maszyna"),
    ("machine_failure", "maszyna"),
])
def test_creator_saves_specific_row_and_opens_existing_on_duplicate(store_path, monkeypatch, kind, typ):
    from gui_dyspozycje_creator import open_dyspozycje_creator
    import gui_dyspozycje_creator as creator

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))
    root.withdraw()
    root.active_login = "brygadzista"
    root.active_role = "brygadzista"
    picks = [source.SourceEntry(kind, "ENTRY-1", "Test konkretny", details="Szczegóły wpisu")]
    monkeypatch.setattr(creator, "load_tool_choices", lambda: [("042", "042 - Test")])
    monkeypatch.setattr(creator, "load_machine_choices", lambda: [("042", "042 - Test")])
    monkeypatch.setattr(creator, "load_exact_entries", lambda *_args, **_kw: picks)
    monkeypatch.setattr(creator, "_load_user_logins", lambda: [])
    monkeypatch.setattr(creator.messagebox, "showinfo", lambda *_a, **_kw: None)
    monkeypatch.setattr(creator.messagebox, "showwarning", lambda *a, **_kw: pytest.fail(str(a)))
    def duplicate(*_a, **_kw):
        return True
    monkeypatch.setattr(creator.messagebox, "askyesno", duplicate)
    opened = []
    root._wm_open_module = lambda mod, id_, **kwargs: opened.append((mod, id_, kwargs)) or True

    def widgets(win):
        for child in win.winfo_children():
            yield child
            yield from widgets(child)

    def create():
        win = open_dyspozycje_creator(root, autor="brygadzista", context={"typ_dyspozycji": typ})
        root.update_idletasks()
        link = next(w for w in widgets(win) if isinstance(w, ttk.Combobox)
                    and picks[0].label in w.cget("values"))
        link.set(picks[0].label)
        next(w for w in widgets(win) if isinstance(w, ttk.Button) and w.cget("text") == "Zapisz").invoke()

    try:
        create()
        existing, = store.load_dyspozycje()
        assert existing["obiekt_id"] == "042"
        assert existing["meta"]["source_entry"]["id"] == "ENTRY-1"
        assert existing["opis"] == "Szczegóły wpisu"
        create()
        assert len(store.load_dyspozycje()) == 1
        assert opened == [("zlecenia", existing["id"], {"exact": True})]
    finally:
        root.destroy()


def test_open_source_uses_exact_entry_not_a_different_inactive_record(monkeypatch):
    from types import SimpleNamespace
    import gui_zlecenia as listing

    record = make_ref("maszyna", "machine_failure", "42", "FAIL-1")
    entry = source.SourceEntry("machine_failure", "FAIL-1", "Awaria: test")
    calls = []
    root = SimpleNamespace(_wm_open_module=lambda mod, obj: calls.append((mod, obj)) or True)
    view = SimpleNamespace(_selected_row=lambda: record, winfo_toplevel=lambda: root)
    monkeypatch.setattr(listing, "resolve_entry", lambda row: entry if row == record else None)
    monkeypatch.setattr(listing, "show_exact_entry", lambda parent, row, picked: calls.append((parent, picked.id)))
    listing.ZleceniaView._on_open_source(view)
    assert calls == [("maszyny", "42"), (root, "FAIL-1")]
    assert not listing._is_linked_source_disposition(record)


def test_tool_link_reads_live_file_and_does_not_retarget_same_title(tmp_path, monkeypatch):
    import json
    import gui_narzedzia as tools

    path = tmp_path / "042.json"
    seed = {"narzedzie": {"id": "42", "zadania": [
        {"id": "a", "tytul": "To samo"},
        {"id": "b", "tytul": "To samo", "opis": "Właściwy wpis"},
    ]}}
    path.write_text(json.dumps(seed, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(tools, "_external_find_tool_by_id", lambda _id: {"id": "42"})
    monkeypatch.setattr(tools, "_external_find_tool_path", lambda _row: str(path))

    record = make_ref("narzedzie", "tool_task", "042", "b")
    assert source.resolve_entry(record).details == "Właściwy wpis"
    seed["narzedzie"]["zadania"].reverse()
    seed["narzedzie"]["zadania"][0]["tytul"] = "Poprawiono nazwę"
    path.write_text(json.dumps(seed, ensure_ascii=False), encoding="utf-8")
    assert source.resolve_entry(record).title == "Zadanie: Poprawiono nazwę"
    seed["narzedzie"]["zadania"].pop(0)
    path.write_text(json.dumps(seed, ensure_ascii=False), encoding="utf-8")
    assert source.resolve_entry(record) is None
