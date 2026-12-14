from __future__ import annotations

import time

import pytest

from services import wm_exe_updates as updates


def make_run(run_id, sha="1234567", **overrides):
    return dict(id=run_id, head_sha=sha + "0" * 33, head_branch=updates.BRANCH,
                status="completed", conclusion="success") | overrides


def artifact(name, **overrides):
    return dict(name=name, expired=False, size_in_bytes=99999) | overrides


def test_installer_is_from_successful_windows_run_and_prefers_installer_only():
    def fetch(url):
        if url == updates.RUNS_URL:
            return {"workflow_runs": [
                make_run(8, status="in_progress", conclusion=None),
                make_run(7, head_branch="main"),
                make_run(6, conclusion="failure"),
                make_run(5),
                make_run(4, "abcdef0"),
            ]}
        if "/5/" in url:
            return {"artifacts": [
                artifact("WarsztatMenager-9.9.9-1234567", expired=True),
                artifact("WarsztatMenager-9.9.8-7654321"),
                artifact("WarsztatMenager-9.9.7-1234567", size_in_bytes=0),
                artifact("WarsztatMenager-1.10.0-1234567"),
                artifact("WarsztatMenager-Instalator-1.10.0-1234567",
                         archive_download_url="https://invalid.example/ignored"),
            ]}
        if "/4/" in url:
            return {"artifacts": [artifact("WarsztatMenager-Instalator-1.9.0-abcdef0")]}
        pytest.fail(f"unexpected request: {url}")

    found = updates.latest_installer(fetch)
    assert found == updates.Installer("1.10.0", 5, "WarsztatMenager-Instalator-1.10.0-1234567")
    assert found.url == f"https://github.com/{updates.REPO}/actions/runs/5#artifacts"
    assert updates.version_key("1.10.0") > updates.version_key("1.9.11")


def test_no_active_artifact_or_network_error_is_not_current():
    def fetch(url):
        if url == updates.RUNS_URL:
            return {"workflow_runs": [make_run(5)]}
        return {"artifacts": [artifact("WarsztatMenager-1.9.1-1234567", expired=True)]}
    assert updates.latest_installer(fetch) is None
    with pytest.raises(OSError):
        updates.latest_installer(lambda _: (_ for _ in ()).throw(OSError("offline")))


def test_footer_button_runs_check_and_offers_explicit_download(monkeypatch):
    import tkinter as tk
    from tkinter import ttk
    import wm_exe_update_ui as ui

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))
    opened = []
    info = updates.Installer("1.2.3", 5, "WarsztatMenager-Instalator-1.2.3-1234567")
    monkeypatch.setattr(ui, "latest_installer", lambda: info)
    monkeypatch.setattr(ui.webbrowser, "open_new_tab", lambda url: opened.append(url) or True)
    try:
        footer = ttk.Frame(root)
        footer.pack()
        button = ui.mount_installer_check(footer, root, "1.2.2")
        button.invoke()
        assert button.instate(["disabled"])
        deadline = time.monotonic() + 3
        while button.instate(["disabled"]) and time.monotonic() < deadline:
            root.update()
            time.sleep(.01)
        assert not button.instate(["disabled"])
        assert opened == []
        dialog = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
        frame = dialog.winfo_children()[0]
        labels = [w.cget("text") for w in frame.winfo_children() if isinstance(w, ttk.Label)]
        assert "Uruchomiona wersja WM: 1.2.2" in labels
        assert "Dostępna aktualizacja: 1.2.3" in labels
        actions = frame.winfo_children()[-1]
        download = next(w for w in actions.winfo_children()
                        if w.cget("text") == "Otwórz instalator na GitHub")
        download.invoke()
        assert opened == [info.url]
    finally:
        root.destroy()


def test_exe_does_not_run_the_git_startup_updater():
    from pathlib import Path
    startup = Path("start.py").read_text(encoding="utf-8").split("if __name__ == ", 1)[-1]
    assert 'if getattr(sys, "frozen", False):' in startup
    assert 'elif not restarted_after_update:' in startup
    assert startup.index('if getattr(sys, "frozen", False):') < startup.index('_wm_git_update_splash()')
