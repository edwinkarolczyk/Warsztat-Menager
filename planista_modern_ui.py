"""Warstwa prezentacji Planisty, bez dostępu do danych produkcyjnych."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from tkinter import TclError, ttk

from ui_theme import get_theme_color

PREFIX = "WMPlanista."
HIDDEN_NOTEBOOK = PREFIX + "Hidden.TNotebook"


def _preference_file() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    return (Path(local) if local else Path.home() / ".config") / "WarsztatMenager" / "planista_view.json"


def load_modern_preference() -> bool:
    try:
        options = json.loads(_preference_file().read_text(encoding="utf-8"))
        return not isinstance(options, dict) or options.get("modern") is not False
    except (OSError, ValueError):
        return True


def save_modern_preference(value: bool) -> None:
    target = _preference_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as handle:
            temporary = Path(handle.name)
            json.dump({"modern": bool(value)}, handle)
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _mix(a: str, b: str, widget, percent: float) -> str:
    rgb_a = widget.winfo_rgb(a)
    rgb_b = widget.winfo_rgb(b)
    return "#" + "".join(f"{round((left * (1-percent) + right * percent) / 257):02x}"
                         for left, right in zip(rgb_a, rgb_b))


# Foreground and background are paired. Keep both when a row is inactive;
# only selection should override the tags. Use darker tints than the WM accent.
ROW_COLORS = {
    "neutral": ("#283c52", "#e7f2ff"),
    "success": ("#1e4534", "#d0f7df"),
    "ready": ("#284530", "#dbf6d8"),
    "warning": ("#493b22", "#ffe4a0"),
    "error": ("#492831", "#ffd9df"),
    "archive": ("#34383f", "#e2e5eb"),
}
ORDER_ROW_COLORS = {
    "active": "neutral", "done": "success", "ready": "ready",
    "approval": "warning", "overdue": "error", "archived": "archive",
}


def apply_row_colors(tree, tags, *, modern=False):
    style = ttk.Style(tree)
    name = PREFIX + ("ModernRows.Treeview" if modern else "ClassicRows.Treeview")
    bg = get_theme_color("bg" if modern else "bg_alt")
    fg = get_theme_color("fg")
    selected = _mix(bg, get_theme_color("selection"), tree, .46 if modern else .52)
    styles = dict(background=bg, fieldbackground=bg, foreground=fg)
    if modern:
        styles.update(rowheight=27, borderwidth=0, relief="flat")
        style.configure(name + ".Heading", background=get_theme_color("bg_alt"), foreground=fg,
                        padding=(7, 7), borderwidth=0, relief="flat", font=("Segoe UI", 9, "bold"))
    style.configure(name, **styles)
    # An !selected background map overrides row tags even on an unfocused tree.
    style.map(name, background=[("selected", selected)], foreground=[("selected", "#ffffff")])
    tree.configure(style=name)
    for tag, semantic in tags.items():
        row_bg, row_fg = ROW_COLORS[semantic]
        tree.tag_configure(tag, background=row_bg, foreground=row_fg)


def configure_styles(widget) -> None:
    theme = ttk.Style(widget)
    bg = get_theme_color("bg", fallback="#17191c")
    panel = get_theme_color("bg_alt", fallback="#212427")
    fg = get_theme_color("fg", fallback="#f1f3f5")
    dim = get_theme_color("fg_dim", fallback="#b8bec5")
    line = get_theme_color("border", fallback="#33373d")
    accent = get_theme_color("selection", fallback="#da4654")
    selected = _mix(bg, accent, widget, .38)
    hover = _mix(panel, fg, widget, .08)

    theme.configure(PREFIX + "TFrame", background=bg)
    theme.configure(PREFIX + "Surface.TFrame", background=panel)
    theme.configure(PREFIX + "TLabel", background=bg, foreground=fg)
    theme.configure(PREFIX + "Surface.TLabel", background=panel, foreground=fg)
    theme.configure(PREFIX + "Muted.TLabel", background=panel, foreground=dim)
    theme.configure(PREFIX + "Title.TLabel", background=panel, foreground=fg, font=("Segoe UI", 13, "bold"))
    theme.configure(PREFIX + "TLabelframe", background=bg, borderwidth=0, relief="flat")
    theme.configure(PREFIX + "TLabelframe.Label", background=bg, foreground=fg, font=("Segoe UI", 10, "bold"))
    for name in ("TButton", "TMenubutton", "Active.TButton", "TRadiobutton", "TCheckbutton"):
        active = name == "Active.TButton"
        style = PREFIX + name
        theme.configure(style, background=selected if active else panel, foreground=fg,
                        borderwidth=0, focuscolor=accent, bordercolor=panel, relief="flat", padding=(9, 5))
        theme.map(style, background=[("pressed", selected), ("selected", selected), ("active", hover)],
                  foreground=[("disabled", get_theme_color("fg_disabled", fallback="#8f9499"))])
    for name in ("TEntry", "TCombobox", "TSpinbox"):
        style = PREFIX + name
        theme.configure(style, fieldbackground=panel, background=panel, foreground=fg,
                        bordercolor=line, lightcolor=panel, darkcolor=panel, relief="flat", padding=4)
        theme.map(style, fieldbackground=[("readonly", panel)], foreground=[("readonly", fg)])
    tree = PREFIX + "Treeview"
    theme.configure(tree, background=bg, fieldbackground=bg, foreground=fg, rowheight=27, borderwidth=0, relief="flat")
    theme.map(tree, background=[("selected", selected)], foreground=[("selected", fg)])
    theme.configure(tree + ".Heading", background=panel, foreground=fg, padding=(7, 7),
                    borderwidth=0, relief="flat", font=("Segoe UI", 9, "bold"))
    theme.map(tree + ".Heading", background=[("active", hover)])
    for name in (PREFIX + "TNotebook", HIDDEN_NOTEBOOK):
        theme.configure(name, background=bg, borderwidth=0, tabmargins=0)
        theme.configure(name + ".Tab", background=panel, foreground=fg, padding=(11, 6), borderwidth=0)
        theme.map(name + ".Tab", background=[("selected", selected), ("active", hover)])
    theme.layout(HIDDEN_NOTEBOOK + ".Tab", [])


_BASE_CLASSES = {
    "TFrame", "TLabel", "TLabelframe", "TButton", "TMenubutton", "TRadiobutton",
    "TCheckbutton", "TEntry", "TCombobox", "TSpinbox", "Treeview", "TNotebook",
}


def apply_styles(widget, enabled: bool) -> None:
    """Mapuj style normalne, nie nadpisuj semantycznych stanów ani ich callbacków."""
    if enabled:
        configure_styles(widget)

    def visit(part):
        try:
            if isinstance(part, ttk.Widget):
                current = str(part.cget("style") or "")
                if not enabled and getattr(part, "_wm_planista_restore_style", False):
                    # Żółty Zapisz albo kontekstowy przycisk mógł zmienić własny styl.
                    if current.startswith(PREFIX):
                        part.configure(style=part._wm_planista_original_style)
                    part._wm_planista_restore_style = False
                elif enabled:
                    widget_class = part.winfo_class()
                    explicit = current in {"WM.H1.TLabel", "WM.Card.TLabel", "WM.Button.TButton", "Toolbutton"}
                    if widget_class in _BASE_CLASSES and (not current or current == widget_class or explicit):
                        part._wm_planista_original_style = current
                        part._wm_planista_restore_style = True
                        part.configure(style=PREFIX + widget_class)
            for child in part.winfo_children():
                visit(child)
        except TclError:
            pass

    visit(widget)
