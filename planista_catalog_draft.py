"""Stan zapisu całej karty w Planiscie."""
from tkinter import TclError, messagebox, ttk

DIRTY_STYLE = "WM.CatalogDirty.TButton"
DIRTY_YELLOW = "#ffeb00"
DIRTY_FOREGROUND = "#111111"


class CatalogDraft:
    """Porównuje aktualny formularz z ostatnim wczytanym lub pustym stanem."""

    def __init__(self, save_button, snapshot, photo):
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
        self.photo.on_change = None

    @property
    def pending(self):
        return self.photo.pending or self.snapshot() != self.saved_fields

    def mark_clean(self, identity=""):
        self.identity = identity
        self.saved_fields = self.snapshot()
        self.refresh()

    def refresh(self, *_args):
        if self.pending:
            if self.style.lookup(DIRTY_STYLE, "background") != DIRTY_YELLOW:
                self.style.configure(
                    DIRTY_STYLE,
                    background=DIRTY_YELLOW, foreground=DIRTY_FOREGROUND,
                    bordercolor="#8c6900", focuscolor=DIRTY_FOREGROUND,
                )
                self.style.map(
                    DIRTY_STYLE,
                    background=[("pressed", "#e7c600"), ("active", "#fff350")],
                    foreground=[("!disabled", DIRTY_FOREGROUND)],
                )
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
