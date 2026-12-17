from copy import deepcopy

import pytest

from planista_order_stage import order_stage


OPS = ["Cięcie", "Wiercenie"]


def _order(**extras):
    return {"id": "0001", "ilosc": 20, "wykonano": 0, "partie": [10, 10],
            "status": "nowe", "termin": "2026-04-17", "postep_operacji_polproduktow": {"P1": {"Cięcie": 8}},
            "plan_polprodukty": {"P1": {"nazwa": "Rurka", "potrzeba": 20, "do_wykonania": 20, "czynnosci": OPS}},
            "postep_operacji_partii": {"P1": {"plan": [[10, 10], [10, 10], OPS], "checks": {},
                                            "progress": {"1": {"Cięcie": 8}}}}, **extras}


def test_stage_labels_recorded_part_no_guessing_and_read_only():
    sample = _order(braki=[{"kod": "SR1", "brakuje": 2}],
                    historia=[{"kiedy": "2026-04-14T06:16:00", "co": "Partia 1/2: Cięcie półproduktu P1 — +8 szt."}])
    before = deepcopy(sample)
    outcome = order_stage(sample)
    assert sample == before
    assert (outcome["first"], outcome["parts"], outcome["finished"], outcome["qty"]) == (1, 2, 0, 20)
    assert "partia 1/2" in outcome["stage"]
    assert outcome["operations"][0] == ("1", "Rurka", "Cięcie", "8 / 10", "Częściowo wykonana")
    # Dalsza operacja jest możliwa tylko w zakresie już pociętych sztuk,
    # ale kolejna partia pozostaje zablokowana.
    assert outcome["operations"][2][-1] == "Czeka na wcześniejszą partię"
    assert outcome["upcoming"][0].startswith("Partia 1 · Cięcie")
    assert outcome["shortages"] == 1 and outcome["last"].day == 14


def test_legacy_partial_without_batch_id_has_warning_not_fake_next_step():
    outcome = order_stage(_order(postep_operacji_partii={}))
    assert outcome["stage"] == "Plan partii wymaga sprawdzenia"
    assert not outcome["upcoming"]
    assert any("bez przypisania" in row[2] for row in outcome["operations"])


@pytest.mark.parametrize(("status", "done", "label"), [
    ("wstrzymane", 0, "Produkcja wstrzymana"),
    ("do akceptacji", 0, "Czeka na akceptację"),
    ("zakończone", 20, "Zgłoszono wykonanie całości"),
])
def test_closed_or_paused_do_not_suggest_production_actions(status, done, label):
    result = order_stage(_order(status=status, wykonano=done))
    assert result["stage"] == label and not result["upcoming"]
