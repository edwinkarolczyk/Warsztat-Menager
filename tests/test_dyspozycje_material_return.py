import dyspozycje_store as DS
import zlecenia_logika as ZL
import zlecenia_progress as ZP


def setup(monkeypatch, tmp_path):
    monkeypatch.setattr(DS, "get_dyspozycje_path", lambda: tmp_path / "dyspozycje.json")
    monkeypatch.setattr(ZL, "read_magazyn", lambda: {"SUR-030": {"jednostka": "szt"}})
    monkeypatch.setattr(ZL, "_raw_definitions", lambda: {"SUR-030": {"jednostka": "szt"}})
    return {
        "id": "0055", "produkt": "Rama", "ilosc": 20, "wykonano": 0, "status": "nowe",
        "braki": [{"kod": "SUR-030", "brakuje": 5, "jednostka": "szt."}],
    }


def test_fresh_shortage_reopens_same_dispatch_and_preserves_history(monkeypatch, tmp_path):
    from gui_zlecenia import _dysp_status_label

    order = setup(monkeypatch, tmp_path)
    first, = ZL._sync_material_dispositions(order, fresh_plan=True)
    did = first["id"]
    DS.set_dyspozycja_status(did, "w_toku", changed_by="Edwin")
    closed = DS.set_dyspozycja_status(did, "zamknieta", changed_by="Edwin", uwagi="Pierwsza dostawa")
    DS.update_dyspozycja(did, {"meta": {**closed["meta"], "ukryta": True, "extra": ["zachowaj"]}})
    ZP._sync_material_dispositions(order, "Edwin")  # stary zapamiętany brak po zapisie uwag
    assert DS.get_dyspozycja(did)["status"] == "zamknieta"
    order["braki"][0]["brakuje"] = 8
    ZP._sync_material_dispositions(order, "Edwin", fresh_plan=True)
    reopened, = DS.load_dyspozycje(strict=True)
    assert reopened["id"] == did and reopened["status"] == "nowa"
    assert reopened["utworzono"] == first["utworzono"] and reopened["zamknieto_at"] == ""
    assert reopened["meta"]["brakuje"] == 8 and reopened["meta"]["extra"] == ["zachowaj"]
    assert not reopened["meta"].get("ukryta")
    history = reopened["meta"]["historia_statusow"]
    assert len(history) == 3 and history[:2] == closed["meta"]["historia_statusow"]
    assert history[-1]["powod"] == "Brak pojawił się ponownie"
    assert history[-1]["poprzednie_zamkniecie"]["uwagi"] == "Pierwsza dostawa"
    assert _dysp_status_label(reopened) == "Nowa · brak wrócił"
    ZP._sync_material_dispositions(order, "Edwin", fresh_plan=True)
    assert DS.load_dyspozycje() == [reopened]


def test_return_of_automatically_suspended_shortage_but_not_manual_pause(monkeypatch, tmp_path):
    order = setup(monkeypatch, tmp_path)
    first, = ZL._sync_material_dispositions(order, fresh_plan=True)
    did = first["id"]
    ZP._sync_material_dispositions({**order, "braki": []}, fresh_plan=True)
    assert DS.get_dyspozycja(did)["meta"]["brak_wygasl_automatycznie"]
    ZP._sync_material_dispositions(order, fresh_plan=True)
    DS.set_dyspozycja_status(did, "w_toku")
    DS.set_dyspozycja_status(did, "wstrzymana")
    ZP._sync_material_dispositions(order, fresh_plan=True)
    assert DS.get_dyspozycja(did)["status"] == "wstrzymana"


def test_units_conflict_or_cancel_does_not_reopen(monkeypatch, tmp_path):
    order = setup(monkeypatch, tmp_path)
    first, = ZL._sync_material_dispositions(order, fresh_plan=True)
    did = first["id"]
    DS.set_dyspozycja_status(did, "w_toku")
    closed = DS.set_dyspozycja_status(did, "zamknieta")
    ZP._sync_material_dispositions({**order, "status": "anulowane"}, fresh_plan=True)
    order["braki"][0]["jednostka"] = "mm"
    ZP._sync_material_dispositions(order, fresh_plan=True)
    assert DS.load_dyspozycje() == [closed]


def test_concurrent_rechecks_never_create_duplicate(monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    order = setup(monkeypatch, tmp_path)
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _i: ZP._sync_material_dispositions(order, fresh_plan=True), range(16)))
    only, = DS.load_dyspozycje(strict=True)
    assert only["obiekt_id"] == "zlecenie:0055:surowiec:SUR-030"
