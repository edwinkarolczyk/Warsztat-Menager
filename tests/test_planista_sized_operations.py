import pytest

from planista_operations_runtime import format_sized_operation, insert_sized_operation


@pytest.mark.parametrize(("op", "value", "holes", "expected"), [
    ("Gwintowanie", "m08", "2", "Gwintowanie (M8, 2 otwory)"),
    ("Gwintowanie", "M10x1.250", "", "Gwintowanie (M10×1,25)"),
    ("Wiercenie", "Ø 6,5 mm", "1", "Wiercenie (Ø6,5 mm, 1 otwór)"),
    ("Wiercenie", "fi 10", "12", "Wiercenie (Ø10 mm, 12 otworów)"),
])
def test_sized_labels(op, value, holes, expected):
    assert format_sized_operation(op, value, holes) == expected


@pytest.mark.parametrize(("op", "value", "holes"), [
    ("Wiercenie", "0", ""), ("Wiercenie", "M8", ""),
    ("Wiercenie", "3,3", "1.5"), ("Gwintowanie", "M8", "0"),
    ("Gwintowanie", "M8x0", ""), ("Gwintowanie", "M", ""),
])
def test_invalid_sizes_do_not_make_labels(op, value, holes):
    with pytest.raises(ValueError):
        format_sized_operation(op, value, holes)


def test_local_variant_keeps_technology_sequence():
    ops = ["Cięcie", "Wiercenie", "Gwintowanie", "Szlifowanie"]
    variant = format_sized_operation("Wiercenie", "8", "2")
    assert insert_sized_operation(ops, variant) == [
        "Cięcie", "Wiercenie", variant, "Gwintowanie", "Szlifowanie"
    ]
    assert ops == ["Cięcie", "Wiercenie", "Gwintowanie", "Szlifowanie"]



def test_operation_grid_uses_two_columns_until_all_three_labels_fit():
    from planista_operations_grid import operation_columns

    assert operation_columns(350, [50, 60, 170], 40) == 2
    assert operation_columns(629, [50, 60, 170], 40) == 2
    assert operation_columns(630, [50, 60, 170], 40) == 3


def test_grid_wraps_dimensions_without_changing_label_data():
    from planista_operations_grid import _wrap_pixels

    label = "Wiercenie (Ø6,5 mm, 4 otwory)"
    lines = _wrap_pixels(label, 14, len).splitlines()
    assert all(len(line) <= 14 for line in lines)
    assert " ".join(lines) == label
