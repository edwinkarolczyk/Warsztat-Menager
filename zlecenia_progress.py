# WM-VERSION: 0.1
# Plik: zlecenia_progress.py
# version: 1.2
# Bezpieczne rozliczanie postepu zlecen produkcyjnych.
# 1.1:
# - planowanie tylko pozostalej ilosci,
# - nadprodukcja trafia do magazynu polproduktow tylko raz,
# - rozliczenie wykonania nie zwalnia cudzych rezerwacji,
# - walidacja stanow przed zuzyciem zapobiega czesciowemu rozliczeniu,
# - kontrolowana nadprodukcja rozlicza dodatkowy materiał i gotowy produkt,
# - nieaktualne dyspozycje brakow surowca sa wstrzymywane.

from __future__ import annotations

from datetime import datetime

import bom
import logika_magazyn as LM
import zlecenia_logika as ZL


def _f(value):
    try:
        return float(value or 0)
    except Exception:
        return 0.0


def _remaining_overrides(order, remaining):
    overrides = order.get("korekty_polproduktow") or {}
    if not overrides:
        return None
    done = _f(order.get("wykonano"))
    from planista_work_revision import expanded_components
    completed = (
        expanded_components(order, done)
        if done > 0
        else {}
    )
    out = {}
    for code, total in overrides.items():
        already = _f((completed.get(code) or {}).get("ilosc"))
        out[str(code)] = max(0.0, _f(total) - already)
    return out


def _pending_materials(order):
    """Migawka nierozliczonego wykonania sprzed przeliczenia planu."""
    done = _f(order.get("wykonano"))
    settled = _f(order.get("materialy_rozliczono_do"))
    already = _f((order.get("materialy_oczekujace") or {}).get("ilosc"))
    ordered = _f(order.get("ilosc"))
    # Nadprodukcja nie należy do starego planu. Jej materiał jest liczony
    # osobno podczas rozliczenia, więc migawka zachowuje tylko część zamówioną.
    pending = max(
        0.0,
        min(done, ordered) - min(settled, ordered) - already,
    )
    if pending <= 1e-9:
        return None
    plan_qty = _f(order.get("pozostalo", order.get("ilosc")))
    if plan_qty <= 0:
        raise ValueError("Brak zakresu planu dla nierozliczonego wykonania.")
    covered = min(pending, plan_qty)
    semis, raw = _planned_consumption(order, covered / plan_qty)
    return {"ilosc": covered, "polprodukty": semis, "surowce": raw}


def _replan_remaining(order, kto="system", pending_snapshot=None, frozen_stock=None):
    """Zwalnia tylko rezerwacje tego zlecenia i planuje pozostala ilosc."""
    from planista_batch_progress import guard_replan_result, guard_replan_scope

    remaining = max(0.0, _f(order.get("ilosc")) - _f(order.get("wykonano")))
    guard_replan_scope(order, remaining)
    # Przed zastąpieniem planu zachowaj materiał na wykonane,
    # ale jeszcze nierozliczone sztuki. Rezerwacje nadal są oddzielne.
    previous = pending_snapshot if pending_snapshot is not None else _pending_materials(order)
    if previous:
        existing = order.setdefault("materialy_oczekujace", {
            "ilosc": 0.0, "polprodukty": {}, "surowce": {},
        })
        existing["ilosc"] = _f(existing.get("ilosc")) + previous["ilosc"]
        for key in ("polprodukty", "surowce"):
            dest = existing.setdefault(key, {})
            for code, amount in previous[key].items():
                dest[code] = _f(dest.get(code)) + amount

    ZL._release_reservations(
        order.get("rezerwacje_polprodukty"), kto, f"przeliczenie:{order.get('id')}"
    )
    ZL._release_reservations(
        order.get("rezerwacje_surowce"), kto, f"przeliczenie:{order.get('id')}"
    )
    order["rezerwacje_polprodukty"] = {}
    order["rezerwacje_surowce"] = {}

    plan, raw = ZL.build_production_plan(
        order["produkt"],
        remaining,
        cut_mm=(
            _f(order.get("rzaz_mm"))
            if order.get("rzaz_mm") is not None
            else ZL.DEFAULT_CUT_MM
        ),
        version=order.get("version"),
        overrides=_remaining_overrides(order, remaining),
        **({"local_components": order["lokalny_sklad"], "frozen_stock": frozen_stock}
           if "lokalny_sklad" in order else {}),
    )
    previous_plan = order.get("plan_polprodukty") or {}
    order["pozostalo"] = remaining
    order["plan_polprodukty"] = plan
    guard_replan_result(previous_plan, order)
    order["zapotrzebowanie_surowce"] = raw
    order["braki"] = ZL.check_materials(raw, 1)

    if remaining > 0 and not order.get("brak_bom"):
        order["rezerwacje_polprodukty"] = ZL._reserve_semis(
            plan, kto, f"zlecenie:{order.get('id')}"
        )
        _unused, order["rezerwacje_surowce"] = ZL.reserve_materials(
            raw,
            1,
            user=kto,
            context=f"zlecenie:{order.get('id')}",
            with_reserved=True,
        )
    order["materialy_zarezerwowane"] = bool(remaining > 0 and not order.get("brak_bom"))
    return order


