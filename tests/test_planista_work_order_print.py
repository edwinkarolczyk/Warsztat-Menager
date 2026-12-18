# WM-VERSION: 0.1

from pathlib import Path

from gui_planista import _work_order_html, _work_order_output_path
from zlecenia_logika import _bars_for_cuts


def _sample_order():
    return {
        "id": "000123",
        "zlec_wew": "ZW-77",
        "produkt": "PRD-01",
        "ilosc": 10,
        "wykonano": 2,
        "termin": "2026-09-30",
        "version": "3",
        "rzaz_mm": 2,
        "zezwol_nadprodukcja": True,
        "uwagi": "Kontrola wymiaru po pierwszej sztuce.",
        "plan_polprodukty": {
            "PP-01": {
                "nazwa": "Rama",
                "potrzeba": 10,
                "z_magazynu": 2,
                "do_wykonania": 8,
                "czynnosci": ["Cięcie", "Wiercenie"],
                "surowiec": {
                    "kod": "R40x40",
                    "nazwa": "Profil 40x40",
                    "ilosc_na_szt": 1250,
                    "jednostka": "mm",
                },
            }
        },
        "zapotrzebowanie_surowce": {
            "R40x40": {
                "ilosc": 10016,
                "jednostka": "mm",
                "nazwa": "Profil 40x40",
                "dlugosc_sztangi_mm": 6000,
                "sztangi_potrzebne": 2,
            }
        },
        "rezerwacje_surowce": {"R40x40": 9000},
        "braki": [
            {
                "kod": "R40x40",
                "nazwa": "Profil 40x40",
                "brakuje": 1016,
                "jednostka": "mm",
            }
        ],
    }


def test_work_order_contains_raw_material_per_piece_and_total():
    html = _work_order_html(_sample_order())

    assert "Zlecenie warsztatowe:" in html
    assert "ZW-77" in html
    assert "Profil 40x40" in html
    assert "class='cut-major'>1250 mm" in html
    assert "Zużycie z rzazem: <b>1252 mm / szt.</b>" in html
    assert "class='qty-major'>8" in html
    assert "Surowiec do pobrania i cięcia" in html
    assert "10016 mm (10.016 m)" in html
    assert "6000 mm (6 m)" in html
    assert "Potrzeba sztang" in html
    assert ">2</b>" in html
    assert "9000 mm (9 m)" in html
    assert "Zarezerwowano z magazynu" in html
    assert "ilość surowca już zablokowana w Magazynie dla tego zlecenia" in html
    assert "Grubość piły/taśmy:</b> 2 mm" in html
    assert "Rzaz piły/tarczy:" not in html
    assert "szerokość materiału zabierana przez narzędzie podczas cięcia" not in html
    assert html.count("class='check-box'") == 2
    assert "Cięcie" in html
    assert "Wiercenie" in html
    assert "Po wykonaniu wszystkich operacji oznacz zlecenie jako wykonane w WM." in html
    assert "Pozostało:" in html
    assert "<b>Pozostało:</b> 8" in html
    assert "Nadprodukcja:</b> TAK" in html


def test_work_order_output_path_uses_active_wm_root(monkeypatch, tmp_path):
    monkeypatch.setenv("WM_ROOT", str(tmp_path))

    path = _work_order_output_path(_sample_order())

    assert path == tmp_path / "data" / "zlecenia" / "karty" / "zlecenie_000123.html"
    assert path.parent.is_dir()


def test_planista_uses_persistent_card_and_common_print_dispatch():
    root = Path(__file__).resolve().parents[1]
    standalone = (root / "gui_planista.py").read_text(encoding="utf-8")
    panel = (root / "gui_planista_panel.py").read_text(encoding="utf-8")

    assert "tempfile.gettempdir()" not in standalone
    assert "tempfile.gettempdir()" not in panel
    assert "dispatch_work_order_print(" in standalone
    assert "dispatch_work_order_print(" in panel


def test_bar_count_respects_real_cut_layout_not_only_total_length():
    # 3 x 3502 mm nie da się rozłożyć na dwóch sztangach 6000 mm,
    # mimo że suma długości jest mniejsza niż 2 x 6000 mm.
    plan = _bars_for_cuts([3502, 3502, 3502], 6000, 10506)

    assert plan["sztangi_potrzebne"] == 3
    assert plan["blad_ciecia"] == ""


def test_bar_count_rejects_piece_longer_than_standard_bar():
    plan = _bars_for_cuts([6102], 6000, 6102)

    assert plan["sztangi_potrzebne"] is None
    assert "dłuższy niż sztanga" in plan["blad_ciecia"]


