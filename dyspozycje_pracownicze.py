# version: 1.0
"""Polecenia pracy oraz wydruki pracownicze niezależne od Magazynu."""
from __future__ import annotations
from datetime import datetime
from html import escape
import math
import os
from pathlib import Path
from typing import Any
import subprocess
import tempfile
import tkinter as tk
from tkinter import messagebox, ttk

GENERAL_SCOPES = ("Zlecenie – konkretna pozycja", "Zlecenie – całość", "Maszyna", "Narzędzie", "Inne zadanie")

def _position_picker_label(row, entry, internal, product_names):
    """Etykieta wyłącznie do wyboru powiązania, nie do zapisu dyspozycji."""
    import bom
    from planista_production_timing import deadline, production_status

    def clean(value):
        return " ".join(str(value or "").split())

    product = clean(entry["produkt"])
    name = clean(row.get("produkt_nazwa") or row.get("nazwa_produktu"))
    if product and not name:
        key = (product, row.get("version"))
        if key not in product_names:
            try:
                product_names[key] = clean(bom.get_produkt(product, version=key[1]).get("nazwa"))
            except (OSError, ValueError, TypeError):
                product_names[key] = ""
        name = product_names[key]
    subject = f"{name} [{product}]" if name and product and name.casefold() != product.casefold() else (name or product)
    due = deadline(row.get("termin"))
    status = "Archiwum" if row.get("archiwum") else clean(production_status(row))
    fields = [f"ID {entry['id']}", f"Nr wew. {internal}" if internal else "Brak nr wew.", subject]
    if due:
        fields.append(f"Termin {due:%d.%m.%Y}")
    if status:
        fields.append(status[:1].upper() + status[1:])
    fields.append(f"Pozostało {entry['pozostalo']:g}/{entry['ilosc']:g} szt.")
    compact = " · ".join((entry["id"], internal or "—", name or product or "—"))
    return "  ·  ".join(field for field in fields if field), subject, compact, name or product or "—", due, status


def general_targets(scope, *, include_completed=False, describe_position=False, picker_rows=None):
    if scope == GENERAL_SCOPES[4]:
        return {"ogolne:inne": {"label": "Inne zadanie"}}
    if scope in GENERAL_SCOPES[2:4]:
        from dyspozycje_sources import load_machine_choices, load_tool_choices
        loader = load_machine_choices if scope == "Maszyna" else load_tool_choices
        return {f"ogolne:{scope}:{key}": {"label": label, "powiazanie_id": str(key)} for key, label in loader()}
    import zlecenia_logika as ZL
    result, groups, product_names = {}, {}, {}
    for row in ZL.list_zlecenia():
        oid = str(row.get("id") or "").strip()
        if not oid:
            continue
        if not include_completed and (row.get("archiwum") or ZL._production_fully_done(row) or row.get("status") == "anulowane"):
            continue
        try:
            qty = float(row.get("ilosc") or 0)
            remaining = max(0, qty - float(row.get("wykonano") or 0))
        except (ValueError, TypeError):
            continue
        product = str(row.get("produkt") or "")
        internal = str(row.get("zlec_wew") or "").strip()
        label = f"{oid} — {product} — pozostało {remaining:g}/{qty:g} szt."
        entry = {"id": oid, "produkt": product, "pozostalo": remaining, "ilosc": qty}
        result[f"ogolne:pozycja:{oid}"] = {"label": label, "powiazanie_id": oid, **entry}
        if describe_position or picker_rows is not None:
            label_ui, subject, compact, name, due, status = _position_picker_label(row, entry, internal, product_names)
            detailed = result[f"ogolne:pozycja:{oid}"]
            detailed.update(picker_label=label_ui, produkt_opis=subject, compact_label=compact, compact_name=name,
                            picker_due=due.strftime("%d.%m.%Y") if due else "", picker_status=status)
            if picker_rows is not None:
                picker_rows.append((row, detailed))
        groups.setdefault(internal or oid, []).append(entry)
    if scope == GENERAL_SCOPES[0]:
        return result
    return {f"ogolne:calosc:{number}": {"label": f"Zlecenie {number} — {len(entries)} poz.", "powiazanie_id": number,
            "pozycje": entries} for number, entries in groups.items()}

