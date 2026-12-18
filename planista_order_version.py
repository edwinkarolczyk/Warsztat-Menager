"""Jawne porównanie i zmiana wersji BOM przed rozpoczęciem produkcji."""
from __future__ import annotations

import hashlib
import json

from packaging.version import InvalidVersion, Version


def newer_version(order: dict) -> str | None:
    import bom

    code = str(order.get("produkt") or "").strip()
    if not code:
        return None
    try:
        active = bom.get_produkt(code)
        target = str(active.get("version") or "").strip()
        current = str(order.get("version") or "").strip()
        if not target or not active.get("is_default") or not bom._product_components(active):
            return None
        if not current:
            # Nie zgadujemy wersji w historycznych zleceniach bez oznaczenia.
            return None
        return target if Version(target) > Version(current) else None
    except (OSError, InvalidVersion, KeyError, TypeError):
        return None


def change_block(order: dict) -> str:
    if order.get("lokalny_sklad"):
        return "Zlecenie ma lokalną rewizję. Zmiana wersji całego BOM nadpisałaby jej skład."
    status = str(order.get("status") or "").strip().casefold()
    if order.get("archiwum") or status in {
        "zakończone", "zakończony", "anulowane", "anulowany", "zamknięte",
    }:
        return "Zlecenie jest zakończone, anulowane lub w archiwum."
    if status in {"w trakcie", "w produkcji", "rozpoczęte"} or any(
        order.get(key) for key in (
            "production_started_at", "wykonano_polprodukty", "postep_operacji_polproduktow",
            "postep_operacji_partii", "materialy_oczekujace",
            "nadprodukcja_polproduktow_zaksiegowana",
        )
    ) or any(float(order.get(key) or 0) > 0 for key in (
        "wykonano", "materialy_rozliczono_do", "nadprodukcja_wyrobu_zaksiegowana",
        "nadprodukcja_zaksiegowana_prod",
    )):
        return "Produkcja już ruszyła. WM nie miesza wersji w jednym zleceniu; rozpoczęte partie zachowują swój plan."
    if float(order.get("ilosc") or 0) <= 0:
        return "Zlecenie nie ma dodatniej ilości do zaplanowania."
    return ""


def _fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def preview_change(order: dict, target: str) -> dict:
    import zlecenia_logika as ZL
    from planista_print_history import PRINT_PENDING, print_status

    if newer_version(order) != target:
        raise ValueError("Dostępna wersja produktu zmieniła się. Otwórz ponownie porównanie.")
    cut = order.get("rzaz_mm")
    plan, materials = ZL.build_production_plan(
        order["produkt"], float(order["ilosc"]),
        cut_mm=ZL.DEFAULT_CUT_MM if cut is None else float(cut), version=target,
        released_semis=order.get("rezerwacje_polprodukty"),
    )
    if not plan:
        raise ValueError("Nowa wersja nie ma składu do zaplanowania.")
    block = change_block(order)
    printed = print_status(order)
    if not block and printed == PRINT_PENDING:
        block = "Wydruk jest w kolejce. Poczekaj na potwierdzenie wysłania przed zmianą wersji."
    # Szkic zawiera m.in. stary plan, bieżącą wersję i zmiany w samym zleceniu.
    # Stan magazynu i definicje wchodzą do odcisku również z wynikiem podglądu.
    return {
        "target": target, "previous": str(order["version"]),
        "plan_polprodukty": plan, "zapotrzebowanie_surowce": materials,
        "blocked": block, "print_status": printed,
        "token": _fingerprint([order, target, plan, materials, printed]),
    }


def comparison_lines(order: dict, preview: dict) -> list[str]:
    from planista_order_parts import cutting_parts, saved_parts

    def amount(value):
        return f"{float(value or 0):g}"

    def semi_text(row):
        if not row:
            return "—"
        raw = row.get("surowiec") or {}
        size = f" · odcinek {amount(raw['ilosc_na_szt'])} {raw.get('jednostka', '')}" if raw.get("ilosc_na_szt") else ""
        return (f"{amount(row.get('potrzeba'))} szt. "
                f"(z magazynu {amount(row.get('z_magazynu'))}, "
                f"do wykonania {amount(row.get('do_wykonania'))}){size}")

    def raw_text(row):
        if not row:
            return "—"
        text = f"{amount(row.get('ilosc'))} {row.get('jednostka', '')}".strip()
        if row.get("sztangi_potrzebne") is not None:
            text += f" · {row['sztangi_potrzebne']} sztang"
        if row.get("blad_ciecia"):
            text += f" · {row['blad_ciecia']}"
        return text

    lines = ["PÓŁPRODUKTY  ·  OBECNIE → PO ZMIANIE"]
    old_plan = order.get("plan_polprodukty") or {}
    new_plan = preview["plan_polprodukty"]
    for code in sorted(old_plan.keys() | new_plan.keys()):
        old, new = old_plan.get(code) or {}, new_plan.get(code) or {}
        lines += [f"{(new or old).get('nazwa') or code} [{code}]",
                  f"  {semi_text(old)} → {semi_text(new)}"]
    old_raw = order.get("zapotrzebowanie_surowce") or {}
    new_raw = preview["zapotrzebowanie_surowce"]
    lines.extend(["", "SUROWCE I ROZKRÓJ  ·  OBECNIE → PO ZMIANIE"])
    if not (old_raw or new_raw):
        lines.append("Brak cięcia lub zużycia surowca.")
    for code in sorted(old_raw.keys() | new_raw.keys()):
        old, new = old_raw.get(code) or {}, new_raw.get(code) or {}
        lines.append(f"{(new or old).get('nazwa') or code} [{code}]: {raw_text(old)} → {raw_text(new)}")

    parts = saved_parts(order)
    if parts and not preview["blocked"]:
        lines += ["", "ROZKRÓJ W PARTIACH  ·  OBECNIE → PO ZMIANIE"]
        old_parts = cutting_parts(order, old_raw, parts)
        new_parts = cutting_parts({**order, "plan_polprodukty": new_plan}, new_raw, parts)
        for before, after in zip(old_parts, new_parts):
            lines.append(f"Partia {after['number']} · {after['quantity']} szt.")
            for code in sorted(before["raw"].keys() | after["raw"].keys()):
                lines.append(f"  {code}: {raw_text(before['raw'].get(code))} → {raw_text(after['raw'].get(code))}")
    return lines
