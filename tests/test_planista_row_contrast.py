import os
import tkinter as tk
from tkinter import ttk

import pytest

import planista_modern_ui as ui
import ui_theme


def _luminance(widget, color):
    rgb = [v / 65535 for v in widget.winfo_rgb(color)]
    channels = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in rgb]
    return sum(v * w for v, w in zip(channels, (.2126, .7152, .0722)))


def _contrast(widget, a, b):
    low, high = sorted([_luminance(widget, a), _luminance(widget, b)])
    return (high + .05) / (low + .05)


@pytest.mark.parametrize("scheme", list(ui_theme.THEMES))
def test_planista_row_pairs_and_selection_remain_readable(scheme, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if os.environ.get("WM_REQUIRE_TK_TESTS"):
            raise
        pytest.skip(str(exc))
    try:
        for name in ("_ACTIVE_THEME_NAME", "_ACTIVE_PALETTE", "_THEME_STYLES_CONFIGURED"):
            monkeypatch.setattr(ui_theme, name, getattr(ui_theme, name))
        ui_theme._THEME_STYLES_CONFIGURED = None
        ui_theme.apply_theme(root, scheme=scheme)
        tree = ttk.Treeview(root)
        style = ttk.Style(root)
        for modern in (False, True):
            ui.apply_row_colors(tree, ui.ORDER_ROW_COLORS, modern=modern)
            style_name = tree.cget("style")
            assert all(pattern[0] == "selected" for pattern in style.map(style_name, "background"))
            bg = style.lookup(style_name, "background")
            selected_bg = style.lookup(style_name, "background", ["selected"])
            assert bg != selected_bg
            assert _contrast(tree, style.lookup(style_name, "foreground"), selected_bg) >= 4.5
            for tag in ui.ORDER_ROW_COLORS:
                assert not tree.tag_configure(tag, "background")
                fg = tree.tag_configure(tag, "foreground")
                assert _contrast(tree, bg, fg) >= 4.5
                assert _contrast(tree, selected_bg, fg) >= 4.5
    finally:
        root.destroy()