def _ensure_semi_item(code):
    rec = LM.get_item(code)
    if rec:
        return rec
    card = bom.get_polprodukt(code)
    return LM.upsert_item(
        {
            "id": code,
            "nazwa": card.get("nazwa") or code,
            "typ": "półprodukt",
            "jednostka": "szt",
            "stan": 0,
            "min_poziom": 0,
            "rezerwacje": 0,
        }
    )


def _ensure_product_item(order):
    code = str(order.get("produkt") or "").strip()
    if not code:
        raise ValueError("Zlecenie nie ma przypisanego produktu.")
    rec = LM.get_item(code)
    if rec:
        item_type = str(rec.get("typ") or "").strip().casefold()
        if item_type and item_type not in {
            "produkt", "produkty", "produkt gotowy", "wyrób", "wyrob",
            "wyrób gotowy", "wyrob gotowy", "gotowy", "finished product",
        }:
            raise ValueError(
                f"Pozycja {code} istnieje w Magazynie jako typ „{rec.get('typ')}”, "
                "a nie jako produkt. Popraw kartę przed rozliczeniem nadprodukcji."
            )
        if not item_type:
            payload = dict(rec)
            payload.update(
                {
                    "id": code,
                    "nazwa": rec.get("nazwa") or code,
                    "typ": "produkt",
                    "jednostka": rec.get("jednostka") or "szt",
                }
            )
            return LM.upsert_item(payload)
        return rec
    try:
        card = ZL.read_bom(code)
    except Exception:
        card = {}
    return LM.upsert_item(
        {
            "id": code,
            "nazwa": card.get("nazwa") or code,
            "typ": "produkt",
            "jednostka": "szt",
            "stan": 0,
            "min_poziom": 0,
            "rezerwacje": 0,
        }
    )


def _unreserved_consumption(order, quantity):
    """Zapotrzebowanie dla nadwyżki, której pierwotny plan nie obejmował."""
    if quantity <= 1e-9:
        return {}, {}
    plan, raw = ZL.build_production_plan(
        order["produkt"],
        quantity,
        cut_mm=(
            _f(order.get("rzaz_mm"))
            if order.get("rzaz_mm") is not None
            else ZL.DEFAULT_CUT_MM
        ),
        version=order.get("version"), local_components=order.get("lokalny_sklad"),
    )
    semis = {
        str(code): _f(rec.get("z_magazynu"))
        for code, rec in plan.items()
        if isinstance(rec, dict) and _f(rec.get("z_magazynu")) > 1e-9
    }
    raw_amounts = {
        str(code): _f(rec.get("ilosc"))
        for code, rec in raw.items()
        if isinstance(rec, dict) and _f(rec.get("ilosc")) > 1e-9
    }
    return semis, raw_amounts


def _validate_unreserved_stock(semis, raw):
    shortages = []
    for code, amount in {**semis, **raw}.items():
        rec = LM.get_item(code) or {}
        free = max(0.0, _f(rec.get("stan")) - _f(rec.get("rezerwacje")))
        if free + 1e-9 < amount:
            shortages.append(f"{code}: potrzeba {amount:g}, wolne {free:g}")
    if shortages:
        raise ValueError(
            "Nie można rozliczyć nadprodukcji — brakuje wolnego materiału:\n"
            + "\n".join(shortages)
        )


def _credit_finished_surplus(order, kto):
    target = max(0.0, _f(order.get("wykonano")) - _f(order.get("ilosc")))
    credited = _f(order.get("nadprodukcja_wyrobu_zaksiegowana"))
    delta = max(0.0, target - credited)
    if delta <= 1e-9:
        return 0.0
    _ensure_product_item(order)
    LM.zwrot(
        str(order.get("produkt")),
        delta,
        kto,
        kontekst=f"nadprodukcja-wyrobu:{order.get('id')}",
    )
    order["nadprodukcja_wyrobu_zaksiegowana"] = credited + delta
    order.setdefault("historia", []).append(
        {
            "kiedy": datetime.now().isoformat(timespec="seconds"),
            "kto": kto,
            "co": f"nadprodukcja wyrobu -> Magazyn ({delta:g} szt.)",
        }
    )
    return delta


