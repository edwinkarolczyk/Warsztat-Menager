"""Przyjęcie z telefonu powinno odświeżyć otwartą tabelę WM."""
import json
from types import SimpleNamespace

import gui_magazyn as gui
import logika_magazyn as warehouse
import magazyn_stock_adjustment as adjustment
from services.wmm_warehouse_mobile import correct_existing_material, receive_existing_material
from services import wmm_api_impl


class _Tree:
    def __init__(self):
        self.rows = {"previous": "SUR-001"}
        self.selected = "previous"
        self.scroll = .25

    def selection(self):
        return (self.selected,) if self.selected else ()

    def item(self, node, key):
        assert key == "values"
        return (self.rows[node],)

    def set(self, node, column):
        assert column == "id"
        return self.rows[node]

    def get_children(self, _parent):
        return tuple(self.rows)

    def yview(self):
        return self.scroll, .5

    def yview_moveto(self, value):
        self.scroll = value

    def selection_set(self, node):
        self.selected = node

    def focus(self, _node):
        pass


def _setup(tmp_path, monkeypatch):
    folder = tmp_path / "data" / "magazyn"
    folder.mkdir(parents=True)
    master = folder / "surowce.json"
    raw = {"id": "SUR-001", "nazwa": "Profil testowy", "typ": "surowiec", "jednostka": "mm"}
    master.write_text(json.dumps([raw]), encoding="utf-8")
    monkeypatch.setattr(warehouse, "MAGAZYN_PATH", str(folder / "magazyn.json"))
    monkeypatch.setattr(warehouse, "_surowce_path", lambda: str(master))
    monkeypatch.setattr(warehouse, "_polprodukty_path", lambda: str(folder / "polprodukty.json"))
    monkeypatch.setattr(wmm_api_impl, "_data_dir", lambda: folder.parent)
    monkeypatch.setattr(adjustment, "get_data_root", lambda: folder.parent)
    initial = {"SUR-001": {**raw, "stan": 6000, "rezerwacje": 2000}}
    warehouse.save_magazyn({"items": initial, "pozycje": initial})
    return folder


def _simulate_open_frame():
    timer = []
    shown = []
    frame = SimpleNamespace(
        tree=_Tree(), cbo_typ={}, _filter_typ=SimpleNamespace(get=lambda: "(wszystkie)"),
        winfo_viewable=lambda: True, winfo_exists=lambda: True,
        after=lambda wait, callback: timer.append((wait, callback)) or len(timer),
        after_cancel=lambda job: timer.append(("cancel", job)),
    )

    def render():
        frame.tree.rows = {f"node-{len(shown)}": "SUR-001"}
        frame.tree.selected = None
        frame.tree.scroll = 0
        shown.append(frame._items_map["SUR-001"]["stan"])

    frame._apply_filters = render
    frame._show_stock_forecast = lambda: None
    for name in ("refresh", "_poll_stock_files", "_stop_stock_refresh", "_selected_item_id"):
        setattr(frame, name, getattr(gui.MagazynFrame, name).__get__(frame))
    return frame, shown, timer


def test_manual_and_auto_refresh_use_committed_mobile_quantity(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    frame, shown, timer = _simulate_open_frame()
    frame.refresh()
    assert shown == [6000]

    # Brak migawki stanu na początku: PZ ma doliczyć do istniejących 6 m, nie do zera.
    item, event = receive_existing_material(
        wmm_api_impl, wmm_api_impl._warehouse, "SUR-001", {"qty": 3000}, "Edwin",
    )
    assert event["stan_przed"] == 6000
    assert item["stan"] == 9000
    frame.refresh()  # ten sam callback co przycisk Odśwież
    assert shown == [6000, 9000]
    assert frame._selected_item_id() == "SUR-001"
    assert frame.tree.scroll == .25

    # Sprawdzenie otwartego okna bez zapisu nie przeładowuje tabeli.
    frame._poll_stock_files()
    assert shown == [6000, 9000]
    wait, callback = timer[-1]
    assert wait == 2000
    receive_existing_material(
        wmm_api_impl, wmm_api_impl._warehouse, "SUR-001", {"qty": 3000}, "Edwin",
    )
    callback()
    assert shown == [6000, 9000, 12000]
    assert frame._selected_item_id() == "SUR-001"
    assert frame.tree.scroll == .25
    assert frame._items_map["SUR-001"]["rezerwacje"] == 2000
    assert frame._forecasts["SUR-001"]["stock"] == 12000
    correct_existing_material(
        wmm_api_impl, wmm_api_impl._warehouse, "SUR-001",
        {"stock": 8500, "expected_stock": 12000, "reason": "Spis", "request_id": "wmm-test-085"},
        "Edwin",
    )
    timer[-1][1]()
    assert shown == [6000, 9000, 12000, 8500]
    assert frame._items_map["SUR-001"]["rezerwacje"] == 2000
    frame._stop_stock_refresh(SimpleNamespace(widget=frame))
    assert timer[-1][0] == "cancel"


def test_legacy_mobile_receipt_does_not_override_newer_desktop_movement(tmp_path, monkeypatch):
    folder = _setup(tmp_path, monkeypatch)
    (folder / "stany.json").write_text(json.dumps({"SUR-001": {"stan": 9000}}), encoding="utf-8")
    (folder / "przyjecia.json").write_text(json.dumps([
        {"item_id": "SUR-001", "typ": "PZ", "source": "WMM",
         "ts": "2026-12-20T12:00:00", "stan_przed": 6000, "stan_po": 9000},
    ]), encoding="utf-8")
    assert gui._load_data()[0]["SUR-001"]["stan"] == 9000

    data = warehouse.load_magazyn(include_external=False)
    item = data["items"]["SUR-001"]
    item["stan"] = 7000
    item["historia"] = [{"op": "RW", "ts": "2026-12-20T12:30:00"}]
    warehouse.save_magazyn(data)
    assert gui._load_data()[0]["SUR-001"]["stan"] == 7000


def test_failed_shared_stock_write_does_not_leave_mobile_only_receipt(tmp_path, monkeypatch):
    folder = _setup(tmp_path, monkeypatch)

    def fail(_data):
        raise OSError("testowy błąd zapisu stanu WM")

    monkeypatch.setattr(warehouse, "save_magazyn", fail)
    import pytest
    with pytest.raises(OSError, match="testowy błąd"):
        receive_existing_material(
            wmm_api_impl, wmm_api_impl._warehouse, "SUR-001", {"qty": 3000}, "Edwin",
        )
    for name in ("stany.json", "przyjecia.json", "magazyn_history.json"):
        assert not (folder / name).exists()
    assert gui._load_data()[0]["SUR-001"]["stan"] == 6000
