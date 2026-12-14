"""Testy przez rzeczywiste karty Planisty, nie przez atrapę formularza."""
import json
import tkinter as tk
from tkinter import ttk

from PIL import Image
import pytest


@pytest.mark.parametrize("semi", [False, True], ids=["produkt", "polprodukt"])
def test_catalog_photo_actions_from_planista(tmp_path, monkeypatch, semi):
    import gui_planowanie  # noqa: F401 - rejestruje również wersjonowanie produktów
    import gui_magazyn_bom as catalog
    import planista_catalog_photo as media_ui
    from gui_planista_panel import PlanistaPanel

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))
    root.withdraw()
    try:
        data = tmp_path / "data"
        monkeypatch.setattr(catalog, "_data_dir", lambda: data)
        monkeypatch.setattr(catalog, "get_path", lambda name: None)
        monkeypatch.setattr(PlanistaPanel, "refresh", lambda self: None)
        monkeypatch.setattr(PlanistaPanel, "_update_clock", lambda self: None)
        errors = []
        monkeypatch.setattr(media_ui, "_msg_error", lambda parent, title, text: errors.append(text))
        monkeypatch.setattr(catalog, "_msg_error", lambda parent, title, text: errors.append(text))
        model = catalog.WarehouseModel()
        identity = "POL-001" if semi else "PR-001"
        if semi:
            model.add_or_update_surowiec({"kod": "SUR-001", "nazwa": "Profil", "jednostka": "mm"})
            model.add_or_update_polprodukt(
                {"kod": identity, "nazwa": "Uchwyt", "surowiec": {
                    "kod": "SUR-001", "jednostka": "mm", "ilosc_na_szt": 20,
                }}
            )
        else:
            model.add_or_update_produkt({"symbol": identity, "nazwa": "Wózek", "BOM": [], "version": "2.0"})
        other = "POL-002" if semi else "PR-002"
        if semi:
            model.add_or_update_polprodukt(
                {"kod": other, "nazwa": "Inna karta", "surowiec": {
                    "kod": "SUR-001", "jednostka": "mm", "ilosc_na_szt": 20,
                }}
            )
        else:
            model.add_or_update_produkt({"symbol": other, "nazwa": "Inna karta", "BOM": []})
        folder = "polprodukty" if semi else "produkty"
        record_path = data / folder / f"{identity}.json"
        read_record = lambda: json.loads(record_path.read_text(encoding="utf-8"))

        planista = PlanistaPanel(root)
        label = "Półprodukty" if semi else "Produkty"
        host = planista._catalog_hosts[label]
        planista.nb.select(host)
        root.update()
        assert len(host.winfo_children()) == 1
        editor = host.winfo_children()[0]
        assert isinstance(editor, catalog.MagazynBOM)
        tree = editor.tree_pp if semi else editor.tree_pr
        photo = editor.pp_photo if semi else editor.pr_photo
        expected_row = 7 if semi else 4
        assert photo.grid_info()["row"] == expected_row
        peers_on_row = [
            child for child in photo.master.grid_slaves(row=expected_row)
            if child is not photo
        ]
        assert peers_on_row == []  # nie przykrywa pól wersji/rewizji ani BOM
        bar = next(child for child in tree.master.winfo_children() if isinstance(child, ttk.Frame))
        save = next(w for w in bar.winfo_children()
                    if isinstance(w, ttk.Button) and w.cget("text") == ("Zapisz" if semi else "Zapisz produkt"))
        new = next(w for w in bar.winfo_children() if isinstance(w, ttk.Button) and w.cget("text") == "Nowy")

        answers = []
        prompts = []

        def confirm(*args, **kwargs):
            prompts.append((args, kwargs))
            return answers.pop(0)

        monkeypatch.setattr(media_ui.messagebox, "askyesno", confirm)

        def select(card=identity):
            column = -1 if semi else 0
            row = next(row for row in tree.get_children() if tree.item(row, "values")[column] == card)
            tree.selection_set(row)
            root.update()

        files = [tmp_path / "pierwsze.png", tmp_path / "drugie.jpg"]
        Image.new("RGB", (192, 106), "blue").save(files[0])
        Image.new("RGB", (100, 150), "green").save(files[1])
        selection = [str(files[0])]
        monkeypatch.setattr(media_ui.filedialog, "askopenfilename", lambda **kwargs: selection[0])
        select()
        photo.choose.invoke()
        assert photo.status.cget("text") == "Nowe zdjęcie · zapisz kartę"
        assert "zmiana zdjęcia" in save.cget("text")
        answers.append(False)
        select(other)
        assert photo.identity == identity and photo.pending
        assert prompts[-1][1]["default"] == "no"

        # Zmiana zakładki nie tworzy od nowa formularza ze szkicem.
        planista.nb.select(planista.orders_tab)
        root.update()
        planista.nb.select(host)
        root.update()
        assert host.winfo_children() == [editor]
        assert photo.pending

        # Wspólny hook nawigacji pozwala wrócić i zapisać kartę.
        answers.append(False)
        assert not planista.confirm_leave_catalog()
        assert photo.pending and not answers
        assert not read_record().get("zdjecie")
        assert list(data.glob("*_media/**/*.*")) == []
        photo.preview.invoke()
        viewer, = [w for w in photo.winfo_children() if isinstance(w, tk.Toplevel)]
        viewer.destroy()
        save.invoke()
        assert not errors
        assert "zmiana zdjęcia" not in save.cget("text")

        first = read_record()
        original = data / first["zdjecie"]
        assert original.read_bytes() == files[0].read_bytes()
        assert (data / first["zdjecie_miniatura"]).is_file()
        if not semi:
            assert first["version"] == "2.0"
        else:
            assert first["surowiec"]["ilosc_na_szt"] == 20

        select()
        assert photo.status.cget("text") == "Zdjęcie zapisane"
        selection[0] = str(files[1])
        photo.choose.invoke()
        photo.undo.invoke()
        assert photo.source is None and not photo.removed
        photo.choose.invoke()
        answers.append(False)
        new.invoke()
        assert photo.pending
        answers.append(True)
        new.invoke()
        assert photo.source is None
        assert read_record()["zdjecie"] == first["zdjecie"]

        select()
        photo.choose.invoke()
        with monkeypatch.context() as broken:
            def fail_write(_path, _record):
                raise OSError("zapis zablokowany")

            broken.setattr(catalog, "_save_catalog_record", fail_write)
            save.invoke()
        assert "zapis zablokowany" in errors.pop()
        assert "zmiana zdjęcia" in save.cget("text")
        assert read_record()["zdjecie"] == first["zdjecie"]
        assert len(list(data.glob("*_media/**/*.*"))) == 2
        save.invoke()  # ponowienie pozostaje możliwe
        second = read_record()
        second_path = data / second["zdjecie"]
        assert second_path.read_bytes() == files[1].read_bytes()
        assert original.is_file()

        select()
        photo.detach.invoke()
        assert read_record()["zdjecie"] == second["zdjecie"]
        photo.undo.invoke()
        assert photo.status.cget("text") == "Zdjęcie zapisane"
        photo.detach.invoke()
        save.invoke()
        assert read_record()["zdjecie"] == read_record()["zdjecie_miniatura"] == ""
        assert original.is_file() and second_path.is_file()
        assert not errors
    finally:
        root.destroy()