def recheck_order_target(scope, key, displayed):
    """Przed zapisem nowego polecenia sprawdź stan i skład wybranego zlecenia."""
    from dyspozycje_order_picker import group_rows

    rows = []
    # Lista zwraca jedynie aktywne rekordy; drzewko rozpoznaje też kolizję
    # technicznego ID z numerem wewnętrznym, której sama etykieta nie rozróżnia.
    fresh = general_targets(scope, picker_rows=rows).get(key)
    if not fresh or not displayed:
        raise ValueError("Wybrane zlecenie nie jest już aktywne. Wróć do wyboru powiązania.")
    if scope == GENERAL_SCOPES[0]:
        exact = next((row for row, rec in rows if rec["id"] == fresh["id"]), {})
        if str(exact.get("status") or "").strip().casefold() in {
            "anulowane", "anulowany", "zamknięte", "zakończone", "zakończony", "do akceptacji",
        }:
            raise ValueError("Ta pozycja nie jest już aktywna. Wróć do wyboru powiązania.")
        return fresh
    number = fresh["powiazanie_id"]
    groups = group_rows(rows)
    if (True, number) in groups and (False, number) in groups:
        raise ValueError("Numer wewnętrzny pokrywa się z technicznym ID. Wybierz konkretną pozycję.")
    if {row["id"] for row in fresh["pozycje"]} != {row["id"] for row in displayed.get("pozycje", ())}:
        raise ValueError("Lista pozycji zlecenia zmieniła się. Wróć do wyboru i odśwież powiązanie.")
    return fresh


def general_task_meta(scope, target, quantity):
    if not target or scope not in GENERAL_SCOPES:
        raise ValueError("Wybierz powiązanie.")
    result = {"zakres_ogolny": scope, "object_label": target["label"]}
    if target.get("powiazanie_id"):
        result["powiazanie_id"] = target["powiazanie_id"]
    if scope == GENERAL_SCOPES[0]:
        try:
            qty = float(str(quantity).replace(",", "."))
        except (ValueError, TypeError):
            raise ValueError("Ilość musi być liczbą.") from None
        if target.get("polprodukt_kod") and not target.get("selectable"):
            raise ValueError("Brak aktualnej ilości tego półproduktu do wykonania. Sprawdź zapisany plan zlecenia.")
        maximum = float(target.get("pozostalo", target.get("ilosc_do_wykonania", 0)))
        if not math.isfinite(qty) or qty <= 0 or qty > maximum + 1e-9:
            raise ValueError(f"Ilość musi być dodatnia i nie większa niż pozostałe {maximum:g} szt.")
        result["ilosc_do_wykonania"] = qty
        result["produkt"] = target.get("produkt", "")
    if target.get("polprodukt_kod"):
        result.update(
            poziom_powiazania="polprodukt", id_zlecenia=target["id"],
            polprodukt_kod=target["polprodukt_kod"], polprodukt_nazwa=target["polprodukt_nazwa"],
        )
    if scope == GENERAL_SCOPES[1]:
        result["pozycje"] = list(target.get("pozycje") or [])
    return result

def is_automatic_disposition(item: dict[str, Any]) -> bool:
    """Automatyczny wpis pozostaje własnością modułu źródłowego."""
    if not isinstance(item, dict):
        return False
    meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
    if bool(meta.get("auto_created")):
        return True
    if str(meta.get("auto_source") or "").strip():
        return True
    if str(meta.get("auto_key") or "").strip():
        return True

    source = str(item.get("modul_zrodlowy") or "").strip().casefold()
    object_id = str(item.get("obiekt_id") or "").strip().casefold()
    # Planista tworzy zarówno Dyspozycję wykonania, jak i automatyczne braki
    # Magazynu. Oba rekordy mają zachować życie razem ze zleceniem źródłowym.
    return source == "zlecenia" and object_id.startswith("zlecenie:")