def _credit_new_surplus(order, old_qty, new_qty, kto):
    """Ksiegowanie nowej nadprodukcji do magazynu polproduktow, bez duplikatow."""
    done = _f(order.get("wykonano"))
    old_over = max(0.0, done - _f(old_qty))
    new_over = max(0.0, done - _f(new_qty))
    credited = _f(order.get("nadprodukcja_zaksiegowana_prod"))
    target = max(old_over, new_over)
    delta_prod = max(0.0, target - credited)
    if delta_prod <= 0:
        return {}

    from planista_work_revision import expanded_components
    expanded = expanded_components(order, delta_prod)
    if any(row.get("bez_zapasu_polproduktu") for row in expanded.values()):
        raise ValueError("Nie można zaksięgować lokalnego wymiaru jako standardowego półproduktu.")
    credited_semis = {}
    for code, rec in expanded.items():
        qty = _f(rec.get("ilosc"))
        if qty <= 0:
            continue
        _ensure_semi_item(code)
        LM.zwrot(code, qty, kto, kontekst=f"nadprodukcja:{order.get('id')}")
        credited_semis[code] = qty

    order["nadprodukcja_zaksiegowana_prod"] = credited + delta_prod
    if credited_semis:
        order.setdefault("historia", []).append(
            {
                "kiedy": datetime.now().isoformat(timespec="seconds"),
                "kto": kto,
                "co": f"nadprodukcja -> magazyn półproduktów ({delta_prod:g} produktu)",
                "polprodukty": credited_semis,
            }
        )
    return credited_semis


def _sync_material_dispositions(order, kto="system"):
    try:
        import dyspozycje_store as DS
    except Exception:
        return

    oid = str(order.get("id") or "")
    active_codes = {str(x.get("kod") or "") for x in (order.get("braki") or [])}
    prefix = f"zlecenie:{oid}:surowiec:"
    for disp in DS.load_dyspozycje():
        object_id = str(disp.get("obiekt_id") or "")
        if disp.get("typ_dyspozycji") != "magazyn" or not object_id.startswith(prefix):
            continue
        code = object_id[len(prefix) :]
        if code not in active_codes and disp.get("status") not in {"zamknieta", "wstrzymana"}:
            DS.update_dyspozycja(
                disp["id"],
                {
                    "status": "wstrzymana",
                    "opis": f"Brak surowca dla zlecenia {oid} już nie występuje.",
                },
            )
    ZL._sync_material_dispositions(order, autor=kto)


def semi_target_save_state(order, code, *, target):
    """Stan pola planu, który widział użytkownik w chwili rozpoczęcia edycji."""
    return (
        order.get("produkt"), order.get("version"), order.get("ilosc"),
        (order.get("korekty_polproduktow") or {}).get(code), float(target),
    )


def _prepare_current_bom(order):
    if order.get("brak_bom"):
        if _f(order.get("wykonano")) > 1e-9:
            raise ValueError("Zlecenie ma wykonanie bez BOM. Wymaga ręcznej weryfikacji materiału; nie przeliczamy historii automatycznie.")
        current_product = bom.get_produkt(order["produkt"])
        if not bom._product_components(current_product):
            raise ValueError("Najpierw uzupełnij półprodukty w kartotece produktu.")
        version = current_product.get("version")
        if version is not None:
            order["version"] = version
        else:
            order.pop("version", None)
        order.pop("brak_bom", None)
    if str(order.get("status") or "").casefold() in {"zakończone", "anulowane"}:
        raise ValueError("Nie można przeliczyć zamkniętego lub anulowanego zlecenia.")
    if _f(order.get("ilosc")) <= _f(order.get("wykonano")):
        raise ValueError("Brak pozostałych wyrobów do ponownego przeliczenia.")


