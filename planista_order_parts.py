"""Plan partii wyrobu bez rozdzielania zlecenia ani jego rezerwacji."""
from decimal import Decimal, InvalidOperation

MAX_PARTS = 100
PRINT_DIAGRAMS_KEY = "planista.print_part_diagrams"


def part_diagrams_enabled(cfg):
    """Na kartach partii domyślnie zostawiamy kompaktową tabelę cięcia."""
    return cfg.get(PRINT_DIAGRAMS_KEY, False) is True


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


def _nonnegative(value):
    """Czytaj zapisane ilości bez zamiany błędnych liczb na polecenie cięcia."""
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return Decimal(0)
    return number if number.is_finite() and number > 0 else Decimal(0)


def _part_weights(order, parts):
    """Zapisany plan po przeliczeniu może obejmować tylko końcówkę zlecenia."""
    total = sum(parts)
    scope = min(Decimal(total), _nonnegative(order.get("pozostalo", total)))
    used = total - scope
    weights = []
    end = 0
    for part in parts:
        start, end = end, end + part
        weights.append(max(Decimal(0), end - max(used, start)))
    return weights


def _allocate_pieces(amount, weights):
    """Zaokrąglij liczbę odcinków raz, potem rozdziel bez gubienia sztuk."""
    from decimal import ROUND_CEILING
    from fractions import Fraction

    count = int(amount.to_integral_value(rounding=ROUND_CEILING))
    total = sum(weights)
    if not total or count <= 0:
        return [0] * len(weights)
    quotas = [Fraction(weight) * count / Fraction(total) for weight in weights]
    results = [int(quota) for quota in quotas]
    order = sorted(range(len(weights)), key=lambda index: (-(quotas[index] - results[index]), index))
    for index in order[:count - sum(results)]:
        results[index] += 1
    return results


def saved_parts(order):
    """Podział widoczny w wielu miejscach, wyłącznie po zapisaniu."""
    try:
        return validate_parts(order.get("ilosc"), order.get("partie") or [])
    except ValueError:
        return []


def part_quantities(order, amount, parts):
    """Te same ilości planu dla podglądu operacji i karty A4."""
    return _allocate_pieces(_nonnegative(amount), _part_weights(order, parts))


def _part_semi_columns(semi, weights):
    """Trzy kolumny karty zgodne ze sobą: potrzeba = magazyn + do wykonania."""
    stock = _nonnegative(semi.get("z_magazynu", 0))
    need = _nonnegative(semi.get("potrzeba"))
    make = _nonnegative(semi.get("do_wykonania", semi.get("ilosc", need - stock)))
    counts = _allocate_pieces(make, weights)
    # Wielkość półproduktu zaokrąglamy globalnie do liczby fizycznych sztuk,
    # nie osobno w każdej partii. Zapasu nie zaokrąglamy.
    targets = _allocate_pieces(max(need, sum(counts) + stock), weights)
    for index, count in enumerate(counts):
        shortage = max(0, count - targets[index])
        if shortage:
            targets[index] += shortage
            for other in range(len(targets)):
                shift = min(shortage, max(0, targets[other] - counts[other]))
                targets[other] -= shift
                shortage -= shift
                if not shortage:
                    break
    columns = []
    left = stock
    for target, count in zip(targets, counts):
        available = min(left, max(0, target - count))
        columns.append((count + available, available, count))
        left -= available
    return columns


def order_parts_for_mobile(order):
    """Plan partii w jednostkach liczbowych i bez zgadywania postępu."""
    parts = saved_parts(order)
    weights = _part_weights(order, parts)
    result = [
        {"numer": i, "ilosc": qty, "zakres": float(weight), "polprodukty": {}}
        for i, (qty, weight) in enumerate(zip(parts, weights), 1)
    ]
    for code, semi in (order.get("plan_polprodukty") or {}).items():
        if isinstance(semi, dict):
            for part, (needed, stock, count) in zip(result, _part_semi_columns(semi, weights)):
                part["polprodukty"][str(code)] = {
                    "potrzeba": float(needed), "z_magazynu": float(stock), "do_wykonania": count,
                }
    return result


def cutting_parts(order, raw_summary, parts):
    """Podziel istniejący plan odcinków; nie przeliczaj BOM, zapasów ani wykonania."""
    from decimal import ROUND_CEILING

    units = {"mm", "milimetr", "milimetry", "milimetrów"}
    weights = _part_weights(order, parts)
    result = [
        {"number": index, "quantity": qty, "scope": weight, "semis": {}, "plan": {}, "raw": {}}
        for index, (qty, weight) in enumerate(zip(parts, weights), 1)
    ]
    saw = _nonnegative(order.get("rzaz_mm", 2))
    allocated_mm = {}
    for code, semi in (order.get("plan_polprodukty") or {}).items():
        if not isinstance(semi, dict):
            continue
        raw = semi["surowiec"] if isinstance(semi.get("surowiec"), dict) else {}
        raw_code = str(raw.get("kod") or raw.get("id") or "").strip()
        info = raw_summary.get(raw_code, {})
        unit = str(info.get("jednostka") or raw.get("jednostka") or "").strip().lower()
        length = _nonnegative(raw.get("ilosc_na_szt"))
        linear = bool(raw_code and unit in units and length)
        for part, (needed, stock, count) in zip(result, _part_semi_columns(semi, weights)):
            if not needed:
                continue
            plan_row = {
                **semi, "nazwa": semi.get("nazwa") or code,
                "potrzeba": needed, "z_magazynu": stock, "do_wykonania": count,
                "surowiec": {**raw, "kod": raw_code, "jednostka": "mm" if linear else unit},
            }
            part["plan"][code] = plan_row
            if count <= 0 or not linear:
                continue
            part["semis"][code] = plan_row
            data = part["raw"].setdefault(raw_code, {
                "nazwa": info.get("nazwa") or raw.get("nazwa") or raw_code,
                "jednostka": "mm",
                "dlugosc_sztangi_mm": _nonnegative(info.get("dlugosc_sztangi_mm")),
                "net_mm": Decimal(0),
                "longest_mm": Decimal(0),
            })
            need = count * (length + saw)
            data["net_mm"] += need
            data["longest_mm"] = max(data["longest_mm"], length + saw)
            allocated_mm[raw_code] = allocated_mm.get(raw_code, Decimal(0)) + need

    for part in result:
        for code, rec in part["raw"].items():
            # Norma strat należy do zlecenia. Rozdziel ją według długości
            # fizycznych cięć, ale nigdy poniżej wymaganej długości odcinków.
            size = rec["dlugosc_sztangi_mm"]
            net = rec["net_mm"]
            total = allocated_mm[code]
            reserve = max(Decimal(0), _nonnegative(raw_summary.get(code, {}).get("ilosc")) - total)
            rec["ilosc"] = net + reserve * net / total
            if not size:
                rec["blad_ciecia"] = "Brak standardowej długości sztangi."
            elif rec["longest_mm"] > size:
                rec["blad_ciecia"] = "Odcinek z rzazem nie mieści się w standardowej sztandze."
            else:
                rec["sztangi_potrzebne"] = int((rec["ilosc"] / size).to_integral_value(
                    rounding=ROUND_CEILING,
                ))
    return result
