import pytest

import dyspozycje_store as store
from dyspozycje_exact_source import SourceEntry


def sample(task_id):
    return store.make_dyspozycja(
        typ_dyspozycji="narzedzie", tytul=f"Zadanie {task_id}",
        obiekt_id="08", modul_zrodlowy="narzedzia",
        meta={"source_entry": SourceEntry("tool_task", task_id, f"Zadanie {task_id}").metadata()},
    )


def test_batch_duplicate_is_all_or_none(tmp_path, monkeypatch):
    path = tmp_path / "list.json"
    monkeypatch.setattr(store, "get_dyspozycje_path", lambda: path)
    stored = store.add_dyspozycje_batch([sample("1"), sample("2")])
    assert len(stored) == len(store.load_dyspozycje()) == 2
    before = path.read_bytes()
    with pytest.raises(store.DispatchBatchConflict):
        store.add_dyspozycje_batch([sample("3"), sample("2")])
    assert path.read_bytes() == before


@pytest.mark.parametrize("data", [b"{", b'{"missing":[]}', b'{"items":[23]}'])
def test_batch_preserves_unreadable_data(tmp_path, monkeypatch, data):
    path = tmp_path / "list.json"
    path.write_bytes(data)
    monkeypatch.setattr(store, "get_dyspozycje_path", lambda: path)
    with pytest.raises(ValueError):
        store.add_dyspozycje_batch([sample("1"), sample("2")])
    assert path.read_bytes() == data


def test_batch_failed_replace_does_not_partially_save(tmp_path, monkeypatch):
    path = tmp_path / "list.json"
    path.write_text("[]")
    monkeypatch.setattr(store, "get_dyspozycje_path", lambda: path)

    def fail(*_args):
        raise OSError("zapis zablokowany")

    monkeypatch.setattr(store.os, "replace", fail)
    with pytest.raises(OSError):
        store.add_dyspozycje_batch([sample("1"), sample("2")])
    assert path.read_text() == "[]"
    assert not list(tmp_path.glob("*.tmp"))


def test_batch_keeps_unknown_fields_in_existing_records_and_container(tmp_path, monkeypatch):
    import json

    path = tmp_path / "list.json"
    old = {**sample("1"), "old_extra": {"value": "keep"}}
    path.write_text(json.dumps({"items": [old], "old_extra": "keep"}))
    monkeypatch.setattr(store, "get_dyspozycje_path", lambda: path)
    store.add_dyspozycje_batch([sample("2"), sample("3")])
    data = json.loads(path.read_text())
    assert data["old_extra"] == "keep"
    assert data["items"][0] == old