def test_cutting_diagram_two_2900_pieces_has_two_kerfs_and_196_remainder(monkeypatch):
    import gui_planista as GP
    import planista_order_parts as OP
    monkeypatch.setattr(OP, "part_diagrams_enabled", lambda _cfg: True)

    order = _sample_order()
    order["ilosc"] = 2
    order["plan_polprodukty"]["PP-01"]["potrzeba"] = 2
    order["plan_polprodukty"]["PP-01"]["z_magazynu"] = 0
    order["plan_polprodukty"]["PP-01"]["do_wykonania"] = 2
    order["plan_polprodukty"]["PP-01"]["surowiec"]["ilosc_na_szt"] = 2900
    raw = order["zapotrzebowanie_surowce"]["R40x40"]
    raw.update({"ilosc": 5804, "sztangi_potrzebne": 1})
    monkeypatch.setattr(GP.ZL, "material_bar_summary", lambda _order: order["zapotrzebowanie_surowce"])

    rendered = _work_order_html(order)

    assert "Plan cięcia sztang" in rendered
    assert "Wariant 1 — 1 × sztanga 6000 mm" in rendered
    assert "Cięcia: 2900 mm + 2900 mm" in rendered
    assert "resztka: 196 mm / sztangę" in rendered
    assert rendered.count("stroke='#111111'") == 2
    assert "class='cut-major'>2900 mm" in rendered
    # Te istniejące elementy karty muszą pozostać po zmianie układu.
    assert "<h1>ZLECENIE DO WYKONANIA</h1>" in rendered
    assert "WM:PLANISTA:ORDER:000123" in rendered
    assert "<div class='qr-block'>" in rendered
    assert "<img alt='QR zlecenia 000123'" in rendered
    assert "Zlecenie wew:</b> ZW-77" in rendered
    assert "Termin:" in rendered
    assert "Wiercenie" in rendered
    assert "Kontrola wymiaru po pierwszej sztuce." in rendered
    assert "window.print()" in rendered
    assert "@page { size: A4 portrait;" in rendered


def test_cutting_diagram_does_not_show_impossible_bar(monkeypatch):
    import gui_planista as GP
    import planista_order_parts as OP
    monkeypatch.setattr(OP, "part_diagrams_enabled", lambda _cfg: True)

    order = _sample_order()
    order["plan_polprodukty"]["PP-01"]["surowiec"]["ilosc_na_szt"] = 6100
    order["zapotrzebowanie_surowce"]["R40x40"]["blad_ciecia"] = (
        "Odcinek 6102 mm jest dłuższy niż sztanga 6000 mm."
    )
    monkeypatch.setattr(GP.ZL, "material_bar_summary", lambda _order: order["zapotrzebowanie_surowce"])

    rendered = _work_order_html(order)

    assert "Odcinek 6102 mm jest dłuższy niż sztanga 6000 mm." in rendered
    assert "Plan cięcia sztang" not in rendered
    assert "<div class='qr-block'>" in rendered


def test_cutting_diagram_repeats_pattern_instead_of_hundreds_of_drawings(monkeypatch):
    import gui_planista as GP
    import planista_order_parts as OP
    monkeypatch.setattr(OP, "part_diagrams_enabled", lambda _cfg: True)

    order = _sample_order()
    order["plan_polprodukty"]["PP-01"]["surowiec"]["ilosc_na_szt"] = 2900
    order["plan_polprodukty"]["PP-01"]["do_wykonania"] = 200
    order["zapotrzebowanie_surowce"]["R40x40"].update({
        "ilosc": 580400,
        "sztangi_potrzebne": 100,
    })
    monkeypatch.setattr(GP.ZL, "material_bar_summary", lambda _order: order["zapotrzebowanie_surowce"])

    rendered = _work_order_html(order)

    assert "Wariant 1 — 100 × sztanga 6000 mm" in rendered
    assert rendered.count("class='cut-diagram'") == 1


def test_a4_print_keeps_original_qr_operations_and_optional_cutting_diagram(monkeypatch):
    from planista_batch_print_runtime import combined_work_orders_html
    import planista_order_parts as OP

    order = _sample_order()
    monkeypatch.setattr(OP, "part_diagrams_enabled", lambda _cfg: False)
    for rendered in (_work_order_html(order), combined_work_orders_html([order])):
        assert "class='cut-diagram'" not in rendered
        assert "Plan cięcia sztang" not in rendered
        assert "Potrzeba sztang</th>" in rendered
        assert "Standardowa sztanga" in rendered
        assert "class='qty-major'" in rendered

    monkeypatch.setattr(OP, "part_diagrams_enabled", lambda _cfg: True)
    rendered = _work_order_html(order)
    assert "@page { size: A4 portrait; margin: 8mm;" in rendered
    assert "karta robocza A4" in rendered
    assert "WM:PLANISTA:ORDER:000123" in rendered
    assert "<div class='qr-block'>" in rendered
    assert "class='check-box'" in rendered
    assert "Plan cięcia sztang" in rendered



