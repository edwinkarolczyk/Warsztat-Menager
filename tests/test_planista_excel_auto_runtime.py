# WM-VERSION: 0.1

from pathlib import Path

import planista_excel_auto_runtime as AUTO
import planista_excel_runtime as RUNTIME
import planista_auto_print_runtime as AUTO_PRINT


def test_excel_is_parsed_from_detached_copy(tmp_path):
    source = tmp_path / "plan.xlsx"
    source.write_bytes(b"excel-test-bytes")
    seen = {}

    def parser(copy_path):
        copy_path = Path(copy_path)
        seen["copy"] = copy_path
        assert copy_path != source
        assert copy_path.is_file()
        assert copy_path.read_bytes() == source.read_bytes()
        return {"ok": True}

    result = AUTO.parse_from_detached_copy(source, parser)

    assert result == {"ok": True}
    assert source.is_file()
    assert source.read_bytes() == b"excel-test-bytes"
    assert not seen["copy"].exists()


def test_auto_state_is_persisted_under_planista_dir(monkeypatch, tmp_path):
    planista_dir = tmp_path / "data" / "planista"
    monkeypatch.setattr(AUTO, "_planista_dir", lambda: planista_dir)

    AUTO.save_auto_state(
        enabled=True,
        source_path=r"C:\Plan\plan.xlsx",
        interval_minutes=5,
        auto_accept=True,
        auto_print=True,
        pending_print_order_ids=["000101"],
    )
    # Częściowy zapis nie może wyzerować pozostałych ustawień automatu.
    AUTO.save_auto_state(enabled=False, source_path=r"C:\Plan\plan.xlsx")
    state = AUTO.load_auto_state()

    assert state == {
        "enabled": False,
        "source_path": r"C:\Plan\plan.xlsx",
        "source_path_b": "",
        "source_sheet": "",
        "source_sheet_b": "",
        **dict.fromkeys(AUTO._SCAN_FIELDS, ""),
        "interval_minutes": 5,
        "auto_accept": True,
        "auto_print": True,
        "pending_print_order_ids": ["000101"],
    }
    assert (planista_dir / "excel_auto_state.json").is_file()


def test_pending_count_counts_only_create_and_update(monkeypatch):
    monkeypatch.setattr(
        RUNTIME,
        "build_order_sync_plan",
        lambda _payload: {
            "items": [
                {"action": "Utwórz"},
                {"action": "Aktualizuj"},
                {"action": "Bez zmian"},
                {"action": "Chronione"},
            ]
        },
    )

    assert RUNTIME._pending_sync_count({"rows": [{}]}) == 2


def test_excel_actions_are_explicit_and_monitoring_is_not_exposed():
    source = Path("planista_excel_dual_ui.py").read_text(encoding="utf-8")
    assert '"1. Sprawdź teraz"' in source
    assert '"2. Zatwierdź wybrane…"' in source
    assert '"3. Drukuj zapisane…"' in source
    assert "Monitoruj wskazane pliki" not in source


def test_manual_and_auto_analysis_use_same_detached_copy_path():
    source = Path("planista_excel_runtime.py").read_text(encoding="utf-8")

    assert "parse_from_detached_copy(original, _parse)" in source
    assert 'payload["source_path"] = str(original)' in source



def test_auto_interval_is_clamped_to_one_through_sixty_minutes():
    assert AUTO.normalize_interval_minutes(0) == 1
    assert AUTO.normalize_interval_minutes(1) == 1
    assert AUTO.normalize_interval_minutes(15) == 15
    assert AUTO.normalize_interval_minutes(999) == 60
    assert AUTO.interval_ms(2) == 120_000


def test_login_compatibility_hook_never_starts_an_excel_job():
    class Root:
        def after(self, *_args, **_kwargs):
            raise AssertionError("Nie uruchamiaj automatu bez polecenia.")

    root = Root()
    RUNTIME.start_global_excel_watcher(root)
    assert not hasattr(root, "_wm_excel_watch_owner")


def test_print_target_requires_saved_and_approved_excel_order():
    approved = {"id": "0001", "status": "nowe", "planista_excel": {"typ": "plan_excel"}}
    assert RUNTIME._approved_excel_order(approved)
    assert not RUNTIME._approved_excel_order({"id": "0001", "status": "nowe"})
    assert not RUNTIME._approved_excel_order({**approved, "status": "do akceptacji"})
    assert not RUNTIME._approved_excel_order({**approved, "archiwum": {"kto": "WM"}})


def test_auto_print_prepares_same_work_order_without_browser_print_script(monkeypatch, tmp_path):
    target = tmp_path / "zlecenie_000101.html"
    monkeypatch.setattr(AUTO_PRINT, "_work_order_output_path", lambda _order: target)
    monkeypatch.setattr(
        AUTO_PRINT,
        "_work_order_html",
        lambda _order: (
            "<html><body>KARTA"
            "<script>window.addEventListener('load',()=>setTimeout(()=>window.print(),250));</script>"
            "</body></html>"
        ),
    )

    path = AUTO_PRINT.prepare_work_order_card({"id": "000101"})

    assert path == target
    content = target.read_text(encoding="utf-8")
    assert "KARTA" in content
    assert "window.print()" not in content


def test_auto_print_dispatches_to_windows_printer_and_registers_event(monkeypatch, tmp_path):
    import types
    import planista_print_history as history
    import zlecenia_logika as ZL

    monkeypatch.setattr(ZL, "list_zlecenia", lambda: [])
    target = tmp_path / "zlecenie_000101.html"
    monkeypatch.setattr(AUTO_PRINT, "_work_order_output_path", lambda _order: target)
    monkeypatch.setattr(AUTO_PRINT, "_work_order_html", lambda _order: "<html>KARTA</html>")
    monkeypatch.setattr(AUTO_PRINT, "os", types.SimpleNamespace(name="nt"))
    calls = []
    monkeypatch.setattr(AUTO_PRINT, "_windows_print", lambda path: calls.append(path) or "mock")
    monkeypatch.setattr(history, "print_history_path", lambda: tmp_path / "rejestr.json")

    AUTO_PRINT.dispatch_work_order_print({"id": "000101"}, user="test", source="test")

    assert calls == [target]
    assert [event["stan"] for event in history.print_events("000101")] == [
        history.PRINT_PENDING, history.PRINT_SENT,
    ]
    assert history.print_events("000101")[-1]["uzytkownik"] == "test"
