import json
from datetime import datetime, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Thread

import pytest

import logika_magazyn as LM
import warehouse_stock_checks as sc
from magazyn_stock_adjustment import StockAdjustmentConflict
from warehouse_item_history import read_item_history, latest_stock_change

NOW = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
OLD = "2026-09-24T11:00:00+00:00"
KEY = "SUR-005"


def put(file, value):
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    root = tmp_path / "data"
    stock = root / "magazyn" / "magazyn.json"
    card = {"id": KEY, "nazwa": "Rura", "rozmiar": "16x1", "jednostka": "mm",
            "dlugosc_sztangi_mm": 6000, "stan": 29373, "rezerwacje": 5586}
    unknown = {**card, "id": "SUR-099", "stan": 400}
    empty = {**card, "id": "SUR-000", "stan": 0}
    put(stock, {"pozycje": {r["id"]: r for r in (card, unknown, empty)}})
    put(stock.with_name("surowce.json"), [card, unknown, empty])
    journal = stock.with_name("magazyn_history.json")
    put(journal, [
        {"item_id": KEY, "op": "PZ", "ts": OLD, "qty": 29373, "stan_po": 29373},
        {"item_id": KEY, "op": "RESERVE", "ts": "2026-12-27T13:00:00+00:00", "qty": 5586},
    ])
    monkeypatch.setattr(LM, "MAGAZYN_PATH", str(stock))
    monkeypatch.setattr(sc, "stock_correction_notice", lambda *a: "")
    orders = [{"ilosc": 2, "wykonano": 1, "status": "w trakcie",
               "zapotrzebowanie_surowce": {KEY: {"ilosc": 1000}}}]
    return root, stock, journal, lambda: [card, unknown, empty], lambda: orders


def listing(s, days=30, now=NOW):
    return sc.queue(s[0], s[3], s[4], days=days, now=now)


def check(s, row, request_id="sample-retry-001", **kw):
    return sc.confirm(s[0], s[3], s[4], row["id"], days=30, author="edwin",
                      role=kw.pop("role", "brygadzista"),
                      payload={"revision": row["revision"], "request_id": request_id},
                      now=kw.pop("now", NOW), **kw)


def test_age_applies_to_physical_stock_not_reservations_and_priority(scenario):
    rows = listing(scenario)
    assert [r["id"] for r in rows] == [KEY, "SUR-099"]
    first = rows[0]
    assert first["stan"] == 29373
    assert first["dlugosc_sztangi_mm"] == 6000
    assert first["age_days"] == 95 and first["priority"]
    assert rows[-1]["age_days"] is None
    assert listing(scenario, days=0) == []
    assert [r["id"] for r in listing(scenario, days=95)] == ["SUR-099"]


def test_confirm_preserves_stock_history_and_replays_idempotently(scenario):
    _, stock, _, _, _ = scenario
    before = stock.read_bytes()
    item = listing(scenario)[0]
    event = check(scenario, item)
    assert event == check(scenario, item)
    assert event["stan"] == 29373 and event["user"] == "edwin"
    assert stock.read_bytes() == before and not stock.with_name("stany.json").exists()
    assert [r["id"] for r in listing(scenario)] == ["SUR-099"]
    assert [r["id"] for r in listing(scenario, now=datetime(2027, 1, 28, 12, tzinfo=timezone.utc))] == [KEY, "SUR-099"]
    with pytest.raises(StockAdjustmentConflict):
        check(scenario, item, "sample-retry-002")
    history, _, warnings = read_item_history(KEY, warehouse_path=stock, orders_dir=None)
    assert not warnings and any(r["op"] == "CHECK" and r["user"] == "edwin" for r in history)
    assert latest_stock_change(KEY, warehouse_path=stock, now=NOW).isoformat() == OLD


def test_rejects_stale_preview_and_unsettled_work(scenario, monkeypatch):
    _, stock, journal, _, _ = scenario
    item = listing(scenario)[0]
    with pytest.raises(PermissionError):
        check(scenario, item, role="pracownik")
    events = json.loads(journal.read_text())
    events.append({"item_id": KEY, "op": "RW", "qty": 200, "ts": "2026-12-28T11:15:00+00:00"})
    put(journal, events)
    with pytest.raises(StockAdjustmentConflict):
        check(scenario, item)
    assert not stock.with_name(sc.CHECK_FILE).exists()
    monkeypatch.setattr(sc, "stock_correction_notice", lambda *a: "Rozlicz zlecenie 12.")
    with pytest.raises(StockAdjustmentConflict, match="zlecenie 12"):
        check(scenario, listing(scenario)[0])


