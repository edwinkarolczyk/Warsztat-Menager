from datetime import date

import pytest

import planista_production_timing as timing
import zlecenia_logika as ZL
import zlecenia_progress as ZP


def stamp(day, hour=8):
    return f"2026-04-{day:02d}T{hour:02d}:00:00"


def order(**kwargs):
    return {**{"id": "0001", "produkt": "R1", "version": "2.0", "ilosc": 20,
               "wykonano": 20, "status": "zakończone", "utworzono": stamp(1),
               "historia": [{"kiedy": stamp(8, 12), "co": "wykonano -> 20 (bez rozliczenia materiału)"}]},
            **kwargs}


def test_timeline_uses_sent_not_pending_and_keeps_print_separate():
    row = order(production_started_at=stamp(6))
    items = timing.milestones(row, [{"czas": stamp(1), "stan": "W kolejce"},
                                    {"czas": stamp(2), "stan": "Wysłano"},
                                    {"czas": stamp(3), "stan": "Wysłano"}])
    actual = dict(items)
    assert actual["Utworzono"].day == 1
    assert actual["Pierwsze wysłanie do druku"].day == 2
    assert actual["Ostatnie wysłanie do druku"].day == 3
    assert actual["Rozpoczęto produkcję"].day == 6
    assert actual["Zgłoszono wykonanie całości"].day == 8
    assert timing.finished_time(order(wykonano=1)) is None


def test_product_statistics_and_recommendations_do_not_mix_versions_or_estimates():
    good = order(production_started_at=stamp(6))
    mixed_codes = [good, order(produkt="OTHER", production_started_at=stamp(6)),
                   order(version="1.0", production_started_at=stamp(6)), order(version=None),
                   order(status="anulowane", production_started_at=stamp(6))]
    approx = order(historia=[{"kiedy": stamp(3), "co": "Partia 1/2: Cięcie półproduktu P — +10 szt."},
                            {"kiedy": stamp(8), "co": "wykonano -> 20"}])
    records = timing.samples([*mixed_codes, approx, order(), order(
        production_start_after_progress=True, production_started_at=stamp(6), historia=approx["historia"],
    )], "R1", "2.0")
    assert timing.product_statistics(records) == [(20.0, True, 1, 1, 3), (20.0, False, 2, 2, 2)]
    assert "1/3" in timing.recommendation(records, 20, "16-04-26")
    due = timing.recommendation(records + records[:1] * 2, 20, "2026-04-18", today=date(2026, 4, 1))
    assert "14.04.2026" in due and "1 dzień + 2 dni" in due and "3 zleceń" in due
    assert "0/3" in timing.recommendation(records * 3, 100, "2026-04-18")


def test_declared_start_is_saved_once_and_changes_status_without_changing_quantity(tmp_path, monkeypatch):
    monkeypatch.setattr(ZL, "_data_dir", lambda: tmp_path)
    path = tmp_path / "zlecenia" / "0001.json"
    ZL._write_json(path, order(status="nowe", wykonano=0, historia=[], termin="2027-01-15"))
    first = timing.mark_start("0001", who="Edwin")
    second = timing.mark_start("0001", who="Kolega")
    assert first == second and len(second["historia"]) == 1
    assert second["historia"][0]["kto"] == "Edwin"
    assert second["status"] == "w trakcie" and second["wykonano"] == 0
    assert second["termin"] == "2027-01-15"
    assert not timing.can_start(second)
    from planista_order_version import change_block
    assert "Produkcja już ruszyła" in change_block(second)


@pytest.mark.parametrize("status", ["wstrzymane", "anulowane", "do akceptacji", "zakończone"])
def test_cannot_start_closed_or_paused_order(status):
    with pytest.raises(ValueError, match="nie można"):
        timing.mark_start_unlocked(order(status=status, wykonano=0), None, who="E")


def test_wm_reports_end_only_after_reaching_quantity(tmp_path, monkeypatch):
    monkeypatch.setattr(ZL, "_data_dir", lambda: tmp_path)
    monkeypatch.setattr(ZL, "_sync_execution_disposition", lambda *_args, **_kw: None)
    path = tmp_path / "zlecenia" / "0001.json"
    ZL._write_json(path, order(status="nowe", wykonano=0, historia=[]))
    started = timing.mark_start("0001", who="Edwin")
    assert "production_finished_at" not in ZP.report_wykonano("0001", 19)
    final = ZP.report_wykonano("0001", 20)
    assert final["status"] == "zakończone" and timing.finished_time(final)
    assert final["production_started_at"] == started["production_started_at"]
    assert ZL._read_json(path)["production_finished_at"] == final["production_finished_at"]


