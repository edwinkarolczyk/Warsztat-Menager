from copy import deepcopy

import pytest

import gui_planowanie  # registers production entry points
from gui_planista import _work_order_html, _work_order_output_path
import zlecenia_logika as ZL
import zlecenia_progress as ZP
from config_manager import ConfigManager
from planista_work_revision import preview_revision, revision_label
from planista_semi_progress_runtime import semi_progress_rows
from planista_batch_progress import batch_progress_rows
from planista_print_history import print_status, record_print_event, PRINT_CHANGED, PRINT_SENT


@pytest.fixture
def job(tmp_path, monkeypatch):
    data = tmp_path / "data"
    import magazyn_io as io
    warehouse = data / "magazyn" / "magazyn.json"
    original_load = io.load
    monkeypatch.setattr(io, "load", lambda path=None: original_load(path or warehouse))
    monkeypatch.setattr(io, "MAGAZYN_PATH", warehouse)
    monkeypatch.setattr(io, "HISTORY_PATH", str(warehouse.with_name("history.json")))
    monkeypatch.setattr(ConfigManager, "path_data", lambda self: str(data))
    monkeypatch.setattr(ZL, "_sync_execution_disposition", lambda *a, **k: None)
    monkeypatch.setattr(ZL, "_sync_material_dispositions", lambda *a, **k: None)
    monkeypatch.setattr(ZP, "_sync_material_dispositions", lambda *a, **k: None)

    def put(directory, code, payload):
        f = data / directory / f"{code}.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        ZL._write_json(f, payload)

    put("magazyn", "surowce", [{"kod": k, "nazwa": k, "jednostka": "mm", "dlugosc_sztangi_mm": 6000}
                                for k in ("SR1", "SR2")])
    for code, material, length in (("POL-A", "SR1", 500), ("POL-B", "SR2", 320), ("POL-C", "SR2", 410), ("POL-D", "SR1", 620)):
        put("polprodukty", code, {"kod": code, "nazwa": code, "surowiec": {
            "kod": material, "ilosc_na_szt": length, "jednostka": "mm"}, "czynnosci": ["Cięcie"]})
    put("produkty", "PR", {"symbol": "PR", "version": "1.0", "is_default": True,
                            "BOM": [{"kod": code, "ilosc_na_szt": 1} for code in ("POL-A", "POL-B")]})
    order = ZL.create_zlecenie("PR", 10, zlec_wew="TEST/178", partie=[4, 6], auto_dyspozycje=False)[0]
    return order, data


def apply(order, code, value, add=False):
    revision = preview_revision(order, code=code, value=value, add=add)
    return ZP.update_zlecenie(order["id"], work_revision=(code, value, add, revision["token"]))


def started(order):
    from planista_unit_progress import add_units

    add_units(order["id"], "POL-A", "Cięcie", 2, number=1, who="test", expected=ZL._read_json(ZL._order_path(order["id"])))
    return ZL._read_json(ZL._order_path(order["id"]))


def test_edit_started_order_preserves_work_and_writes_revised_print(job):
    order, data = job
    order = started(order)
    previous = deepcopy(order)
    record_print_event(order, PRINT_SENT, user="test")
    updated = apply(order, "POL-B", "380")
    assert revision_label(updated) == "R02"
    assert print_status(updated) == PRINT_CHANGED
    assert updated["zlec_wew"] == previous["zlec_wew"]
    assert updated["partie"] == [4, 6]
    assert updated["postep_operacji_partii"] == previous["postep_operacji_partii"]
    assert updated["historia"][:-1] == previous["historia"]
    assert updated["zapotrzebowanie_surowce"]["SR2"]["ilosc"] == 10 * 382
    assert ZL._read_json(data / "polprodukty" / "POL-B.json")["surowiec"]["ilosc_na_szt"] == 320
    assert "_R02.html" in str(_work_order_output_path(updated))
    assert _work_order_output_path(updated) != _work_order_output_path(previous)
    doc = _work_order_html(updated)
    assert "R02" in doc and "TEST/178" in doc and "380 mm" in doc
    assert batch_progress_rows(updated)[1]["POL-A"]["operacje"][0]["wykonano"] == 2


def test_add_semi_and_keep_on_later_replan(job):
    order, _ = job
    updated = apply(started(order), "POL-C", 2, add=True)
    assert next(row for row in semi_progress_rows(updated) if row["kod"] == "POL-C")["potrzeba"] == 20
    assert batch_progress_rows(updated)[1]["POL-C"]["operacje"][0]["do_wykonania"] == 8
    again = ZP.update_zlecenie(updated["id"], przelicz_bom=True)
    assert again["plan_polprodukty"]["POL-C"]["potrzeba"] == 20
    assert revision_label(again) == "R02"


def test_reject_started_code_and_shared_untracked_bar(job):
    order, _ = job
    order = started(order)
    with pytest.raises(ValueError, match="historię wykonania"):
        preview_revision(order, code="POL-A", value=520)
    with pytest.raises(ValueError, match="sztangi"):
        preview_revision(order, code="POL-D", value=1, add=True)
    assert ZL._read_json(ZL._order_path(order["id"])) == order


def test_snapshot_is_invalid_after_new_progress(job):
    order, _ = job
    proposal = preview_revision(order, code="POL-B", value=355)
    current = started(order)
    with pytest.raises(ValueError, match="zmieniły"):
        ZP.update_zlecenie(order["id"], work_revision=("POL-B", 355, False, proposal["token"]))
    assert ZL._read_json(ZL._order_path(order["id"])) == current


