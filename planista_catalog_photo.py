"""Wspólny panel zdjęcia dla karty produktu i półproduktu."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import ImageTk

from planista_product_media_runtime import (
    IMAGE_SUFFIXES,
    load_photo,
    order_product_preview,
    resolve_product_media,
    store_catalog_photo,
)
from ui_utils import _msg_error

_KEYS = ("zdjecie", "zdjecie_miniatura")


class CatalogPhoto(ttk.Frame):
    def __init__(self, parent, data_dir, *, save_button, semi=False):
        super().__init__(parent)
        self.data_dir = data_dir
        self.semi = semi
        self.save_button = save_button
        self.save_caption = str(save_button.cget("text"))
        self.preview = ttk.Button(self, text="Podgląd", command=self.open_preview)
        self.preview.pack(side="left", padx=(0, 6))
        self.choose = ttk.Button(self, command=self.choose_file)
        self.choose.pack(side="left", padx=(0, 4))
        self.detach = ttk.Button(self, text="Odepnij", command=self.remove)
        self.detach.pack(side="left", padx=(0, 4))
        self.undo = ttk.Button(self, text="Cofnij", command=self.reset)
        self.undo.pack(side="left", padx=(0, 6))
        self.status = ttk.Label(self)
        self.status.pack(side="left", fill="x", expand=True)
        self.load_record({})

    @property
    def pending(self):
        return self.source is not None or self.removed

    def confirm_discard(self):
        return not self.pending or messagebox.askyesno(
            "Niezapisane zdjęcie",
            "Zmiana zdjęcia nie jest zapisana. Odrzucić ją?\n"
            "Wybierz Nie, żeby wrócić i zapisać kartę.",
            default=messagebox.NO,
            parent=self,
        )

    def load_record(self, record, identity=""):
        self.identity = identity
        self.saved = {key: str(record.get(key) or "") for key in _KEYS}
        self.reset()

    def reset(self):
        self.source = None
        self.removed = False
        self.refresh()

    def remove(self):
        self.source = None
        self.removed = any(self.saved.values())
        self.refresh()

    def image_for(self, size, *, original=False):
        if self.removed:
            return None
        if self.source is not None:
            try:
                return load_photo(self.source, size)
            except Exception:
                return None
        return order_product_preview(self.data_dir, self.saved, size, original=original)

    def choose_file(self):
        selected = filedialog.askopenfilename(
            parent=self,
            title="Wybierz zdjęcie",
            filetypes=[("Obrazy", " ".join(f"*{s}" for s in sorted(IMAGE_SUFFIXES)))],
        )
        if not selected:
            return
        try:
            candidate = Path(selected)
            image = load_photo(candidate, (76, 52))
        except Exception as exc:
            _msg_error(self, "Zdjęcie", f"Nie można wczytać zdjęcia.\n{exc}")
            return
        self.source = candidate
        self.removed = False
        self.refresh(image)

    def refresh(self, image=None):
        image = self.image_for((76, 52)) if image is None else image
        self.picture = ImageTk.PhotoImage(image, master=self) if image is not None else None
        attached = not self.removed and (self.source is not None or any(self.saved.values()))
        self.preview.configure(image=self.picture or "", state="normal" if self.picture else "disabled")
        self.choose.configure(text="Zmień zdjęcie…" if attached else "Dodaj zdjęcie…")
        self.detach.configure(state="normal" if attached else "disabled")
        self.undo.configure(state="normal" if self.pending else "disabled")
        self.save_button.configure(
            text=f"{self.save_caption} • zmiana zdjęcia" if self.pending else self.save_caption,
        )
        if self.removed:
            status = "Odpięcie po zapisaniu karty"
        elif self.source is not None:
            status = "Nowe zdjęcie · zapisz kartę" if self.picture else "Plik źródłowy niedostępny"
        elif not attached:
            status = "Brak zdjęcia"
        elif not self.picture:
            status = "Nie można odczytać zdjęcia"
        elif not resolve_product_media(self.data_dir, self.saved["zdjecie"]):
            status = "Tylko miniatura · brak oryginału"
        else:
            status = "Zdjęcie zapisane"
        self.status.configure(text=status)

    def open_preview(self):
        size = (
            max(160, min(1100, self.winfo_screenwidth() - 90)),
            max(120, min(800, self.winfo_screenheight() - 160)),
        )
        image = self.image_for(size, original=True)
        if image is None:
            _msg_error(self, "Zdjęcie", "Nie można otworzyć podglądu zdjęcia.")
            self.refresh()
            return
        viewer = tk.Toplevel(self)
        viewer.title("Zdjęcie półproduktu" if self.semi else "Zdjęcie produktu")
        viewer.transient(self.winfo_toplevel())
        picture = ImageTk.PhotoImage(image, master=viewer)
        panel = ttk.Label(viewer, image=picture, padding=8)
        panel.image = picture
        panel.pack()
        ttk.Button(viewer, text="Zamknij", command=viewer.destroy).pack(pady=(0, 8))
        viewer.bind("<Escape>", lambda _event: viewer.destroy())
        viewer.focus_set()

    def save_with(self, record, identity, save, existing):
        new = None
        try:
            if self.source is not None:
                new = store_catalog_photo(self.data_dir, identity, self.source, semi=self.semi)
            updated = {key: existing[key] for key in _KEYS if key in existing}
            if new is not None:
                updated = new
            elif self.removed:
                updated = dict.fromkeys(_KEYS, "")
            # Przy edycji innego pola w starej kartotece nie dodawaj pustych pól.
            payload = dict(record)
            payload.update(updated)
            save(payload)
        except Exception as exc:
            if new is not None:
                for value in new.values():
                    try:
                        path = resolve_product_media(self.data_dir, value)
                        if path is not None:
                            path.unlink()
                    except OSError:
                        pass
            _msg_error(self, "Zapis karty", f"Nie udało się zapisać karty.\n{exc}")
            return False
        return True
