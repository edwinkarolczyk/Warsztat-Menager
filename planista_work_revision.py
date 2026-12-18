"""Lokalny skład jednego zlecenia, jawny podgląd i ochrony prac rozpoczętych."""
from __future__ import annotations

from copy import deepcopy
from math import isfinite

LINEAR = {"mm", "milimetr", "milimetry", "milimetrów"}
EPS = 1e-9


def expanded_components(order, qty):
    if "lokalny_sklad" in order:
        return {code: {**row, "ilosc": row["na_wyrob"] * qty}
                for code, row in order["lokalny_sklad"].items()}
    import bom
    return bom.compute_bom_for_prd(order["produkt"], qty, version=order.get("version"))


def revision_label(order):
    number = order.get("rewizja_planu")
    return f"R{number:02d}" if isinstance(number, int) and number >= 2 else ""


def row_locked(order, code):
    """Także cofnięta operacja zostawia ślad fizycznej pracy."""
    if any((order.get(key) or {}).get(code) for key in (
        "postep_operacji_polproduktow", "postep_operacji_partii",
        "wykonano_polprodukty", "nadprodukcja_polproduktow_zaksiegowana",
    )):
        return True
    events = order.get("historia") or []
    return any(code.casefold() in str(e.get("co") or "").casefold()
               and ("operac" in str(e.get("co") or "").casefold()
                    or "wykonano" in str(e.get("co") or "").casefold()
                    or "półprodukt" in str(e.get("co") or "").casefold())
               and not e.get("rewizja_planu")
               for e in events if isinstance(e, dict))


def _num(value, label):
    try:
        value = float(str(value).strip().replace(",", "."))
    except (ValueError, TypeError):
        raise ValueError(f"{label}: wpisz liczbę.") from None
    if not isfinite(value) or value <= 0:
        raise ValueError(f"{label}: wpisz dodatnią, skończoną liczbę.")
    return value


