"""Kompaktowy wybór operacji w karcie półproduktu."""
import tkinter as tk
from tkinter import font as tkfont, ttk


MAX_COLUMNS = 5


def operation_columns(width: int, label_widths: list[int], chrome: int) -> int:
    # Very long descriptions may wrap; they must not force all the other
    # operations back into two columns on a wide window.
    cell = max(150, min(210, max(label_widths, default=0) + chrome))
    return max(2, min(MAX_COLUMNS, len(label_widths), width // cell))


def _wrap_pixels(text, width, measure):
    lines = []
    remaining = text
    while remaining and measure(remaining) > width:
        split = 1
        while split < len(remaining) and measure(remaining[:split + 1]) <= width:
            split += 1
        word_end = remaining.rfind(" ", 0, split + 1)
        if word_end > 0:
            split = word_end
        lines.append(remaining[:split].rstrip())
        remaining = remaining[split:].lstrip()
    if remaining:
        lines.append(remaining)
    return "\n".join(lines)


class OperationsGrid(ttk.Frame):
    """Przechowuje zaznaczenia w kolejności technologii, niezależnie od układu."""
    def __init__(self, parent, *, single_column=False):
        super().__init__(parent, takefocus=False)
        self.single_column = single_column
        self._active = ""
        self._choices = {}
        self.style = ttk.Style(self)
        self.label_font = tkfont.nametofont("TkDefaultFont", root=self)
        self.chrome = max(40, self.label_font.measure("MMMM") + 12)
        self.canvas = tk.Canvas(
            self, height=max(96, self.label_font.metrics("linespace") * 7),
            width=1, highlightthickness=0, borderwidth=0, takefocus=False,
        )
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrollbar.pack(side="right", fill="y")
        if self.single_column:
            self.horizontal = ttk.Scrollbar(self, orient="horizontal", command=self.canvas.xview)
            self.canvas.configure(xscrollcommand=self.horizontal.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.checks = ttk.Frame(self.canvas)
        self.window = self.canvas.create_window((0, 0), window=self.checks, anchor="nw")
        self.canvas.bind("<Configure>", self._resize)
        self.checks.bind("<Configure>", self._update_scroll_region)
        self.bind("<<ThemeChanged>>", self._sync_theme, add="+")
        for widget in (self.canvas, self.checks):
            self._bind_wheel(widget)
        self._sync_theme()

    def _sync_theme(self, _event=None):
        background = self.style.lookup("TFrame", "background")
        if background:
            self.canvas.configure(background=background)

    def _update_scroll_region(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox(self.window))

    def _bind_wheel(self, widget):
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            widget.bind(event, self._wheel, add="+")

    def _wheel(self, event):
        if self.canvas.yview() == (0.0, 1.0):
            return
        direction = -1 if event.num == 4 or event.delta > 0 else 1
        self.canvas.yview_scroll(direction, "units")
        return "break"

    def _resize(self, event):
        self._layout(event.width)

    def _layout(self, width):
        label_widths = [self.label_font.measure(label) for label in self._choices]
        if self.single_column:
            columns = 1
            content_width = max(width, max(label_widths, default=0) + self.chrome + 12)
            if content_width > width:
                if not self.horizontal.winfo_manager():
                    self.horizontal.pack(side="bottom", fill="x", before=self.canvas)
            elif self.horizontal.winfo_manager():
                self.horizontal.pack_forget()
                self.canvas.xview_moveto(0)
        else:
            columns = operation_columns(width, label_widths, self.chrome)
            content_width = width
        self.canvas.itemconfigure(self.window, width=content_width)
        self.columns = columns
        for column in range(MAX_COLUMNS):
            self.checks.columnconfigure(
                column, weight=int(column < columns), uniform="ops" if column < columns else "",
            )
        text_width = max(24, width // columns - self.chrome)
        for index, (label, (_, button)) in enumerate(self._choices.items()):
            button.configure(text=label if self.single_column else _wrap_pixels(label, text_width, self.label_font.measure))
            button.grid(row=index // columns, column=index % columns, sticky="ew", padx=(4, 8), pady=2)

    def selected(self):
        return [label for label, (var, _) in self._choices.items() if var.get()]

    def set_selection(self, names):
        keys = {name.casefold() for name in names}
        for label, (var, _) in self._choices.items():
            var.set(label.casefold() in keys)

    def set_choices(self, choices, selected=()):
        choices = list(dict.fromkeys(choices))
        if choices != list(self._choices):
            for _, button in self._choices.values():
                button.destroy()
            self._choices.clear()
            for label in choices:
                checked = tk.BooleanVar(self)
                button = ttk.Checkbutton(
                    self.checks, text=label, variable=checked,
                    command=lambda name=label: self._changed(name),
                )
                button.bind("<FocusIn>", lambda _event, name=label: self.reveal(name), add="+")
                self._bind_wheel(button)
                self._choices[label] = (checked, button)
            self._layout(max(1, self.canvas.winfo_width()))
            self.canvas.yview_moveto(0)
            if self._active not in self._choices:
                self._active = ""
        self.set_selection(selected)

    def active_label(self):
        return self._active

    def _changed(self, name):
        self._active = name
        self.event_generate("<<OperationsChanged>>")

    def reveal(self, name):
        label = next((label for label in self._choices if label.casefold() == name.casefold()), "")
        if not label:
            return
        self._active = label
        button = self._choices[label][1]

        def scroll():
            if not button.winfo_exists():
                return
            content = self.checks.winfo_height()
            top = button.winfo_y()
            bottom = top + button.winfo_height()
            offset = self.canvas.canvasy(0)
            visible = self.canvas.winfo_height()
            if top < offset:
                self.canvas.yview_moveto(top / max(1, content))
            elif bottom > offset + visible:
                self.canvas.yview_moveto((bottom - visible) / max(1, content))

        self.after_idle(scroll)
