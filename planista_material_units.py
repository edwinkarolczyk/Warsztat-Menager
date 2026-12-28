"""Equivalent unit labels share a scale; changing scale requires replanning."""


def unit_key(value):
    text = str(value or "").strip().casefold().rstrip(".")
    for key, names in (
        ("mm", {"mm", "milimetr", "milimetry", "milimetrów"}),
        ("m", {"m", "mb", "m.b", "metr", "metry", "metrów"}),
        ("szt", {"szt", "sztuka", "sztuki", "sztuk"}),
        ("oczek", {"oczko", "oczka", "oczek"}),
        ("kg", {"kg", "kilogram", "kilogramy", "kilogramów"}),
    ):
        if text in names:
            return key
    return text


def conflicting_units(left, right):
    a, b = unit_key(left), unit_key(right)
    return bool(a and b and a != b)


def conflict_caption(saved, current, *, source="kartoteka"):
    return f"Niezgodna jednostka: plan {unit_key(saved)}, {source} {unit_key(current)}."


def legacy_eye_count(saved, current):
    """Old chain cards stored eye quantities under the generic piece label."""
    return unit_key(saved) == "szt" and unit_key(current) == "oczek"


def changes_length_scale(saved, current):
    """Reject explicit reinterpreting a length as a count (or a different scale)."""
    return conflicting_units(saved, current) and bool(
        {unit_key(saved), unit_key(current)} & {"mm", "m"}
    )
