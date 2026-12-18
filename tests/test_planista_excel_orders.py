# WM-VERSION: 0.2
# Plik: tests/test_planista_excel_orders.py
# version: 1.3

from __future__ import annotations

import pytest

import planista_excel_orders as sync
from planista_excel_match import STATUS_AMBIGUOUS, STATUS_FOUND, STATUS_MISSING


def _row(
    order="659",
    code="1.327.50",
    qty=640,
    *,
    date="2026-09-14",
    process="zgrzane",
    status=STATUS_FOUND,
    source_row=4,
):
    return {
        "source_row": source_row,
        "nr_zlec": str(order),
        "excel_oznaczenie": code,
        "produkt": f"{code} Produkt testowy",
        "ilosc": float(qty),
        "data_wysylki": date,
        "proces": process,
        "match_status": status,
        "wm_symbol": code if status == STATUS_FOUND else "",
        "wm_nazwa": "Produkt testowy" if status == STATUS_FOUND else "",
        "excel_change_fields": [],
    }


def _payload(rows, removed=None):
    return {
        "source_path": "C:/plan/Plan Produkcji 2026.xlsx",
        "source_name": "Plan Produkcji 2026.xlsx",
        "sheet": "PLAN 2026",
        "source_sha256": "abc123",
        "rows": [dict(row) for row in rows],
        "removed_rows": [dict(row) for row in (removed or [])],
    }


def _imported_order(
    order_id="000101",
    external="659",
    code="1.327.50",
    qty=640,
    *,
    date="2026-09-14",
    process="zgrzane",
    status="nowe",
):
    return {
        "id": order_id,
        "produkt": code,
        "ilosc": float(qty),
        "wykonano": 0.0,
        "status": status,
        "termin": date,
        "zlec_wew": str(external),
        "planista_excel": {
            "schema": 1,
            "typ": "plan_excel",
            "nr_zlec": str(external),
            "wm_symbol": code,
            "proces": process,
            "identity": f"{str(external).casefold()}|{code.casefold()}",
        },
    }


def test_two_different_products_under_same_external_order_are_two_creates():
    rows = [
        _row(code="1.327.50", qty=640),
        _row(code="1.620.165", qty=84, source_row=5),
    ]

    plan = sync.build_order_sync_plan(_payload(rows), orders=[])

    assert [item["action"] for item in plan["items"]] == [
        sync.ACTION_CREATE,
        sync.ACTION_CREATE,
    ]
    assert plan["items"][0]["identity"] != plan["items"][1]["identity"]


def test_duplicate_same_product_under_same_external_order_requires_decision():
    rows = [
        _row(qty=100, source_row=4),
        _row(qty=200, source_row=5),
    ]

    plan = sync.build_order_sync_plan(_payload(rows), orders=[])

    assert len(plan["items"]) == 2
    assert all(item["action"] == sync.ACTION_CONFLICT for item in plan["items"])
    assert plan["items"][0]["identity"] != plan["items"][1]["identity"]
    assert plan["items"][0]["identity"].endswith("|wiersz:4")
    assert plan["items"][1]["identity"].endswith("|wiersz:5")
    assert plan["can_write"] is False


def test_explicit_duplicate_conflict_can_create_separate_order(monkeypatch):
    rows = [
        _row(qty=100, source_row=4),
        _row(qty=200, source_row=5),
    ]
    payload = _payload(rows)
    plan = sync.build_order_sync_plan(payload, orders=[])
    item = plan["items"][0]

    created = []

    monkeypatch.setattr(sync.ZL, "list_zlecenia", lambda: [])
    monkeypatch.setattr(
        sync.ZL,
        "create_zlecenie",
        lambda product, qty, **kwargs: (
            created.append((product, qty, kwargs))
            or {"id": "000901", "produkt": product},
            [],
        ),
    )

    result = sync.resolve_conflict_create(payload, item, autor="test")

    assert result["written"] == 1
    assert created[0][0] == "1.327.50"
    assert created[0][1] == 100
    assert created[0][2]["zlec_wew"] == "659"
    assert created[0][2]["excel_provenance"]["identity"].endswith("|wiersz:4")


def test_explicit_duplicate_conflict_can_link_existing_order(monkeypatch):
    rows = [
        _row(qty=100, source_row=4),
        _row(qty=200, source_row=5),
    ]
    payload = _payload(rows)
    plan = sync.build_order_sync_plan(payload, orders=[])
    item = plan["items"][1]
    existing = {
        "id": "000902",
        "produkt": "1.327.50",
        "ilosc": 200.0,
        "status": "nowe",
        "termin": "2026-09-14",
        "zlec_wew": "659",
    }
    provenance = []

    monkeypatch.setattr(sync.ZL, "list_zlecenia", lambda: [existing])
    monkeypatch.setattr(
        sync.ZL,
        "update_zlecenie",
        lambda order_id, **kwargs: provenance.append((order_id, kwargs["excel_provenance"], kwargs["kto"])) or {},
    )

    result = sync.resolve_conflict_link(payload, item, "000902", autor="test")

    assert result["status"] == "ok"
    assert result["order_id"] == "000902"
    assert provenance[0][1]["identity"].endswith("|wiersz:5")