def preview_revision(order, *, code, value, add=False):
    import bom
    import zlecenia_logika as ZL
    from planista_order_version import _fingerprint
    from planista_batch_progress import guard_replan_result
    from planista_print_history import PRINT_PENDING, PRINT_UNCONFIRMED, print_status

    if order.get("archiwum") or order.get("brak_bom") or str(order.get("status", "")).casefold() in {
        "anulowane", "zakończone", "zamknięte", "do akceptacji",
    }:
        raise ValueError("To zlecenie nie ma aktywnego planu do zmiany.")
    if any(order.get(key) for key in (
        "materialy_oczekujace", "wykonano", "materialy_rozliczono_do",
        "nadprodukcja_wyrobu_zaksiegowana", "nadprodukcja_zaksiegowana_prod",
    )):
        raise ValueError("Zgłoszono już gotowe wyroby lub rozliczono materiał. Nie zmieniaj ich składu w tym zleceniu.")
    if print_status(order) in {PRINT_PENDING, PRINT_UNCONFIRMED}:
        raise ValueError("Najpierw wyjaśnij stan poprzedniego wydruku w kolejce.")
    qty = _num(order.get("ilosc"), "Ilość zlecenia")
    old_plan = order.get("plan_polprodukty") or {}
    if not old_plan:
        raise ValueError("Brak zapisanego planu do porównania.")
    if not code or "/" in code or "\\" in code or code in {".", ".."}:
        raise ValueError("Wybierz półprodukt.")
    if add and any(key.casefold() == code.casefold() for key in old_plan):
        raise ValueError("Półprodukt o tym kodzie jest już w planie.")
    if (code in old_plan) == bool(add):
        raise ValueError("Półprodukt już jest w planie albo nie ma go wśród zapisanych pozycji.")
    if row_locked(order, code):
        raise ValueError(f"{code}: ta pozycja ma już historię wykonania. Jej wymiar zostaje bez zmian.")

    overrides = dict(order.get("korekty_polproduktow") or {})
    components = deepcopy(order.get("lokalny_sklad") or {})
    if not components:
        for key, row in old_plan.items():
            components[key] = {field: deepcopy(row.get(field)) for field in
                               ("nazwa", "czynnosci", "surowiec", "norma_strat_procent")}
            components[key]["na_wyrob"] = float(row.get("wyliczone", row.get("potrzeba", 0)) or 0) / qty
    if add:
        card = bom.get_polprodukt(code)
        components[code] = {
            "nazwa": card.get("nazwa") or code, "czynnosci": list(card.get("czynnosci") or []),
            "surowiec": dict(card.get("surowiec") or {}),
            "norma_strat_procent": float(card.get("norma_strat_procent", card.get("norma_strat_proc", 0)) or 0),
            "na_wyrob": _num(value, "Sztuk półproduktu na wyrób"),
        }
    component = components[code]
    sr = component.get("surowiec") or {}
    raw_code = str(sr.get("kod") or sr.get("id") or "")
    unit = str(ZL._raw_definitions().get(raw_code, {}).get("jednostka") or sr.get("jednostka") or "").lower()
    if not raw_code or not unit:
        raise ValueError("Półprodukt nie ma kompletnej definicji surowca.")
    if not add:
        if unit not in LINEAR:
            raise ValueError("Długość zmienisz tylko dla surowca liczonego w mm.")
        new_length = _num(value, "Nowa długość odcinka [mm]")
        if abs(new_length - float(sr.get("ilosc_na_szt") or 0)) <= EPS:
            raise ValueError("Wpisz inną długość odcinka.")
        sr["ilosc_na_szt"] = new_length
        # Kartoteka/magazyn półproduktów identyfikuje kod, nie lokalny wymiar.
        component["bez_zapasu_polproduktu"] = True
    if unit in LINEAR:
        _num(sr.get("ilosc_na_szt"), "Długość odcinka [mm]")
        for other, old_row in old_plan.items():
            old_raw = old_row.get("surowiec") or {}
            if other != code and raw_code == str(old_raw.get("kod") or old_raw.get("id") or "") and row_locked(order, other):
                raise ValueError(f"{code} i rozpoczęty {other} korzystają z {raw_code}. WM nie wie, z której sztangi już cięto. Nie zmienia wspólnego rozkroju.")
    cut = order.get("rzaz_mm")
    cut = ZL.DEFAULT_CUT_MM if cut is None else float(cut)
    frozen = {key: float(row.get("z_magazynu") or 0) for key, row in old_plan.items() if key != code}
    plan, materials = ZL.build_production_plan(
        order["produkt"], qty, cut_mm=cut, version=order.get("version"),
        overrides=overrides, local_components=components, frozen_stock=frozen,
        released_semis=order.get("rezerwacje_polprodukty"),
    )
    if any(row.get("blad_ciecia") for raw, row in materials.items() if raw == raw_code):
        raise ValueError(materials[raw_code]["blad_ciecia"])
    for key in old_plan.keys() - {code}:
        # Nie dotykaj zamrożonej technologii ani zakresu innych pozycji.
        fields = ("czynnosci", "surowiec", "potrzeba", "do_wykonania", "z_magazynu")
        if any(old_plan[key].get(f) != plan[key].get(f) for f in fields):
            raise ValueError(f"{key}: zmieniła się inna pozycja. Nie zapisano rewizji.")
    candidate = {**order, "plan_polprodukty": plan, "lokalny_sklad": components,
                 "polprodukty_z_magazynu_baza": {key: row["z_magazynu"] for key, row in plan.items()}}
    guard_replan_result(old_plan, candidate)
    mag = ZL.read_magazyn()
    stock_view = {raw: mag.get(raw, {}) for raw in materials}
    raw_available = {
        raw: float(rec.get("dostepne") or 0) + min(
            float(rec.get("rezerwacje") or 0),
            float((order.get("rezerwacje_surowce") or {}).get(raw) or 0),
        ) for raw, rec in stock_view.items()
    }
    return {
        "plan_polprodukty": plan, "zapotrzebowanie_surowce": materials, "blocked": "",
        "lokalny_sklad": components, "polprodukty_z_magazynu_baza": candidate["polprodukty_z_magazynu_baza"],
        "token": _fingerprint([order, code, plan, materials, components, stock_view]),
        "raw_available": raw_available,
    }
