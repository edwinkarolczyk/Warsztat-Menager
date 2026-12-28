"""WM 1.0: WMM uses the same order/closure business rules as desktop WM."""
from pathlib import Path

import pytest

import zlecenia_logika as ZL
import dyspozycje_store as DS
import dyspozycje_access as DA
import planista_dispatch_runtime as PD
from services import wmm_api as API


def test_wmm_creates_canonical_bom_order(monkeypatch, tmp_path):
    data = tmp_path / "data"
    monkeypatch.setattr(ZL, "_data_dir", lambda: data)
    monkeypatch.setattr(API, "_data_dir", lambda: data)
    monkeypatch.setattr(API, "_planista_products", lambda: [
        {"kod": "P1", "version": 7}
    ])
    captured = {}

    def create(product, qty, **kwargs):
        captured.update({"product": product, "qty": qty, **kwargs})
        return ({"id": "000125", "plan_polprodukty": {"A": {"potrzeba": 18}}}, [])

    create._wm_full_transaction = True
    monkeypatch.setattr(ZL, "create_zlecenie", create)
    result = API._create_planista_order({
        "product_code": "P1", "quantity": 6, "external_no": "INT-1"
    }, "Edwin")
    assert result["id"] == "000125"
    assert result["plan_polprodukty"]["A"]["potrzeba"] == 18
    assert captured["reserve"] is True
    assert captured["auto_dyspozycje"] is True
    assert captured["version"] == 7
    assert captured["zlec_wew"] == "INT-1"


def test_wmm_product_disposition_closure_checks_planista(monkeypatch):
    monkeypatch.setattr(DS, "get_dyspozycja", lambda _id: {
        "id": "D1", "typ_dyspozycji": "zlecenie_wykonania",
        "status": "w_toku", "obiekt_id": "zlecenie:000125",
    })
    monkeypatch.setattr(DA, "resolve_role_for_login", lambda _name: "brygadzista")
    calls = []
    monkeypatch.setattr(PD, "close_completed_planista_dispatch",
        lambda order, **kwargs: (
            calls.append((order, kwargs["who"], kwargs["role"]))
            or {"id": "D1", "status": "zamknieta"}
        ))
    saved = API._set_disposition_status("D1", "zamknieta", "Edwin")
    assert saved["status"] == "zamknieta"
    assert calls == [("000125", "Edwin", "brygadzista")]


def test_wmm_refuses_unlinked_production_close(monkeypatch):
    monkeypatch.setattr(DS, "get_dyspozycja", lambda _id: {
        "id": "D1", "typ_dyspozycji": "zlecenie_wykonania",
        "status": "w_toku", "obiekt_id": "zlec-elsewhere",
    })
    with pytest.raises(RuntimeError, match="bez powiązanego"):
        API._set_disposition_status("D1", "zamknieta", "Edwin")


def test_headless_wmm_creation_rolls_back_partial_order(monkeypatch, tmp_path):
    import logika_magazyn as LM
    import planista_audit_runtime as PAR

    data = tmp_path / "data"
    orders = data / "zlecenia"
    orders.mkdir(parents=True)
    monkeypatch.setattr(ZL, "_data_dir", lambda: data)
    monkeypatch.setattr(API, "_data_dir", lambda: data)
    monkeypatch.setattr(API, "_planista_products", lambda: [
        {"kod": "P1", "version": 1}
    ])
    monkeypatch.setattr(LM, "_warehouse_path", lambda: data / "magazyn.json")
    stock = {"RAW": 20}
    monkeypatch.setattr(PAR, "_canonical_warehouse_snapshot", lambda: dict(stock))
    monkeypatch.setattr(PAR, "_restore_canonical_warehouse",
                        lambda original: stock.update(original))
    monkeypatch.setattr(PAR, "_disposition_snapshot", lambda: (None, None))
    monkeypatch.setattr(PAR, "_restore_disposition_snapshot", lambda *_: None)

    def fail_after_first_write(*_args, **_kwargs):
        (orders / "000125.json").write_text('{"id":"000125"}', encoding="utf-8")
        stock["RAW"] -= 5
        raise RuntimeError("przerwany zapis")

    monkeypatch.setattr(ZL, "create_zlecenie", fail_after_first_write)
    with pytest.raises(RuntimeError, match="przerwany zapis"):
        API._create_planista_order({"product_code": "P1", "quantity": 6}, "Edwin")
    assert stock["RAW"] == 20
    assert not (orders / "000125.json").exists()



