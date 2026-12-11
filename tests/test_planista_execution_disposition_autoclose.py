"""Regression tests for automatic Planista -> execution-disposition status sync."""
import zlecenia_logika as ZL


def test_completed_full_order_targets_closed_disposition():
    assert ZL._execution_dispatch_target_status({
        "status": "zakończone", "ilosc": 10, "wykonano": 10,
    }) == "zamknieta"


def test_completed_order_with_short_quantity_does_not_close_disposition():
    assert ZL._execution_dispatch_target_status({
        "status": "zakończone", "ilosc": 10, "wykonano": 8,
    }) == "w_toku"


def test_in_progress_full_quantity_closes_stale_status():
    assert ZL._execution_dispatch_target_status({
        "status": "w trakcie", "ilosc": 10, "wykonano": 10,
    }) == "zamknieta"


def test_auto_close_uses_store_transitions_and_records_reason():
    class FakeStore:
        calls = []

        @classmethod
        def set_dyspozycja_status(cls, disp_id, status, **kwargs):
            cls.calls.append((disp_id, status, kwargs))
            return {"id": disp_id, "status": status}

    result = ZL._apply_execution_dispatch_status(
        FakeStore,
        {"id": "D-1", "status": "nowa"},
        "zamknieta",
        actor="operator",
    )

    assert result["status"] == "zamknieta"
    assert [call[1] for call in FakeStore.calls] == ["w_toku", "zamknieta"]
    assert FakeStore.calls[-1][2]["uwagi"] == "Zamknięto automatycznie ze źródła: Planista."


def test_reconcile_closes_only_related_finished_dispositions(monkeypatch):
    import dyspozycje_store as DS
    order = {"id": "974", "ilosc": 10, "wykonano": 10,
             "materialy_rozliczono_do": 0, "status": "zakończone"}
    rows = [
        {"id": "D1", "status": "w_toku", "typ_dyspozycji": "zlecenie_wykonania", "obiekt_id": "zlecenie:974"},
        {"id": "D2", "status": "nowa", "typ_dyspozycji": "magazyn", "obiekt_id": "zlecenie:974:surowiec:SUR-001"},
        {"id": "D3", "status": "nowa", "typ_dyspozycji": "magazyn", "obiekt_id": "zlecenie:9740:surowiec:SUR-001"},
        {"id": "D4", "status": "nowa", "typ_dyspozycji": "maszyna", "obiekt_id": "zlecenie:974"},
        {"id": "D5", "status": "nowa", "typ_dyspozycji": "zlecenie_wykonania", "obiekt_id": "zlecenie:974", "meta": {"poziom_wykonania": "polprodukt"}},
    ]
    monkeypatch.setattr(DS, "load_dyspozycje", lambda: rows)

    def change(did, status, **kwargs):
        row = next(item for item in rows if item["id"] == did)
        row["status"] = status
        return dict(row)

    monkeypatch.setattr(DS, "set_dyspozycja_status", change)
    assert ZL.close_finished_order_dispositions(order, autor="Edwin") == {"production": 1, "material": 1}
    assert [row["status"] for row in rows] == ["zamknieta", "zamknieta", "nowa", "nowa", "nowa"]
    assert ZL.close_finished_order_dispositions(order) == {"production": 0, "material": 0}
    assert ZL.close_finished_order_dispositions(dict(order, wykonano=9)) == {"production": 0, "material": 0}
    assert ZL.close_finished_order_dispositions(dict(order, status="anulowane")) == {"production": 0, "material": 0}