def matches_task_group(item, group):
    if not isinstance(item, dict):
        return False
    automatic = is_automatic_disposition(item)
    return automatic if group == "automatic" else not automatic if group == "employee" else True


def active_employee_rows(rows, login):
    key = str(login or "").strip().casefold()
    return [row for row in rows if matches_task_group(row, "employee") and key
            and str(row.get("przypisane_do") or "").strip().casefold() == key
            and not row.get("dla_wszystkich") and row.get("status") != "zamknieta"
            and not (row.get("meta") or {}).get("ukryta") and not (row.get("meta") or {}).get("hidden")]

def _cell(value):
    return escape(str(value or "—")).replace("\n", "<br>")

def employee_cards_html(groups):
    sections = []
    for login, rows in groups:
        parts = []
        for i, row in enumerate(rows, 1):
            meta = row.get("meta") or {}
            task = row.get("tytul") or "Zadanie"
            description = str(row.get("opis") or "")
            context = str(meta.get("object_label") or row.get("obiekt_id") or "")
            lines = [task]
            if description and description != task:
                lines.append(description)
            if context:
                lines.append(context)
            for item in meta.get("pozycje") or []:
                lines.append(f"{item.get('id', '')} — {item.get('produkt', '')}: {item.get('pozostalo', '')} szt.")
            qty = meta.get("ilosc_do_wykonania")
            qty = f"{float(qty):g} szt." if isinstance(qty, (int, float)) else ""
            parts.append(f"<tr><td>{i}</td><td>{_cell(chr(10).join(lines))}</td><td>{_cell(qty)}</td><td>{_cell(row.get('termin'))}<br>{_cell(row.get('priorytet'))}</td><td>□</td></tr>")
        sections.append(f"<section><div>WARSZTAT MENAGER • {datetime.now():%d.%m.%Y}</div><h1>DYSPOZYCJA PRACY</h1><h2>{_cell(login)}</h2><table><thead><tr><th>Lp.</th><th>Zadanie / obiekt</th><th>Ilość</th><th>Termin / priorytet</th><th>Wyk.</th></tr></thead><tbody>{''.join(parts)}</tbody></table><p>Uwagi pracownika:</p><div class='notes'></div><div class='sign'>Podpis brygadzisty &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; Podpis pracownika</div></section>")
    return "<!doctype html><html lang='pl'><meta charset='utf-8'><title>Dyspozycje pracy</title><style>@page{size:A4 portrait;margin:13mm}body{font:12pt Arial;color:#111}h1,h2{text-align:center;margin:8px}table{width:100%;border-collapse:collapse}td,th{border:1px solid #777;padding:7px;vertical-align:top;overflow-wrap:anywhere}th{background:#eee}tr{break-inside:avoid}thead{display:table-header-group}section+section{break-before:page;page-break-before:always}.notes{height:25mm;border:1px solid #aaa}.sign{margin-top:22mm;text-align:center}</style><body>" + "".join(sections) + "</body></html>"

