from datetime import datetime, timedelta, timezone

import pytest

import gui_panel
import login_summary_runtime
import zlecenia_logika as ZL
import zlecenia_progress as ZP
from __version__ import get_version
from gui_planista import _work_order_html
from planista_batch_print_runtime import combined_work_orders_html
from planista_order_parts import parse_parts, split_evenly
from planista_print_history import PRINT_CHANGED, PRINT_SENT, order_print_fingerprint, print_status
from planista_reminders import DEFAULTS, collect_reminders


def test_equal_and_manual_parts():
    assert split_evenly(500, 4) == [125] * 4
    assert split_evenly(25, 5) == [5] * 5
    assert split_evenly(26, 5) == [6, 5, 5, 5, 5]
    assert parse_parts(500, "120; 130; 120; 130") == [120, 130, 120, 130]
    assert parse_parts(500, "") == []
    for bad in ("120; 120", "0; 500", "250,5; 249,5", "500", "250; 250;"):
        with pytest.raises(ValueError):
            parse_parts(500, bad)
    with pytest.raises(ValueError):
        split_evenly(4, 5)


def test_save_parts_preserves_order_totals_and_stock(monkeypatch, tmp_path):
    target = tmp_path / "0072.json"
    initial = {"id": "0072", "ilosc": 500, "wykonano": 6, "rezerwacje_surowce": {"P": 10}}
    ZL._write_json(target, initial)
    monkeypatch.setattr(ZL, "_order_path", lambda _id: target)
    monkeypatch.setattr(ZL, "_sync_execution_disposition", lambda *_a, **_kw: None)
    monkeypatch.setattr(ZP, "_sync_material_dispositions", lambda *_a, **_kw: None)

    def unexpected(*_a, **_kw):
        pytest.fail("Podział nie może uruchomić przeliczania ani korekty Magazynu.")

    monkeypatch.setattr(ZP, "_replan_remaining", unexpected)
    monkeypatch.setattr(ZP, "_credit_new_surplus", unexpected)
    with pytest.raises(ValueError):
        ZP.update_zlecenie("0072", ilosc=600, partie=[125] * 4)
    assert ZL._read_json(target) == initial
    saved = ZP.update_zlecenie("0072", partie=[125] * 4)
    assert saved["partie"] == [125] * 4
    assert saved["rezerwacje_surowce"] == initial["rezerwacje_surowce"]
    assert saved["id"] == "0072"
    assert saved["wykonano"] == 6
    assert ZL._read_json(target) == saved
    assert "partie" not in ZP.update_zlecenie("0072", partie=[])


def test_print_has_numbered_part_cards_and_no_stale_quantities():
    legacy = {"id": "0072", "ilosc": 500}
    planned = dict(legacy, partie=[125] * 4)
    ev = {"stan": PRINT_SENT, "wersja": order_print_fingerprint(legacy)}
    registry = {"orders": {"0072": [ev]}}
    assert print_status(dict(legacy, partie=[]), registry) == PRINT_SENT
    assert print_status(planned, registry) == PRINT_CHANGED
    for html in (_work_order_html(planned), combined_work_orders_html([planned])):
        assert "PARTIE PRODUKCYJNE: 4 · RAZEM 500 szt." in html
        assert html.count("<div class='part-card'>") == 4
        assert "Partia 4/4 · <b>125 szt.</b>" in html
    assert "Partie wymagają korekty" in _work_order_html(dict(planned, ilosc=600))
    assert "Partia 4/4" not in _work_order_html(dict(planned, ilosc=600))


def test_login_alerts_distinguish_new_stale_and_sent():
    now = datetime.now(timezone.utc)
    local_day = now.astimezone().date().isoformat()
    created = (now - timedelta(hours=25)).isoformat()
    sent_at = (now - timedelta(hours=3)).isoformat()
    base = {"produkt": "Profil", "ilosc": 25, "utworzono": created, "termin": local_day}
    sent = dict(base, id="01")
    stale = dict(base, id="02", partie=[5] * 5)
    error = dict(base, id="03")
    registry = {
        "legacy_ids": ["09"],
        "orders": {
            "01": [{"stan": PRINT_SENT, "wersja": order_print_fingerprint(sent), "czas": sent_at}],
            "02": [{"stan": PRINT_SENT, "wersja": order_print_fingerprint(dict(base, id="02")), "czas": sent_at}],
            "03": [{"stan": "Błąd"}],
            "08": [{"stan": "W kolejce"}],
        },
    }
    orders = [sent, stale, error, dict(base, id="04"),
              dict(base, id="05", archiwum=True), dict(base, id="06", wykonano=25),
              dict(base, id="07", utworzono=now.isoformat()),
              dict(base, id="08"), dict(base, id="09"),
              dict(base, id="10", status="anulowane")]
    results = {row["id"]: row["text"] for row in collect_reminders(orders, registry, DEFAULTS, now=now)}
    assert set(results) == {"01", "02", "03", "04"}
    for key, fragment in {"01": "od wysłania do druku 3 h", "02": "wyślij aktualną kartę",
                           "03": "błąd wysłania", "04": "nie wysłano do druku od 1 d 1 h"}.items():
        assert fragment in results[key]
    assert login_summary_runtime._should_show_summary({
        "previous": now, "planista_reminders": [results["04"]],
    })
    assert collect_reminders(orders, registry, dict.fromkeys(DEFAULTS, 0), now=now) == []


