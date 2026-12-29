"""Fixtures use the production file contracts, never real data."""

import json
from pathlib import Path
from types import SimpleNamespace

import tempfile
import unittest
from unittest.mock import patch

from services import wmm_diagnostics
from wm_diagnostics import scan, permitted


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def make_data(tmp_path):
    root = tmp_path / "data"
    (root / "zlecenia").mkdir(parents=True)
    mag = root / "magazyn"
    card = {"id": "SUR1", "nazwa": "Profil 40x20",
            "rodzaj": "Profil", "rozmiar": "40x20",
            "jednostka": "mm", "dlugosc_sztangi_mm": 6000,
            "stan": 60000, "rezerwacje": 1000}
    write(mag / "magazyn.json", {"items": {"SUR1": card}})
    write(mag / "surowce.json", [card])
    write(mag / "polprodukty.json", {})
    write(mag / "stany.json", {"SUR1": {"stan": 60000, "jednostka": "mm"}})
    write(mag / "magazyn_history.json", [])
    write(root / "zlecenia" / "0001.json", {
        "id": "0001", "ilosc": 500, "wykonano": 0, "partie": [250, 250],
        "status": "nowe", "rezerwacje_surowce": {"SUR1": 1000},
        "zapotrzebowanie_surowce": {"SUR1": {"ilosc": 1000, "jednostka": "mm"}},
    })
    return root


def run(root, **kwargs):
    return scan(root, peer_data_dir=kwargs.get("peer", root),
                warehouse_path=kwargs.get("warehouse",
                                          root / "magazyn" / "magazyn.json"))


def order(data):
    return data / "zlecenia" / "0001.json"


def codes(report):
    return {entry["code"] for entry in report["issues"]}


