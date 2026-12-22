import json

import pytest

import logika_magazyn as LM
import magazyn_stock_adjustment as adjustment
import zlecenia_logika as ZL
import zlecenia_progress as ZP
from warehouse_correction_guard import pending_stock_movements


def _order(**changes):
    return {"id": "0012", "zlec_wew": "ZW-12/26", "ilosc": 2, "pozostalo": 2, "wykonano": 1,
            "materialy_rozliczono_do": 0, "zapotrzebowanie_surowce": {
                "SUR-001": {"ilosc": 40000, "jednostka": "mm"},
            }, **changes}


def _write(path, order):
    path.write_text(json.dumps(order), encoding="utf-8")


@pytest.mark.parametrize("stock_after_count", [80000, 115000])
def test_stock_count_requires_reported_consumption_to_be_settled_first(tmp_path, monkeypatch, stock_after_count):
    folder, orders = tmp_path / "magazyn", tmp_path / "zlecenia"
    folder.mkdir()
    orders.mkdir()
    path = orders / "0012.json"
    _write(path, _order())
    monkeypatch.setattr(adjustment, "get_data_root", lambda: tmp_path)
    monkeypatch.setattr(ZL, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(LM, "MAGAZYN_PATH", str(folder / "magazyn.json"))
    monkeypatch.setattr(LM, "_surowce_path", lambda: str(folder / "surowce.json"))
    monkeypatch.setattr(LM, "_polprodukty_path", lambda: str(folder / "polprodukty.json"))
    monkeypatch.setattr(ZP, "_replan_remaining", lambda order, *_a, **_kw: order)
    monkeypatch.setattr(ZL, "_sync_execution_disposition", lambda *_a, **_kw: None)
    monkeypatch.setattr(ZP, "_sync_material_dispositions", lambda *_a, **_kw: None)
    material = {"id": "SUR-001", "nazwa": "Profil", "jednostka": "mm", "stan": 100000}
    LM.save_magazyn({"items": {"SUR-001": material}})
    before_order = path.read_bytes()
    before_stock = (folder / "magazyn.json").read_bytes()
    with pytest.raises(adjustment.StockAdjustmentConflict, match=r"ZW-12/26 .*20 m"):
        adjustment.adjust_actual_stock("SUR-001", stock_after_count, current_stock=100000,
                                       user="Test", reason="Spis", item=material)
    assert path.read_bytes() == before_order
    assert (folder / "magazyn.json").read_bytes() == before_stock
    assert not (folder / "stany.json").exists()

    ZP.rozlicz_material("0012")
    assert LM.get_item("SUR-001")["stan"] == 80000
    record = adjustment.adjust_actual_stock("SUR-001", stock_after_count, current_stock=80000,
                                            expected_stock=80000, user="Test", reason="Spis", item=material)
    assert record["stan_przed"] == 80000
    assert LM.get_item("SUR-001")["stan"] == stock_after_count
    ZP.rozlicz_material("0012")
    assert LM.get_item("SUR-001")["stan"] == stock_after_count


def test_pending_material_survives_plan_change_but_reservation_alone_does_not_block(tmp_path):
    _write(tmp_path / "0012.json", _order(archiwum=True, zapotrzebowanie_surowce={},
            materialy_oczekujace={"ilosc": 1, "surowce": {"SUR-001": 12000}}))
    _write(tmp_path / "0013.json", _order(id="0013", wykonano=0, rezerwacje_surowce={"SUR-001": 40000}))
    _write(tmp_path / "0014.json", _order(id="0014", materialy_rozliczono_do=1))
    legacy = _order(id="0015", historia=[{"co": "wykonano -> 1"}])
    del legacy["materialy_rozliczono_do"]
    _write(tmp_path / "0015.json", legacy)
    assert pending_stock_movements("SUR-001", orders_dir=tmp_path) == [("ZW-12/26 (WM 0012)", 12000)]
    assert pending_stock_movements("SUR-002", orders_dir=tmp_path) == []


def test_unknown_plan_is_marked_not_guessed(tmp_path):
    _write(tmp_path / "0012.json", _order(brak_bom=True))
    assert pending_stock_movements("SUR-001", orders_dir=tmp_path) == [("ZW-12/26 (WM 0012)", None)]


def test_stock_allocated_to_complete_sets_alone_does_not_block_a_count(tmp_path):
    import planista_semi_progress_runtime as progress

    order = _order(wykonano=0, sledzenie_polproduktow=True, status="nowe",
                   plan_polprodukty={"P1": {"potrzeba": 2, "z_magazynu": 2}},
                   wykonano_polprodukty={"P1": 0})
    assert progress.proposed_product_completion(order)["from_semis"] == 2
    _write(tmp_path / "0012.json", order)
    assert pending_stock_movements("SUR-001", orders_dir=tmp_path) == []


def test_ready_sets_block_only_the_unsettled_remainder_for_the_planned_material(tmp_path):
    order = _order(wykonano=1, materialy_rozliczono_do=1, pozostalo=1,
                   sledzenie_polproduktow=True, status="w trakcie",
                   plan_polprodukty={"P1": {"potrzeba": 2}},
                   wykonano_polprodukty={"P1": 2})
    path = tmp_path / "0012.json"
    _write(path, order)
    assert pending_stock_movements("SUR-001", orders_dir=tmp_path) == [("ZW-12/26 (WM 0012)", 40000)]
    assert pending_stock_movements("SUR-002", orders_dir=tmp_path) == []
    assert json.loads(path.read_text(encoding="utf-8")) == order
    order["wykonano_polprodukty"]["P1"] = 1  # one operation was undone
    _write(path, order)
    assert pending_stock_movements("SUR-001", orders_dir=tmp_path) == []