def test_duplicate_conflict_can_link_legacy_imported_order(monkeypatch):
    rows = [
        _row(qty=100, source_row=4),
        _row(qty=200, source_row=5),
    ]
    payload = _payload(rows)
    plan = sync.build_order_sync_plan(payload, orders=[])
    item = plan["items"][0]
    legacy = _imported_order(order_id="000903", qty=100)

    candidates = sync.conflict_link_candidates(item, orders=[legacy])
    assert [order["id"] for order in candidates] == ["000903"]

    provenance = []
    monkeypatch.setattr(sync.ZL, "list_zlecenia", lambda: [legacy])
    monkeypatch.setattr(
        sync.ZL,
        "update_zlecenie",
        lambda order_id, **kwargs: provenance.append((order_id, kwargs["excel_provenance"], kwargs["kto"])) or {},
    )

    result = sync.resolve_conflict_link(payload, item, "000903", autor="test")

    assert result["status"] == "ok"
    assert provenance[0][1]["identity"].endswith("|wiersz:4")


def test_same_imported_line_is_idempotent_and_source_row_is_not_identity():
    existing = _imported_order()
    row = _row(source_row=999)

    plan = sync.build_order_sync_plan(_payload([row]), orders=[existing])

    item = plan["items"][0]
    assert item["action"] == sync.ACTION_NONE
    assert item["order_id"] == "000101"
    assert item["identity"] == "659|1.327.50"
    assert plan["can_write"] is False


def test_quantity_date_and_process_change_update_same_imported_order():
    existing = _imported_order()
    row = _row(qty=700, date="2026-09-18", process="malowane")

    plan = sync.build_order_sync_plan(_payload([row]), orders=[existing])

    item = plan["items"][0]
    assert item["action"] == sync.ACTION_UPDATE
    assert item["order_id"] == "000101"
    assert item["changes"] == ["Ilość", "Data wysyłki", "Proces"]


def test_missing_and_ambiguous_products_never_auto_create():
    rows = [
        _row(status=STATUS_MISSING),
        _row(code="5.300.600", status=STATUS_AMBIGUOUS, source_row=5),
    ]

    plan = sync.build_order_sync_plan(_payload(rows), orders=[])

    assert all(item["action"] == sync.ACTION_SKIP for item in plan["items"])
    assert plan["can_write"] is False


def test_started_or_completed_order_is_protected_from_excel_overwrite():
    for status in ("w trakcie", "wstrzymane", "zakończone"):
        existing = _imported_order(status=status)
        plan = sync.build_order_sync_plan(_payload([_row(qty=700)]), orders=[existing])
        assert plan["items"][0]["action"] == sync.ACTION_PROTECTED


def test_product_replacement_is_conflict_not_silent_create():
    existing = _imported_order(code="1.327.50")
    row = _row(code="1.620.165")
    row["excel_change_fields"] = ["Produkt"]

    plan = sync.build_order_sync_plan(_payload([row]), orders=[existing])

    item = plan["items"][0]
    assert item["action"] == sync.ACTION_CONFLICT
    assert item["changes"] == ["Produkt"]


def test_manual_order_with_same_business_key_blocks_duplicate_creation():
    manual = {
        "id": "000050",
        "produkt": "1.327.50",
        "ilosc": 640.0,
        "status": "nowe",
        "termin": "2026-09-14",
        "zlec_wew": "659",
    }

    plan = sync.build_order_sync_plan(_payload([_row()]), orders=[manual])

    assert plan["items"][0]["action"] == sync.ACTION_CONFLICT
    assert plan["items"][0]["order_id"] == "000050"


def test_removed_excel_row_never_deletes_order_automatically():
    existing = _imported_order()
    removed = _row()
    removed["excel_change_status"] = "Usunięta pozycja"

    plan = sync.build_order_sync_plan(_payload([], removed=[removed]), orders=[existing])

    item = plan["items"][0]
    assert item["action"] == sync.ACTION_REMOVED
    assert item["order_id"] == "000101"
    assert plan["can_write"] is False