def snapshot(root):
    return {p.relative_to(root): p.read_bytes()
            for p in root.rglob("*") if p.is_file()}


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = make_data(Path(temporary.name))

    def test_clean_scan_does_not_change_any_file(self):
        data = self.data
        before = snapshot(data)
        report = run(data)
        assert report["summary"] == {"ok": 7, "errors": 0,
                                     "warnings": 0, "unchecked": 0}
        assert snapshot(data) == before
        assert report["mode"] == "read_only"


    def test_invalid_part_sum_and_unit_mismatch(self):
        data = self.data
        row = json.loads(order(data).read_text())
        row["partie"] = [250, 270]
        row["zapotrzebowanie_surowce"]["SUR1"]["jednostka"] = "szt"
        write(order(data), row)
        report = run(data)
        assert {"PART_SUM", "UNIT_CONFLICT"} <= codes(report)


    def test_unit_alias_and_approved_overproduction(self):
        data = self.data
        row = json.loads(order(data).read_text())
        row.update(wykonano=510, zezwol_nadprodukcja=True)
        row["zapotrzebowanie_surowce"]["SUR1"]["jednostka"] = "milimetry"
        write(order(data), row)
        assert run(data)["issues"] == []


    def test_bad_order_file_is_not_renamed_or_ignored(self):
        data = self.data
        order(data).write_text("{")
        before = snapshot(data)
        report = run(data)
        assert "INVALID_JSON" in codes(report)
        assert "ORPHANS_UNCHECKED" in codes(report)
        assert report["summary"]["unchecked"] > 0
        assert snapshot(data) == before


    def test_missing_catalog_never_proves_missing_card(self):
        data = self.data
        (data / "magazyn" / "surowce.json").unlink()
        row = json.loads(order(data).read_text())
        row["rezerwacje_surowce"]["UNKNOWN"] = 100
        write(order(data), row)
        report = run(data)
        assert "MISSING_FILE" in codes(report)
        assert "MISSING_CARD" not in codes(report)
        assert report["summary"]["unchecked"] > 0


    def test_unknown_root_does_not_scan(self):
        data = self.data
        report = run(data, peer=data.parent)
        assert codes(report) == {"ROOT_MISMATCH"}
        assert report["summary"]["ok"] == 0


    def test_missing_card_and_historical_closed_order(self):
        data = self.data
        row = json.loads(order(data).read_text())
        row["rezerwacje_surowce"]["DELETED"] = 100
        write(order(data), row)
        assert "MISSING_CARD" in codes(run(data))
        row["status"] = "zakończone"
        write(order(data), row)
        assert "MISSING_CARD" not in codes(run(data))


    def test_orphan_warning_uses_net_history_and_not_closed_orders(self):
        data = self.data
        hist = data / "magazyn" / "magazyn_history.json"
        write(hist, [
            {"item_id": "SUR1", "op": "RESERVE", "qty": 500,
             "comment": "zlecenie:0099"},
            {"item_id": "SUR1", "op": "UNRESERVE", "qty": 300,
             "comment": "usuniecie:0099"},
            {"item_id": "SUR1", "op": "RESERVE", "qty": 1000,
             "comment": "zlecenie:0001"},
        ])
        report = run(data)
        issue = next(x for x in report["issues"] if x["code"] == "POSSIBLE_ORPHAN")
        assert issue["severity"] == "warning"
        assert "0099" in issue["object_id"]
        comparison = issue["reservation_comparison"]
        assert comparison["history"] == {
            "reserved": "500", "released": "300", "balance": "200", "events": 2,
        }
        assert comparison["current"] == {
            "physical": "60000", "reserved_all": "1000", "available": "59000", "unit": "mm",
        }
        assert comparison["order_link_confirmed"] is False
        assert issue["warehouse_item_id"] == "SUR1"
        from gui_diagnostics import report_text
        summary = report_text(report)
        assert "Saldo: 200" in summary and "Zarezerwowane łącznie: 1000 mm" in summary

    def test_orphan_comparison_does_not_invent_current_state_for_catalog_only_card(self):
        data = self.data
        mag = data / "magazyn"
        write(mag / "magazyn.json", {"items": {}})
        write(mag / "magazyn_history.json", [
            {"item_id": "SUR1", "op": "RESERVE", "qty": 500, "comment": "zlecenie:0099"},
        ])
        before = snapshot(data)
        issue = next(x for x in run(data)["issues"] if x["code"] == "POSSIBLE_ORPHAN")
        assert issue["reservation_comparison"]["current"] is None
        assert snapshot(data) == before

    def test_orphan_comparison_skips_retained_archived_order_and_balanced_history(self):
        data = self.data
        archived = json.loads(order(data).read_text())
        archived.update(id="0099", archiwum={"data": "2026-12-01"})
        write(data / "zlecenia" / "0099.json", archived)
        write(data / "magazyn" / "magazyn_history.json", [
            {"item_id": "SUR1", "op": "RESERVE", "qty": 500, "comment": "zlecenie:0099"},
            {"item_id": "SUR1", "op": "RESERVE", "qty": 500, "comment": "zlecenie:0090"},
            {"item_id": "SUR1", "op": "UNRESERVE", "qty": 500, "comment": "usuniecie:0090"},
        ])
        assert "POSSIBLE_ORPHAN" not in codes(run(data))


    def test_batch_ledger_checks_sequence_and_aggregate(self):
        data = self.data
        row = json.loads(order(data).read_text())
        row.update(
            postep_operacji_partii={
                "PP1": {"plan": [[250, 250], [250, 250], ["cięcie", "wiercenie"]],
                        "checks": {"2": ["wiercenie"]}},
            },
            postep_operacji_polproduktow={"PP1": {"wiercenie": 0}},
        )
        write(order(data), row)
        assert {"BATCH_SEQUENCE", "OPERATION_SEQUENCE", "BATCH_TOTAL"} <= codes(run(data))


    def test_concurrent_change_discards_findings(self):
        data = self.data
        from wm_diagnostics import Snapshot
        old = Snapshot.read

        def change(self, area, path, shape, **kwargs):
            result = old(self, area, path, shape, **kwargs)
            if path == order(data):
                path.write_text(json.dumps({"id": "0001", "ilosc": 1}))
            return result

        with patch.object(Snapshot, "read", change):
            assert codes(run(data)) == {"DATA_CHANGED"}


    def test_stock_quantity_and_duplicate_candidates(self):
        data = self.data
        path = data / "magazyn" / "surowce.json"
        rows = json.loads(path.read_text())
        rows.append({**rows[0], "id": "SUR2", "stan": -2})
        write(path, rows)
        assert {"STOCK_QUANTITY", "POSSIBLE_DUPLICATE"} <= codes(run(data))


    def test_modern_catalog_replaces_missing_legacy_without_inventing_stock(self):
        data = self.data
        mag = data / "magazyn"
        (mag / "polprodukty.json").unlink()
        write(data / "polprodukty" / "POL-053.json", {
            "kod": "POL-053", "nazwa": "Blaszka", "jednostka": "szt",
            "surowiec": {"kod": "SUR1", "ilosc_na_szt": 1},
        })
        row = json.loads(order(data).read_text())
        row["rezerwacje_polprodukty"] = {"POL-053": 2}
        write(order(data), row)
        before = snapshot(data)
        report = run(data)
        assert not {"MISSING_FILE", "MISSING_CARD", "CATALOG_UNCHECKED",
                    "ORPHANS_UNCHECKED", "SEMI_CATALOG_UNCHECKED"} & codes(report)
        assert report["summary"] == {"ok": 7, "errors": 0, "warnings": 0, "unchecked": 0}
        assert snapshot(data) == before


    def test_duplicates_are_independent_even_without_any_semi_catalog(self):
        data = self.data
        mag = data / "magazyn"
        (mag / "polprodukty.json").unlink()
        raw = json.loads((mag / "surowce.json").read_text())
        write(mag / "surowce.json", raw + [{**raw[0], "id": "SUR2"}])
        report = run(data)
        assert {"SEMI_CATALOG_UNCHECKED", "POSSIBLE_DUPLICATE",
                "ORPHANS_UNCHECKED"} <= codes(report)
        assert "CATALOG_UNCHECKED" not in codes(report)


    def test_unreadable_current_semi_source_is_not_silently_discarded(self):
        data = self.data
        path = data / "polprodukty" / "POL-053.json"
        path.parent.mkdir()
        path.write_text("{", encoding="utf-8")
        row = json.loads(order(data).read_text())
        row["rezerwacje_polprodukty"] = {"POL-053": 2}
        write(order(data), row)
        report = run(data)
        assert {"INVALID_JSON", "ORPHANS_UNCHECKED"} <= codes(report)
        assert "MISSING_CARD" not in codes(report)


    def test_no_read_only_report_claims_1760_pieces_or_suggests_a_bar_length(self):
        data = self.data
        mag = data / "magazyn"
        catalog = json.loads((mag / "surowce.json").read_text())
        catalog[0].update(jednostka="szt", dlugosc_sztangi_mm=0)
        catalog.append({"id": "SUR-022", "nazwa": "Bednarka",
                        "jednostka": "mm", "dlugosc_sztangi_mm": 0})
        write(mag / "surowce.json", catalog)
        row = json.loads(order(data).read_text())
        row["zapotrzebowanie_surowce"]["SUR1"]["ilosc"] = 1760
        row["rezerwacje_surowce"] = {}
        write(order(data), row)
        report = run(data)
        warnings = {i["object_id"]: i for i in report["issues"] if i["code"] == "BAR_LENGTH"}
        assert "SUR-022" in warnings
        assert "pomiaru" in warnings["SUR-022"]["next_step"]
        collision = next(i for i in report["issues"] if i["area"] == "reservations"
                         and i["code"] == "UNIT_CONFLICT")
        assert "1760 mm" in collision["message"]
        assert "1760 szt" not in collision["message"]
        assert "Planista" not in collision["message"]
        assert "przelicz plan" in collision["next_step"]
        assert collision["order_id"] == "0001"
        assert collision["material_id"] == "SUR1"
        assert "jednostka i norma" in collision["edit_help"]

    def test_check_again_is_conservative(self):
        from gui_diagnostics import check_again_result, issue_key

        data = self.data
        path = data / "magazyn" / "magazyn_history.json"
        write(path, [{"item_id": "SUR1", "op": "RESERVE", "qty": 7,
                      "comment": "zlecenie:000002"}])
        before = snapshot(data)
        report = run(data)
        problem = next(x for x in report["issues"] if x["code"] == "POSSIBLE_ORPHAN")
        key = issue_key(problem)
        assert "nadal występuje" in check_again_result(report, key)
        assert snapshot(data) == before
        path.unlink()
        assert "Nie potwierdzono poprawy" in check_again_result(run(data), key)
        write(path, [])
        assert "nie pojawił się" in check_again_result(run(data), key)



    def test_concurrent_new_semi_card_discards_partial_snapshot(self):
        data = self.data
        from wm_diagnostics import Snapshot
        folder = data / "polprodukty"
        folder.mkdir()
        original = Snapshot.stable

        def changed(self):
            write(folder / "POL-053.json", {"kod": "POL-053"})
            return original(self)

        with patch.object(Snapshot, "stable", changed):
            assert codes(run(data)) == {"DATA_CHANGED"}


    def test_role(self):
        for role, allowed in (("brygadzista", True), ("administrator", True),
                              ("admin", True), ("operator", False),
                              ("guest", False), ("", False)):
            with self.subTest(role=role):
                assert permitted(role) is allowed


    def test_wmm_endpoint_requires_pairing_and_privileged_session(self):
        data = self.data
        responses = []

        class Handler:
            path = "/api/v1/diagnostics"
            headers = {}
            paired = True

            def do_GET(self):
                responses.append("original")

            def _require_pairing_key(self):
                if not self.paired:
                    self._send(401, {})
                return self.paired

            def _send(self, status, payload):
                responses.append((status, payload))

        sessions = {"op": {"role": "operator"}, "admin": {"role": "brygadzista"}}
        impl = SimpleNamespace(_WmmHandler=Handler, _touch_session=sessions.get)
        patcher = patch.object(wmm_diagnostics, "scan_runtime", lambda: run(data))
        patcher.start()
        self.addCleanup(patcher.stop)
        wmm_diagnostics.install(impl)
        wmm_diagnostics.install(impl)
        handler = Handler()
        handler.paired = False
        handler.do_GET()
        assert responses[-1][0] == 401
        handler.paired = True
        handler.do_GET()
        assert responses[-1][0] == 401
        handler.headers = {"X-WMM-Session": "op"}
        handler.do_GET()
        assert responses[-1][0] == 403
        handler.headers = {"X-WMM-Session": "admin"}
        handler.do_GET()
        assert responses[-1][0] == 200
        assert responses[-1][1]["mode"] == "read_only"
        handler.path = "/health"
        handler.do_GET()
        assert responses[-1] == "original"


