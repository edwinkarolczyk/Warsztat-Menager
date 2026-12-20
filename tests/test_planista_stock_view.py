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


def test_order_card_shows_own_reservation_and_shortage_in_metres(monkeypatch):
    inventory = {"SUR-01": {"nazwa": "Profil 40×20", "stan": 18000,
                             "rezerwacje": 14000, "jednostka": "mm"}}
    monkeypatch.setattr(ZL, "read_magazyn", lambda: inventory)
    monkeypatch.setattr(ZL, "material_bar_summary", lambda _: {
        "SUR-01": {"ilosc": 9000, "jednostka": "mm",
                   "dlugosc_sztangi_mm": 6000, "sztangi_potrzebne": 2},
    })
    order = {"plan_polprodukty": {"P": {"do_wykonania": 2,
                                        "surowiec": {"kod": "SUR-01", "ilosc_na_szt": 4500}}},
             "rezerwacje_surowce": {"SUR-01": 6000}, "zlec_wew": "ZW-025/26"}
    before = repr((order, inventory))
    rows = view.order_material_rows(order)
    assert view.order_material_cell_values(rows[0]) == ("Profil 40×20 · SUR-01", "6 m", "Brakuje 6 m")
    assert view.order_availability(order, material_rows=rows) == [("SUR-01: Zamówić", "mm", 6000)]
    inventory["SUR-01"]["stan"] += 6000
    assert view.order_material_cell_values(view.order_material_rows(order)[0])[-1] == "Wystarczy"
    inventory["SUR-01"]["stan"] -= 6000
    assert repr((order, inventory)) == before


def test_order_card_does_not_confuse_pieces_with_length_or_unknown_units(monkeypatch):
    monkeypatch.setattr(ZL, "read_magazyn", lambda: {
        "K": {"nazwa": "Kołek", "stan": 5, "rezerwacje": 2, "jednostka": "szt."},
        "R": {"nazwa": "Rura", "stan": 12, "rezerwacje": 5, "jednostka": "mb"},
    })
    monkeypatch.setattr(ZL, "material_bar_summary", lambda _: {
        "K": {"ilosc": 5, "jednostka": "szt."},
        "R": {"ilosc": 5000, "jednostka": "mm"},
    })
    rows = view.order_material_rows({"plan_polprodukty": {"P": {}},
                                     "rezerwacje_surowce": {"K": 2, "R": 5}})
    assert [view.order_material_cell_values(row) for row in rows] == [
        ("Kołek · K", "2 szt.", "Wystarczy"),
        ("Rura · R", "—", "Sprawdź jednostkę"),
    ]