def update_zlecenie(
    zlec_id,
    *,
    ilosc=None,
    uwagi=None,
    zlec_wew=None,
    termin=None,
    rzaz_mm=None,
    korekty_polproduktow=None,
    allow_overproduction=None,
    przelicz_bom=False,
    bom_preview_token=None,
    partie=None,
    expected_fields=None,
    version_change=None,
    semi_target_patch=None,
    work_revision=None,
    excel_provenance=None,
    kto="system",
):
    from math import isfinite

    p = ZL._order_path(zlec_id)
    order = ZL._read_json(p)
    if expected_fields and any(order.get(key) != value for key, value in expected_fields.items()):
        raise ValueError("Inny użytkownik zapisał zmianę w edytowanych polach. Otwórz ponownie edycję i porównaj dane.")
    confirmed_bom = None
    if bom_preview_token is not None:
        from planista_bom_preview import preview_bom

        if not przelicz_bom or any(value is not None for value in (
            ilosc, uwagi, zlec_wew, termin, rzaz_mm, korekty_polproduktow,
            allow_overproduction, partie, version_change, semi_target_patch,
            work_revision, excel_provenance, expected_fields,
        )):
            raise ValueError("Przeliczenie z podglądu zatwierdź osobno od innych zmian.")
        confirmed_bom = preview_bom(order)
        if bom_preview_token != confirmed_bom["token"]:
            raise ValueError("Zlecenie, kartoteka lub zapasy zmieniły się po podglądzie. Pokaż różnice ponownie.")
    if work_revision is not None:
        from planista_work_revision import preview_revision, revision_label

        if przelicz_bom or any(value is not None for value in (
            ilosc, uwagi, zlec_wew, termin, rzaz_mm, korekty_polproduktow,
            allow_overproduction, partie, version_change, semi_target_patch, excel_provenance,
        )):
            raise ValueError("Zatwierdź rewizję osobno od innych zmian.")
        code, value, add, token = work_revision
        proposal = preview_revision(order, code=code, value=value, add=add)
        if proposal["token"] != token:
            raise ValueError("Zlecenie lub zapasy zmieniły się po podglądzie. Porównaj ponownie.")
        old_plan = order["plan_polprodukty"]
        old_raw = order.get("zapotrzebowanie_surowce") or {}
        frozen = {key: float(row.get("z_magazynu") or 0) for key, row in old_plan.items() if key != code}
        order["lokalny_sklad"] = proposal["lokalny_sklad"]
        order["polprodukty_z_magazynu_baza"] = proposal["polprodukty_z_magazynu_baza"]
        _replan_remaining(order, kto, frozen_stock=frozen)
        if any(order.get(key) != proposal[key] for key in ("plan_polprodukty", "zapotrzebowanie_surowce")):
            raise ValueError("Plan zmienił się podczas zapisu. Porównaj ponownie.")
        number = int(order.get("rewizja_planu") or 1) + 1
        order["rewizja_planu"] = number
        reason = "dodano do zlecenia" if add else "zmieniono długość odcinka"
        order.setdefault("historia", []).append({
            "kiedy": datetime.now().isoformat(timespec="seconds"), "kto": kto,
            "co": f"Rewizja planu {revision_label(order)}: {code}, {reason}",
            "rewizja_planu": number, "poprzedni_plan": old_plan, "poprzednie_surowce": old_raw,
        })
        ZL._write_json(p, order)
        ZL._sync_execution_disposition(order, autor=kto)
        _sync_material_dispositions(order, kto)
        return order
    if semi_target_patch:
        import planista_semi_progress_runtime as PS

        if korekty_polproduktow is not None or version_change is not None:
            raise ValueError("Korekty półproduktów nie można łączyć z nadpisaniem całego składu.")
        targets = PS._full_semi_targets(order)
        korekty_polproduktow = dict(order.get("korekty_polproduktow") or {})
        for code, (expected, value) in semi_target_patch.items():
            row = targets.get(code)
            if not row or semi_target_save_state(order, code, target=row["potrzeba"]) != expected:
                raise ValueError(f"{code}: plan zmienił się podczas edycji. Otwórz ponownie zlecenie.")
            korekty_polproduktow[code] = value
    previous_layout = dict(order)
    old_qty = _f(order.get("ilosc"))
    changed, replan = [], False
    pending_snapshot = None

    if version_change is not None:
        if order.get("lokalny_sklad"):
            raise ValueError("Zlecenie ma lokalną rewizję. Zmiana wersji całego BOM nadpisałaby jej skład.")
        from planista_order_version import preview_change

        if przelicz_bom or any(value is not None for value in (
            ilosc, uwagi, zlec_wew, termin, rzaz_mm, korekty_polproduktow, allow_overproduction, partie,
        )):
            raise ValueError("Zmianę wersji zapisz osobno, po potwierdzeniu porównania.")
        target, token = version_change
        preview = preview_change(order, target)
        if preview["blocked"]:
            raise ValueError(preview["blocked"])
        if token != preview["token"]:
            raise ValueError("Zlecenie, kartoteka lub zapasy zmieniły się po podglądzie. Porównaj ponownie.")
        order["version"] = target
        if order.pop("korekty_polproduktow", None):
            changed.append("wyzerowano ręczne korekty półproduktów")
        order.pop("brak_bom", None)
        changed.append(f"wersja produktu: {preview['previous']} → {target}")
        replan = True

    if partie is not None:
        from planista_order_parts import validate_parts

        parts = validate_parts(order.get("ilosc") if ilosc is None else ilosc, partie)
        if parts != (order.get("partie") or []):
            if parts:
                order["partie"] = parts
            else:
                order.pop("partie", None)
            changed.append("podział na partie")

    if ilosc is not None:
        new_qty = float(ilosc)
        if not isfinite(new_qty) or new_qty < 0:
            raise ValueError("Ilość musi być skończona i nieujemna.")
        if new_qty != old_qty:
            # Migawka musi korzystać ze STAREJ ilości i starego planu.
            pending_snapshot = _pending_materials(order)
            order["ilosc"] = new_qty
            replan = True
            changed.append(f"ilosc -> {new_qty:g}")

    if rzaz_mm is not None:
        cut = float(rzaz_mm)
        if not isfinite(cut) or cut < 0:
            raise ValueError("Rzaz musi być skończony i nieujemny.")
        if cut != _f(order.get("rzaz_mm", ZL.DEFAULT_CUT_MM)):
            if order.get("postep_operacji_partii"):
                raise ValueError("Nie można zmienić rzazu po odhaczeniu operacji w partiach.")
            order["rzaz_mm"] = cut
            replan = True
            changed.append(f"rzaz_mm -> {cut:g}")

    if korekty_polproduktow is not None:
        vals = {str(k): float(v) for k, v in korekty_polproduktow.items()}
        if any(not isfinite(v) or v < 0 for v in vals.values()):
            raise ValueError("Ilość półproduktu musi być skończona i nieujemna.")
        if order.get("postep_operacji_partii"):
            import planista_semi_progress_runtime as PS

            previous = PS._full_semi_targets(order)
            candidate = PS._full_semi_targets({**order, "korekty_polproduktow": vals})
            for code in order["postep_operacji_partii"]:
                if _f((previous.get(code) or {}).get("potrzeba")) != _f((candidate.get(code) or {}).get("potrzeba")):
                    raise ValueError(f"{code}: nie można zmienić ilości po odhaczeniu operacji w partii.")
        elif not (order.get("partie") or previous_layout.get("partie")):
            import planista_semi_progress_runtime as PS

            previous = PS._full_semi_targets(previous_layout)
            candidate = PS._full_semi_targets({**order, "korekty_polproduktow": vals})
            baseline = PS._preview_stock_baseline(previous_layout, previous)
            made = previous_layout.get("wykonano_polprodukty") or {}
            operations = previous_layout.get("postep_operacji_polproduktow") or {}
            for code in made.keys() | operations.keys():
                before = _f((previous.get(code) or {}).get("potrzeba"))
                after = _f((candidate.get(code) or {}).get("potrzeba"))
                if after + 1e-9 >= before:
                    continue
                op_rows = operations.get(code) or {}
                done = max(_f(made.get(code)), max((_f(v) for v in op_rows.values()), default=0.0))
                from_stock = min(after, max(0.0, _f(baseline.get(code))))
                if done > after - from_stock + 1e-9:
                    raise ValueError(f"{code}: nie można obniżyć planu poniżej zgłoszonego postępu ({done:g} szt.).")
        order["korekty_polproduktow"] = vals
        replan = True
        changed.append("korekty półproduktów")

    if termin is not None and str(order.get("termin") or "") != str(termin or ""):
        order["termin"] = str(termin or "")
        changed.append(f"termin -> {order['termin']}")
    if uwagi is not None and order.get("uwagi") != uwagi:
        order["uwagi"] = uwagi
        changed.append("uwagi")
    if zlec_wew is not None and order.get("zlec_wew") != zlec_wew:
        if zlec_wew in ("", None):
            order.pop("zlec_wew", None)
        else:
            order["zlec_wew"] = zlec_wew
        changed.append(f"zlec_wew -> {zlec_wew}")

    if allow_overproduction is not None:
        enabled = bool(allow_overproduction)
        if enabled != bool(order.get("zezwol_nadprodukcja")) and not enabled and (
            _f(order.get("wykonano")) > _f(order.get("ilosc")) + 1e-9
            or _f(order.get("nadprodukcja_wyrobu_zaksiegowana")) > 1e-9
            or any(
                _f(value) > 1e-9
                for value in (order.get("nadprodukcja_polproduktow_zaksiegowana") or {}).values()
            )
        ):
            raise ValueError(
                "Nie można wyłączyć nadprodukcji, ponieważ zlecenie ma już "
                "zgłoszoną lub zaksięgowaną nadwyżkę."
            )
        if enabled != bool(order.get("zezwol_nadprodukcja")):
            order["zezwol_nadprodukcja"] = enabled
            changed.append(
                "nadprodukcja -> dozwolona" if enabled else "nadprodukcja -> zablokowana"
            )

    if przelicz_bom:
        _prepare_current_bom(order)
        replan = True
        changed.append("przeliczenie wg lokalnego składu" if order.get("lokalny_sklad") else "przeliczenie wg aktualnego BOM")

    qty_changed = _f(order.get("ilosc")) != old_qty
    layout_changed = qty_changed or (order.get("partie") or []) != (previous_layout.get("partie") or [])
    if (replan or layout_changed) and str(previous_layout.get("status") or "").strip().casefold() in {
        "zakończone", "zakończony", "anulowane", "zamknięte",
    }:
        raise ValueError("Możesz zmienić dane opisowe, ale nie plan zamkniętego lub anulowanego zlecenia.")
    if layout_changed:
        from planista_batch_progress import protect_changed_part_layout, guard_replan_result

        protect_changed_part_layout(previous_layout, order)
        if not replan:
            guard_replan_result(previous_layout.get("plan_polprodukty") or {}, order)
    if qty_changed:
        _credit_new_surplus(order, old_qty, _f(order.get("ilosc")), kto)
    if replan:
        _replan_remaining(order, kto, pending_snapshot=pending_snapshot)
        if confirmed_bom is not None:
            from planista_bom_preview import verify_applied_preview

            verify_applied_preview(order, confirmed_bom)
        if version_change is not None and any(
            order.get(key) != preview[key]
            for key in ("plan_polprodukty", "zapotrzebowanie_surowce")
        ):
            raise ValueError("Plan zmienił się w czasie zapisu. Porównaj ponownie.")
    if changed:
        order.setdefault("historia", []).append(
            {
                "kiedy": datetime.now().isoformat(timespec="seconds"),
                "kto": kto,
                "co": "; ".join(changed),
            }
        )
    if excel_provenance is not None:
        ZL._record_excel_provenance(order, excel_provenance, kto)
    if changed or excel_provenance is not None:
        ZL._write_json(p, order)
    if changed and changed != ["podział na partie"]:
        ZL._sync_execution_disposition(order, autor=kto)
        _sync_material_dispositions(order, kto)
    return order