class DiagnosticDisplayTests(unittest.TestCase):
    def test_gui_prioritises_error_and_copies_readable_summary(self):
        import time
        import tkinter as tk
        from tkinter import ttk

        import gui_diagnostics as gui
        from wm_diagnostics import Report

        result = Report()
        result.add("stock", "warning", "BAR_LENGTH", "SUR-022", "Brak długości.")
        result.add("reservations", "error", "UNIT_CONFLICT", "0055 / SUR-030",
                   "Plan mm, karta szt.", order_id="0055", material_id="SUR-030",
                   edit_help="Pole: jednostka zlecenia 0055.")
        report = result.result()
        self.assertIn("Co zrobić:", gui.report_text(report))
        self.assertLess(gui.report_text(report).index("0055 / SUR-030"),
                        gui.report_text(report).index("SUR-022"))
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)

        def children(widget):
            yield widget
            for child in widget.winfo_children():
                yield from children(child)

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        data = make_data(Path(directory.name))
        write(data / "magazyn" / "magazyn_history.json", [
            {"item_id": "SUR1", "op": "RESERVE", "qty": 500, "comment": "zlecenie:000002"},
        ])
        report["issues"] += run(data)["issues"]
        calls = []
        root._wm_open_module = lambda *a, **k: calls.append((a, k)) or True
        with patch.object(gui, "scan_runtime", lambda: report):
            gui.open_diagnostics(root, root, login="test", rola="brygadzista")
            until = time.monotonic() + 2
            while time.monotonic() < until:
                root.update()
                trees = [w for w in children(root) if isinstance(w, ttk.Treeview)]
                tree = next(w for w in trees if "message" in w["columns"])
                if tree.get_children():
                    break
                time.sleep(0.02)

            key, _, orphan = tree.get_children()
            self.assertEqual(tree.set(key, "object"), "0055 / SUR-030")
            tree.selection_set(key)
            root.update()
            self.assertTrue(any("Co zrobić:" in str(w["text"]) for w in children(root)
                                if isinstance(w, ttk.Label)))
            button = next(w for w in children(root) if isinstance(w, ttk.Button)
                          and w["text"] == "Kopiuj skrót")
            button.invoke()
            self.assertIn("0055 / SUR-030", root.clipboard_get())
            self.assertFalse(root.clipboard_get().startswith("{"))

            open_card = next(w for w in children(root) if isinstance(w, ttk.Button)
                             and w["text"] == "Otwórz kartę surowca")
            self.assertFalse(open_card.winfo_viewable())
            tree.selection_set(orphan)
            root.update()
            self.assertTrue(open_card.winfo_viewable())
            self.assertTrue(any("Saldo: 500" in w["text"] for w in children(root)
                                if isinstance(w, ttk.Label)))
            self.assertTrue(any("59000 mm" in w["text"] for w in children(root)
                                if isinstance(w, ttk.Label)))
            open_card.invoke()
            self.assertEqual(calls, [(("magazyn", "SUR1"), {"exact": True, "open_card": True})])
            tree.selection_set(key)
            root.update()
            self.assertFalse(open_card.winfo_viewable())
            target = next(w for w in children(root) if isinstance(w, ttk.Button)
                          and w["text"] == "Otwórz materiały zlecenia")
            target.invoke()
            self.assertEqual(calls[-1], (("planowanie", "0055"), {"exact": True, "detail": "materials"}))
            why = next(w for w in children(root) if isinstance(w, ttk.Button)
                       and w["text"] == "Dlaczego nie mogę zapisać?")
            with patch.object(gui.messagebox, "showinfo") as show:
                why.invoke()
            self.assertIn("0055", show.call_args.args[1])
            tree.selection_set(orphan)
            root.update()
            self.assertEqual(target["text"], "Otwórz historię rezerwacji")
            target.invoke()
            self.assertEqual(calls[-1], (("magazyn", "SUR1"), {"exact": True, "detail": "reservations"}))
            self.assertEqual(root._wm_diagnostics_return,
                             ("test", ("reservations", "POSSIBLE_ORPHAN", "000002 / SUR1")))
            recheck = next(w for w in children(root) if isinstance(w, ttk.Button)
                           and w["text"] == "Sprawdź ponownie")
            recheck.invoke()
            until = time.monotonic() + 2
            while time.monotonic() < until:
                root.update()
                if any("nadal występuje" in str(w["text"]) for w in children(root)
                       if isinstance(w, ttk.Label)):
                    break
                time.sleep(0.02)
            else:
                self.fail("Ponowny skan nie pokazał wyniku")
            self.assertEqual(tree.set(tree.selection()[0], "object"), "000002 / SUR1")

            from gui_magazyn_history import open_item_history
            history = open_item_history(
                root, "SUR1", {"jednostka": "mm"},
                warehouse_path=data / "magazyn" / "magazyn.json",
                orders_dir=data / "zlecenia", show_reservations=True,
            )
            tabs = next(w for w in children(history) if isinstance(w, ttk.Notebook))
            self.assertEqual(tabs.tab(tabs.select(), "text"), "Rezerwacje")
            history.destroy()

    def test_selected_warehouse_card_opens_same_editor_as_double_click(self):
        import gui_magazyn as warehouse

        warehouse_panel = SimpleNamespace(_selected_item_id=lambda: "SUR-001",
                                          refresh=lambda: None)
        with patch.object(warehouse, "open_edit_dialog") as open_editor:
            assert warehouse.MagazynFrame.open_selected_card(warehouse_panel)
        assert open_editor.call_args.args == (warehouse_panel, "SUR-001")

