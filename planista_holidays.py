"""Polskie święta ustawowe do oznaczeń w kalendarzu, bez odczytu grafiku.

Lista: art. 1 ustawy o dniach wolnych od pracy (Dz.U. 2025 poz. 296).
https://eli.gov.pl/eli/DU/2025/296/ogl
"""
from datetime import date, timedelta
from functools import lru_cache


_FIXED = {
    (1, 1): "Nowy Rok",
    (5, 1): "Święto Państwowe",
    (5, 3): "Święto Konstytucji 3 Maja",
    (8, 15): "Wniebowzięcie NMP",
    (11, 1): "Wszystkich Świętych",
    (11, 11): "Święto Niepodległości",
    (12, 25): "Boże Narodzenie",
    (12, 26): "Drugi dzień Bożego Narodzenia",
}


def _easter(year):
    """Datowanie Wielkanocy w kalendarzu gregoriańskim (Meeus/Jones/Butcher)."""
    golden = year % 19
    century, remainder = divmod(year, 100)
    quarter_century, century_rest = divmod(century, 4)
    solar = (century + 8) // 25
    lunar = (century - solar + 1) // 3
    epact = (19 * golden + century - quarter_century - lunar + 15) % 30
    leap, leap_rest = divmod(remainder, 4)
    correction = (32 + 2 * century_rest + 2 * leap - epact - leap_rest) % 7
    full = (golden + 11 * epact + 22 * correction) // 451
    month, day = divmod(epact + correction - 7 * full + 114, 31)
    return date(year, month, day + 1)


@lru_cache(maxsize=32)
def _holiday_dates(year):
    easter = _easter(year)
    result = {date(year, month, day): name for (month, day), name in _FIXED.items()}
    for offset, name in ((0, "Wielkanoc"), (1, "Poniedziałek Wielkanocny"),
                         (49, "Zielone Świątki"), (60, "Boże Ciało")):
        result[easter + timedelta(days=offset)] = name
    if year >= 2011:
        result[date(year, 1, 6)] = "Święto Trzech Króli"
    if year >= 2025:
        result[date(year, 12, 24)] = "Wigilia Bożego Narodzenia"
    return result


def holiday_name(day):
    """Zwróć nazwę święta lub pusty tekst; weekendy liczymy w widoku."""
    return _holiday_dates(day.year).get(day, "")



def is_workday(day):
    """Kalendarz planistyczny: pon.–pt., z pominięciem polskich świąt."""
    return day.weekday() < 5 and not holiday_name(day)


def weekday_holidays_between(start, finish):
    """Święta w dni powszednie w przedziale [start, finish)."""
    return sum(
        start <= day < finish and day.weekday() < 5
        for year in range(start.year, finish.year + 1)
        for day in _holiday_dates(year)
    )
