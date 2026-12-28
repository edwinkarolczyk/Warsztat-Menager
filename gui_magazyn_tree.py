"""Drzewko rodzaju i wymiaru, bez agregacji stanów."""
from collections import defaultdict
import re

from warehouse_material_suggestions import display_family_size, material_group_keys


def _natural(value):
    return tuple((1, int(part)) if part.isdigit() else (0, part) for part in re.split(r"(\d+)", value))


def group_material_rows(rows):
    families = {}
    for item_id, item, values in rows:
        family, size = display_family_size(item, item_id)
        family_key, size_key = material_group_keys(item, item_id)
        group = families.setdefault(family_key, (family, defaultdict(list)))
        group[1][size_key].append((item_id, size, values))
    for kind in sorted(families, key=_natural):
        family, sizes = families[kind]
        variants = []
        for key in sorted(sizes, key=lambda val: (not val, _natural(val))):
            cards = sizes[key]
            label = cards[0][1] or "Brak wymiaru"
            variants.append((key, label, cards))
        yield kind, family, variants