def test_wmm_planista_detail_exposes_semiproducts_and_operations(monkeypatch):
    import planista_semi_progress_runtime as PS

    order = {
        "id": "000125",
        "produkt": "P1",
        "ilosc": 6,
        "wykonano": 0,
        "status": "nowe",
        "historia": [],
        "wykonano_polprodukty": {"A": 0},
        "postep_operacji_polproduktow": {"A": {"Cięcie": 6}},
    }
    monkeypatch.setattr(
        PS,
        "_full_semi_targets",
        lambda _order: {
            "A": {
                "nazwa": "Rama",
                "potrzeba": 6,
                "czynnosci": ["Cięcie", "Spawanie"],
            }
        },
    )
    monkeypatch.setattr(
        PS,
        "semi_progress_rows",
        lambda _order: [
            {
                "kod": "A",
                "nazwa": "Rama",
                "potrzeba": 6,
                "z_magazynu": 0,
                "do_wykonania": 6,
                "wykonano": 0,
                "pozostalo": 6,
            }
        ],
    )

    detail = API._planista_mobile_order(order)

    assert detail["id"] == "000125"
    assert detail["wmm_revision"]
    semi = detail["wmm_polprodukty"][0]
    assert semi["kod"] == "A"
    assert semi["nazwa"] == "Rama"
    assert semi["do_wykonania"] == 6
    assert [op["nazwa"] for op in semi["operacje"]] == ["Cięcie", "Spawanie"]
    assert semi["operacje"][0]["wykonana"] is True
    assert semi["operacje"][1]["wykonana"] is False
    assert semi["operacje"][1]["dostepna"] is True



def test_wmm_planista_detail_exposes_cutting_data(monkeypatch):
    import planista_semi_progress_runtime as PS

    order = {
        "id": "000126",
        "produkt": "P2",
        "ilosc": 10,
        "wykonano": 0,
        "status": "nowe",
        "rzaz_mm": 2,
        "historia": [
            {
                "kiedy": "2026-09-25T09:10:00",
                "kto": "Edwin",
                "co": "operacja Cięcie półproduktu POL-019: wykonano -> 10",
            }
        ],
        "plan_polprodukty": {
            "POL-019": {
                "nazwa": "Ośka blatu",
                "potrzeba": 10,
                "z_magazynu": 0,
                "do_wykonania": 10,
                "czynnosci": ["Cięcie"],
                "surowiec": {
                    "kod": "SR-M8",
                    "nazwa": "Pręt gwintowany M8",
                    "jednostka": "mm",
                    "ilosc_na_szt": 245,
                },
            }
        },
    }
    monkeypatch.setattr(
        PS,
        "_full_semi_targets",
        lambda _order: {
            "POL-019": {
                "nazwa": "Ośka blatu",
                "potrzeba": 10,
                "czynnosci": ["Cięcie"],
            }
        },
    )
    monkeypatch.setattr(
        PS,
        "semi_progress_rows",
        lambda _order: [
            {
                "kod": "POL-019",
                "nazwa": "Ośka blatu",
                "potrzeba": 10,
                "z_magazynu": 0,
                "do_wykonania": 10,
                "wykonano": 0,
                "pozostalo": 10,
            }
        ],
    )
    monkeypatch.setattr(
        ZL,
        "material_bar_summary",
        lambda _order: {
            "SR-M8": {
                "nazwa": "Pręt gwintowany M8",
                "jednostka": "mm",
                "dlugosc_sztangi_mm": 6000,
                "sztangi_potrzebne": 1,
            }
        },
    )

    detail = API._planista_mobile_order(order)
    semi = detail["wmm_polprodukty"][0]
    raw = semi["surowiec"]

    assert raw["kod"] == "SR-M8"
    assert raw["ilosc_na_szt"] == 245
    assert raw["grubosc_pily_tasmy_mm"] == 2
    assert raw["do_odciecia_na_szt_mm"] == 247
    assert raw["dlugosc_sztangi_mm"] == 6000
    assert raw["sztangi_potrzebne"] == 1
    assert detail["historia"][0]["kto"] == "Edwin"


