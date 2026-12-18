import json
from copy import deepcopy

import pytest
import planista_semi_progress_runtime as PS
import zlecenia_progress as ZP


@pytest.fixture
def active_order(tmp_path, monkeypatch):
    path = tmp_path / "0001.json"
    data = {"id": "0001", "status": "nowe", "produkt": "PROD1", "ilosc": 10,
            "wykonano": 0, "plan_polprodukty": {"X": {"potrzeba": 10, "z_magazynu": 2,
                                                      "do_wykonania": 8, "czynnosci": ["Cięcie"]}}}
    monkeypatch.setattr(ZP.ZL, "_order_path", lambda _id: path)
    monkeypatch.setattr(ZP.bom, "compute_bom_for_prd", lambda *a, **k: {
        "X": {"ilosc": 10, "czynnosci": ["Cięcie"]},
    })
    monkeypatch.setattr(ZP.ZL, "_sync_execution_disposition", lambda *a, **k: None)
    monkeypatch.setattr(ZP, "_sync_material_dispositions", lambda *a, **k: None)
    return path, data


@pytest.mark.parametrize("status", ["anulowane", "zakończone", "zamknięte"])
def test_closed_orders_reject_aggregate_and_wmm_nonbatch_completion(active_order, status):
    path, data = active_order
    data["status"] = status
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="zamkniętego lub anulowanego"):
        ZP.report_wykonano("0001", 10)
    with pytest.raises(ValueError, match="zamkniętego lub anulowanego"):
        PS._complete_polprodukt_operation_unlocked("0001", "X", "Cięcie", request_marker="wmm")
    assert path.read_bytes() == before


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf")])
def test_nonfinite_finished_quantity_never_reaches_disk(active_order, bad):
    path, data = active_order
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="skończoną"):
        ZP.report_wykonano("0001", bad)
    assert path.read_bytes() == before


@pytest.mark.parametrize("progress", [dict(wykonano_polprodukty={"X": 5}),
                                      dict(postep_operacji_polproduktow={"X": {"Cięcie": 5}})])
def test_unbatched_plan_cannot_be_lowered_below_stock_plus_work(active_order, monkeypatch, progress):
    path, data = active_order
    data.update(deepcopy(progress))
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    base = ZP.semi_target_save_state(data, "X", target=10)
    replans = []
    monkeypatch.setattr(ZP, "_replan_remaining", lambda *a, **k: replans.append(True))
    with pytest.raises(ValueError, match="poniżej zgłoszonego postępu"):
        ZP.update_zlecenie("0001", semi_target_patch={"X": (base, 6)})
    assert not replans and path.read_bytes() == before
    result = ZP.update_zlecenie("0001", semi_target_patch={"X": (base, 7)})
    assert replans and result["korekty_polproduktow"] == {"X": 7.0}