def test_work_order_dates_and_version_warning(monkeypatch):
    import bom
    monkeypatch.setattr(bom, "get_produkt", lambda code, version=None: {
        "version": version or "4",
        "bom_updated_at": "2026-12-10T08:30:00" if version else "2026-12-11T09:00:00",
    })
    order = _sample_order()
    order["historia"] = [{"co": "zmiana terminu", "kiedy": "2026-12-11T07:45:00"}]
    order["uwagi"] = ""
    rendered = _work_order_html(order)
    assert "Zmiana BOM:</b> 10.12.2026 08:30" in rendered
    assert "Zmiana zlecenia:</b> 11.12.2026 07:45" in rendered
    assert "aktualny BOM 4" in rendered
    assert "class='notes'" not in rendered
    assert "Wydruk:</b>" in rendered


def test_current_preview_uses_only_current_order():
    from gui_planista_panel import PlanistaPanel
    from types import SimpleNamespace
    calls = []
    fake = SimpleNamespace(_selected=lambda: {"id": "0061"}, _print_orders=lambda ids, **kw: calls.append((ids, kw)))
    PlanistaPanel.preview_current_order(fake)
    assert calls == [(["0061"], {"preview": True})]



def test_print_groups_material_and_sorts_lengths_without_changing_bom(monkeypatch):
    from copy import deepcopy
    import gui_planista as GP

    def semi(name, material, length, unit="mm"):
        return {"nazwa": name, "potrzeba": 2, "do_wykonania": 2,
                "czynnosci": ["Cięcie", "Gratowanie"],
                "surowiec": {"kod": material, "nazwa": material, "jednostka": unit,
                             "ilosc_na_szt": length}}

    order = _sample_order()
    order["plan_polprodukty"] = {
        "SHORT": semi("Krótki", "SUR-028", 156),
        "OTHER": semi("Drugi", "SUR-030", 2000),
        "SAME-B": semi("Zawias", "SUR-028", 1003),
        "LONG": semi("Długi", "SUR-028", 1456),
        "SAME-A": semi("Bok", "SUR-028", 1003),
        "UNKNOWN": semi("Bez długości", "SUR-028", None),
        "NONLINEAR": semi("Sztuki", "SUR-030", 99, "szt."),
    }
    original = deepcopy(order)
    monkeypatch.setattr(GP.ZL, "material_bar_summary", lambda _order: {})
    rendered = _work_order_html(order)
    assert rendered.count("class='material-group'") == 2
    table = rendered.split("<table class='semi-table'>", 1)[1].split("</table>", 1)[0]
    codes = ["LONG", "SAME-A", "SAME-B", "SHORT", "UNKNOWN", "OTHER", "NONLINEAR"]
    offsets = [table.index(f">{code}</span>") for code in codes]
    assert offsets == sorted(offsets)
    assert all(f"Poz. {i:02d}" in table for i in range(1, 8))
    assert table.count("class='check-box'") == 14
    assert "Poz. 08" not in table
    assert order == original
    assert "grayscale(100%)" in rendered



def test_work_order_prints_full_sized_operation_labels():
    from planista_operations_runtime import format_sized_operation

    order = _sample_order()
    operations = [
        format_sized_operation("Wiercenie", "6,5", "4", hole_type="Na wylot"),
        format_sized_operation("Wiercenie", "8", hole_type="Nie na wylot"),
        format_sized_operation("Gwintowanie", "M8", "2"),
    ]
    order["plan_polprodukty"]["PP-01"]["czynnosci"] = operations
    html = _work_order_html(order)
    assert all(label in html for label in operations)
    assert html.count("class='check-box'") == 3


def test_part_print_doubles_product_photo_without_border_or_empty_placeholder(monkeypatch, tmp_path):
    import base64
    import io
    import re
    from PIL import Image
    import bom
    import gui_planista as GP

    original = tmp_path / "wozek.jpg"
    Image.new("RGB", (850, 600), "#325c85").save(original)
    product = {"nazwa": "Wózek testowy", "zdjecie": original.name}
    requested = []

    def get_product(code, version=None):
        requested.append((code, version))
        return product

    monkeypatch.setattr(bom, "get_produkt", get_product)
    monkeypatch.setattr(GP, "get_data_root", lambda: tmp_path)
    order = _sample_order()
    order.update(partie=[5, 5], version="2.0")
    printed = _work_order_html(order)
    assert ("<div class='product-block has-photo'>") in printed
    match = re.search(r"\.product-thumb\s*\{([^}]+)\}", printed)
    assert match and all(token in match[1] for token in ("width:40mm;", "height:36mm;", "object-fit:contain;", "border:none;"))
    jpgs = re.findall(r"<img class='product-thumb'[^>]+src='data:image/jpeg;base64,([^']+)'", printed)
    assert len(jpgs) == 2
    with Image.open(io.BytesIO(base64.b64decode(jpgs[0]))) as photo:
        assert photo.width == 600
        assert photo.height > 400
    assert (order["produkt"], "2.0") in requested
    assert "WM:PLANISTA:ORDER:000123:PART:1" in printed

    product["zdjecie"] = "brak.png"
    unpictured = _work_order_html(order)
    assert "<img class='product-thumb'" not in unpictured
    assert "product-thumb-empty" not in unpictured
    assert "Wózek testowy" in unpictured
    assert "WM:PLANISTA:ORDER:000123:PART:1" in unpictured
