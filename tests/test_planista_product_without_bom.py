"""Zapis produktu z pustym BOM bez okna Tk."""
from types import SimpleNamespace
import gui_magazyn_bom as GMB
from planista_versions_runtime import install_planista_versions_runtime


def test_product_card_allows_empty_bom_with_version(monkeypatch, tmp_path):
    saved = []
    errors = []

    class Model:
        produkty = {}
        prd_dir = tmp_path

        def add_or_update_produkt(self, record):
            saved.append(dict(record))

    class UI:
        _product_save_identity_ok = GMB.MagazynBOM._product_save_identity_ok

        def _build_produkty(self, parent):
            pass

        def _new_produkt(self):
            pass

        def _on_pr_select(self, event=None):
            pass

        def _load_produkty(self):
            pass

    monkeypatch.setattr(GMB, "WarehouseModel", Model)
    monkeypatch.setattr(GMB, "MagazynBOM", UI)
    monkeypatch.setattr(GMB, "_msg_error", lambda *args: errors.append(args))
    install_planista_versions_runtime()
    ui = UI()
    ui.model = Model()
    ui.pr_vars = {
        key: SimpleNamespace(get=lambda v=value: v, set=lambda v: None)
        for key, value in {"symbol": "TEST", "nazwa": "Produkt bez BOM", "version": "1.0", "revision": "1"}.items()
    }
    ui.pr_photo = SimpleNamespace(
        save_with=lambda record, _id, save, _existing: (save(record), True)[1],
    )
    ui.pr_draft = SimpleNamespace(identity=None, mark_clean=lambda *_: None)
    ui._product_bom_rows = []
    ui._save_produkt()
    assert not errors
    assert len(saved) == 1
    assert saved[0]["symbol"] == "TEST"
    assert saved[0]["BOM"] == []
    assert saved[0]["version"] == "1.0"
