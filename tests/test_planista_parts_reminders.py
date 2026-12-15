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
        assert "PARTIE PRODUKCYJNE" not in html
        assert html.count("class='part-sheet'") == 4
        assert "PARTIA 4 / 4</b><span>125 szt. wyrobu" in html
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
            "08": [{"stan": "W kolejce", "czas": now.isoformat()}],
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
    import planista_order_parts as OP
    from planista_order_parts import cutting_parts

    monkeypatch.setattr(OP, "part_diagrams_enabled", lambda _cfg: True)

    monkeypatch.setattr(ZL, "_raw_definitions", lambda: {})
    order = _linear_order([125] * 4, 500)
    raw = ZL.material_bar_summary(order, pack_bars=False)
    assert [p["semis"]["P01"]["do_wykonania"] for p in cutting_parts(order, raw, order["partie"])] == [125] * 4
    for card in (_work_order_html(order), combined_work_orders_html([order])):
        assert card.count("PARTIA DO WYKONANIA") == 4
        assert "Surowiec — podsumowanie zlecenia" not in card
        assert "Plan cięcia sztang</h2>" not in card
        assert "Potrzeba sztang</th>" not in card
        assert card.count("Sztangi: 25 × 6000 mm") == 4
        for i in range(1, 5):
            part = re.search(fr"data-part='{i}'>(.*?)(?:data-part='|</body>)", card, re.S)[1]
            assert f"PARTIA {i} / 4</b><span>125 szt. wyrobu" in part
            assert "Potrzeba: 125<br>" in part and "class='qty-major'>125</b>" in part
            assert "Potrzeba: 500" not in part
    assert order["plan_polprodukty"]["P01"]["do_wykonania"] == 500


def test_cut_split_preserves_counts_with_stock_rounding_and_remaining_plan(monkeypatch):
    from planista_order_parts import cutting_parts

    monkeypatch.setattr(ZL, "_raw_definitions", lambda: {})
    order = _linear_order([7, 11, 7], 13.25, scope=16)
    raw = ZL.material_bar_summary(order, pack_bars=False)
    rows = cutting_parts(order, raw, order["partie"])
    assert [r["scope"] for r in rows] == [0, 9, 7]
    assert [r["semis"].get("P01", {}).get("do_wykonania", 0) for r in rows] == [0, 8, 6]
    assert "W aktualnym planie tej partii: 9 szt." in _work_order_html(order)
    no_material = dict(order, plan_polprodukty={})
    assert "Brak półproduktów" in _work_order_html(no_material)


def test_cut_split_surfaces_missing_bar_lengths_and_blocks_stale_plan(monkeypatch):
    monkeypatch.setattr(ZL, "_raw_definitions", lambda: {})
    order = _linear_order([5] * 5, 25, material_length=0)
    card = _work_order_html(order)
    assert card.count("class='qty-major'>5</b>") == 5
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
    assert ".part-sheet + .part-sheet { break-before:page; page-break-before:always; }" in card
    assert card.count("class='part-sheet'") == 2
    assert card.count("Zlecenie warsztatowe:</b> DEMO-072") == 2
    assert "PARTIA 1 / 2</b><span>90 szt. wyrobu" in card
    assert "PARTIA 2 / 2</b><span>410 szt. wyrobu" in card
    first = card.split("data-part='1'>", 1)[1].split("data-part='2'>", 1)[0]
    assert "Potrzeba: 90<br>" in first and "Potrzeba: 410<br>" not in first
    assert "Potrzeba: 410<br>" in card.split("data-part='2'>", 1)[1]


def test_full_cards_repeat_operations_and_need_400_not_800(monkeypatch):
    monkeypatch.setattr(ZL, "_raw_definitions", lambda: {})
    order = _linear_order([400, 400], 800)
    order.update(id="0052", zlec_wew="DEMO")
    order["plan_polprodukty"]["P01"].update(
        potrzeba=800, z_magazynu=0, czynnosci=["Cięcie", "Gratowanie"],
    )
    order["plan_polprodukty"]["P01"]["surowiec"]["ilosc_na_szt"] = 514
    order["zapotrzebowanie_surowce"]["SR1"]["ilosc"] = 412800
    order["braki"] = [{"kod": "SR1", "brakuje": 412800}]
    order["rezerwacje_surowce"] = {"SR1": 10}
    for card in (_work_order_html(order), combined_work_orders_html([order])):
        assert card.count("Potrzeba: 400<br>") == 2
        assert card.count("class='qty-major'>400</b>") == 2
        assert card.count("206400 mm (206.4 m)") == 2
        assert card.count("Gratowanie") == 2
        assert card.count("Wspólna</td>") == 2
        assert card.count("WM:PLANISTA:ORDER:0052:PART:1") == 1
        assert card.count("WM:PLANISTA:ORDER:0052:PART:2") == 1
        assert card.count("Całe zlecenie zamknij w WM dopiero po wykonaniu wszystkich partii.") == 2
        assert "Potrzeba: 800" not in card
        assert "412800" not in card
        assert "<svg class='cut-diagram'" not in card
        assert "Wariant 1" not in card
        assert "514 mm" in card and "516 mm / szt." in card


def test_part_stock_and_make_add_up_and_keep_non_cut_operations():
    from planista_order_parts import cutting_parts

    order = {"ilosc": 2, "partie": [1, 1], "plan_polprodukty": {
        "A": {"potrzeba": 2, "z_magazynu": 1, "do_wykonania": 1, "czynnosci": ["Spawanie"]},
    }}
    one, two = cutting_parts(order, {}, [1, 1])
    assert [row["plan"]["A"]["potrzeba"] for row in (one, two)] == [1, 1]
    assert [row["plan"]["A"]["do_wykonania"] for row in (one, two)] == [1, 0]
    assert [row["plan"]["A"]["z_magazynu"] for row in (one, two)] == [0, 1]
    assert "Spawanie" in _work_order_html(order)


def test_order_product_thumbnail_uses_active_store_and_falls_back_to_original(tmp_path):
    from PIL import Image
    from planista_product_media_runtime import order_product_preview

    root = tmp_path / "data"
    root.mkdir()
    with Image.new("RGB", (200, 100), "green") as source:
        source.save(root / "produkt.png")
        source.save(tmp_path / "outside.png")
    (root / "broken.jpg").write_text("bad", encoding="utf-8")
    record = {"zdjecie": "produkt.png", "zdjecie_miniatura": "broken.jpg"}
    assert order_product_preview(root, record, (68, 46)).size == (68, 34)
    assert order_product_preview(root, record, (500, 300), original=True).size == (200, 100)
    assert order_product_preview(root, {"zdjecie": "../outside.png"}, (68, 46)) is None