def test_dispatch_unit_check_is_read_only_and_links_materials(tmp_path):
    from gui_diagnostics import repair_destination

    data = make_data(tmp_path)
    job = json.loads(order(data).read_text())
    job["zapotrzebowanie_surowce"]["SUR1"]["jednostka"] = "szt."
    write(order(data), job)
    write(data / "dyspozycje" / "dyspozycje.json", {"items": [
        {"id": "D-1", "typ_dyspozycji": "magazyn", "modul_zrodlowy": "zlecenia",
         "status": "nowa", "obiekt_id": "zlecenie:0001:surowiec:SUR1",
         "meta": {"zlecenie_id": "0001", "surowiec": "SUR1"}}]})
    before = snapshot(data)
    issue, = [issue for issue in run(data)["issues"] if issue["code"] == "DISPATCH_UNIT"]
    assert "plan szt, Magazyn mm" in issue["message"]
    assert repair_destination(issue)[:3] == ("planowanie", "0001", "materials")
    assert snapshot(data) == before


def test_invalid_dispatch_row_is_reported_without_rewriting(tmp_path):
    data = make_data(tmp_path)
    write(data / "dyspozycje" / "dyspozycje.json", {"items": [{"id": "D1"}, {"id": "D1"}]})
    before = snapshot(data)
    report = run(data)
    assert any(issue["area"] == "dispatches" and issue["code"] == "INVALID_JSON" for issue in report["issues"])
    assert snapshot(data) == before
