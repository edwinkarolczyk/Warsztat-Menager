from gui_dyspozycje_creator import _linked_order_position, _order_position_instruction


def test_only_concrete_order_positions_can_supply_fallback():
    target = {"id": "0081", "polprodukt_kod": "POL-01", "polprodukt_nazwa": "Drut ruchomy"}
    assert _linked_order_position("ogolne:polprodukt:0081:POL-01", target)
    assert _linked_order_position("ogolne:pozycja:0081", target)
    assert not _linked_order_position("ogolne:calosc:1018", target)
    assert not _linked_order_position("ogolne:inne", target)
    assert not _linked_order_position("ogolne:pozycja:0081", None)
    assert _order_position_instruction(target, {"ilosc_do_wykonania": 3}) == "Wykonaj półprodukt Drut ruchomy · 3 szt."
    assert _order_position_instruction({"compact_name": "Rama"}, {"ilosc_do_wykonania": 2}) == "Wykonaj produkt Rama · 2 szt."
