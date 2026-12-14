"""Plan partii wyrobu bez rozdzielania zlecenia ani jego rezerwacji."""
from decimal import Decimal, InvalidOperation

MAX_PARTS = 100


def _positive_int(value, label):
    try:
        number = Decimal(str(value).strip())
        if number.is_finite() and 0 < number <= 10**12 and number == int(number):
            return int(number)
    except (InvalidOperation, ValueError):
        pass
    raise ValueError(f"{label}: wpisz dodatnią liczbę całkowitą.")


def split_evenly(total, count):
    total = _positive_int(total, "Ilość zlecenia")
    count = _positive_int(count, "Liczba partii")
    if not 2 <= count <= min(MAX_PARTS, total):
        raise ValueError(f"Podaj od 2 do {min(MAX_PARTS, total)} partii wyrobu.")
    base, remainder = divmod(total, count)
    return [base + (index < remainder) for index in range(count)]


def validate_parts(total, parts):
    if parts == []:
        return []
    if not isinstance(parts, (list, tuple)) or not 2 <= len(parts) <= MAX_PARTS:
        raise ValueError(f"Podaj od 2 do {MAX_PARTS} partii albo zostaw pole puste.")
    total = _positive_int(total, "Ilość zlecenia")
    values = [_positive_int(part, f"Partia {i}") for i, part in enumerate(parts, 1)]
    if sum(values) != total:
        raise ValueError(f"Partie dają {sum(values)} szt.; zlecenie ma {total} szt.")
    return values


def parse_parts(total, text):
    return validate_parts(total, text.replace(",", ";").split(";") if text.strip() else [])


def parts_html(order):
    parts = order.get("partie")
    if not parts:
        return ""
    try:
        values = validate_parts(order.get("ilosc"), parts)
    except ValueError:
        # Zmiana ilości przez Excel/WMM nie ma kasować ręcznego podziału.
        return ("<div class='bom-warning'>Partie wymagają korekty: "
                "ich suma nie odpowiada aktualnej ilości zlecenia.</div>")
    cards = "".join(
        f"<div class='part-card'><span class='check-box'></span>"
        f"Partia {i}/{len(values)} · <b>{qty} szt.</b></div>"
        for i, qty in enumerate(values, 1)
    )
    return (f"<div class='part-title'><b>PARTIE PRODUKCYJNE: {len(values)}"
            f" · RAZEM {sum(values)} szt.</b></div><div class='part-grid'>{cards}</div>")