def test_mobile_start_checks_revision_and_does_not_duplicate_on_replay(tmp_path, monkeypatch):
    from services import wmm_api as impl
    from types import SimpleNamespace
    monkeypatch.setattr(ZL, "_data_dir", lambda: tmp_path)
    path = tmp_path / "zlecenia" / "0001.json"
    initial = order(status="nowe", wykonano=0, historia=[])
    ZL._write_json(path, initial)
    responses, cache = [], {}

    def idempotent(key, _path, perform, fingerprint):
        cache_key = (key, fingerprint)
        if cache_key in cache:
            return True, cache[cache_key]
        cache[cache_key] = perform()
        return False, cache[cache_key]

    monkeypatch.setattr(impl, "_run_idempotent", idempotent)

    def send(key, revision, allowed=True):
        handler = SimpleNamespace(
            path="/api/v1/planista/orders/0001/start",
            _read_json=lambda: {"base_revision": revision}, _require_pairing_key=lambda: allowed,
            _author=lambda: "WMM Edwin", _request_id=lambda: key,
            _send=lambda code, body: responses.append((code, body)),
        )
        impl._WmmHandler.do_POST(handler)

    base = impl._wmm_revision(initial)
    send("unauthorized", base, allowed=False)
    assert responses == [] and ZL._read_json(path) == initial
    send("outdated", "stale")
    assert responses[-1][0] == 409
    send("start", base)
    status, payload = responses[-1]
    result = payload["item"]
    assert status == 200 and result["production_started_at"]
    assert result["production_start_supported"] is True and result["production_can_start"] is False
    assert result["wmm_revision"] != base
    send("start", base)
    assert responses[-1][1]["replayed"]
    assert len(ZL._read_json(path)["historia"]) == 1


def test_first_partial_cut_changes_status_without_claiming_a_start_time(tmp_path, monkeypatch):
    import planista_semi_progress_runtime as PS

    monkeypatch.setattr(ZL, "_data_dir", lambda: tmp_path)
    target = {"P1": {"nazwa": "Rama", "potrzeba": 200, "czynnosci": ["Cięcie", "Wiercenie"]}}
    monkeypatch.setattr(PS, "_full_semi_targets", lambda _order: target)
    monkeypatch.setattr(PS, "_preview_stock_baseline", lambda *_args: {})
    path = ZL._order_path("0001")
    initial = {"id": "0001", "status": "nowe", "ilosc": 200, "wykonano": 0, "termin": "2027-01-15"}
    ZL._write_json(path, initial)
    assert PS.report_polprodukt_operation("0001", "P1", "Cięcie", 0)["status"] == "nowe"
    result = PS.report_polprodukt_operation("0001", "P1", "Cięcie", 100, kto="Edwin")
    assert result == ZL._read_json(path)
    assert result["status"] == "w trakcie" and result["wykonano"] == 0
    assert result["termin"] == initial["termin"] and "production_started_at" not in result
    assert timing.first_progress(result) is not None
    again = PS.report_polprodukt_operation("0001", "P1", "Cięcie", 100, kto="Edwin")
    assert again["historia"] == result["historia"]

    for protected in ("wstrzymane", "do akceptacji", "anulowane", "zakończone"):
        item = {**initial, "status": protected, "postep_operacji_polproduktow": {"P1": {"Cięcie": 100}}}
        assert timing.production_status(item) == protected
        timing.advance_on_operation(item, who="Edwin", when="2026-12-18T07:00:00")
        assert item["status"] == protected and "historia" not in item



def test_suggestion_excludes_statutory_holidays_and_local_revisions():
    baseline = order(historia=[], production_started_at="2026-11-02T08:00:00+01:00",
                     production_finished_at="2026-11-09T14:00:00+01:00")
    revised = order(**{**baseline, "rewizja_planu": 2, "lokalny_sklad": {"NOWY": {}}})
    assert timing.samples([revised] * 3, "R1", "2.0") == []
    rows = timing.samples([baseline] * 3 + [revised], "R1", "2.0")
    assert timing.suggested_start(rows, 20, "2026-12-29") == (date(2026, 12, 16), 5, 3)
    assert timing._weekday_span(date(2026, 12, 23), date(2026, 12, 29)) == 2
    assert timing._subtract_weekdays(date(2026, 12, 24), 1) == date(2026, 12, 22)
