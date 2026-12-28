"""Porównanie kart surowców bez zmian w kartotece, rezerwacjach i stanach."""
from collections import defaultdict
from itertools import combinations
import re
import unicodedata


def _text(value):
    text = unicodedata.normalize("NFKD", str(value or "").casefold().replace("ł", "l"))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"(?<!\w)(?:fi|ø|⌀|φ)\s*(?=\d)", "ø", text)
    text = re.sub(r"(?<=\d)\s*[x×]\s*(?=\d)", "x", text)
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    text = re.sub(r"(?<=\d)\s*mm\b", "", text)
    return " ".join(text.split())


def _field(item, *keys):
    for key in keys:
        value = str(item.get(key) or "").strip()
        if value:
            return value
    return ""


def display_family_size(item, item_id=""):
    """Rozpoznaj nazwę widoczną w Magazynie i wymiar bez zmiany rekordu."""
    name = _field(item, "nazwa", "name")
    kind = _field(item, "rodzaj", "kategoria")
    size = _field(item, "rozmiar", "wymiar", "size", "fi")
    family = name
    # Starsze karty mają w nazwie „Drut – Ø8”, nowsze samo „Drut”.
    suffix = re.search(r"(?<=\S)(?:\s*[-–—]\s*|\s+)(?=(?:fi\s*|[Øø⌀φ]\s*)?\d)", name, re.I)
    if suffix and size and _text(name[suffix.end():]).lstrip("ø") == _text(size).lstrip("ø"):
        family = name[:suffix.start()].strip()
    if not family or _text(family) == _text(item_id):
        family = kind or name or item_id
    return family, size


def material_group_keys(item, item_id=""):
    family, size = display_family_size(item, item_id)
    family_key, size_key = _text(family), _text(size)
    if re.match(r"^(drut|rura|pret|walek)\b", family_key) and re.fullmatch(r"ø?\d+(?:\.\d+)?(?:x\d+(?:\.\d+)?)*", size_key):
        size_key = size_key.lstrip("ø")
    return family_key, size_key


def warehouse_search_text(value):
    return _text(value)


def material_suggestions(items):
    """Pary różnych ID: ta sama nazwa lub ten sam rodzaj i wymiar.

    Wejście zawiera tylko surowce. Równość pól to wskazówka, nie dowód,
    że karty da się połączyć (np. brak danych o gatunku lub powłoce).
    """
    by_name = defaultdict(list)
    by_spec = defaultdict(list)
    by_family_size = defaultdict(list)
    cards = {}
    for item_id, item in items:
        name = _field(item, "nazwa", "name")
        kind = _field(item, "rodzaj", "kategoria")
        if _text(kind) in {"surowce", "surowiec", "material", "materialy"}:
            kind = ""
        size = _field(item, "rozmiar", "wymiar", "size", "fi")
        unit = _field(item, "jednostka", "jm")
        length = _field(item, "dlugosc_sztangi_mm", "dlugosc")
        if _text(length) in {"0", "0.0"}:
            length = ""
        grade = _field(item, "gatunek", "material", "materiał")
        coating = _field(item, "powloka", "powłoka", "wykonczenie")
        values = (name, kind, size, unit, length, grade, coating)
        norms = tuple(map(_text, values))
        cards[item_id] = (values, norms)
        family, dimension = material_group_keys(item, item_id)
        if family and dimension and family != _text(item_id) and dimension not in {"-", "—", "0"}:
            by_family_size[family, dimension].append(item_id)
        if norms[0] and norms[0] != _text(item_id):
            by_name[norms[0]].append(item_id)
        if norms[1] and norms[2]:
            by_spec[norms[1:3]].append(item_id)

    matches = defaultdict(set)
    for reason, buckets in (("name", by_name), ("spec", by_spec), ("family_size", by_family_size)):
        for group in buckets.values():
            for pair in combinations(sorted(group), 2):
                matches[pair].add(reason)

    headings = ("nazwy", "rodzaj", "wymiar", "jednostka", "długość sztangi", "gatunek", "powłoka")
    rows = []
    for (a, b), matched in matches.items():
        labels_a, norms_a = cards[a]
        labels_b, norms_b = cards[b]
        # Sama wspólna nazwa (np. Profil) nie oznacza duplikatu różnych wymiarów.
        if matched == {"name"} and norms_a[2] and norms_b[2] and norms_a[2] != norms_b[2]:
            continue
        changed = [label for label, x, y in zip(headings[1:], norms_a[1:], norms_b[1:]) if x and y and x != y]
        if "family_size" in matched and "wymiar" in changed:
            changed.remove("wymiar")
        missing = [label for label, x, y in zip(headings[1:5], norms_a[1:5], norms_b[1:5])
                   if bool(x) != bool(y) or (label in {"rodzaj", "wymiar", "jednostka"} and not (x or y))]
        if changed:
            priority, hint = 2, "Sprawdź różnice"
        elif {"name", "spec"} <= matched and not missing:
            priority, hint = 0, "Możliwy duplikat"
        else:
            priority, hint = 1, "Porównaj karty"
        reasons = []
        if "name" in matched:
            reasons.append("ta sama nazwa")
        if "spec" in matched:
            reasons.append("ten sam rodzaj i wymiar")
            if "name" not in matched and not changed:
                reasons.append("sprawdź ujednolicenie nazw")
        if "family_size" in matched and "spec" not in matched:
            reasons.append("ta sama nazwa grupy i wymiar")
        if changed:
            reasons.append("różnice: " + ", ".join(changed))
        if missing:
            reasons.append("brak danych: " + ", ".join(missing))
        rows.append((priority, hint, a, labels_a, b, labels_b, "; ".join(reasons)))
    return [row[1:] for row in sorted(rows, key=lambda row: (row[0], row[2], row[4]))]
