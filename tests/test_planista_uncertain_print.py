from datetime import datetime, timedelta, timezone

import pytest

import planista_auto_print_runtime as AUTO
import planista_batch_print_runtime as BATCH
import planista_print_history as HISTORY
from planista_reminders import collect_reminders


@pytest.fixture
def registry(monkeypatch, tmp_path):
    path = tmp_path / "druk.json"
    monkeypatch.setattr(HISTORY, "print_history_path", lambda: path)
    HISTORY.ensure_print_registry([])
    return path


def order(oid="0027"):
    return {"id": oid, "produkt": "P", "status": "nowe", "ilosc": 2}


def age_pending(path, oid):
    data = HISTORY.load_print_history()
    data["orders"][oid][-1]["czas"] = (
        datetime.now(timezone.utc) - HISTORY.PRINT_PENDING_TIMEOUT - timedelta(minutes=1)
    ).isoformat()
    HISTORY._save(path, data)


def test_fifo_timeout_is_derived_and_reminds_even_without_other_rules(registry):
    row = order()
    HISTORY.record_print_event(row, HISTORY.PRINT_PENDING)
    data = HISTORY.load_print_history()
    event = data["orders"][row["id"]][-1]
    created = datetime.fromisoformat(event["czas"])
    options = {"no_print_hours": 0, "before_due_hours": 0}
    assert HISTORY.print_status(row, data, now=created) == HISTORY.PRINT_PENDING
    assert collect_reminders([row], data, options, now=created) == []
    later = created + HISTORY.PRINT_PENDING_TIMEOUT
    assert HISTORY.print_status(row, data, now=later) == HISTORY.PRINT_UNCONFIRMED
    assert "nie potwierdzono wysłania" in collect_reminders([row], data, options, now=later)[0]["text"]
    assert HISTORY.print_events(row["id"])[-1]["stan"] == HISTORY.PRINT_PENDING


def test_confirmed_retry_is_per_id_and_late_callback_cannot_clobber(registry):
    a, b = order("A"), order("B")
    old_token = HISTORY.begin_print_attempts([a, b], user="old", source="WM")
    with pytest.raises(RuntimeError, match="trwa poprzednia"):
        HISTORY.begin_print_attempts([a], user="new", source="WM", confirmed_retry_ids={"A"})
    age_pending(registry, "A")
    age_pending(registry, "B")
    before = registry.read_bytes()
    with pytest.raises(RuntimeError, match="B: nie potwierdzono"):
        HISTORY.begin_print_attempts([a, b], user="new", source="WM", confirmed_retry_ids={"A"})
    assert registry.read_bytes() == before
    token = HISTORY.begin_print_attempts([a], user="new", source="WM", confirmed_retry_ids={"A"})
    HISTORY.finish_print_attempts([a, b], HISTORY.PRINT_SENT, user="old", source="WM", token=old_token)
    assert HISTORY.print_status(a) == HISTORY.PRINT_PENDING
    assert HISTORY.print_status(b) == HISTORY.PRINT_SENT
    HISTORY.finish_print_attempts([a], HISTORY.PRINT_SENT, user="new", source="WM", token=token)
    assert HISTORY.print_status(a) == HISTORY.PRINT_SENT


def test_automatic_dispatch_cannot_prepare_or_send_an_unconfirmed_retry(registry, monkeypatch):
    row = order()
    HISTORY.record_print_event(row, HISTORY.PRINT_PENDING)
    age_pending(registry, row["id"])
    calls = []
    monkeypatch.setattr(AUTO, "prepare_work_order_card", lambda *_: calls.append("single"))
    monkeypatch.setattr(BATCH, "prepare_batch_pdf", lambda *_: calls.append("batch"))
    with pytest.raises(RuntimeError, match="ponów ręcznie"):
        AUTO.dispatch_work_order_print(row)
    with pytest.raises(RuntimeError, match="ponów ręcznie"):
        BATCH.dispatch_batch_print([row])
    assert not calls


def _track_real_orders(monkeypatch, folder, *orders):
    import zlecenia_logika as ZL

    def path(oid):
        return folder / f"{oid}.json"

    monkeypatch.setattr(ZL, "_order_path", path)
    for row in orders:
        ZL._write_json(path(row["id"]), row)
    return ZL


