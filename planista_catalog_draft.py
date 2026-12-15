"""Stan zapisu całej karty w Planiscie."""
from tkinter import TclError, Toplevel, messagebox, ttk

DIRTY_STYLE = "WM.CatalogDirty.TButton"
DIRTY_YELLOW = "#ffeb00"
DIRTY_FOREGROUND = "#111111"


def configure_dirty_style(style):
    if style.lookup(DIRTY_STYLE, "background") == DIRTY_YELLOW:
        return
    style.configure(
        DIRTY_STYLE, background=DIRTY_YELLOW, foreground=DIRTY_FOREGROUND,
        bordercolor="#8c6900", focuscolor=DIRTY_FOREGROUND,
    )
    style.map(
        DIRTY_STYLE, background=[("pressed", "#e7c600"), ("active", "#fff350")],
        foreground=[("!disabled", DIRTY_FOREGROUND)],
    )


class CatalogDraft:
    """Porównuje aktualny formularz z ostatnim wczytanym lub pustym stanem."""

    def __init__(self, save_button, snapshot, photo=None):
        self.button = save_button
        self.snapshot = snapshot
        self.photo = photo
        self.caption = str(save_button.cget("text"))
        self.normal_style = str(save_button.cget("style"))
        self.identity = ""
        self.saved_fields = snapshot()
        self.style = ttk.Style(save_button)
        self.traces = []
        save_button.bind("<Destroy>", self._unwatch, add="+")
        if photo is not None:
            photo.on_change = self.refresh

    def watch(self, *variables):
        for variable in variables:
            self.traces.append((variable, variable.trace_add("write", self.refresh)))

    def _unwatch(self, _event):
        for variable, trace in self.traces:
            try:
                variable.trace_remove("write", trace)
            except TclError:
                pass
        self.traces.clear()
        if self.photo is not None:
            self.photo.on_change = None

    @property
    def pending(self):
        return bool(self.photo is not None and self.photo.pending) or self.snapshot() != self.saved_fields

    def mark_clean(self, identity=""):
        self.identity = identity
        self.saved_fields = self.snapshot()
        self.refresh()

    def refresh(self, *_args):
        if self.pending:
            configure_dirty_style(self.style)
            self.button.configure(style=DIRTY_STYLE, text=f"{self.caption} • niezapisane zmiany")
        else:
            self.button.configure(style=self.normal_style, text=self.caption)

    def confirm_discard(self):
        return not self.pending or messagebox.askyesno(
            "Niezapisane zmiany",
            "Ta karta ma niezapisane zmiany. Odrzucić je?\n"
            "Wybierz Nie, żeby wrócić i zapisać kartę.",
            default=messagebox.NO,
            parent=self.button,
        )



def confirm_planista_exit(root, content=None):
    """Wspólna bramka przy zmianie modułu, wylogowaniu i kończeniu WM."""
    content = content if content is not None else getattr(root, "main_content", None)
    if content is not None and content.winfo_exists():
        for child in content.winfo_children():
            confirm = getattr(child, "confirm_leave_catalog", None)
            if callable(confirm) and not confirm():
                return False
    def confirm_dialogs(parent):
        for child in getattr(parent, "winfo_children", lambda: ())():
            if not isinstance(child, Toplevel):
                continue
            if not confirm_dialogs(child):
                return False
            confirm = getattr(child, "_wm_confirm_order_draft", None)
            if callable(confirm) and not confirm():
                return False
        return True

    return confirm_dialogs(root)
