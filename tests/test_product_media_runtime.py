from pathlib import Path

from PIL import Image

from planista_product_media_runtime import resolve_product_media, store_product_media


def test_store_product_photo_and_create_thumbnail(tmp_path):
    source = tmp_path / "source.png"
    Image.new("RGB", (1200, 800), "white").save(source)
    data = tmp_path / "data"

    stored = store_product_media(data, "PR-001", "zdjecie", source)

    original = resolve_product_media(data, stored["path"])
    thumbnail = resolve_product_media(data, stored["thumbnail"])
    assert original is not None and original.is_file()
    assert thumbnail is not None and thumbnail.is_file()
    with Image.open(thumbnail) as image:
        assert image.width <= 480
        assert image.height <= 360


def test_technical_drawing_is_not_supported(tmp_path):
    source = tmp_path / "drawing.jpg"
    Image.new("RGB", (80, 60), "white").save(source)
    import pytest
    with pytest.raises(ValueError, match="wyłącznie zdjęcie produktu"):
        store_product_media(tmp_path / "data", "PR-002", "rysunek_techniczny", source)


def test_missing_media_is_handled_without_error(tmp_path):
    assert resolve_product_media(tmp_path, "produkty_media/missing/photo.jpg") is None


def test_media_path_cannot_escape_data_directory(tmp_path):
    assert resolve_product_media(tmp_path, "../outside.jpg") is None


def test_replacing_media_keeps_previous_file_for_archived_versions(tmp_path):
    data = tmp_path / "data"
    first = tmp_path / "first.png"
    second = tmp_path / "second.png"
    Image.new("RGB", (20, 20), "white").save(first)
    Image.new("RGB", (30, 30), "black").save(second)

    old = store_product_media(data, "PR-004", "zdjecie", first)
    new = store_product_media(data, "PR-004", "zdjecie", second)

    assert old["path"] != new["path"]
    assert resolve_product_media(data, old["path"]).is_file()
    assert resolve_product_media(data, new["path"]).is_file()


def test_thumbnail_rotates_phone_photo_without_changing_original(tmp_path):
    from planista_product_media_runtime import order_product_preview

    source = tmp_path / "sideways.jpg"
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (120, 80)).save(source, exif=exif)
    stored = store_product_media(tmp_path / "data", "PR", "zdjecie", source)
    record = {"zdjecie": stored["path"], "zdjecie_miniatura": stored["thumbnail"]}
    data = tmp_path / "data"
    assert (data / stored["path"]).read_bytes() == source.read_bytes()
    assert order_product_preview(data, record, (200, 200)).size == (80, 120)
    (data / stored["thumbnail"]).unlink()
    assert order_product_preview(data, record, (200, 200)).size == (80, 120)


def test_failed_semiproduct_import_does_not_leave_broken_photo(tmp_path):
    import pytest
    from planista_semiproduct_media_runtime import store_semiproduct_photo

    source = tmp_path / "broken.jpg"
    source.write_bytes(b"not an image")
    with pytest.raises(OSError):
        store_semiproduct_photo(tmp_path / "data", "POL-001", source)
    assert list((tmp_path / "data").glob("**/*.*")) == []
