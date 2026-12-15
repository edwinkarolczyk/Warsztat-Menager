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