def _planned_consumption(order, factor):
    semis = {
        code: _f(total) * factor
        for code, total in (order.get("rezerwacje_polprodukty") or {}).items()
        if _f(total) * factor > 0
    }
    raw = {
        code: _f(data.get("ilosc")) * factor
        for code, data in (order.get("zapotrzebowanie_surowce") or {}).items()
        if isinstance(data, dict) and _f(data.get("ilosc")) * factor > 0
    }
    return semis, raw


def _validate_stock_before_consumption(order, semis, raw):
    from planista_stock_view import order_material_cell_amount

    from planista_material_units import changes_length_scale, conflict_caption

    raw_plan = order.get("zapotrzebowanie_surowce") or {}
    definitions = ZL._raw_definitions() if raw else {}
    for code, amount in raw.items():
        record = raw_plan.get(code) or {}
        saved_unit = record.get("jednostka") if isinstance(record, dict) else None
        if not saved_unit or amount <= 1e-9:
            continue
        physical = LM.get_item(code) or {}
        for source, current_unit in (("kartoteka", (definitions.get(code) or {}).get("jednostka")),
                                     ("Magazyn", physical.get("jednostka"))):
            if changes_length_scale(saved_unit, current_unit):
                raise ValueError(
                    f"Nie można rozliczyć materiału {code}. "
                    f"{conflict_caption(saved_unit, current_unit, source=source)} "
                    "Sprawdź normę półproduktu i zapisany plan przed rozliczeniem."
                )

    shortages = []
    own_releases = {}
    totals = {}
    for consumption, field in (
        (semis, "rezerwacje_polprodukty"), (raw, "rezerwacje_surowce"),
    ):
        own = order.get(field) or {}
        for code, amount in consumption.items():
            totals[code] = totals.get(code, 0.0) + amount
            own_releases[code] = own_releases.get(code, 0.0) + min(
                amount, max(0.0, _f(own.get(code)))
            )
    for code, amount in totals.items():
        rec = LM.get_item(code) or {}
        state = max(0.0, _f(rec.get("stan")))
        reserved = max(0.0, _f(rec.get("rezerwacje")))
        protected = reserved - min(reserved, own_releases[code])
        available = max(0.0, state - protected)
        if available + 1e-9 < amount:
            unit = str(rec.get("jednostka") or "")
            fmt = lambda value: order_material_cell_amount(value, unit)
            shortages.append(
                f"{code}: brakuje {fmt(amount - available)} "
                f"(potrzeba {fmt(amount)}, można użyć {fmt(available)})."
            )
    if shortages:
        raise ValueError(
            "Nie można rozliczyć materiału. Rezerwacje innych zleceń pozostają bez zmian:\n"
            + "\n".join(shortages)
        )


