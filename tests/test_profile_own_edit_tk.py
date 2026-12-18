# version: 1.0
import tkinter as tk
from tkinter import ttk

import gui_profile


def _texts(widget):
    out = []
    try:
        text = str(widget.cget("text") or "")
    except Exception:
        text = ""
    if text:
        out.append(text)
    for child in widget.winfo_children():
        out.extend(_texts(child))
    return out


def test_regular_profile_shows_own_edit_and_no_admin_banner(monkeypatch):
    monkeypatch.setattr(
        gui_profile._BaseProfileView,
        "_render_simple_profile",
        lambda _self, _parent: None,
    )
    calls = []
    monkeypatch.setattr(
        gui_profile.ProfileView,
        "_open_edit_profile",
        lambda _self: calls.append("edit"),
    )

    root = tk.Tk()
    try:
        parent = ttk.Frame(root)
        parent.pack(fill="both", expand=True)
        view = gui_profile.ProfileView.__new__(gui_profile.ProfileView)
        gui_profile.ProfileView._render_simple_profile(view, parent)
        root.update_idletasks()

        texts = _texts(parent)
        assert "Mój profil" in texts
        assert "Edytuj mój profil" in texts
        assert "Administracja profili" not in texts
        assert "Ustawienia profili" not in texts

        button = next(
            child
            for frame in parent.winfo_children()
            for child in frame.winfo_children()
            if isinstance(child, ttk.Button)
            and str(child.cget("text")) == "Edytuj mój profil"
        )
        button.invoke()
        assert calls == ["edit"]
    finally:
        root.destroy()


def test_profile_reopens_same_login_summary_without_touching_marker(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    import login_summary_runtime as summary

    monkeypatch.setattr(gui_profile._BaseProfileView, "_render_simple_profile", lambda *_: None)
    marker = tmp_path / "login_summary.json"
    monkeypatch.setattr(summary, "_state_path", lambda: marker)
    old = datetime(2026, 12, 14, 8, 0, tzinfo=timezone.utc)
    now = datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc)
    seen_thresholds = []
    monkeypatch.setattr(summary, "_now_utc", lambda: now)
    monkeypatch.setattr(summary, "_unread_pm", lambda login: [])
    monkeypatch.setattr(summary, "_active_user_dysp", lambda login: ([], []))
    monkeypatch.setattr(summary, "_active_tool_tasks", lambda login: [])
    monkeypatch.setattr(summary, "_activity_since", lambda login, since: seen_thresholds.append(since) or [])
    summary._save_login_marker("Edwin", old)

    root = tk.Tk()
    root.active_login = "Edwin"
    try:
        # Podsumowanie bez nowych spraw nie wyskakuje automatycznie.
        assert not summary.show_login_summary(root, "Edwin")
        before = marker.read_bytes()
        assert summary._last_login("Edwin") == now
        panel = ttk.Frame(root)
        panel.pack(fill="both")
        profile = gui_profile.ProfileView.__new__(gui_profile.ProfileView)
        profile.login = "Edwin"
        profile._render_simple_profile(panel)
        root.update_idletasks()
        button = next(
            child for section in panel.winfo_children() for child in section.winfo_children()
            if isinstance(child, ttk.Button) and child.cget("text") == "Podsumowanie logowania"
        )
        button.invoke()
        first = root._wm_login_summary_window
        assert first.winfo_exists()
        assert "Brak spraw wymagających uwagi." in _texts(first)
        assert any(old.astimezone().strftime("%d-%m-%y") in text for text in _texts(first))
        assert marker.read_bytes() == before
        button.invoke()
        assert first is root._wm_login_summary_window
        first.destroy()
        button.invoke()
        second = root._wm_login_summary_window
        assert second is not first and second.winfo_exists()
        assert seen_thresholds == [old, old, old, old]
        assert marker.read_bytes() == before

        assert not summary.show_login_summary(root, "Inny", from_profile=True)
        other_panel = ttk.Frame(root)
        profile.login = "Inny"
        profile._render_simple_profile(other_panel)
        assert "Podsumowanie logowania" not in _texts(other_panel)

        root.active_login = "Gość"
        summary.reset_login_summary_session(root)
        assert not second.winfo_exists()
        assert not summary.show_login_summary(root, "Edwin", from_profile=True)
        assert marker.read_bytes() == before
    finally:
        root.destroy()
