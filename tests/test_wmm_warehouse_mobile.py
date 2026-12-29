from __future__ import annotations

import json
from pathlib import Path

import pytest

from services.wmm_warehouse_mobile import receive_existing_material


class _FakeImpl:
    def __init__(self, data_dir: Path):
        self._data = data_dir

    def _data_dir(self) -> Path:
        return self._data

    @staticmethod
    def _read_json(path: Path):
        return json.loads(path.read_text(encoding="utf-8"))

    @staticmethod
    def _write_json_atomic(path: Path, value) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".test.tmp")
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)


def _prepare(tmp_path: Path):
    data = tmp_path / "data"
    magazyn = data / "magazyn"
    magazyn.mkdir(parents=True)
    master = [
        {
            "kod": "SR001",
            "nazwa": "Pręt fi8",
            "rodzaj": "pręt",
            "rozmiar": "fi8",
            "jednostka": "kg",
            "lokalizacja": "Regał A1",
        }
    ]
    master_path = magazyn / "surowce.json"
    master_path.write_text(json.dumps(master, ensure_ascii=False, indent=2), encoding="utf-8")
    (magazyn / "stany.json").write_text(
        json.dumps({"SR001": {"stan": 10.0}}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    impl = _FakeImpl(data)

    def loader():
        rows = json.loads(master_path.read_text(encoding="utf-8"))
        states = json.loads((magazyn / "stany.json").read_text(encoding="utf-8"))
        out = []
        for source in rows:
            row = dict(source)
            row["id"] = row["kod"]
            state = states.get(row["id"], {})
            row["stan"] = state.get("stan", 0.0)
            out.append(row)
        return out

    return impl, loader, master_path, magazyn


def test_receive_increases_stock_and_does_not_touch_material_master(tmp_path, monkeypatch):
    import logika_magazyn as LM

    impl, loader, master_path, magazyn = _prepare(tmp_path)
    monkeypatch.setattr(LM, "MAGAZYN_PATH", str(magazyn / "magazyn.json"))
    monkeypatch.setattr(LM, "_surowce_path", lambda: str(master_path))
    monkeypatch.setattr(LM, "_polprodukty_path", lambda: str(magazyn / "missing.json"))
    master_before = master_path.read_bytes()

    item, receipt = receive_existing_material(
        impl,
        loader,
        "SR001",
        {
            "qty": "2,5",
            "document": "WZ 123/2026",
            "supplier": "Hurtownia Test",
            "note": "Dostawa poranna",
        },
        "edwin",
    )

    assert master_path.read_bytes() == master_before
    states = json.loads((magazyn / "stany.json").read_text(encoding="utf-8"))
    assert states["SR001"]["stan"] == 12.5
    assert item["stan"] == 12.5
    assert LM.load_magazyn(include_external=False)["items"]["SR001"]["stan"] == 12.5
    assert item["jednostka"] == "kg"
    assert receipt["qty"] == 2.5
    assert receipt["user"] == "edwin"
    assert receipt["stan_przed"] == 10.0
    assert receipt["stan_po"] == 12.5
    assert receipt["source"] == "WMM"

    receipts = json.loads((magazyn / "przyjecia.json").read_text(encoding="utf-8"))
    history = json.loads((magazyn / "magazyn_history.json").read_text(encoding="utf-8"))
    assert receipts[-1]["item_id"] == "SR001"
    assert history[-1]["op"] == "PZ"


def test_receive_rejects_new_material_and_non_positive_qty(tmp_path, monkeypatch):
    import logika_magazyn as LM

    impl, loader, master_path, magazyn = _prepare(tmp_path)
    monkeypatch.setattr(LM, "MAGAZYN_PATH", str(magazyn / "magazyn.json"))
    monkeypatch.setattr(LM, "_surowce_path", lambda: str(master_path))
    monkeypatch.setattr(LM, "_polprodukty_path", lambda: str(magazyn / "missing.json"))
    master_before = master_path.read_bytes()
    states_before = (magazyn / "stany.json").read_bytes()

    with pytest.raises(RuntimeError, match="Nie znaleziono surowca"):
        receive_existing_material(impl, loader, "NOWY", {"qty": 4}, "edwin")

    with pytest.raises(RuntimeError, match="większa od zera"):
        receive_existing_material(impl, loader, "SR001", {"qty": 0}, "edwin")

    assert master_path.read_bytes() == master_before
    assert (magazyn / "stany.json").read_bytes() == states_before
    assert not (magazyn / "przyjecia.json").exists()


def test_mobile_count_keeps_reservation_and_history_after_unrelated_movement(
    tmp_path, monkeypatch
):
    import logika_magazyn as LM
    import magazyn_stock_adjustment as adjustment
    from services.wmm_warehouse_mobile import correct_existing_material

    impl, loader, master, magazyn = _prepare(tmp_path)
    monkeypatch.setattr(adjustment, "get_data_root", impl._data_dir)
    monkeypatch.setattr(LM, "MAGAZYN_PATH", str(magazyn / "magazyn.json"))
    monkeypatch.setattr(LM, "_surowce_path", lambda: str(master))
    monkeypatch.setattr(LM, "_polprodukty_path", lambda: str(magazyn / "missing.json"))
    master_before = master.read_bytes()
    a = {"id": "SR001", "nazwa": "Profil A", "stan": 100, "rezerwacje": 40}
    b = {"id": "SR002", "nazwa": "Profil B", "stan": 20}
    items = {"SR001": a, "SR002": b}
    LM.save_magazyn({"items": items, "pozycje": items})
    LM.zapisz_stan_magazynu(LM.load_magazyn())
    payload = {"stock": 86, "expected_stock": 100, "reason": "Spis",
               "request_id": "count-001"}
    updated, correction = correct_existing_material(impl, loader, "SR001", payload, "Edwin")
    assert updated["stan"] == 86
    assert correction == updated["corrections"][0]
    LM.zuzyj("SR002", 2, "Test")
    current = LM.load_magazyn()["items"]
    assert current["SR001"]["stan"] == 86 and current["SR001"]["rezerwacje"] == 40
    assert current["SR002"]["stan"] == 18
    replayed, same = correct_existing_material(impl, loader, "SR001", payload, "Edwin")
    assert replayed["corrections"] == [same] == [correction]
    assert master.read_bytes() == master_before
    assert (same["stan_przed"], same["stan_po"], same["user"], same["comment"]) == (
        100, 86, "Edwin", "Spis"
    )
    before = (magazyn / "stany.json").read_bytes()
    with pytest.raises(adjustment.StockAdjustmentConflict, match="podglądu"):
        correct_existing_material(impl, loader, "SR001", {
            **payload, "request_id": "count-002", "stock": 10
        }, "Edwin")
    assert (magazyn / "stany.json").read_bytes() == before


def test_mobile_adjust_restricts_session_role_and_ignores_payload_actor(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import services.wmm_warehouse_mobile as mobile

    calls = []
    replies = []
    monkeypatch.setattr(mobile, "correct_existing_material", lambda _i, _l, key, payload, actor, **kwargs:
                        (calls.append((key, actor)) or ({"stan": 0}, {})))
    handler = SimpleNamespace(headers={"X-WMM-Session": "session"},
                              _send=lambda status, response: replies.append(status))
    for user in (None, {"role": "pracownik"}, {"role": "Brygadzista", "login": "Edwin"}):
        impl = SimpleNamespace(_touch_session=lambda token: user)
        mobile._correct_from_session(handler, impl, None, "A", {"actor": "Fake"})
    assert replies == [401, 403, 200]
    assert calls == [("A", "Edwin")]


def test_stock_correction_via_wm_http_route(tmp_path, monkeypatch):
    from http.client import HTTPConnection
    from http.server import ThreadingHTTPServer
    from threading import Thread

    import logika_magazyn as LM
    import zlecenia_logika as ZL
    import magazyn_stock_adjustment as adjustment
    from services import wmm_api
    from services import wmm_api_impl as impl

    fake, _, master, magazyn = _prepare(tmp_path)
    rows = json.loads(master.read_text(encoding="utf-8"))
    rows[0].update(jednostka="mm", dlugosc_sztangi_mm=6000)
    master.write_text(json.dumps(rows), encoding="utf-8")
    monkeypatch.setattr(impl, "_data_dir", fake._data_dir)
    monkeypatch.setattr(ZL, "_data_dir", fake._data_dir)
    monkeypatch.setattr(adjustment, "get_data_root", fake._data_dir)
    monkeypatch.setattr(LM, "MAGAZYN_PATH", str(magazyn / "magazyn.json"))
    monkeypatch.setattr(LM, "_surowce_path", lambda: str(master))
    monkeypatch.setattr(LM, "_polprodukty_path", lambda: str(magazyn / "missing.json"))
    monkeypatch.setattr(impl, "_pairing_key", lambda: "TEST-WMM")
    session = impl._new_session({"login": "Edwin", "role": "brygadzista"})
    server = ThreadingHTTPServer(("127.0.0.1", 0), impl._WmmHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = HTTPConnection("127.0.0.1", server.server_port, timeout=5)

    def request(method, path, body=None, key="TEST-WMM"):
        headers = {"X-WMM-Key": key, "X-WMM-Session": session, "Content-Type": "application/json"}
        client.request(method, path, None if body is None else json.dumps(body), headers)
        response = client.getresponse()
        return response.status, json.loads(response.read())

    try:
        path = "/api/v1/warehouse/SR001/adjust"
        payload = {"stock": 0, "expected_stock": 10, "reason": "Spis",
                   "request_id": "count-http-001"}
        assert request("POST", path, payload, key="INVALID")[0] == 401
        order_path = ZL._order_path("0001")
        order = {"id": "0001", "zlec_wew": "ZW-HTTP", "ilosc": 2, "wykonano": 1,
                 "materialy_rozliczono_do": 0,
                 "zapotrzebowanie_surowce": {"SR001": {"ilosc": 4}}}
        ZL._write_json(order_path, order)
        states_before = (magazyn / "stany.json").read_bytes()
        code, blocked = request("POST", path, payload)
        assert code == 422 and "ZW-HTTP" in blocked["error"]
        assert (magazyn / "stany.json").read_bytes() == states_before
        ZL._write_json(order_path, {**order, "materialy_rozliczono_do": 1})
        code, result = request("POST", path, payload)
        assert code == 200 and result["item"]["stan"] == 0
        assert LM.load_magazyn()["items"]["SR001"]["stan"] == 0
        assert request("POST", path, {**payload, "request_id": "count-http-002"})[0] == 409
        code, history = request("GET", "/api/v1/warehouse")
        assert code == 200
        assert history["items"][0]["corrections"] == [result["correction"]]
        assert history["items"][0]["can_adjust_bars"] is True
        bar_path = path + "-bars"
        bars = [{"count": 2, "length_mm": 6000}, {"count": 1, "length_mm": 3500}]
        payload = {"stock": 15500, "expected_stock": 0, "reason": "Spis",
                   "request_id": "count-http-bars-001", "bars": bars}
        assert request("POST", bar_path, {**payload, "stock": 16})[0] == 400
        assert LM.load_magazyn()["items"]["SR001"]["stan"] == 0
        code, result = request("POST", bar_path, payload)
        assert code == 200 and result["item"]["stan"] == 15500
        assert result["correction"]["bars"] == bars
        assert result["item"]["corrections"][0]["bars"] == bars
        assert request("POST", bar_path, payload)[1]["correction"] == result["correction"]
        assert request("POST", bar_path, {**payload, "bars": list(reversed(bars))})[0] == 409
        assert LM.load_magazyn()["items"]["SR001"]["stan"] == 15500
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        impl._drop_session(session)


def test_create_raw_material_through_wmm_http_shares_planista_card(tmp_path, monkeypatch):
    from http.client import HTTPConnection
    from http.server import ThreadingHTTPServer
    from threading import Thread

    import gui_magazyn_bom as catalog
    import logika_magazyn as warehouse
    import planista_stock_runtime as stock
    from services import wmm_api
    from services import wmm_api_impl as impl

    fake, _, master, magazyn = _prepare(tmp_path)
    monkeypatch.setattr(impl, "_data_dir", fake._data_dir)
    monkeypatch.setattr(catalog, "_data_dir", fake._data_dir)
    monkeypatch.setattr(stock, "_raw_file", lambda: master)
    monkeypatch.setattr(warehouse, "MAGAZYN_PATH", str(magazyn / "magazyn.json"))
    monkeypatch.setattr(warehouse, "_surowce_path", lambda: str(master))
    monkeypatch.setattr(warehouse, "_polprodukty_path", lambda: str(magazyn / "missing.json"))
    monkeypatch.setattr(impl, "_pairing_key", lambda: "TEST-WMM")
    kinds = [
        {"nazwa": "Profil", "pole": "wymiar", "wymiary": ["20×20×2"]},
        {"nazwa": "Śruba", "pole": "szt", "wymiary": ["M8"]},
    ]
    impl._write_json_atomic(magazyn / "rodzaje_surowcow.json", kinds)
    boss = impl._new_session({"login": "Edwin", "role": "brygadzista"})
    worker = impl._new_session({"login": "Operator", "role": "pracownik"})
    server = ThreadingHTTPServer(("127.0.0.1", 0), impl._WmmHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = HTTPConnection("127.0.0.1", server.server_port, timeout=5)

    def request(method="POST", body=None, session=boss, key="TEST-WMM",
                request_id="wmm-create-test", path="/api/v1/warehouse/catalog"):
        headers = {"X-WMM-Key": key, "X-WMM-Session": session,
                   "X-WMM-Request-ID": request_id, "Content-Type": "application/json"}
        client.request(method, path, None if body is None else json.dumps(body), headers)
        response = client.getresponse()
        return response.status, json.loads(response.read())

    try:
        body = {"kind": "Profil", "size": "20×20×2", "length_mm": 3000,
                "actor": "Test", "stock": 1000}
        assert request(body=body, key="BAD")[0] == 401
        assert request(body=body, session="missing")[0] == 401
        assert request(body=body, session=worker)[0] == 403
        assert request("GET", session=worker)[0] == 403
        status, options = request("GET")
        assert status == 200 and options["kinds"][0]["sizes"] == ["20×20×2"]
        assert request(body={**body, "size": "wrong"})[0] == 400
        assert request(body={**body, "length_mm": True})[0] == 400
        status, created = request(body=body)
        assert status == 201
        key = created["item"]["kod"]
        assert request(body=body) == (200, created)
        assert request(body={**body, "length_mm": 6000})[0] == 409
        assert request(body=body, request_id="wmm-another-tap")[0] == 409
        stored = catalog.WarehouseModel().inventory_raw_materials()[key]
        assert stored["wymiar"] == "20×20×2" and stored["dlugosc_sztangi_mm"] == 3000
        assert stored["wmm_creation"]["actor"] == "Edwin"
        physical = warehouse.load_magazyn(include_external=False)["items"][key]
        assert physical["stan"] == 0 and physical["rezerwacje"] == 0
        status, listing = request("GET", path="/api/v1/warehouse")
        assert status == 200
        assert any(row["id"] == key and "wmm_creation" not in row for row in listing["items"])
        status, piece = request(body={"kind": "Śruba", "size": "M8"}, request_id="wmm-piece-test")
        assert status == 201 and piece["item"]["jednostka"] == "szt"
        assert piece["item"]["dlugosc_sztangi_mm"] == 0
        assert request(body={**body, "kind": "Nieznany"}, request_id="wmm-bad-kind")[0] == 400
        before = b"[corrupt file"
        master.write_bytes(before)
        assert request(body=body, request_id="wmm-corrupt-test")[0] == 500
        assert master.read_bytes() == before
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        impl._drop_session(boss)
        impl._drop_session(worker)


@pytest.mark.parametrize("plan_unit, should_close", [("kilogramy", True), ("mm", False)])
def test_mobile_receipt_reconciles_real_linked_dispatch(tmp_path, monkeypatch, plan_unit, should_close):
    import dyspozycje_store as DS
    import logika_magazyn as LM
    import zlecenia_logika as ZL

    impl, loader, master, magazyn = _prepare(tmp_path)
    monkeypatch.setattr(LM, "MAGAZYN_PATH", str(magazyn / "magazyn.json"))
    monkeypatch.setattr(LM, "_surowce_path", lambda: str(master))
    monkeypatch.setattr(LM, "_polprodukty_path", lambda: str(magazyn / "missing.json"))
    monkeypatch.setattr(DS, "get_dyspozycje_path", lambda: tmp_path / "dyspozycje.json")
    order_file = tmp_path / "0055.json"
    order_file.write_text(json.dumps({
        "id": "0055", "zapotrzebowanie_surowce": {"SR001": {"ilosc": 12, "jednostka": plan_unit}},
        "rezerwacje_surowce": {},
    }))
    monkeypatch.setattr(ZL, "_order_path", lambda _id: order_file)
    dispatch = DS.add_dyspozycja(DS.make_dyspozycja(
        typ_dyspozycji="magazyn", tytul="Zamówić pręt", modul_zrodlowy="zlecenia",
        obiekt_id="zlecenie:0055:surowiec:SR001", meta={"zlecenie_id": "0055", "surowiec": "SR001"},
    ))
    _, receipt = receive_existing_material(impl, loader, "SR001", {"qty": 2}, "edwin")
    assert receipt["stan_po"] == 12
    current = DS.get_dyspozycja(dispatch["id"])
    if should_close:
        assert receipt["dispatches_closed_count"] == 1
        assert current["status"] == "zamknieta"
        _, next_receipt = receive_existing_material(impl, loader, "SR001", {"qty": 1}, "edwin")
        assert "dispatches_closed_count" not in next_receipt
        assert len(DS.get_dyspozycja(dispatch["id"])["meta"]["historia_statusow"]) == 2
    else:
        assert receipt["dispatch_warnings"]
        assert current["status"] == "nowa"