def test_revision_replaces_only_own_reservation_and_rolls_back(job, monkeypatch):
    import logika_magazyn as LM
    order, _ = job
    LM.upsert_item({"id": "SR2", "nazwa": "Profil B", "typ": "surowiec", "jednostka": "mm", "stan": 30000})
    # Second order has its own reservation. Replan this order first so both are engaged.
    order = ZP.update_zlecenie(order["id"], przelicz_bom=True)
    other = ZL.create_zlecenie("PR", 5, auto_dyspozycje=False)[0]
    other_path = ZL._order_path(other["id"])
    other_bytes = other_path.read_bytes()
    assert LM.get_item("SR2")["rezerwacje"] == 15 * 322
    order = apply(order, "POL-B", 380)
    assert LM.get_item("SR2")["rezerwacje"] == 10 * 382 + 5 * 322
    assert other_path.read_bytes() == other_bytes
    path = ZL._order_path(order["id"])
    before = path.read_bytes()
    monkeypatch.setattr(ZL, "_sync_execution_disposition", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("awaria")))
    with pytest.raises(RuntimeError, match="awaria"):
        apply(order, "POL-B", 391)
    assert path.read_bytes() == before
    assert LM.get_item("SR2")["rezerwacje"] == 10 * 382 + 5 * 322


def test_order_editor_reissues_pdf_from_saved_revision(job, monkeypatch):
    import os
    import tkinter as tk
    from tkinter import messagebox, ttk
    from gui_planista_panel import PlanistaPanel

    order, _ = job
    order = started(order)
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    root.geometry("1280x820")
    printed = []
    try:
        monkeypatch.setattr(PlanistaPanel, "_selected", lambda self: order)
        monkeypatch.setattr(PlanistaPanel, "refresh", lambda self: None)
        monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)
        monkeypatch.setattr(PlanistaPanel, "_print_orders", lambda self, ids, **kwargs: printed.append((ids, kwargs)))
        monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
        panel = PlanistaPanel(root)
        panel.pack(fill="both", expand=True)
        panel.edit_order()
        root.update()

        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        def widget(kind, label):
            return next(w for w in descendants(root) if isinstance(w, kind) and w.cget("text") == label)

        menus = [w for w in descendants(root) if isinstance(w, tk.Menu)]
        m, index = next((w, index) for w in menus if w.index("end") is not None
                        for index in range(w.index("end") + 1) if w.type(index) == "command"
                        and w.entrycget(index, "label") == "Zmień plan niewykonanych prac…")
        m.invoke(index)
        root.update()
        window = next(w for w in descendants(root) if isinstance(w, tk.Toplevel)
                      and w.title() == "Zmień plan niewykonanych prac")
        pick = next(w for w in descendants(window) if isinstance(w, ttk.Combobox))
        assert not any("[POL-A]" in item for item in pick.cget("values"))
        assert "[POL-B]" in pick.get()
        amount = next(w for w in descendants(window) if isinstance(w, ttk.Entry) and w is not pick)
        amount.delete(0, "end")
        amount.insert(0, "380")
        widget(ttk.Button, "Pokaż różnice").invoke()
        root.update()
        screen = next(w for w in descendants(window) if isinstance(w, tk.Text))
        assert "ROZKRÓJ W PARTIACH" in screen.get("1.0", "end")
        widget(ttk.Button, "Zatwierdź rewizję").invoke()
        root.update()
        current = ZL._read_json(ZL._order_path(order["id"]))
        assert revision_label(current) == "R02"
        assert printed == [([order["id"]], {"preview": True, "single": True})]
    finally:
        root.destroy()


def test_stale_pdf_cannot_be_submitted_after_revision(job):
    from planista_print_history import begin_print_attempts, finish_print_attempts, PRINT_PENDING

    order, _ = job
    token = begin_print_attempts([order], user="test", source="Planista")
    with pytest.raises(ValueError, match="poprzedniego wydruku"):
        preview_revision(order, code="POL-B", value=380)
    finish_print_attempts([order], PRINT_SENT, user="test", source="Planista", token=token)
    updated = apply(order, "POL-B", 380)
    with pytest.raises(ValueError, match="zmieniła się rewizja"):
        begin_print_attempts([order], user="test", source="Planista")
    begin_print_attempts([updated], user="test", source="Planista")
    assert print_status(updated) == PRINT_PENDING


def test_revised_card_renders_to_pdf_with_real_browser(job, monkeypatch):
    import os
    from pathlib import Path
    from planista_batch_print_runtime import prepare_batch_pdf

    binary = os.getenv("WM_TEST_PDF_BROWSER")
    if not binary:
        pytest.skip("Set WM_TEST_PDF_BROWSER to run Chromium PDF integration.")
    from pypdf import PdfReader
    order, _ = job
    updated = apply(started(order), "POL-B", 380)
    monkeypatch.setattr("planista_batch_print_runtime._find_browser", lambda: Path(binary))
    pdf = prepare_batch_pdf([updated])
    assert "_R02_" in pdf.name
    pages = PdfReader(pdf).pages
    assert len(pages) >= 2
    text = "\\n".join(page.extract_text() for page in pages)
    assert text.count("R02") >= 2
    assert "380 mm" in text
    assert "TEST/178" in text
