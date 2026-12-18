import planista_stock_view as view
import zlecenia_logika as ZL


def test_forecast_does_not_deduct_planned_reservation_twice():
    orders = [
        {"ilosc": 1, "zapotrzebowanie_surowce": {"P": {"ilosc": 40}},
         "rezerwacje_surowce": {"P": 40}},
        {"ilosc": 1, "zapotrzebowanie_surowce": {"P": {"ilosc": 27}}},
    ]
    table, pending = view.project_stock({"P": {"stan": 100, "rezerwacje": 40}}, orders)
    assert table["P"] == {"stock": 100, "left": 33, "shortage": 0, "fraction": .33}
    assert not pending


def test_forecast_separates_unsettled_execution_and_other_reservations():
    orders = [
        {"ilosc": 10, "wykonano": 6, "materialy_rozliczono_do": 4,
         "zapotrzebowanie_surowce": {"P": {"ilosc": 50}},
         "rezerwacje_surowce": {"P": 25}},
        {"status": "anulowane", "ilosc": 1, "zapotrzebowanie_surowce": {"P": {"ilosc": 50}}},
    ]
    table, pending = view.project_stock({"P": {"stan": 20, "rezerwacje": 30}}, orders)
    assert table["P"]["shortage"] == 5
    assert pending


def test_bar_status_checks_whole_bars_and_infeasible_geometry(monkeypatch):
    monkeypatch.setattr(ZL, "read_magazyn", lambda: {
        "F": {"stan": 12000},
        "P": {"stan": 13000, "rezerwacje": 7000},
        "A": {"stan": 13000, "rezerwacje": 7000},
    })
    monkeypatch.setattr(ZL, "material_bar_summary", lambda _: {
        "F": {"ilosc": 7000, "jednostka": "mm", "dlugosc_sztangi_mm": 6000, "blad_ciecia": "Za długi"},
        "P": {"ilosc": 7100, "jednostka": "mm", "dlugosc_sztangi_mm": 6000, "sztangi_potrzebne": 2},
        "A": {"ilosc": 7100, "jednostka": "mm", "dlugosc_sztangi_mm": 6000, "sztangi_potrzebne": 2},
    })
    cuts = {code: {"do_wykonania": 2, "surowiec": {"kod": code, "ilosc_na_szt": 3500}} for code in ("P", "A", "F")}
    assert view.order_availability({"plan_polprodukty": cuts, "rezerwacje_surowce": {"A": 7000}}) == [
        ("F: Sprawdź rozkrój", "", None),
        ("P: Zamówić", "mm", 6000),
        ("A: Wystarczy", "mm", None),
    ]


def test_no_plan_does_not_show_green():
    assert view.order_availability({"brak_bom": True}) == [("Sprawdź plan materiałowy", "", None)]