def test_apply_requires_explicit_approval_and_writes_provenance(monkeypatch):
    payload = _payload([_row()])
    plan = sync.build_order_sync_plan(payload, orders=[])

    with pytest.raises(sync.ExcelOrderSyncError):
        sync.apply_order_sync(payload, plan, approved_identities=set())

    created = []

    def fake_create(product, qty, **kwargs):
        created.append((product, qty, kwargs))
        return {"id": "000777", "produkt": product}, []

    monkeypatch.setattr(sync.ZL, "list_zlecenia", lambda: [])
    monkeypatch.setattr(sync.ZL, "create_zlecenie", fake_create)

    result = sync.apply_order_sync(
        payload,
        plan,
        approved_identities={plan["items"][0]["identity"]},
        autor="test",
    )

    assert result["written"] == 1
    assert created[0][0] == "1.327.50"
    assert created[0][2]["zlec_wew"] == "659"
    assert created[0][2]["termin"] == "2026-09-14"
    assert created[0][2]["excel_provenance"]["nr_zlec"] == "659"
    assert created[0][2]["excel_provenance"]["wm_symbol"] == "1.327.50"
    assert "source_row" not in created[0][2]["excel_provenance"]


def test_apply_rechecks_duplicate_before_create(monkeypatch):
    payload = _payload([_row()])
    plan = sync.build_order_sync_plan(payload, orders=[])
    existing = _imported_order()

    monkeypatch.setattr(sync.ZL, "list_zlecenia", lambda: [existing])
    monkeypatch.setattr(
        sync.ZL,
        "create_zlecenie",
        lambda *args, **kwargs: pytest.fail("create must not run"),
    )

    with pytest.raises(sync.ExcelOrderSyncError):
        sync.apply_order_sync(
            payload,
            plan,
            approved_identities={plan["items"][0]["identity"]},
        )


def test_apply_rechecks_protected_status_before_update(monkeypatch):
    existing = _imported_order(status="nowe")
    payload = _payload([_row(qty=700)])
    plan = sync.build_order_sync_plan(payload, orders=[existing])
    protected_now = _imported_order(status="w trakcie")

    monkeypatch.setattr(sync.ZL, "list_zlecenia", lambda: [protected_now])
    monkeypatch.setattr(sync.ZL, "update_zlecenie", lambda *args, **kwargs: pytest.fail("update must not run"))

    with pytest.raises(sync.ExcelOrderSyncError):
        sync.apply_order_sync(
            payload,
            plan,
            approved_identities={plan["items"][0]["identity"]},
        )


def test_1900_excel_date_is_a_non_resolvable_import_conflict():
    row = _row(date="")
    payload = _payload([row])
    payload["import_diagnostics"] = {
        "row_warnings": [{
            "source_row": 4,
            "reasons": [
                "Data wysyłki z wiersza 4 wskazuje rok 1900 lub wcześniejszy; "
                "wartość odrzucono i wymaga ręcznej korekty w Excelu."
            ],
        }]
    }

    plan = sync.build_order_sync_plan(payload, orders=[])

    item = plan["items"][0]
    assert item["action"] == sync.ACTION_CONFLICT
    assert "Konflikt daty w Excelu" in item["reason"]
    assert plan["can_write"] is False
    with pytest.raises(sync.ExcelOrderSyncError, match="błędną datą Excel"):
        sync.resolve_conflict_create(payload, item)
    with pytest.raises(sync.ExcelOrderSyncError, match="błędną datą Excel"):
        sync.resolve_conflict_link(payload, item, "000999")


def test_transaction_writes_excel_source_once_and_keeps_wmm_progress(tmp_path, monkeypatch):
    import zlecenia_progress as progress

    path = tmp_path / "0042.json"
    existing = {"id": "0042", "produkt": "1.327.50", "status": "w trakcie", "ilosc": 10,
                "wykonano": 1, "postep_operacji_polproduktow": {"SUR": {"Cięcie": 8}},
                "termin": "2026-12-21", "historia": [{"co": "operacja z WMM"}]}
    write = sync.ZL._write_json
    write(path, existing)
    calls = []

    def spy(target, data):
        if target == path:
            calls.append(target)
        return write(target, data)

    monkeypatch.setattr(sync.ZL, "_order_path", lambda _id: path)
    monkeypatch.setattr(sync.ZL, "_write_json", spy)
    monkeypatch.setattr(sync.ZL, "_sync_execution_disposition", lambda *a, **k: None)
    monkeypatch.setattr(progress, "_sync_material_dispositions", lambda *a, **k: None)
    meta = {"nr_zlec": "42", "wm_symbol": "1.327.50"}
    progress.update_zlecenie("0042", termin="2026-12-22",
                             expected_fields={"termin": "2026-12-21"}, excel_provenance=meta)
    assert calls == [path]
    actual = sync.ZL._read_json(path)
    assert actual["wykonano"] == 1
    assert actual["postep_operacji_polproduktow"] == existing["postep_operacji_polproduktow"]
    assert actual["planista_excel"] == meta and actual["termin"] == "2026-12-22"
    assert actual["historia"][0] == existing["historia"][0]
