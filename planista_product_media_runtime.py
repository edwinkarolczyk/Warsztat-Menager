"""Przechowywanie i odczyt zdjęć w danych WM, również dla starszych kartotek."""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageOps

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp"}
_IMAGE_ERRORS = (OSError, ValueError, RuntimeError, SyntaxError, Image.DecompressionBombError)
_MAX_FILE_SIZE = 30 * 1024 * 1024
_MAX_PIXELS = 40_000_000


def load_photo(path: Path, size: tuple[int, int]) -> Image.Image:
    if path.suffix.casefold() not in IMAGE_SUFFIXES:
        raise ValueError("Wybierz zdjęcie w formacie JPG, PNG, GIF, BMP, TIFF lub WEBP.")
    if path.stat().st_size > _MAX_FILE_SIZE:
        raise ValueError("Zdjęcie przekracza 30 MB. Zmniejsz plik i spróbuj ponownie.")
    with Image.open(path) as source:
        if source.width * source.height > _MAX_PIXELS:
            raise ValueError("Zdjęcie przekracza 40 megapikseli.")
        source.draft("RGB", size)
        image = ImageOps.exif_transpose(source)
        image.thumbnail(size, Image.Resampling.LANCZOS)
        return image.convert("RGBA")


def resolve_product_media(data_dir: str | Path, relative_path: str | None) -> Path | None:
    if not relative_path:
        return None
    root = Path(data_dir).resolve()
    try:
        candidate = (root / str(relative_path)).resolve()
        candidate.relative_to(root)
        return candidate if candidate.is_file() else None
    except (OSError, ValueError, RuntimeError):
        return None


def order_product_preview(data_dir, product, size, *, original=False):
    """Przygotuj obraz z kartoteki bez opuszczania aktywnego katalogu danych."""
    keys = ("zdjecie", "zdjecie_miniatura") if original else ("zdjecie_miniatura", "zdjecie")
    for key in keys:
        try:
            path = resolve_product_media(data_dir, product.get(key))
            if path is not None:
                return load_photo(path, size)
        except _IMAGE_ERRORS:
            continue
    return None


def store_catalog_photo(data_dir, identity, source, *, semi=False):
    root = Path(data_dir).resolve()
    source_path = Path(source)
    safe_id = re.sub(r"[^0-9A-Za-z._-]+", "_", str(identity or "").strip()).strip("._")
    if not safe_id:
        raise ValueError("Nieprawidłowe oznaczenie pozycji.")
    folder = (root / ("polprodukty_media" if semi else "produkty_media") / safe_id[:100]).resolve()
    folder.relative_to(root)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"zdjecie_{uuid4().hex}"
    original = folder / f"{name}{source_path.suffix.casefold()}"
    thumbnail = folder / f"{name}_miniatura.jpg"
    try:
        if source_path.stat().st_size > _MAX_FILE_SIZE:
            raise ValueError("Zdjęcie przekracza 30 MB. Zmniejsz plik i spróbuj ponownie.")
        if original.suffix not in IMAGE_SUFFIXES:
            raise ValueError("Wybierz plik graficzny.")
        shutil.copyfile(source_path, original)
        image = load_photo(original, (480, 360))
        background = Image.new("RGB", image.size, "white")
        background.paste(image, mask=image.getchannel("A"))
        background.save(thumbnail, "JPEG", quality=84, optimize=True)
    except Exception:
        for path in (original, thumbnail):
            path.unlink(missing_ok=True)
        raise
    return {
        "zdjecie": original.relative_to(root).as_posix(),
        "zdjecie_miniatura": thumbnail.relative_to(root).as_posix(),
    }


def store_product_media(data_dir, symbol, kind, source):
    if kind != "zdjecie":
        raise ValueError("Obsługiwane jest wyłącznie zdjęcie produktu.")
    stored = store_catalog_photo(data_dir, symbol, source)
    return {"path": stored["zdjecie"], "thumbnail": stored["zdjecie_miniatura"]}