def _consume_mapping(order, mapping_name, consumption, kto, context):
    mapping = dict(order.get(mapping_name) or {})
    for code, amount in consumption.items():
        rec = LM.get_item(code) or {}
        reserved_for_order = _f(mapping.get(code))
        release = min(_f(rec.get("rezerwacje")), reserved_for_order, amount)
        if release > 0:
            LM.zwolnij_rezerwacje(code, release, kto, kontekst=context)
        LM.zuzyj(code, amount, kto, kontekst=context)
        mapping[code] = max(0.0, reserved_for_order - release)
    order[mapping_name] = {k: v for k, v in mapping.items() if _f(v) > 1e-9}


def report_wykonano(
    zlec_id, wykonano, kto="system", *, allow_incomplete_semis=False,
    from_prepared_sets=False,
):
    """Zapisz postęp. Ostatnie wykonanie rozlicza magazyn w tej samej transakcji."""
    p = ZL._order_path(zlec_id)
    order = ZL._read_json(p)
    from math import isfinite
    from planista_operation_undo import is_closed

    old, new = _f(order.get("wykonano")), float(wykonano)
    if not isfinite(new):
        raise ValueError("Wykonana ilość musi być skończoną liczbą.")
    if is_closed(order):
        if new == old and str(order.get("status", "")).casefold() == "zakończone":
            return order  # Bezpieczne ponowienie zapisu ostatniej sztuki.
        raise ValueError("Nie można zgłosić wykonania zamkniętego lub anulowanego zlecenia.")
    if order.get("archiwum") or str(order.get("status", "")).strip().casefold() == "do akceptacji":
        raise ValueError("Nie można zgłosić wykonania zlecenia z archiwum lub oczekującego na akceptację.")
    qty = _f(order.get("ilosc"))

    if from_prepared_sets:
        from planista_semi_progress_runtime import prepared_product_closure

        # Inside the order/warehouse transaction: a correction from WMM or
        # a change of quantity since opening the dialog cannot finalize stale counts.
        if qty <= 0 or abs(new - qty) > 1e-9:
            raise ValueError("Ilość zlecenia się zmieniła. Sprawdź aktualne komplety przed zamknięciem.")
        readiness = prepared_product_closure(order)
        if not readiness["can_close"]:
            raise ValueError(readiness["close_reason"])
        new = qty
        allow_incomplete_semis = False

    if new < old:
        raise ValueError("Nie można zmniejszyć ilości już wykonanej.")
    if new < 0:
        raise ValueError("Wykonana ilość nie może być ujemna.")
    if new > qty + 1e-9 and not order.get("zezwol_nadprodukcja"):
        raise ValueError(
            "Wykonano nie może przekraczać ilości zlecenia. "
            "Włącz w danych zlecenia opcję nadprodukcji albo zwiększ ilość produktu."
        )
    if new <= old and not from_prepared_sets:
        return order

    from planista_semi_progress_runtime import semi_shortages_for_completion

    if not allow_incomplete_semis:
        shortages = semi_shortages_for_completion(order, new)
        if shortages:
            details = "\n".join(
                f"{row['nazwa']}: brakuje zgłosić {row['brakuje']:g} szt."
                for row in shortages
            )
            raise ValueError(
                "Zgłoszony postęp półproduktów jest za mały dla tej liczby gotowych produktów:\n"
                + details
            )

    order["wykonano"] = new
    closing = qty > 0 and new >= qty
    if closing:
        order["status"] = "zakończone"
        if old < qty or from_prepared_sets:
            from planista_production_timing import record_finish
            record_finish(order)
    elif new > 0 and order.get("status") == "nowe":
        order["status"] = "w trakcie"

    order.setdefault("historia", []).append(
        {
            "kiedy": datetime.now().isoformat(timespec="seconds"),
            "kto": kto,
            "co": f"wykonano -> {new:g} (bez rozliczenia materiału)",
        }
    )
    if closing:
        from planista_batch_progress import guard_replan_scope

        # Nie zamykaj zlecenia z niedokończoną fizyczną partią.
        guard_replan_scope(order, 0)
        # Zapisuj status dopiero po udanym odpisie. W razie błędu opakowanie
        # transakcji odtwarza stan bez nadpisywania równoległego przyjęcia WMM.
        try:
            return _settle_order_material(p, order, kto, zlec_id, automatic=True)
        except Exception as exc:
            raise ValueError(f"Zlecenie nie zostało zakończone. Nie rozliczono materiału: {exc}") from exc
    ZL._write_json(p, order)
    ZL._sync_execution_disposition(order, autor=kto)
    return order


