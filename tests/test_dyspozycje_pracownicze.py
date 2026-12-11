"""Regresje poleceń pracy i produktów bez BOM."""
import pytest
import dyspozycje_pracownicze as DP
import dyspozycje_store as DS
import planista_dispatch_runtime as PDR
import planista_safety_runtime as PS


def test_general_type_preserved_and_production_hidden_only_for_creation():
    assert DS.normalize_dyspozycja({"typ_dyspozycji": "zlecenie_ogolne"})["typ_dyspozycji"] == "zlecenie_ogolne"
    labels = ["Zlecenie ogólne", "Zlecenie produkcyjne", "Maszyna"]
    assert PDR.creator_type_values(labels, edit_mode=False) == ["Zlecenie ogólne", "Maszyna"]
    assert PDR.creator_type_values(labels, edit_mode=True) == labels


def test_partial_employee_task_validates_quantity():
    target = {"label": "0052 — uchwyt", "powiazanie_id": "0052", "pozostalo": 800}
    result = DP.general_task_meta(DP.GENERAL_SCOPES[0], target, "100")
    assert result["ilosc_do_wykonania"] == 100
    assert result["powiazanie_id"] == "0052"
    for value in ("801", "0", "nan", "-1"):
        with pytest.raises(ValueError):
            DP.general_task_meta(DP.GENERAL_SCOPES[0], target, value)


def test_print_excludes_closed_and_other_employee_tasks_and_escapes_text():
    a = {"przypisane_do": "Edwin", "tytul": "<cięcie>", "status": "nowa"}
    rows = [a, dict(a, status="zamknieta"), dict(a, przypisane_do="Inny"), dict(a, dla_wszystkich=True)]
    assert DP.active_employee_rows(rows, "edwin") == [a]
    html = DP.employee_cards_html([("Edwin", [a])])
    assert "&lt;cięcie&gt;" in html
    assert "A4 portrait" in html


def test_missing_bom_is_not_fully_reserved():
    ready, label = PS._reservation_state({"brak_bom": True})
    assert ready is False
    assert "BOM" in label


def test_employee_and_automatic_groups_are_disjoint():
    manual = {"typ_dyspozycji": "zlecenie_ogolne", "modul_zrodlowy": "dyspozycje", "obiekt_id": "ogolne:pozycja:0052", "przypisane_do": "Edwin", "status": "nowa"}
    auto_order = dict(manual, typ_dyspozycji="zlecenie_wykonania", modul_zrodlowy="zlecenia", obiekt_id="zlecenie:0052")
    auto_stock = dict(auto_order, typ_dyspozycji="magazyn", obiekt_id="zlecenie:0052:surowiec:SUR-1")
    auto_machine = dict(manual, typ_dyspozycji="maszyna", meta={"auto_source": "machine_cycle_review"})
    manual_machine = dict(manual, typ_dyspozycji="maszyna", modul_zrodlowy="maszyny", obiekt_id="75")
    rows = [manual, auto_order, auto_stock, auto_machine, manual_machine]
    assert [r for r in rows if DP.matches_task_group(r, "employee")] == [manual, manual_machine]
    assert [r for r in rows if DP.matches_task_group(r, "automatic")] == [auto_order, auto_stock, auto_machine]
    assert DP.active_employee_rows(rows, "Edwin") == [manual, manual_machine]