def test_wmm_order_exposes_split_plan_and_bounded_product_picture(monkeypatch, tmp_path):
    import base64
    from io import BytesIO
    from PIL import Image
    import bom
    from planista_order_parts import order_parts_for_mobile
    from services.wmm_planista_mobile import _product_card_media

    order = {"produkt": "TEST", "ilosc": 800, "partie": [400, 400],
             "plan_polprodukty": {"P1": {"potrzeba": 800, "do_wykonania": 800}}}
    parts = order_parts_for_mobile(order)
    assert [p["polprodukty"]["P1"]["do_wykonania"] for p in parts] == [400, 400]
    assert [p["ilosc"] for p in parts] == [400, 400]
    assert "wykonano" not in parts[0]["polprodukty"]["P1"]
    assert order_parts_for_mobile(dict(order, ilosc=801)) == []
    with Image.new("RGB", (2000, 1000), "blue") as photo:
        photo.save(tmp_path / "produkt.png")
    monkeypatch.setattr(bom, "get_produkt", lambda code, version: {
        "nazwa": "Testowy produkt", "zdjecie": "produkt.png",
    })
    media = _product_card_media(order, tmp_path)
    assert media["wmm_produkt_nazwa"] == "Testowy produkt"
    data = base64.b64decode(media["wmm_produkt_jpeg"])
    assert len(data) <= 65536
    with Image.open(BytesIO(data)) as decoded:
        assert decoded.format == "JPEG" and decoded.size == (320, 160)


def test_wmm_batch_post_is_scoped_idempotent_and_updates_aggregate(monkeypatch, tmp_path):
    import json
    from urllib.parse import quote
    from services import wmm_api_impl as impl

    data = tmp_path / "data"
    (data / "zlecenia").mkdir(parents=True)
    monkeypatch.setattr(ZL, "_data_dir", lambda: data)
    monkeypatch.setattr(ZL, "material_bar_summary", lambda _: {})
    order = {"id": "0073", "ilosc": 24, "pozostalo": 24, "partie": [10, 14],
             "status": "nowe", "plan_polprodukty": {"P1": {
                 "potrzeba": 96, "do_wykonania": 96,
                 "czynnosci": ["Cięcie", "Wiercenie"],
             }}}
    path = data / "zlecenia" / "0073.json"
    ZL._write_json(path, order)
    def read():
        return json.loads(path.read_text(encoding="utf-8-sig"))
    calls = {}
    def run_idempotent(request_id, url, perform, fingerprint):
        key = (request_id, url, fingerprint)
        if key in calls:
            return True, calls[key]
        item = calls[key] = perform()
        return False, item
    monkeypatch.setattr(impl, "_run_idempotent", run_idempotent)
    responses = []
    def post(part, op, request_id, revision=None):
        scope = f"/parts/{part}" if part else ""
        handler = type("Request", (), {})()
        handler.path = f"/api/v1/planista/orders/0073{scope}/semiproducts/P1/operations/{quote(op)}"
        handler._read_json = lambda: {"completed": True, "base_revision": revision or impl._wmm_revision(read())}
        handler._require_pairing_key = lambda: True
        handler._author = lambda: "Edwin"
        handler._request_id = lambda: request_id
        handler._send = lambda code, body: responses.append((code, body))
        impl._WmmHandler.do_POST(handler)
        return responses[-1]

    assert post(None, "Cięcie", "whole")[0] == 400
    assert post(2, "Wiercenie", "bad-order")[0] == 400
    rejected, error = post(2, "Cięcie", "before-first")
    assert rejected == 400 and "partii 1" in error["error"]
    assert post(3, "Cięcie", "bad-part")[0] == 400
    revision = impl._wmm_revision(read())
    assert revision != impl._wmm_revision(dict(read(), partie=[11, 13]))
    status, payload = post(1, "Cięcie", "cut-1", revision)
    assert status == 200
    parts = payload["item"]["wmm_partie"]
    ops1, ops2 = [p["polprodukty"]["P1"]["operacje"] for p in parts]
    assert ops1[0]["wykonana"] and ops1[0]["wykonano"] == 40
    assert not ops2[0]["wykonana"] and ops2[0]["do_wykonania"] == 56
    assert not ops2[0]["dostepna"]
    assert "partii 1" in parts[1]["polprodukty"]["P1"]["blokada_operacji"]
    assert post(2, "Cięcie", "first-in-progress")[0] == 400
    assert post(1, "Cięcie", "cut-1", revision)[1]["replayed"]
    assert post(2, "Cięcie", "stale", revision)[0] == 409
    assert post(1, "Cięcie", "already-checked")[0] == 200
    assert len(read()["historia"]) == 2
    assert read()["historia"][-1]["co"].startswith("status -> w trakcie")
    assert read()["postep_operacji_polproduktow"]["P1"]["Cięcie"] == 40
    assert not read()["wykonano_polprodukty"]
    assert post(1, "Wiercenie", "drill-1")[0] == 200
    assert read()["wykonano_polprodukty"]["P1"] == 40
    assert post(2, "Cięcie", "cut-2")[0] == 200
    assert post(2, "Wiercenie", "drill-2")[0] == 200
    assert read()["wykonano_polprodukty"]["P1"] == 96
    assert read()["status"] == "w trakcie"
    assert read().get("wykonano", 0) == 0


