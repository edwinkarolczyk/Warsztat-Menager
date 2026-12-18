from __future__ import annotations

import os
import time

import pytest

from planista_semi_labels import LAYOUTS, expand_copies, label_rows, prepare_semi_labels_pdf


def _orders():
    return [
        {"id": "0081", "zlec_wew": "24/126", "produkt": "SZ", "produkt_nazwa": "Szafa warsztatowa", "ilosc": 10, "partie": [4, 6],
         "termin": "2026-12-21", "rewizja_planu": 2, "plan_polprodukty": {
             "POL-008": {"nazwa": "Zawias do szafy", "potrzeba": 20, "do_wykonania": 20},
             "POL-009": {"nazwa": "Płyta spawana z ramą wzmacnianą", "potrzeba": 10, "do_wykonania": 8, "z_magazynu": 2},
         }},
        {"id": "0082", "produkt": "WOZ", "nazwa_produktu": "Wózek serwisowy", "ilosc": 2, "termin": "2026-12-22",
         "plan_polprodukty": {"POL-008": {"nazwa": "Zawias do wózka", "potrzeba": 8}}},
    ]


def test_label_rows_are_distinct_per_order_and_batch_and_copies_do_not_change_quantity():
    rows = label_rows(_orders())
    assert [(row.key, row.qty) for row in rows] == [
        (("0081", "POL-008", 1), 8), (("0081", "POL-009", 1), 4),
        (("0081", "POL-008", 2), 12), (("0081", "POL-009", 2), 6),
        (("0082", "POL-008", None), 8),
    ]
    assert [r.qty for r in expand_copies(rows, {rows[0].key: 2, rows[2].key: 1})] == [8, 8, 12]
    assert rows[-1].internal == ""
    assert [row.product_name for row in rows] == ["Szafa warsztatowa"] * 4 + ["Wózek serwisowy"]
    with pytest.raises(ValueError, match="prawidłowy"):
        label_rows([{**_orders()[0], "partie": [1, 2]}])


def test_label_resolves_product_name_with_the_order_version(monkeypatch):
    import bom

    def get_product(code, *, version):
        assert (code, version) == ("WOZ", "1.2")
        return {"nazwa": "Wózek z kartoteki"}

    order = {**_orders()[1], "nazwa_produktu": "", "version": "1.2"}
    monkeypatch.setattr(bom, "get_produkt", get_product)
    assert label_rows([order])[0].product_name == "Wózek z kartoteki"
    monkeypatch.setattr(bom, "get_produkt", lambda *_args, **_kw: {})
    assert label_rows([order])[0].product_caption == "WOZ"


@pytest.mark.parametrize("layout,count", [(next(iter(LAYOUTS)), 8), (list(LAYOUTS)[1], 3)])
def test_pdf_a4_pagination_and_qr_targets(layout, count, tmp_path, monkeypatch):
    from pypdf import PdfReader
    from reportlab.graphics.barcode import qr

    old = qr.QrCodeWidget
    payloads = []
    def widget(value, **kw):
        payloads.append(value)
        return old(value, **kw)
    monkeypatch.setattr(qr, "QrCodeWidget", widget)
    rows = label_rows(_orders())
    labels = expand_copies(rows, {rows[0].key: count, rows[-1].key: 1})
    path = prepare_semi_labels_pdf(labels, layout, output_dir=tmp_path)
    document = PdfReader(path)
    assert document.trailer["/Root"]["/ViewerPreferences"]["/PrintScaling"] == "/None"
    pages = document.pages
    assert len(pages) == 2
    assert round(float(pages[0].mediabox.width)) == 595
    assert round(float(pages[0].mediabox.height)) == 842
    first, last = (page.extract_text() for page in pages)
    assert first.count("Zawias do szafy") == count
    assert first.count("Partia 1/2") == count
    assert " ".join(first.split()).count("Do produktu: SZ · Szafa warsztatowa") == count
    assert "Do produktu: WOZ · Wózek serwisowy" in " ".join(last.split())
    assert first.index("Zawias do szafy") < first.index("Do produktu:")
    assert first.count("R02") == count
    assert "Zawias do wózka" in last and "ZLECENIE WM" in last
    assert payloads == ["WM:PLANISTA:ORDER:0081:PART:1"]*count + ["WM:PLANISTA:ORDER:0082"]
    assert path.is_file()


def test_dialog_reads_selected_orders_and_previews_chosen_number(tmp_path, monkeypatch):
    import tkinter as tk
    from tkinter import ttk
    from pathlib import Path
    from types import SimpleNamespace
    from gui_planista_panel import PlanistaPanel
    import planista_semi_labels_ui as ui
    import zlecenia_logika as ZL

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    root.geometry("1000x700")
    frame = ttk.Frame(root)
    frame.pack()
    opened = []
    try:
        by_order = {row["id"]: row for row in _orders()}
        monkeypatch.setattr(ZL, "_order_path", lambda oid: oid)
        monkeypatch.setattr(ZL, "_read_json", lambda oid: by_order[oid])
        def export(rows, layout):
            opened.append((rows, layout))
            return tmp_path / "labels.pdf"
        monkeypatch.setattr(ui, "prepare_semi_labels_pdf", export)
        monkeypatch.setattr(ui, "_open_pdf", lambda path: opened.append(path))
        frame._selected_ids_for_pdf = lambda: ["0081"]
        PlanistaPanel.open_semi_labels(frame)
        root.update()

        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        def find(cls, label):
            return next(w for w in descendants(root) if isinstance(w, cls) and w.cget("text") == label)

        tree = next(w for w in descendants(root) if isinstance(w, ttk.Treeview))
        assert len(tree.get_children()) == 4
        assert tree.set(tree.get_children()[0], "product") == "SZ · Szafa warsztatowa"
        tree.selection_set(tree.get_children()[0])
        spinner = next(w for w in descendants(root) if isinstance(w, ttk.Spinbox))
        spinner.set("3")
        find(ttk.Button, "Ustaw").invoke()
        assert tree.set(tree.get_children()[0], "copies") == "3"
        find(ttk.Button, "Podgląd PDF").invoke()
        until = time.monotonic() + 2
        while len(opened) < 2 and time.monotonic() < until:
            root.update()
            time.sleep(.025)
        assert [row.key for row in opened[0][0]] == [("0081", "POL-008", 1)]*3
        assert opened[1] == tmp_path / "labels.pdf"
    finally:
        root.destroy()


def test_windows_print_uses_a4_and_no_scale_in_sumatra(monkeypatch, tmp_path):
    import planista_batch_print_runtime as runtime
    from types import SimpleNamespace
    argv = []
    real_os = runtime.os
    monkeypatch.setattr(runtime, "os", SimpleNamespace(name="nt", environ=real_os.environ))
    monkeypatch.setattr(runtime, "_find_sumatra", lambda: tmp_path / "SumatraPDF.exe")
    monkeypatch.setattr(runtime.subprocess, "run", lambda args, **kw: argv.extend(args))
    paper = tmp_path / "etykiety.pdf"
    runtime._print_one_pdf(paper, no_scale=True)
    assert argv[-3:] == ["-print-settings", "paper=A4,noscale", str(paper)]
