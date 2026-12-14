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