def prepare_employee_pdf(groups):
    from config_manager import ConfigManager
    from planista_auto_print_runtime import _find_browser
    browser = _find_browser()
    if not browser:
        raise RuntimeError("Nie znaleziono Edge ani Chrome do utworzenia PDF.")
    directory = Path(ConfigManager().path_data()) / "dyspozycje" / "wydruki"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"dyspozycje_A4_{datetime.now():%Y%m%d_%H%M%S_%f}.pdf"
    try:
        with tempfile.TemporaryDirectory(prefix="WM_dyspozycje_") as tmp:
            source = Path(tmp) / "dyspozycje.html"
            source.write_text(employee_cards_html(groups), encoding="utf-8")
            run = subprocess.run([str(browser), "--headless=new", "--disable-gpu",
                "--no-first-run", "--no-pdf-header-footer", f"--user-data-dir={Path(tmp)/'profil'}",
                f"--print-to-pdf={target}", source.resolve().as_uri()],
                capture_output=True, timeout=90, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if run.returncode or not target.is_file():
                raise RuntimeError("Nie udało się utworzyć PDF.")
        with target.open("rb") as handle:
            if handle.read(5) != b"%PDF-":
                raise RuntimeError("Niepoprawny plik PDF.")
        return target
    except Exception:
        target.unlink(missing_ok=True)
        raise

def open_employee_print(parent, *, login, role, selected=None):
    from dyspozycje_access import ACTION_EDIT, is_role_action_allowed
    from dyspozycje_store import load_dyspozycje
    from gui_dyspozycje_creator import _load_user_logins
    can_all = is_role_action_allowed(role, ACTION_EDIT)
    users = _load_user_logins() if can_all else [login]
    users = [user for user in users if user]
    win = tk.Toplevel(parent)
    win.title("Wydruk poleceń pracy A4")
    win.transient(parent)
    form = ttk.Frame(win, padding=14)
    form.pack(fill="both", expand=True)
    selected_login = str((selected or {}).get("przypisane_do") or "")
    var = tk.StringVar(value=selected_login if selected_login in users else (users[0] if users else ""))
    ttk.Label(form, text="Pracownik (użytkownik WM)").pack(anchor="w")
    ttk.Combobox(form, textvariable=var, values=users, state="readonly", width=36).pack(fill="x", pady=5)
    options = ["Aktywne zadania pracownika", "Zaznaczona dyspozycja"]
    if can_all:
        options.append("Wszyscy pracownicy – osobne karty")
    mode = tk.StringVar(value=options[0])
    ttk.Combobox(form, textvariable=mode, values=options, state="readonly").pack(fill="x", pady=5)
    ttk.Label(form, text="Zadania wspólne nie są automatycznie powielane na kartach pracowników.").pack(anchor="w", pady=5)

    def perform(print_now):
        try:
            rows = load_dyspozycje()
            if mode.get() == options[1]:
                item = next((r for r in rows if r.get("id") == (selected or {}).get("id")), None)
                if not item:
                    raise ValueError("Najpierw zaznacz polecenie pracy w tabeli.")
                if is_automatic_disposition(item):
                    raise ValueError("Dyspozycje automatyczne nie są poleceniami pracy dla pracownika.")
                owner = str(item.get("przypisane_do") or "")
                if not can_all and owner.casefold() != str(login).casefold() and not item.get("dla_wszystkich"):
                    raise PermissionError("Brak dostępu do wydruku tej dyspozycji.")
                groups = [(owner or ("Dla wszystkich" if item.get("dla_wszystkich") else "Nieprzypisane"), [item])]
            else:
                chosen = users if can_all and len(options) == 3 and mode.get() == options[-1] else [var.get()]
                if any(user not in users for user in chosen):
                    raise PermissionError("Wybierz użytkownika z listy.")
                groups = [(user, active_employee_rows(rows, user)) for user in chosen]
                groups = [(user, items) for user, items in groups if items]
            if not groups:
                raise ValueError("Brak aktywnych przypisanych zadań do wydruku.")
            path = prepare_employee_pdf(groups)
            if print_now:
                from planista_batch_print_runtime import _print_one_pdf
                _print_one_pdf(path)
                messagebox.showinfo("Wydruk", f"Wysłano PDF do drukowania.\n{path}", parent=win)
            elif os.name == "nt":
                os.startfile(str(path))
            else:
                import webbrowser
                webbrowser.open(path.resolve().as_uri())
        except Exception as exc:
            messagebox.showerror("Wydruk", str(exc), parent=win)

    ttk.Button(form, text="Podgląd PDF", command=lambda: perform(False)).pack(side="left", pady=8)
    ttk.Button(form, text="Drukuj A4", command=lambda: perform(True)).pack(side="left", padx=8, pady=8)
    ttk.Button(form, text="Zamknij", command=win.destroy).pack(side="right", pady=8)