def test_version_read_through_panel_matches_package():
    assert gui_panel._get_app_version() == gui_panel.APP_VERSION == get_version()


def _linear_order(parts, amount, *, material_length=6000, scope=None):
    order = {
        "id": "LOT-1",
        "produkt": "Produkt testowy",
        "ilosc": sum(parts),
        "partie": parts,
        "rzaz_mm": 2,
        "plan_polprodukty": {
            "P01": {
                "nazwa": "Profil docinany",
                "do_wykonania": amount,
                "surowiec": {"kod": "SR1", "jednostka": "mm", "ilosc_na_szt": 1000},
            },
        },
        "zapotrzebowanie_surowce": {
            "SR1": {
                "nazwa": "Profil",
                "jednostka": "mm",
                "ilosc": 1002 * amount,
                "dlugosc_sztangi_mm": material_length,
            },
        },
    }
    if scope is not None:
        order["pozostalo"] = scope
    return order


def test_cut_pieces_and_plans_are_separate_for_each_part(monkeypatch):
    import re
    from planista_order_parts import cutting_parts

    monkeypatch.setattr(ZL, "_raw_definitions", lambda: {})
    order = _linear_order([125] * 4, 500)
    raw = ZL.material_bar_summary(order, pack_bars=False)
    assert [p["semis"]["P01"]["do_wykonania"] for p in cutting_parts(order, raw, order["partie"])] == [125] * 4
    for card in (_work_order_html(order), combined_work_orders_html([order])):
        assert "Cięcie według partii" in card
        assert "Surowiec — podsumowanie zlecenia" in card
        assert "Plan cięcia sztang</h2>" not in card
        assert "Potrzeba sztang</th>" not in card
        assert card.count("Sztangi: 25 × 6000 mm") == 4
        for i in range(1, 5):
            part = re.search(fr"data-part='{i}'>(.*?)(?:data-part='|</body>)", card, re.S)[1]
            assert f"Partia {i}/4 · 125 szt. wyrobu" in part
            assert "<td><b>125 szt.</b></td>" in part
            assert "<td><b>500 szt.</b></td>" not in part
    assert order["plan_polprodukty"]["P01"]["do_wykonania"] == 500


def test_cut_split_preserves_counts_with_stock_rounding_and_remaining_plan(monkeypatch):
    from planista_order_parts import cutting_parts

    monkeypatch.setattr(ZL, "_raw_definitions", lambda: {})
    order = _linear_order([7, 11, 7], 13.25, scope=16)
    raw = ZL.material_bar_summary(order, pack_bars=False)
    rows = cutting_parts(order, raw, order["partie"])
    assert [r["scope"] for r in rows] == [0, 9, 7]
    assert [r["semis"].get("P01", {}).get("do_wykonania", 0) for r in rows] == [0, 8, 6]
    assert "w aktualnym planie: 9 szt." in _work_order_html(order)
    no_material = dict(order, plan_polprodukty={})
    assert "Brak odcinków w zapisanym planie tej partii." in _work_order_html(no_material)


def test_cut_split_surfaces_missing_bar_lengths_and_blocks_stale_plan(monkeypatch):
    monkeypatch.setattr(ZL, "_raw_definitions", lambda: {})
    order = _linear_order([5] * 5, 25, material_length=0)
    card = _work_order_html(order)
    assert card.count("<td><b>5 szt.</b></td>") == 5
    assert "Brak standardowej długości sztangi" in card
    stale = _work_order_html(dict(order, ilosc=26))
    assert "Plan cięcia wstrzymany do korekty partii." in stale
    assert "data-part=" not in stale
    assert "Sztangi:" not in stale
    not_split = dict(order, partie=[])
    assert "Surowiec do pobrania i cięcia" in _work_order_html(not_split)


def test_screenshot_case_has_planned_90_and_410_on_separate_sheets(monkeypatch):
    from planista_order_parts import part_quantities, saved_parts

    monkeypatch.setattr(ZL, "_raw_definitions", lambda: {})
    order = _linear_order([90, 410], 500)
    parts = saved_parts(order)
    assert parts == [90, 410]
    assert part_quantities(order, 500, parts) == [90, 410]
    assert saved_parts(dict(order, ilosc=501)) == []
    card = combined_work_orders_html([dict(order, id="DEMO-072")])
    assert ".part-sheet { break-before:page; page-break-before:always; }" in card
    assert card.count("class='part-cut part-sheet'") == 2
    assert card.count("Zlecenie DEMO-072</b>") == 2
    assert "PARTIA 1 / 2</b><span>90 szt. wyrobu" in card
    assert "PARTIA 2 / 2</b><span>410 szt. wyrobu" in card
    first = card.split("data-part='1'>", 1)[1].split("data-part='2'>", 1)[0]
    assert "<td><b>90 szt.</b></td>" in first and "<td><b>410 szt.</b></td>" not in first
    assert "<td><b>410 szt.</b></td>" in card.split("data-part='2'>", 1)[1]