def test_wmm_does_not_guess_which_batch_had_legacy_partial_work(monkeypatch):
    order = {"id": "0073", "ilosc": 24, "pozostalo": 24, "partie": [10, 14],
             "plan_polprodukty": {"P1": {"potrzeba": 96, "do_wykonania": 96,
                                             "czynnosci": ["Cięcie", "Wiercenie"]}},
             "postep_operacji_polproduktow": {"P1": {"Cięcie": 40}}}
    monkeypatch.setattr(ZL, "material_bar_summary", lambda _: {})
    result = API._planista_mobile_order(order)
    for part in result["wmm_partie"]:
        record = part["polprodukty"]["P1"]
        assert "wcześniejszy postęp" in record["blokada_operacji"]
        assert "operacje" not in record
    order["postep_operacji_polproduktow"]["P1"]["Cięcie"] = 96
    confident = API._planista_mobile_order(order)
    for number, part in enumerate(confident["wmm_partie"], 1):
        cut, drill = part["polprodukty"]["P1"]["operacje"]
        assert cut["wykonana"]
        assert drill["dostepna"] == (number == 1)


def test_replan_after_batch_progress_keeps_next_batch_writable(tmp_path, monkeypatch):
    import pytest
    import zlecenia_progress as ZP
    import planista_semi_progress_runtime as PS
    from services.wmm_planista_mobile import _complete_batch
    from planista_batch_progress import batch_progress_rows, guard_replan_scope
    from gui_planista import _work_order_html

    p = tmp_path / "0073.json"
    monkeypatch.setattr(ZL, "_order_path", lambda _: p)
    monkeypatch.setattr(ZL, "material_bar_summary", lambda *a, **k: {})
    monkeypatch.setattr(ZL, "_sync_execution_disposition", lambda *a, **k: None)
    monkeypatch.setattr(ZP, "_sync_material_dispositions", lambda *a, **k: None)
    monkeypatch.setattr(ZL, "_release_reservations", lambda *a, **k: None)
    monkeypatch.setattr(ZL, "_reserve_semis", lambda *a, **k: {})
    monkeypatch.setattr(ZL, "reserve_materials", lambda *a, **k: ({}, {}))
    monkeypatch.setattr(ZL, "check_materials", lambda *a, **k: {})
    monkeypatch.setattr(PS, "_full_semi_targets", lambda _: {
      "P1": {"potrzeba":24,"czynnosci":["Cięcie","Wiercenie"]}})
    def plan(quantity):
        return {"P1": {"potrzeba":quantity,"do_wykonania":quantity,"czynnosci":["Cięcie","Wiercenie"]}}
    monkeypatch.setattr(ZL, "build_production_plan", lambda _, count, **kw: (plan(count), {}))
    o = {"id":"0073","produkt":"PD","ilosc":24,"partie":[10,14],"pozostalo":24,"status":"nowe","plan_polprodukty":plan(24)}
    ZL._write_json(p, o)
    with pytest.raises(ValueError, match="nie ma odhaczonej ostatniej operacji"):
        incomplete = _complete_batch(ZL._read_json(p), p, 1, "P1", "Cięcie", "Tester", "")
        guard_replan_scope(incomplete, 14)
    for op in ["Cięcie","Wiercenie"]:
        o = _complete_batch(ZL._read_json(p), p, 1, "P1", op, "Tester", "")
    assert o["wykonano_polprodukty"]["P1"] == 10
    ZP.report_wykonano("0073", 10, kto="Tester")
    assert API._planista_mobile_order(ZL._read_json(p))["wmm_partie"][1]["polprodukty"]["P1"]["operacje"][0]["dostepna"]
    updated = ZP.update_zlecenie("0073", przelicz_bom=True)
    assert updated["pozostalo"] == 14
    detail = API._planista_mobile_order(updated)
    first, second = [part["polprodukty"]["P1"] for part in detail["wmm_partie"]]
    assert first["aktualny_plan_do_wykonania"] == 0
    assert first["do_wykonania"] == 10
    assert all(op["wykonana"] for op in first["operacje"])
    assert second["do_wykonania"] == 14
    assert second["operacje"][0]["dostepna"]
    assert batch_progress_rows(updated)[1]["P1"]["operacje"] == first["operacje"]
    assert batch_progress_rows(updated)[2]["P1"]["operacje"] == second["operacje"]
    html = _work_order_html(updated)
    part_one, part_two = html.split("data-part='2'>")
    assert "WM:PLANISTA:ORDER:0073:PART:1" in part_one
    assert "WM:PLANISTA:ORDER:0073:PART:2" in part_two
    assert "Wiercenie: 10/10 szt." in part_one
    assert "Wiercenie · 0/14 szt." in part_two
    for op in ["Cięcie", "Wiercenie"]:
        updated = _complete_batch(ZL._read_json(p), p, 2, "P1", op, "Tester", "")
    assert updated["wykonano_polprodukty"]["P1"] == 24
    assert updated["postep_operacji_polproduktow"]["P1"] == {"Cięcie": 24, "Wiercenie": 24}
    assert updated["wykonano"] == 10
    assert "materialy_rozliczono_do" not in updated


