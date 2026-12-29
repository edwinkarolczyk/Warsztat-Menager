from concurrent.futures import ThreadPoolExecutor
import json
import threading

import pytest

import dyspozycje_store as store


def _use_test_path(monkeypatch, tmp_path):
    path = tmp_path / "dyspozycje.json"
    monkeypatch.setattr(store, "_active_dyspozycje_path", lambda: path)
    monkeypatch.setattr(
        store,
        "_migrate_legacy_if_needed",
        lambda _path: None,
    )
    return path


def test_concurrent_additions_do_not_lose_records(monkeypatch, tmp_path):
    path = _use_test_path(monkeypatch, tmp_path)
    workers = 16
    start = threading.Barrier(workers)

    def add_one(index):
        record = store.make_dyspozycja(
            typ_dyspozycji="narzedzie",
            tytul=f"Równoległa {index}",
            autor="test",
        )
        start.wait(timeout=5)
        return store.add_dyspozycja(record)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(add_one, range(workers)))

    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["version"] == 1
    assert len(raw["items"]) == workers
    assert {row["id"] for row in raw["items"]} == {
        row["id"] for row in results
    }


def test_failed_atomic_replace_keeps_previous_json(monkeypatch, tmp_path):
    path = _use_test_path(monkeypatch, tmp_path)
    first = store.make_dyspozycja(
        typ_dyspozycji="maszyna",
        tytul="Pierwsza",
    )
    second = store.make_dyspozycja(
        typ_dyspozycji="maszyna",
        tytul="Druga",
    )
    store.save_dyspozycje([first])

    original = json.loads(path.read_text(encoding="utf-8"))

    def fail_replace(_src, _dst):
        raise OSError("symulowany błąd replace")

    monkeypatch.setattr(store.os, "replace", fail_replace)
    with pytest.raises(OSError, match="symulowany błąd replace"):
        store.save_dyspozycje([second])

    after = json.loads(path.read_text(encoding="utf-8"))
    assert after == original
    assert not list(tmp_path.glob(".dyspozycje.json.*.tmp"))


@pytest.mark.parametrize("data", [
    b"{", b'{"missing":[]}', b'{"items":[{"id":"D1"},1]}',
    b'[{"id":"D1","meta":"broken"}]', b'[{"id":"D1"},{"id":"D1"}]',
    b'{"items":[],"items":[{"id":"D1"}]}',
])
def test_every_write_refuses_to_replace_invalid_source(monkeypatch, tmp_path, data):
    path = _use_test_path(monkeypatch, tmp_path)
    path.write_bytes(data)
    original_mtime = path.stat().st_mtime_ns
    record = store.make_dyspozycja(typ_dyspozycji="magazyn", tytul="Nowa")
    operations = [
        lambda: store.add_dyspozycja(record),
        lambda: store.save_dyspozycje([record]),
        lambda: store.update_dyspozycja("D1", {"opis": "Nowy"}),
        lambda: store.set_dyspozycja_status("D1", "w_toku"),
        lambda: store.delete_dyspozycja("D1"),
        lambda: store.sync_order_material_shortages("0055", {}, actor="Edwin", fresh_plan=True),
        lambda: store.add_dyspozycje_batch([record]),
    ]
    for action in operations:
        with pytest.raises(store.DispatchStorageError, match="kopię zapasową"):
            action()
        assert path.read_bytes() == data and path.stat().st_mtime_ns == original_mtime


def test_a_legacy_list_is_read_and_unknown_fields_are_preserved(monkeypatch, tmp_path):
    path = _use_test_path(monkeypatch, tmp_path)
    original = {"id": "D1", "dodatkowe": "zostaje", "tytul": "Stary"}
    path.write_text(json.dumps([original]), encoding="utf-8-sig")
    record = store.make_dyspozycja(typ_dyspozycji="maszyna", tytul="Nowa")
    store.add_dyspozycja(record)
    assert json.loads(path.read_text())["items"][0] == original
    store.update_dyspozycja("D1", {"tytul": "Nowy tytuł"})
    assert json.loads(path.read_text())["items"][0]["dodatkowe"] == "zostaje"


def test_invalid_legacy_is_not_replaced_by_a_new_database(monkeypatch, tmp_path):
    path = tmp_path / "data" / "dyspozycje" / "dyspozycje.json"
    old = tmp_path / "old.json"
    old.write_text("{")
    monkeypatch.setattr(store, "_active_dyspozycje_path", lambda: path)
    monkeypatch.setattr(store, "_legacy_root_dyspozycje_path", lambda: old)
    monkeypatch.setattr(store, "_legacy_dyspozycje_path", lambda: tmp_path / "missing.json")
    with pytest.raises(store.DispatchStorageError):
        store.add_dyspozycja(store.make_dyspozycja(typ_dyspozycji="magazyn", tytul="Nowa"))
    assert not path.exists()
    assert old.read_text() == "{"


def test_wmm_read_and_status_return_recovery_message(monkeypatch, tmp_path):
    from services import wmm_api as api

    path = _use_test_path(monkeypatch, tmp_path)
    path.write_text("{")
    for action in (api._dispositions, lambda: api._set_disposition_status("D1", "w_toku", "Edwin")):
        with pytest.raises(RuntimeError, match="kopię zapasową"):
            action()
    assert path.read_text() == "{"