def test_even_unchanged_physical_stock_correction_resets_age(scenario):
    _, stock, _, _, _ = scenario
    put(stock.with_name("stany.json"), {KEY: {"stan": 29373, "historia": [
        {"typ": "KOREKTA_STANU", "ts": "2026-12-27T10:00:00+00:00",
         "stan_przed": 29373, "stan_po": 29373}]}})
    assert [r["id"] for r in listing(scenario)] == ["SUR-099"]


def test_http_requires_pairing_and_brigadier_and_confirms(scenario, monkeypatch):
    from services import wmm_api
    from services import wmm_api_impl as impl
    import zlecenia_logika as ZL

    root, _, _, _, orders_loader = scenario
    monkeypatch.setattr(impl, "_data_dir", lambda: root)
    monkeypatch.setattr(impl, "_pairing_key", lambda: "TEST-WMM")
    monkeypatch.setattr(ZL, "list_zlecenia", orders_loader)
    monkeypatch.setattr(sc, "reminder_days", lambda: 30)
    allowed = impl._new_session({"login": "edwin", "role": "brygadzista"})
    denied = impl._new_session({"login": "test", "role": "pracownik"})
    server = ThreadingHTTPServer(("127.0.0.1", 0), impl._WmmHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = HTTPConnection("127.0.0.1", server.server_port, timeout=5)

    def req(method, path, session="", pairing="TEST-WMM", payload=None):
        headers = {"X-WMM-Key": pairing, "X-WMM-Session": session, "Content-Type": "application/json"}
        client.request(method, path, None if payload is None else json.dumps(payload), headers)
        resp = client.getresponse()
        return resp.status, json.loads(resp.read())

    try:
        index = "/api/v1/warehouse/checks"
        target = f"/api/v1/warehouse/{KEY}/confirm-check"
        assert req("GET", index)[0] == 401
        assert req("GET", index, allowed, pairing="BAD")[0] == 401
        assert req("GET", index, denied)[0] == 403
        status, body = req("GET", index, allowed)
        assert status == 200 and body["days"] == 30
        assert body["items"][0]["id"] == KEY
        payload = {"revision": body["items"][0]["revision"], "request_id": "wmm-check-test-1"}
        assert req("POST", target, denied, payload=payload)[0] == 403
        status, body = req("POST", target, allowed, payload=payload)
        assert status == 200 and body["check"]["user"] == "edwin"
        assert req("POST", target, allowed, payload=payload) == (status, body)
        assert all(r["id"] != KEY for r in req("GET", index, allowed)[1]["items"])
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_settings_uses_shared_schema_and_respects_zero():
    original = sc.reminder_days()
    cfg = sc.ConfigManager()
    field = cfg._schema_idx[sc.SETTING]
    assert (field["type"], field["default"], field["min"], field["max"]) == ("int", 30, 0, 3650)
    try:
        cfg.set(sc.SETTING, 0)
        assert sc.reminder_days() == 0
        cfg.set(sc.SETTING, 45)
        assert sc.reminder_days() == 45
    finally:
        cfg.set(sc.SETTING, original)


def test_manual_dispatch_only_opens_prefilled_creator(monkeypatch):
    from types import SimpleNamespace
    import gui_magazyn as gui
    import gui_dyspozycje_creator as creator

    calls = []
    monkeypatch.setattr(creator, "open_dyspozycje_creator",
                        lambda master, **kwargs: calls.append(kwargs))
    monkeypatch.setattr(gui, "_get_selected_item", lambda owner: (KEY, {
        "nazwa": "Rura", "rozmiar": "16x1", "typ": "surowiec",
    }))
    gui.MagazynFrame._assign_stock_check(SimpleNamespace(user_role="pracownik", user_login="test"))
    assert not calls
    gui.MagazynFrame._assign_stock_check(SimpleNamespace(user_role="brygadzista", user_login="Edwin"))
    assert calls[0]["autor"] == "Edwin"
    assert KEY in calls[0]["context"]["opis"]
    assert calls[0]["context"]["meta"]["zakres_ogolny"] == "Inne zadanie"