def test_wmm_detail_get_includes_order_semi_thumbnails_without_copying_into_batches(monkeypatch, tmp_path):
    import base64
    from io import BytesIO

    from PIL import Image
    from services import wmm_api_impl as api

    root = tmp_path / "data"
    (root / "zlecenia").mkdir(parents=True)
    (root / "polprodukty").mkdir()
    with Image.new("RGB", (800, 600), "green") as photo:
        photo.save(root / "detail.png")
        photo.save(tmp_path / "outside.png")
    ZL._write_json(root / "polprodukty" / "P1.json", {"zdjecie": "detail.png"})
    ZL._write_json(root / "polprodukty" / "P2.json", {"zdjecie": "../outside.png"})
    ZL._write_json(root / "polprodukty" / "P3.json", {"zdjecie": "not-found.jpg"})
    monkeypatch.setattr(ZL, "_data_dir", lambda: root)
    monkeypatch.setattr(ZL, "material_bar_summary", lambda _: {})
    order = {"id": "0073", "ilosc": 24, "pozostalo": 24, "partie": [10, 14], "status": "nowe",
             "plan_polprodukty": {code: {"potrzeba": 24, "do_wykonania": 24, "czynnosci": ["Cięcie"]}
                                  for code in ("P1", "P2", "P3")}}
    ZL._write_json(root / "zlecenia" / "0073.json", order)

    calls = []
    handler = type("Request", (), {})()
    handler.path = "/api/v1/planista/orders/0073"
    handler._send = lambda code, payload: calls.append((code, payload))
    handler._require_pairing_key = lambda: False
    api._WmmHandler.do_GET(handler)
    assert not calls
    handler._require_pairing_key = lambda: True
    api._WmmHandler.do_GET(handler)
    assert calls[0][0] == 200
    detail = calls[0][1]["item"]
    rows = {record["kod"]: record for record in detail["wmm_polprodukty"]}
    jpeg = base64.b64decode(rows["P1"]["wmm_polprodukt_jpeg"], validate=True)
    assert len(jpeg) <= 64 * 1024
    with Image.open(BytesIO(jpeg)) as image:
        assert image.format == "JPEG" and image.size == (320, 240)
    assert "wmm_polprodukt_jpeg" not in rows["P2"]
    assert "wmm_polprodukt_jpeg" not in rows["P3"]
    assert all("wmm_polprodukt_jpeg" not in part["polprodukty"]["P1"]
               for part in detail["wmm_partie"])
    assert "wmm_polprodukt_jpeg" not in api._planista_mobile_order(order)["wmm_polprodukty"][0]
    assert detail["wmm_revision"] == api._wmm_revision(order)