def _has_legacy_material_posting(order):
    legacy_postings = [
        str(item.get("co") or "")
        for item in (order.get("historia") or [])
        if isinstance(item, dict)
        and str(item.get("co") or "").startswith("wykonano ->")
        and "(bez rozliczenia materiału)" not in str(item.get("co") or "")
    ]
    return (
        "materialy_rozliczono_do" not in order
        and _f(order.get("wykonano")) > 1e-9 and bool(legacy_postings)
    )


def material_settlement_quantities(order):
    """Preview the exact quantities proposed by settlement; does not write anything."""
    qty = _f(order.get("ilosc"))
    done = _f(order.get("wykonano"))
    settled = _f(order.get("materialy_rozliczono_do"))
    # Old completion could have posted consumption before a separate settle action existed.
    if _has_legacy_material_posting(order):
        raise ValueError(
            "To starsze zlecenie ma historię wykonania z możliwym rozchodem materiału. "
            "Nie rozliczaj go ponownie bez ręcznej weryfikacji magazynu i historii."
        )

    if done <= settled + 1e-9:
        return None
    if order.get("brak_bom"):
        raise ValueError("Brak półproduktów (BOM) w planie zlecenia. Nie można rozliczyć nieznanego zapotrzebowania materiałowego.")
    if done < 0 or (
        done > qty + 1e-9 and not order.get("zezwol_nadprodukcja")
    ):
        raise ValueError("Nieprawidłowa ilość wykonana do rozliczenia materiału.")

    delta = done - settled
    pending = order.get("materialy_oczekujace") or {}
    pending_qty = _f(pending.get("ilosc"))
    if pending_qty > delta + 1e-9:
        raise ValueError("Zapisane oczekujące zużycie przekracza nierozliczone wykonanie.")
    current_qty = max(0.0, delta - pending_qty)
    planned_qty = _f(order.get("pozostalo", qty))
    surplus_qty = max(0.0, done - qty) - max(0.0, settled - qty)
    planned_current_qty = max(0.0, current_qty - surplus_qty)
    if planned_current_qty > planned_qty + 1e-9 or (
        planned_current_qty > 1e-9 and planned_qty <= 0
    ):
        raise ValueError(
            "Plan materiałowy nie obejmuje całego nierozliczonego wykonania. "
            "Sprawdź i przelicz plan przed rozliczeniem."
        )
    if surplus_qty > 1e-9 and not order.get("zezwol_nadprodukcja"):
        raise ValueError("Zlecenie nie zezwala na rozliczenie nadprodukcji.")
    factor = min(1.0, planned_current_qty / planned_qty) if planned_qty > 0 else 0.0
    semis, raw = _planned_consumption(order, factor)
    extra_semis, extra_raw = _unreserved_consumption(order, surplus_qty)
    for code, amount in extra_semis.items():
        semis[code] = _f(semis.get(code)) + amount
    for code, amount in extra_raw.items():
        raw[code] = _f(raw.get(code)) + amount
    for code, amount in (pending.get("polprodukty") or {}).items():
        semis[code] = _f(semis.get(code)) + _f(amount)
    for code, amount in (pending.get("surowce") or {}).items():
        raw[code] = _f(raw.get(code)) + _f(amount)
    return semis, raw, extra_semis, extra_raw