@pytest.mark.parametrize("field,old,new", [
    ("termin", "2026-01-20", "2027-01-20"),
    ("uwagi", "pierwsza wersja", "nowe uwagi"),
    ("ilosc", 2, 4),
])
def test_print_queue_rejects_regular_edits_with_same_revision(registry, monkeypatch, tmp_path, field, old, new):
    row = {**order(), field: old, "rewizja_planu": 2}
    fresh = {**row, field: new}
    _track_real_orders(monkeypatch, tmp_path, fresh)
    before = registry.read_bytes()
    with pytest.raises(ValueError, match="zmieniła się treść karty A4"):
        HISTORY.begin_print_attempts([row], user="test", source="WM")
    assert registry.read_bytes() == before
    assert HISTORY.begin_print_attempts([fresh], user="test", source="WM")


def test_combined_dispatch_does_not_send_file_if_edit_happened_while_rendering(registry, monkeypatch, tmp_path):
    a = {**order("0026"), "termin": "2027-01-20"}
    b = {**order("0027"), "termin": "2027-01-21"}
    ZL = _track_real_orders(monkeypatch, tmp_path, a, b)
    pdf = tmp_path / "archiwalny_podglad.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    was_sent = []

    def during_render(rows):
        assert rows[0]["termin"] == a["termin"]
        ZL._write_json(ZL._order_path(a["id"]), {**a, "termin": "2027-02-20"})
        return pdf

    monkeypatch.setattr(BATCH, "prepare_batch_pdf", during_render)
    monkeypatch.setattr(BATCH, "_print_one_pdf", lambda path: was_sent.append(path))
    with pytest.raises(ValueError, match="zmieniła się treść karty A4"):
        BATCH.dispatch_batch_print([a, b])
    assert not was_sent
    assert pdf.read_bytes() == b"%PDF-1.4\n"
    assert [row["stan"] for row in HISTORY.print_events(a["id"])] == [
        HISTORY.PRINT_PENDING, HISTORY.PRINT_ERROR,
    ]


def test_sent_part_card_becomes_changed_for_new_visible_progress_or_diagram_option(registry, monkeypatch):
    cfg = {"diagrams": False}
    monkeypatch.setattr(HISTORY, "_a4_diagrams_enabled", lambda: cfg["diagrams"])
    row = {**order(), "partie": [1, 1]}
    HISTORY.record_print_event(row, HISTORY.PRINT_SENT)
    saved_history = registry.read_bytes()
    assert HISTORY.print_status(row) == HISTORY.PRINT_SENT
    progress = {"PP": {"checks": {"1": ["Cięcie"]}, "plan": [[1, 1], [1, 1], ["Cięcie"]]}}
    assert HISTORY.print_status({**row, "postep_operacji_partii": progress}) == HISTORY.PRINT_CHANGED
    assert HISTORY.print_status({**row, "historia": [{"opis": "wewnętrzny log"}]}) == HISTORY.PRINT_SENT
    cfg["diagrams"] = True
    assert HISTORY.print_status(row) == HISTORY.PRINT_CHANGED
    assert registry.read_bytes() == saved_history


def test_render_and_result_refer_to_frozen_diagram_option(registry, monkeypatch):
    cfg = {"diagrams": False}
    monkeypatch.setattr(HISTORY, "_a4_diagrams_enabled", lambda: cfg["diagrams"])
    row = order()
    snapshot, = HISTORY.snapshot_a4_cards([row])
    token = HISTORY.begin_print_attempts([snapshot], user="test", source="WM")
    cfg["diagrams"] = True
    with pytest.raises(ValueError, match="Ustawienie rysunków"):
        HISTORY.recheck_a4_cards([snapshot], source="WM")
    HISTORY.finish_print_attempts([snapshot], HISTORY.PRINT_SENT, user="test", source="WM", token=token)
    events = HISTORY.print_events(row["id"])
    assert events[0]["wersja_karty_a4"] == events[1]["wersja_karty_a4"]
    assert HISTORY.print_status(row) == HISTORY.PRINT_CHANGED


def test_legacy_sent_events_are_not_rewritten_or_marked_stale_eagerly(registry):
    row = order()
    event = {"stan": HISTORY.PRINT_SENT, "wersja": HISTORY.order_print_fingerprint(row)}
    data = {"schema": 1, "legacy_ids": [], "orders": {row["id"]: [event]}}
    HISTORY._save(registry, data)
    before = registry.read_bytes()
    assert HISTORY.print_status(row) == HISTORY.PRINT_SENT
    assert HISTORY.print_status({**row, "ilosc": 1}) == HISTORY.PRINT_CHANGED
    assert registry.read_bytes() == before
