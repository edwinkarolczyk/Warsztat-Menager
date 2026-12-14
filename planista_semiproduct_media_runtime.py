"""Zgodne wstecznie pomocniki dla zdjęć półproduktów."""
from planista_product_media_runtime import (
    resolve_product_media as resolve_semiproduct_photo,
    store_catalog_photo,
)


def store_semiproduct_photo(data_dir, code, source):
    return store_catalog_photo(data_dir, code, source, semi=True)