def rozlicz_material(zlec_id, kto="system"):
    """Rozlicz magazyn wyłącznie do ilości już zapisanej jako wykonana."""
    p = ZL._order_path(zlec_id)
    order = ZL._read_json(p)
    return _settle_order_material(p, order, kto, zlec_id)


def _settle_order_material(path, order, kto, zlec_id, *, automatic=False):
    amounts = material_settlement_quantities(order)
    if amounts is None and not automatic:
        return order
    semis, raw, extra_semis, extra_raw = amounts or ({}, {}, {}, {})
    _validate_unreserved_stock(extra_semis, extra_raw)
    _validate_stock_before_consumption(order, semis, raw)
    qty = _f(order.get("ilosc"))
    done = _f(order.get("wykonano"))
    context = f"rozliczenie-materialu:{zlec_id}"

    _consume_mapping(order, "rezerwacje_polprodukty", semis, kto, context)
    _consume_mapping(order, "rezerwacje_surowce", raw, kto, context)

    order["materialy_rozliczono_do"] = done
    order.pop("materialy_oczekujace", None)
    if automatic:
        order["historia"][-1]["co"] = f"wykonano -> {done:g} (z automatycznym rozliczeniem)"
    order.setdefault("historia", []).append({
        "kiedy": datetime.now().isoformat(timespec="seconds"),
        "kto": kto,
        "co": (f"rozliczono materiał do -> {done:g}"
               + (" (automatycznie przy zakończeniu)" if automatic else "")),
    })

    if done > qty + 1e-9:
        _credit_finished_surplus(order, kto)

    if automatic:
        def describe(code, amount):
            item = LM.get_item(code) or {}
            return {"kod": code, "nazwa": item.get("nazwa") or code,
                    "ilosc": amount, "jednostka": item.get("jednostka") or ""}

        released = []
        for field in ("rezerwacje_polprodukty", "rezerwacje_surowce"):
            for code, owned in order.get(field, {}).items():
                rec = LM.get_item(code) or {}
                actual = min(_f(rec.get("rezerwacje")), _f(owned))
                if actual > 1e-9:
                    LM.zwolnij_rezerwacje(code, actual, kto, kontekst=context)
                    released.append(describe(code, actual))
            order[field] = {}
        order["pozostalo"] = 0.0
        order["braki"] = []
        order["materialy_zarezerwowane"] = False
        # Bez przeliczania zakończonego zlecenia z aktualnej kartoteki.
        order["automatyczne_rozliczenie"] = {
            "zuzyto": [describe(code, amount) for mapping in (semis, raw)
                       for code, amount in mapping.items() if amount > 1e-9],
            "zwolniono": released,
        }
    else:
        _replan_remaining(order, kto)

    ZL._write_json(path, order)
    ZL._sync_execution_disposition(order, autor=kto)
    _sync_material_dispositions(order, kto)
    return order
