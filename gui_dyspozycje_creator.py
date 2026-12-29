# version: 1.5
# Zmiany 1.5:
# - Kreator pokazuje polskie nazwy typów Dyspozycji, zachowując techniczne wartości w danych.
# Zmiany 1.4:
# - Zamknięcie automatycznej Dyspozycji przeglądu z kreatora aktualizuje również serwis maszyny.
# Zmiany 1.3:
# - Zlecenie wykonania wybiera realne Zlecenie, Produkt albo Półprodukt i ilość do wykonania.
# - Dyspozycja zapisuje nr zlecenia/poziom wykonania oraz podgląd zapotrzebowania z Magazynu.
# - Wyszukiwarka działa również dla źródeł wykonania.
# Zmiany 1.2:
# - Nowa Dyspozycja pokazuje od razu bieżącą datę w polu terminu.
# - Termin jest tylko do odczytu; zmiana odbywa się przez kalendarz lub szybkie przyciski.
# - Przy wyszukiwarce obiektu dodano etykietę „Wyszukaj:”.
# Zmiany 1.1:
# - Termin jest edytowany jako DD-MM-RR, z kalendarzem oraz skrótami +2 dni, +1 tydzień i +2 tygodnie.
# - Do pliku termin nadal trafia jako YYYY-MM-DD; błędny format jest blokowany.
# - Brak przypisanego użytkownika automatycznie ustawia Dyspozycję dla wszystkich.
# - Autor zapisu jest pobierany z bieżącej sesji.
"""Wspólny kreator Dyspozycji z dynamicznymi listami obiektów."""

from __future__ import annotations

import calendar
import datetime as _dt
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from dyspozycje_exact_source import entry_choices, load_exact_entries, source_link
from dyspozycje_sources import (
    load_magazyn_choices,
    load_machine_choices,
    load_tool_choices,
    load_zlecenie_wykonania_choices,
    load_zlecenie_wykonania_context,
)
from dyspozycje_store import (
    add_dyspozycja,
    add_dyspozycje_batch,
    DispatchBatchConflict,
    DispatchStorageError,
    close_dyspozycja,
    load_dyspozycje,
    make_dyspozycja,
    update_dyspozycja,
)
from maszyny_dyspozycje import sync_machine_review_from_dyspozycja

_DYSP_TYPE_LABELS = {
    "narzedzie": "Narzędzie",
    "maszyna": "Maszyna",
    "magazyn": "Magazyn",
    "zlecenie_wykonania": "Wykonanie produkcji",
    "zlecenie_ogolne": "Zlecenie ogólne",
}


def _dysp_type_value(value: Any) -> str:
    raw = str(value or "").strip()
    if raw == "zamowienie":
        return "zlecenie_wykonania"
    for key, label in _DYSP_TYPE_LABELS.items():
        if raw.casefold() == label.casefold():
            return key
    return raw


def _dysp_type_label(value: Any) -> str:
    key = _dysp_type_value(value)
    return _DYSP_TYPE_LABELS.get(key, str(value or ""))

try:
    from profiles_store import load_profiles_users, resolve_profiles_path
except Exception:  # pragma: no cover
    load_profiles_users = None  # type: ignore
    resolve_profiles_path = None  # type: ignore


def _deadline_to_display(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    for fmt in ("%Y-%m-%d", "%d-%m-%y", "%d-%m-%Y"):
        try:
            return _dt.datetime.strptime(raw, fmt).strftime("%d-%m-%y")
        except ValueError:
            continue
    return raw


def _deadline_to_iso(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    for fmt in ("%d-%m-%y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return _dt.datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError("Termin musi mieć format DD-MM-RR, np. 27-08-26.")


def _normalize_object_id(value: str) -> set[str]:
    raw = str(value or "").strip()
    out = {raw} if raw else set()
    if raw.isdigit():
        out.add(raw.zfill(3))
        out.add(str(int(raw)))
    return {item for item in out if item}


def _dysp_date_text(row: dict[str, Any]) -> str:
    return str(
        row.get("updated_at")
        or row.get("created_at")
        or row.get("utworzono")
        or row.get("data")
        or ""
    ).strip()


def _dysp_title_text(row: dict[str, Any]) -> str:
    return str(row.get("tytul") or "Dyspozycja").strip()


def _linked_order_position(object_id, target):
    return bool(target and str(object_id or "").startswith(("ogolne:pozycja:", "ogolne:polprodukt:")))


def _order_position_instruction(target, meta):
    if target.get("polprodukt_kod"):
        name = target.get("polprodukt_nazwa") or target["polprodukt_kod"]
        subject = f"półprodukt {name}"
    else:
        name = target.get("compact_name") or target.get("produkt") or target["id"]
        subject = f"produkt {name}"
    return f"Wykonaj {subject} · {meta['ilosc_do_wykonania']:g} szt."


def _dysp_description_text(row: dict[str, Any]) -> str:
    return str(row.get("opis") or row.get("description") or "").strip()


def _dysp_assignee_text(row: dict[str, Any]) -> str:
    if bool(row.get("dla_wszystkich")):
        return "wszyscy"
    return str(row.get("przypisane_do") or "—").strip() or "—"


def _find_recent_dyspozycje_for_object(
    typ: str,
    object_id: str,
    *,
    limit: int = 5,
    skip_id: str = "",
) -> list[dict[str, Any]]:
    typ_norm = str(typ or "").strip().lower()
    variants = _normalize_object_id(object_id)
    if not typ_norm or not variants:
        return []

    try:
        rows = load_dyspozycje()
    except Exception:
        rows = []

    matched: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue

        row_id = str(row.get("id") or "").strip()
        if skip_id and row_id == skip_id:
            continue

        row_typ = str(
            row.get("typ_dyspozycji") or row.get("typ") or ""
        ).strip().lower()
        if row_typ != typ_norm:
            continue

        row_object_id = str(
            row.get("obiekt_id")
            or row.get("object_id")
            or row.get("narzedzie_id")
            or row.get("maszyna_id")
            or ""
        ).strip()
        if not variants.intersection(_normalize_object_id(row_object_id)):
            continue

        matched.append(row)

    matched.sort(key=_dysp_date_text, reverse=True)
    return matched[:limit]


def _format_dyspozycje_history(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "Brak wcześniejszych dyspozycji dla tego obiektu"

    lines: list[str] = []
    for row in rows:
        date_text = _dysp_date_text(row)
        if len(date_text) >= 10:
            date_text = date_text[:10]
        priority = str(row.get("priorytet") or "normalny").strip()
        status = str(row.get("status") or "—").strip()
        title = _dysp_title_text(row)
        opis = _dysp_description_text(row)
        assignee = _dysp_assignee_text(row)

        block = (
            f"{date_text or '—'} | {priority} | {status}\n"
            f"{title}"
        )
        if opis and opis != title:
            block += f"\nOpis: {opis}"
        block += f"\nPrzypisane: {assignee}"
        lines.append(block)

    return "\n\n".join(lines)


def _task_title(task: Any) -> str:
    if isinstance(task, dict):
        return str(
            task.get("tytul")
            or task.get("title")
            or task.get("text")
            or task.get("nazwa")
            or task.get("opis")
            or ""
        ).strip()
    return str(task or "").strip()


def _task_done(task: Any) -> bool:
    if isinstance(task, dict):
        return bool(task.get("done") or task.get("wykonane"))
    return False


def _extract_tool_tasks(tool: dict[str, Any]) -> list[str]:
    raw = tool.get("zadania")
    tasks: list[Any] = []
    if isinstance(raw, list):
        tasks = raw
    elif isinstance(raw, dict):
        for value in raw.values():
            if isinstance(value, list):
                tasks.extend(value)
            elif isinstance(value, dict):
                for title, done in value.items():
                    tasks.append({"tytul": str(title), "done": bool(done)})
            elif isinstance(value, str) and value.strip():
                tasks.append(value.strip())
    elif isinstance(raw, str) and raw.strip():
        tasks = [line.strip() for line in raw.splitlines() if line.strip()]

    out: list[str] = []
    for task in tasks:
        title = _task_title(task)
        if not title:
            continue
        mark = "☑" if _task_done(task) else "☐"
        out.append(f"{mark} {title}")
    return out


def _format_machine_months(value: Any) -> str:
    months = {
        1: "Styczeń",
        2: "Luty",
        3: "Marzec",
        4: "Kwiecień",
        5: "Maj",
        6: "Czerwiec",
        7: "Lipiec",
        8: "Sierpień",
        9: "Wrzesień",
        10: "Październik",
        11: "Listopad",
        12: "Grudzień",
    }
    if not value:
        return "—"
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        return str(value)
    out: list[str] = []
    for item in value:
        try:
            out.append(months.get(int(item), str(item)))
        except (TypeError, ValueError):
            out.append(str(item))
    return ", ".join(out) if out else "—"


def _find_tool_preview(tool_id: str) -> dict[str, str]:
    variants = _normalize_object_id(tool_id)
    if not variants:
        return {}
    try:
        from gui_narzedzia import _external_load_tools_rows
    except Exception:
        return {}
    try:
        rows = _external_load_tools_rows()
    except Exception:
        rows = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("id") or row.get("nr") or row.get("numer") or "").strip()
        rid_variants = _normalize_object_id(rid)
        if not variants.intersection(rid_variants):
            continue
        preview = {
            "ID": rid or tool_id,
            "Nazwa": str(row.get("nazwa") or row.get("name") or "—"),
            "Typ": str(row.get("typ") or row.get("type") or "—"),
            "Status": str(row.get("status") or "—"),
        }
        tasks = _extract_tool_tasks(row)
        if tasks:
            preview["Zadania narzędzia"] = "\n".join(tasks[:12])
            if len(tasks) > 12:
                preview["Zadania narzędzia"] += (
                    f"\n… oraz {len(tasks) - 12} więcej"
                )
        else:
            preview["Zadania narzędzia"] = (
                "Brak zadań przypisanych do narzędzia"
            )
        return preview
    return {}


def _find_machine_preview(machine_id: str) -> dict[str, str]:
    variants = _normalize_object_id(machine_id)
    if not variants:
        return {}
    try:
        rows = load_machine_choices()
    except Exception:
        rows = []
    for object_id, label in rows or []:
        oid = str(object_id or "").strip()
        if variants.intersection(_normalize_object_id(oid)):
            return {
                "ID": oid or machine_id,
                "Nazwa": str(label or "—"),
                "Typ": "—",
                "Status": "—",
                "Lokalizacja": "—",
            }
    try:
        from gui_maszyny import load_machines_rows
        machines = load_machines_rows()
    except Exception:
        machines = []
    for row in machines or []:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("id") or row.get("nr_ewid") or "").strip()
        if not variants.intersection(_normalize_object_id(rid)):
            continue
        workers = row.get("review_workers") or []
        if isinstance(workers, list):
            workers_text = ", ".join(
                str(item) for item in workers if str(item).strip()
            )
        else:
            workers_text = str(workers or "—")
        return {
            "ID": rid or machine_id,
            "Nazwa": str(row.get("nazwa") or row.get("name") or "—"),
            "Typ": str(row.get("typ") or row.get("type") or "—"),
            "Status": str(row.get("status") or "—"),
            "Lokalizacja": str(row.get("lokalizacja") or row.get("hala") or "—"),
            "Domyślny typ przeglądu": str(
                row.get("default_review_type") or "—"
            ),
            "Miesiące przeglądu": _format_machine_months(
                row.get("review_months")
            ),
            "Sugerowani serwisanci": workers_text or "—",
            "Wpisy serwisowe": str(
                len(row.get("reviews") or row.get("zadania") or [])
            ),
        }
    return {}


def _tool_data_for_card(tool_id: str) -> dict[str, Any]:
    variants = _normalize_object_id(tool_id)
    if not variants:
        return {}
    try:
        from gui_narzedzia import _external_load_tools_rows
        rows = _external_load_tools_rows()
    except Exception:
        rows = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("id") or row.get("nr") or row.get("numer") or "").strip()
        if variants.intersection(_normalize_object_id(rid)):
            return dict(row)
    return {}


def _machine_data_for_card(machine_id: str) -> dict[str, Any]:
    variants = _normalize_object_id(machine_id)
    if not variants:
        return {}
    try:
        from gui_maszyny import load_machines_rows
        rows = load_machines_rows()
    except Exception:
        rows = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("id") or row.get("nr_ewid") or "").strip()
        if variants.intersection(_normalize_object_id(rid)):
            return dict(row)
    return {}


def _cards_output_dir() -> Path:
    base = Path.cwd() / "wydruki" / "karty"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _print_tool_card_from_dyspo(
    master: tk.Widget,
    object_id: str,
    dyspozycja: dict[str, Any] | None = None,
) -> None:
    tool_id = str(object_id or "").strip()
    if not tool_id:
        messagebox.showwarning("Dyspozycje", "Brak numeru narzędzia.", parent=master)
        return
    tool = _tool_data_for_card(tool_id)
    if not tool:
        messagebox.showwarning(
            "Dyspozycje",
            f"Nie znaleziono danych narzędzia: {tool_id}",
            parent=master,
        )
        return
    try:
        from tool_card_pdf import generate_tool_card
        generate_tool_card(
            tool,
            _cards_output_dir(),
            dyspozycja=dyspozycja,
            open_after=True,
        )
    except Exception as exc:
        messagebox.showerror(
            "Dyspozycje",
            f"Nie udało się wygenerować karty narzędzia:\n{exc}",
            parent=master,
        )


def _print_machine_card_from_dyspo(
    master: tk.Widget,
    object_id: str,
    dyspozycja: dict[str, Any] | None = None,
) -> None:
    machine_id = str(object_id or "").strip()
    if not machine_id:
        messagebox.showwarning("Dyspozycje", "Brak numeru maszyny.", parent=master)
        return
    machine = _machine_data_for_card(machine_id)
    if not machine:
        messagebox.showwarning(
            "Dyspozycje",
            f"Nie znaleziono danych maszyny: {machine_id}",
            parent=master,
        )
        return
    try:
        from machine_card_pdf import generate_machine_card
        generate_machine_card(
            machine,
            _cards_output_dir(),
            dyspozycja=dyspozycja,
            open_after=True,
        )
    except Exception as exc:
        messagebox.showerror(
            "Dyspozycje",
            f"Nie udało się wygenerować karty maszyny:\n{exc}",
            parent=master,
        )


def _print_blank_tool_card_from_dyspo(
    master: tk.Widget,
    dyspozycja: dict[str, Any] | None = None,
) -> None:
    try:
        from tool_card_pdf import generate_blank_tool_card

        generate_blank_tool_card(
            _cards_output_dir(),
            dyspozycja=dyspozycja,
            open_after=True,
        )
    except Exception as exc:
        messagebox.showerror(
            "Dyspozycje",
            f"Nie udało się wygenerować pustej karty narzędzia:\n{exc}",
            parent=master,
        )


def _print_blank_machine_card_from_dyspo(
    master: tk.Widget,
    dyspozycja: dict[str, Any] | None = None,
) -> None:
    try:
        from machine_card_pdf import generate_blank_machine_card

        generate_blank_machine_card(
            _cards_output_dir(),
            dyspozycja=dyspozycja,
            open_after=True,
        )
    except Exception as exc:
        messagebox.showerror(
            "Dyspozycje",
            f"Nie udało się wygenerować pustej karty maszyny:\n{exc}",
            parent=master,
        )


def _try_open_tool_editor(master: tk.Widget, object_id: str) -> None:
    """Otwiera normalny widok narzędzia używany przez moduł Narzędzia."""
    tool_id = str(object_id or "").strip()
    if not tool_id:
        messagebox.showwarning("Dyspozycje", "Brak numeru narzędzia.", parent=master)
        return

    try:
        from gui_narzedzia import open_tool_from_external_context

        opened = open_tool_from_external_context(
            master.winfo_toplevel(),
            tool_id,
        )
        if not opened:
            messagebox.showwarning(
                "Dyspozycje",
                f"Nie znaleziono narzędzia: {tool_id}",
                parent=master,
            )
    except Exception as exc:
        messagebox.showerror(
            "Dyspozycje",
            f"Nie udało się otworzyć edytora narzędzia:\n{exc}",
            parent=master,
        )


def _load_user_logins() -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    if callable(load_profiles_users) and callable(resolve_profiles_path):
        try:
            rows = load_profiles_users(path=resolve_profiles_path(None))
        except Exception:
            rows = []
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            login = str(row.get("login") or "").strip()
            if not login:
                continue
            key = login.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(login)
    out.sort(key=str.lower)
    return out


def _options_for_type(typ: str) -> tuple[str, str, list[tuple[str, str]]]:
    key = str(typ or "").strip().lower()
    if key == "narzedzie":
        return ("narzedzia", "Narzędzie:", load_tool_choices())
    if key == "maszyna":
        return ("maszyny", "Maszyna:", load_machine_choices())
    if key == "magazyn":
        return ("magazyn", "Pozycja magazynowa:", load_magazyn_choices())
    if key == "zlecenie_wykonania":
        return ("zlecenia", "Zlecenie wykonania:", load_zlecenie_wykonania_choices())
    return ("", "Obiekt:", [])


def _try_open_machine_usage(
    master: tk.Widget, object_id: str, object_label: str = ""
) -> None:
    """Otwiera istniejący moduł maszyn z kontekstem wybranej maszyny."""
    machine_id = str(object_id or "").strip()
    label = str(object_label or "").strip()
    if not machine_id and not label:
        messagebox.showwarning("Dyspozycje", "Brak wybranej maszyny.", parent=master)
        return

    try:
        from gui_maszyny import open_machine_usage

        open_machine_usage(master.winfo_toplevel(), machine_id, label=label)
    except Exception as exc:
        messagebox.showerror(
            "Dyspozycje",
            f"Nie udało się otworzyć użytkowania maszyny:\n{exc}",
            parent=master,
        )


def _style_position_popup(combo, enabled=True, colors=None):
    """Tk rysuje rozwijaną listę osobno; weź wygląd z istniejącej tabeli WM."""
    style = ttk.Style(combo)
    try:
        popup = combo.tk.call("ttk::combobox::PopdownWindow", combo._w)
        listing = f"{popup}.f.l"
        if not enabled:
            previous = getattr(combo, "_wm_position_popup_options", None)
            if previous:
                combo.tk.call(listing, "configure", *previous)
            return
        options = {
            "background": style.lookup("WM.Treeview", "fieldbackground"),
            "foreground": style.lookup("WM.Treeview", "foreground"),
            "selectbackground": style.lookup("WM.Treeview", "background", ("selected",)),
            "selectforeground": style.lookup("WM.Treeview", "foreground", ("selected",)),
            "font": style.lookup("TCombobox", "font", default="TkDefaultFont"),
        }
        if not hasattr(combo, "_wm_position_popup_options"):
            flags = [f"-{key}" for key in options if options[key]]
            combo._wm_position_popup_options = [
                arg for flag in flags for arg in (flag, combo.tk.call(listing, "cget", flag))
            ]
        args = [arg for key, value in options.items() if value for arg in (f"-{key}", value)]
        combo.tk.call(listing, "configure", *args)
        if colors is not None:
            def style_rows():
                try:
                    if not combo.winfo_exists():
                        return
                    for index, value in enumerate(combo.cget("values")):
                        if combo.tk.call(listing, "get", index) == value:
                            combo.tk.call(listing, "itemconfigure", index, "-foreground", colors.get(value, ""))
                except tk.TclError:
                    pass
            combo.after_idle(style_rows)

    except tk.TclError:
        # Gdy dana wersja Tk używa innego menu, wybór nadal ma się otworzyć.
        return


def open_dyspozycje_creator(
    master: tk.Widget | None = None,
    *,
    autor: str = "",
    context: dict[str, Any] | None = None,
) -> tk.Toplevel:
    ctx = dict(context or {})
    edit_mode = bool(ctx.get("edit_mode"))
    wizard_mode = bool(ctx.get("kreator_krokowy")) and not edit_mode
    existing_id = str(ctx.get("id") or "").strip()
    root = master.winfo_toplevel() if master else None
    win = tk.Toplevel(root)
    win.title("Nowy kreator dyspozycji" if wizard_mode else (
        "Kreator – Edytuj Dyspozycję" if edit_mode else "Kreator – Dodaj Dyspozycję"
    ))
    if wizard_mode:
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        width, height = min(1100, sw-36), min(710, sh-78)
        win.geometry(f"{width}x{height}+{max(0, (sw-width)//2)}+{max(0, (sh-height)//2-16)}")
    else:
        win.geometry("1200x800")
    win.resizable(True, True)
    if not wizard_mode:
        try:
            win.state("zoomed")
        except Exception:
            win.attributes("-zoomed", True)

    frame = ttk.Frame(win, padding=12)
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(1, weight=1)
    frame.rowconfigure(9, weight=1)

    if wizard_mode:
        header = tk.StringVar(win)
        from ui_theme import attach_theme
        attach_theme(win)
        ttk.Label(frame, textvariable=header, style="WM.H1.TLabel", anchor="center").pack(fill="x", pady=(6, 14))
        page_host = ttk.Frame(frame)
        page_host.pack(fill="both", expand=True)
        for_type, for_target, for_details = (ttk.Frame(page_host) for _ in range(3))
        for page in (for_type, for_target, for_details):
            page.columnconfigure(1, weight=1)
        for_target.rowconfigure(9, weight=1)
    else:
        for_type = for_target = for_details = frame
        ttk.Label(frame, text="Edycja Dyspozycji" if edit_mode else "Nowa Dyspozycja",
                  style="WM.H1.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 12))

    if not wizard_mode:
        ttk.Label(for_type, text="Typ Dyspozycji:").grid(row=1, column=0, sticky="w", pady=4)
    initial_type = _dysp_type_value(ctx.get("typ_dyspozycji") or "narzedzie")
    if not edit_mode and initial_type == "zlecenie_wykonania":
        initial_type = "zlecenie_ogolne"
    var_type = tk.StringVar(value=initial_type)
    var_type_display = tk.StringVar(value=_dysp_type_label(initial_type))
    cb_type = ttk.Combobox(
        for_type,
        textvariable=var_type_display,
        values=[label for key, label in _DYSP_TYPE_LABELS.items() if edit_mode or key not in {"magazyn", "zlecenie_wykonania"}],
        state="readonly",
        width=24,
    )
    if not wizard_mode:
        cb_type.grid(row=1, column=1, sticky="w", pady=4)
    if edit_mode:
        cb_type.configure(state="disabled")
    from dyspozycje_pracownicze import GENERAL_SCOPES, general_targets
    target_controls = for_target
    if wizard_mode:
        target_controls = ttk.LabelFrame(for_target, text="Wybór powiązania", padding=12)
        target_controls.grid(row=1, column=0, columnspan=3, sticky="ew")
        target_controls.columnconfigure(1, weight=1)

    scope_frame = ttk.Frame(target_controls)
    scope_frame.grid(row=1, column=2, sticky="w", padx=(10, 0))
    ttk.Label(scope_frame, text="Dotyczy:").pack(side="left")
    saved_scope = str((ctx.get("meta") or {}).get("zakres_ogolny") or "")
    offered_scopes = tuple(scope for scope in GENERAL_SCOPES if scope not in {"Maszyna", "Narzędzie"})
    # Starsze polecenie można edytować z dotychczasowym powiązaniem.
    if edit_mode and saved_scope in {"Maszyna", "Narzędzie"}:
        offered_scopes += (saved_scope,)
    var_general_scope = tk.StringVar(value=saved_scope if saved_scope in offered_scopes else offered_scopes[0])
    cb_general_scope = ttk.Combobox(scope_frame, textvariable=var_general_scope, values=offered_scopes, state="readonly", width=28)
    cb_general_scope.pack(side="left", padx=5)
    scope_frame.grid_remove()
    general_contexts = {}

    var_object_label = tk.StringVar(value="Obiekt:")
    lbl_object = ttk.Label(target_controls, textvariable=var_object_label)
    lbl_object.grid(row=3, column=0, sticky="w", pady=4)

    var_object_display = tk.StringVar()
    cb_object = ttk.Combobox(
        target_controls,
        textvariable=var_object_display,
        values=[],
        state="readonly",
        width=48,
    )
    cb_object.grid(row=3, column=1, sticky="ew", pady=4)

    # Drugi wybór przy Maszynie/Narzędziu nie zastępuje obiektu ani jego zdjęcia.
    link_none = "Bez wskazywania wpisu"
    link_frame = ttk.Frame(target_controls)
    link_frame.grid(row=3, column=2, sticky="w", padx=(10, 0), pady=4)
    ttk.Label(link_frame, text="Konkretny wpis:").pack(side="left")
    var_link = tk.StringVar(value=link_none)
    cb_link = ttk.Combobox(link_frame, textvariable=var_link, state="readonly", width=33)
    cb_link.pack(side="left", padx=(6, 0))
    link_frame.grid_remove()
    link_options = {}
    saved_link = source_link(ctx) if edit_mode else None

    var_exec_qty = tk.StringVar(value=str(((ctx.get('meta') or {}).get('ilosc_do_wykonania') if isinstance(ctx.get('meta'), dict) else '') or '1'))
    exec_qty_frame = ttk.Frame(target_controls)
    exec_qty_frame.grid(row=3, column=2, sticky="w", padx=(10, 0), pady=4)
    qty_caption = ttk.Label(exec_qty_frame, text="Ilość do wykonania:")
    qty_caption.pack(side="left")
    ent_exec_qty = ttk.Entry(exec_qty_frame, textvariable=var_exec_qty, width=12)
    ent_exec_qty.pack(side="left", padx=(6, 0))
    exec_qty_frame.grid_remove()

    var_object_search = tk.StringVar()
    lbl_object_search = ttk.Label(target_controls, text="Wyszukaj:")
    lbl_object_search.grid(row=2, column=0, sticky="w", pady=4)
    lbl_object_search.grid_remove()
    ent_object_search = ttk.Entry(target_controls, textvariable=var_object_search)
    ent_object_search.grid(row=2, column=1, sticky="ew", pady=4)
    ent_object_search.grid_remove()

    if wizard_mode:
        for_details.columnconfigure(0, weight=1)
        for_details.columnconfigure(1, weight=1)
        assignment_box = ttk.LabelFrame(for_details, text="Odbiorca, termin i priorytet", padding=12)
        assignment_box.grid(row=1, column=0, sticky="new", padx=(0, 8))
        assignment_box.columnconfigure(1, weight=1)
        description_box = ttk.LabelFrame(for_details, text="Treść polecenia", padding=12)
        description_box.grid(row=1, column=1, sticky="new", padx=(8, 0))
        description_box.columnconfigure(0, weight=1)
    else:
        assignment_box = description_box = for_details

    description_label = ttk.Label(description_box, text="Opis:")
    description_label.grid(row=0 if wizard_mode else 4, column=0, sticky="nw", pady=4)
    txt_desc = tk.Text(description_box, height=7 if wizard_mode else 6, width=35 if wizard_mode else 54, wrap="word" if wizard_mode else "char")
    txt_desc.grid(row=1 if wizard_mode else 4, column=0 if wizard_mode else 1, sticky="ew", pady=4)
    if ctx.get("opis"):
        txt_desc.insert("1.0", str(ctx.get("opis")))

    ttk.Label(assignment_box, text="Priorytet:").grid(row=5, column=0, sticky="w", pady=4)
    var_priority = tk.StringVar(value=str(ctx.get("priorytet") or "normalny"))
    cb_priority = ttk.Combobox(
        assignment_box,
        textvariable=var_priority,
        values=["niski", "normalny", "wysoki", "krytyczny"],
        state="readonly",
        width=24,
    )
    cb_priority.grid(row=5, column=1, sticky="w", pady=4)

    ttk.Label(assignment_box, text="Termin (DD-MM-RR):").grid(row=6, column=0, sticky="w", pady=4)
    initial_deadline = _deadline_to_display(ctx.get("termin") or "")
    if not initial_deadline:
        initial_deadline = _dt.date.today().strftime("%d-%m-%y")
    var_deadline = tk.StringVar(value=initial_deadline)
    deadline_frame = ttk.Frame(assignment_box)
    deadline_frame.grid(row=6, column=1, sticky="w", pady=4)
    ent_deadline = ttk.Entry(
        deadline_frame,
        textvariable=var_deadline,
        width=14,
        state="readonly",
    )
    ent_deadline.pack(side="left", anchor="w") if not wizard_mode else ent_deadline.pack(anchor="w")
    deadline_actions = ttk.Frame(deadline_frame) if wizard_mode else deadline_frame
    if wizard_mode:
        deadline_actions.pack(anchor="w", pady=(5, 0))
    ttk.Button(
        deadline_actions,
        text="📅 Kalendarz",
        command=lambda: _open_deadline_calendar(),
    ).pack(side="left", padx=(0, 4) if wizard_mode else (8, 0))
    ttk.Button(
        deadline_actions,
        text="+2 dni",
        command=lambda: _set_deadline_offset(2),
    ).pack(side="left", padx=(0, 4) if wizard_mode else (8, 0))
    ttk.Button(
        deadline_actions,
        text="+1 tydzień",
        command=lambda: _set_deadline_offset(7),
    ).pack(side="left", padx=(0, 4) if wizard_mode else (8, 0))
    ttk.Button(
        deadline_actions,
        text="+2 tygodnie",
        command=lambda: _set_deadline_offset(14),
    ).pack(side="left", padx=(0, 4) if wizard_mode else (8, 0))

    var_assigned = tk.StringVar(value=str(ctx.get("przypisane_do") or ""))
    var_all = tk.BooleanVar(value=bool(ctx.get("dla_wszystkich", False)) or (
        wizard_mode and not var_assigned.get().strip()
    ))
    if wizard_mode:
        all_users = "Dla wszystkich"
        recipient_display = tk.StringVar(win, value=all_users if var_all.get() else var_assigned.get())
        ttk.Label(assignment_box, text="Odbiorca:").grid(row=0, column=0, sticky="w", pady=4)
        cb_assigned = ttk.Combobox(assignment_box, textvariable=recipient_display,
                                   values=(all_users, *_load_user_logins()), state="readonly", width=22)
        cb_assigned.grid(row=0, column=1, sticky="ew", pady=(2, 8))

        def select_recipient(_event=None):
            universal = recipient_display.get() == all_users
            var_all.set(universal)
            var_assigned.set("" if universal else recipient_display.get())

        cb_assigned.bind("<<ComboboxSelected>>", select_recipient)
    else:
        chk_all = ttk.Checkbutton(assignment_box, text="Dyspozycja dla wszystkich", variable=var_all)
        chk_all.grid(row=7, column=1, sticky="w", pady=(8, 4))
        ttk.Label(assignment_box, text="Przypisane do:").grid(row=8, column=0, sticky="w", pady=4)
        cb_assigned = ttk.Combobox(assignment_box, textvariable=var_assigned,
                                   values=_load_user_logins(), state="normal", width=24)
        cb_assigned.grid(row=8, column=1, sticky="w", pady=4)

    object_panel = ttk.LabelFrame(for_target, text="Powiązany obiekt dyspozycji")
    object_panel.grid(row=9, column=0, columnspan=2, sticky="nsew", pady=(14, 0))
    object_panel.columnconfigure(0, weight=1)
    object_panel.rowconfigure(1, weight=1)

    var_object_panel_info = tk.StringVar(
        value="Wybierz typ i obiekt dyspozycji, aby zobaczyć powiązany element."
    )
    lbl_object_panel_info = ttk.Label(
        object_panel,
        textvariable=var_object_panel_info,
        wraplength=640 if wizard_mode else 900,
        justify="left",
    )
    lbl_object_panel_info.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 6))

    object_card = ttk.Frame(object_panel)
    object_card.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 8))
    object_card.columnconfigure(1, weight=1)

    object_panel_buttons = ttk.Frame(object_panel)
    object_panel_buttons.grid(row=2, column=0, sticky="w", padx=10, pady=(0, 10))

    equipment_photo = ttk.Label(object_panel, anchor="center") if wizard_mode else None

    def _show_equipment_photo(typ, object_id):
        if equipment_photo is None:
            return
        from dysp_creator_window_runtime import Image, ImageOps, ImageTk, _resolve_image_path, _row_for_object

        path = _resolve_image_path(typ, _row_for_object(typ, object_id)) if object_id else None
        equipment_photo.unbind("<Button-1>")
        equipment_photo.photo = None
        equipment_photo.configure(image="", text="Brak zdjęcia", cursor="arrow")
        equipment_photo.grid(row=0, column=1, rowspan=2, padx=10, pady=6, sticky="ne")
        if path is None or Image is None or ImageTk is None:
            return

        def load_photo(max_size):
            with Image.open(path) as original:
                image = ImageOps.exif_transpose(original) if ImageOps else original.copy()
                image.thumbnail(max_size)
                return ImageTk.PhotoImage(image, master=win)

        try:
            equipment_photo.photo = load_photo((192, 120))
        except (OSError, ValueError, tk.TclError):
            return
        equipment_photo.configure(image=equipment_photo.photo, text="", cursor="hand2")

        def enlarge(_event):
            try:
                large = load_photo((min(850, win.winfo_screenwidth()-70),
                                    min(630, win.winfo_screenheight()-100)))
            except (OSError, ValueError, tk.TclError):
                return
            zoom = tk.Toplevel(win)
            zoom.title("Zdjęcie obiektu")
            zoom.transient(win)
            label = ttk.Label(zoom, image=large)
            label.photo = large
            label.pack(padx=10, pady=8)
            zoom.grab_set()

            def close():
                zoom.destroy()
                if win.winfo_exists():
                    win.grab_set()

            ttk.Button(zoom, text="Zamknij", command=close).pack(pady=(0, 8))
            zoom.bind("<Escape>", lambda _event: close())
            zoom.protocol("WM_DELETE_WINDOW", close)

        equipment_photo.bind("<Button-1>", enlarge)

    options_map: dict[str, str] = {}
    all_labels: list[str] = []
    source_module = {"value": ""}
    execution_context = {"value": {}}
    execution_qty_touched = {"value": False}

    def _set_deadline_offset(days: int) -> None:
        target = _dt.date.today() + _dt.timedelta(days=int(days))
        var_deadline.set(target.strftime("%d-%m-%y"))

    def _open_deadline_calendar() -> None:
        try:
            initial_iso = _deadline_to_iso(var_deadline.get())
            initial = _dt.date.fromisoformat(initial_iso) if initial_iso else _dt.date.today()
        except Exception:
            initial = _dt.date.today()

        picker = tk.Toplevel(win)
        picker.title("Wybierz termin")
        picker.resizable(False, False)
        picker.transient(win)
        state = {"year": initial.year, "month": initial.month}
        month_names = [
            "Styczeń", "Luty", "Marzec", "Kwiecień", "Maj", "Czerwiec",
            "Lipiec", "Sierpień", "Wrzesień", "Październik", "Listopad", "Grudzień",
        ]

        top = ttk.Frame(picker, padding=(10, 10, 10, 4))
        top.pack(fill="x")
        title_var = tk.StringVar()
        ttk.Button(top, text="◀", width=3, command=lambda: _move_month(-1)).pack(side="left")
        ttk.Label(top, textvariable=title_var, width=20, anchor="center").pack(side="left", padx=8)
        ttk.Button(top, text="▶", width=3, command=lambda: _move_month(1)).pack(side="left")

        body = ttk.Frame(picker, padding=(10, 4, 10, 10))
        body.pack(fill="both", expand=True)

        def _close_picker() -> None:
            try:
                picker.grab_release()
            except Exception:
                pass
            try:
                picker.destroy()
            finally:
                try:
                    win.grab_set()
                except Exception:
                    pass

        def _pick_day(day: int) -> None:
            chosen = _dt.date(state["year"], state["month"], int(day))
            var_deadline.set(chosen.strftime("%d-%m-%y"))
            _close_picker()

        def _render_month() -> None:
            for child in body.winfo_children():
                child.destroy()
            title_var.set(f"{month_names[state['month'] - 1]} {state['year']}")
            for col, label in enumerate(("Pn", "Wt", "Śr", "Cz", "Pt", "So", "Nd")):
                ttk.Label(body, text=label, width=4, anchor="center").grid(
                    row=0, column=col, padx=1, pady=(0, 4)
                )
            weeks = calendar.monthcalendar(state["year"], state["month"])
            for row_idx, week in enumerate(weeks, start=1):
                for col_idx, day in enumerate(week):
                    if day == 0:
                        ttk.Label(body, text="", width=4).grid(row=row_idx, column=col_idx)
                    else:
                        ttk.Button(
                            body,
                            text=str(day),
                            width=4,
                            command=lambda d=day: _pick_day(d),
                        ).grid(row=row_idx, column=col_idx, padx=1, pady=1)

        def _move_month(delta: int) -> None:
            month = state["month"] + int(delta)
            year = state["year"]
            if month < 1:
                month = 12
                year -= 1
            elif month > 12:
                month = 1
                year += 1
            state["year"] = year
            state["month"] = month
            _render_month()

        picker.protocol("WM_DELETE_WINDOW", _close_picker)
        _render_month()
        picker.update_idletasks()
        try:
            x = win.winfo_rootx() + max(0, (win.winfo_width() - picker.winfo_width()) // 2)
            y = win.winfo_rooty() + max(0, (win.winfo_height() - picker.winfo_height()) // 2)
            picker.geometry(f"+{x}+{y}")
        except Exception:
            pass
        try:
            picker.grab_set()
        except Exception:
            pass

    def _current_dyspozycja_for_print() -> dict[str, Any]:
        try:
            deadline = _deadline_to_iso(var_deadline.get())
        except ValueError:
            deadline = var_deadline.get().strip()
        assigned = var_assigned.get().strip()
        for_all = bool(var_all.get()) or not assigned
        return {
            "opis": txt_desc.get("1.0", "end").strip(),
            "termin": deadline,
            "przypisane_do": "" if for_all else assigned,
            "priorytet": var_priority.get().strip(),
            "autor": str(autor or ctx.get("autor") or "").strip(),
        }

    def _clear_object_card() -> None:
        for child in object_card.winfo_children():
            child.destroy()

    def _render_object_card(title: str, data: dict[str, str]) -> None:
        _clear_object_card()
        ttk.Label(
            object_card,
            text=title,
            font=("Segoe UI", 11, "bold"),
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        if not data:
            ttk.Label(
                object_card,
                text="Nie znaleziono danych powiązanego obiektu.",
            ).grid(row=1, column=0, columnspan=2, sticky="w")
            return
        for idx, (label, value) in enumerate(data.items(), start=1):
            ttk.Label(object_card, text=f"{label}:").grid(
                row=idx, column=0, sticky="e", padx=(0, 8), pady=2
            )
            ttk.Label(
                object_card, text=value, justify="left", wraplength=900
            ).grid(row=idx, column=1, sticky="w", pady=2)

    btn_open_tool = ttk.Button(
        object_panel_buttons,
        text="Otwórz edytor narzędzia",
        command=lambda: _try_open_tool_editor(
            win,
            options_map.get(var_object_display.get().strip(), ""),
        ),
    )
    btn_print_tool_card = ttk.Button(
        object_panel_buttons,
        text="Drukuj kartę narzędzia",
        command=lambda: _print_tool_card_from_dyspo(
            win,
            options_map.get(var_object_display.get().strip(), ""),
            _current_dyspozycja_for_print(),
        ),
    )
    btn_print_blank_tool_card = ttk.Button(
        object_panel_buttons,
        text="Drukuj pustą kartę narzędzia",
        command=lambda: _print_blank_tool_card_from_dyspo(
            win,
            _current_dyspozycja_for_print(),
        ),
    )

    btn_open_machine = ttk.Button(
        object_panel_buttons,
        text="Otwórz użytkowanie maszyny",
        command=lambda: _try_open_machine_usage(
            win,
            options_map.get(var_object_display.get().strip(), ""),
            var_object_display.get().strip(),
        ),
    )

    btn_print_machine_card = ttk.Button(
        object_panel_buttons,
        text="Drukuj kartę maszyny",
        command=lambda: _print_machine_card_from_dyspo(
            win,
            options_map.get(var_object_display.get().strip(), ""),
            _current_dyspozycja_for_print(),
        ),
    )

    btn_print_blank_machine_card = ttk.Button(
        object_panel_buttons,
        text="Drukuj pustą kartę maszyny",
        command=lambda: _print_blank_machine_card_from_dyspo(
            win,
            _current_dyspozycja_for_print(),
        ),
    )

    if not edit_mode:
        object_panel.grid_remove()

    def _execution_requirements(object_id: str, qty_value: str):
        ctx_exec = load_zlecenie_wykonania_context(object_id) or {}
        try:
            qty = float(str(qty_value or '1').replace(',', '.'))
        except (TypeError, ValueError):
            return ctx_exec, None
        try:
            from produkty_store import ProductCatalog
            from polprodukty_store import SemiProductCatalog
            from planowanie_zapotrzebowanie import RequirementCalculator
            pc = ProductCatalog()
            calc = RequirementCalculator(pc, SemiProductCatalog(pc.cfg))
            level = str(ctx_exec.get('poziom_wykonania') or '')
            if level == 'zlecenie':
                result = calc.calculate_with_stock(str(ctx_exec.get('product_code') or ''), qty)
            elif level == 'produkt':
                result = calc.calculate_with_stock(str(ctx_exec.get('product_code') or ''), qty)
            elif level == 'polprodukt':
                result = calc.calculate_semi_with_stock(str(ctx_exec.get('polprodukt_code') or ''), qty, ignore_root_stock=True)
            else:
                result = None
        except Exception:
            result = None
        return ctx_exec, result

    def _refresh_object_panel(*_args) -> None:
        typ = var_type.get().strip().lower()
        order_scope = typ == "zlecenie_ogolne" and var_general_scope.get() in GENERAL_SCOPES[:2]
        if not edit_mode and not order_scope and not wizard_mode:
            if typ != "zlecenie_wykonania":
                object_panel.grid_remove()
            return
        selected_label = var_object_display.get().strip()
        object_id = options_map.get(selected_label, "").strip()

        if equipment_photo is not None:
            equipment_photo.grid_remove()
        for child in object_panel_buttons.winfo_children():
            child.pack_forget()
        _clear_object_card()

        if wizard_mode and typ in {"narzedzie", "maszyna"}:
            object_panel.grid()
            entry = link_options.get(var_link.get())
            var_object_panel_info.set(
                (f"{selected_label} · {entry.label}" if entry else f"{selected_label} · Bez wskazywania wpisu")
                if object_id else "Wybierz maszynę lub narzędzie, a następnie konkretny wpis albo zadanie własne."
            )
            if entry is not None and entry.details:
                var_object_panel_info.set(var_object_panel_info.get() + chr(10) + entry.details[:180])
            if object_id:
                _show_equipment_photo(typ, object_id)
        elif typ == "narzedzie":
            var_object_panel_info.set(
                "Narzędzie powiązane z dyspozycją: "
                f"{selected_label or object_id or 'brak wyboru'}"
            )
            tool_preview = _find_tool_preview(object_id)
            history = _find_recent_dyspozycje_for_object(
                "narzedzie",
                object_id,
                skip_id=existing_id,
            )
            tool_preview["Ostatnie dyspozycje"] = _format_dyspozycje_history(
                history
            )
            _render_object_card(
                "Karta narzędzia",
                tool_preview,
            )
            btn_open_tool.pack(side="left")
            btn_print_tool_card.pack(side="left", padx=(8, 0))
            btn_print_blank_tool_card.pack(side="left", padx=(8, 0))
        elif typ == "maszyna":
            var_object_panel_info.set(
                "Maszyna powiązana z dyspozycją: "
                f"{selected_label or object_id or 'brak wyboru'}"
            )
            machine_preview = _find_machine_preview(object_id)
            history = _find_recent_dyspozycje_for_object(
                "maszyna",
                object_id,
                skip_id=existing_id,
            )
            machine_preview["Ostatnie dyspozycje"] = (
                _format_dyspozycje_history(history)
            )
            _render_object_card(
                "Karta maszyny",
                machine_preview,
            )
            btn_open_machine.pack(side="left")
            btn_print_machine_card.pack(side="left", padx=(8, 0))
            btn_print_blank_machine_card.pack(side="left", padx=(8, 0))
        elif order_scope:
            object_panel.grid()
            target = general_contexts.get(object_id, {})
            if not target:
                var_object_panel_info.set("Wpisz fragment nazwy lub symbolu albo wybierz z drzewka.")
            elif wizard_mode:
                timing = []
                due = target.get("picker_due")
                status = target.get("picker_status")
                if due:
                    timing.append(f"Termin: {due}")
                if status:
                    timing.append(f"Status: {status}")
                if target.get("pozostalo") is not None:
                    left = target["pozostalo"]
                    total = target.get("ilosc")
                    timing.append(f"Pozostało: {left:g}/{total:g} szt." if total is not None else f"Pozostało: {left:g} szt.")
                if "pozycje" in target:
                    timing.append(f"Pozycje w całym zleceniu: {len(target['pozycje'])}")
                var_object_panel_info.set(" · ".join(timing) or "Wybrano powiązanie.")
            elif target.get("polprodukt_kod"):
                var_object_panel_info.set(f"Półprodukt: {selected_label}")
            else:
                level = "Całe zlecenie" if var_general_scope.get() == GENERAL_SCOPES[1] else "Produkt"
                var_object_panel_info.set(f"{level}: {selected_label}")
        elif typ == 'zlecenie_wykonania':
            object_panel.grid()
            ctx_exec, req = _execution_requirements(object_id, var_exec_qty.get())
            execution_context['value'] = ctx_exec
            level = str(ctx_exec.get('poziom_wykonania') or 'wykonanie')
            preview = {
                'Poziom': level,
                'Nr zlecenia': str(ctx_exec.get('nr_zlecenia') or '—'),
                'Produkt': str(ctx_exec.get('product_code') or '—'),
                'Półprodukt': str(ctx_exec.get('polprodukt_code') or '—'),
                'Ilość do wykonania': var_exec_qty.get(),
            }
            if isinstance(req, dict):
                shortages = []
                for row in req.get('rows') or []:
                    try:
                        missing = float(row.get('brak') or 0)
                    except (TypeError, ValueError):
                        missing = 0
                    if missing > 0:
                        shortages.append(f"{row.get('typ','')} {row.get('kod','')}: {missing:g} {row.get('jednostka','')}")
                preview['Braki / do wykonania'] = '\n'.join(shortages[:18]) if shortages else 'Brak braków wg bieżącego Magazynu'
            var_object_panel_info.set('Wykonanie powiązane z Planowaniem i bieżącym stanem Magazynu.')
            _render_object_card('Wykonanie produkcyjne', preview)
        else:
            if not edit_mode:
                object_panel.grid_remove()
            var_object_panel_info.set(
                "Dla tego typu dyspozycji nie ma jeszcze edytora "
                "kontekstowego w dolnym panelu."
            )

    def _toggle_assigned(*_args) -> None:
        if wizard_mode:
            return
        if var_all.get():
            try:
                cb_assigned.configure(state="disabled")
            except Exception:
                pass
        else:
            try:
                cb_assigned.configure(state="normal")
            except Exception:
                pass

    def _refresh_specific_entries(_event=None):
        link_options.clear()
        typ = var_type.get()
        if typ not in {"maszyna", "narzedzie"}:
            link_frame.grid_remove()
            var_link.set(link_none)
            return
        link_frame.grid()
        if saved_link is not None:
            label = str(saved_link.get("label") or saved_link["id"])
            cb_link.configure(values=(label,), state="disabled")
            var_link.set(label)
            cb_object.configure(state="disabled")
            ent_object_search.configure(state="disabled")
            return
        object_id = options_map.get(var_object_display.get(), "")
        allows = getattr(root, "_wm_dysp_source_allowed", None)
        module = "maszyny" if typ == "maszyna" else "narzedzia"
        if object_id and (not callable(allows) or allows(module)):
            try:
                link_options.update(entry_choices(load_exact_entries(typ, object_id)))
            except (OSError, ValueError, RuntimeError):
                cb_link.configure(values=(link_none,), state="disabled")
                var_link.set("Nie udało się odczytać wpisów")
                return
        cb_link.configure(values=(link_none, *link_options), state="readonly" if link_options else "disabled")
        var_link.set(link_none if link_options else "Brak aktywnych wpisów")

    picker_groups = {}
    picker_semi = {}
    picker_colors = {}

    def _display_order_choice(record):
        return ((record.get("compact_label") if wizard_mode else None) or record.get("picker_label")
                or record["label"])

    def _open_order_tree():
        from dyspozycje_order_picker import open_order_picker

        def apply_choice(key):
            if key in picker_semi:
                rec = picker_semi[key]
                label = _display_order_choice(rec)
                general_contexts[key] = rec
                if label not in options_map:
                    all_labels.append(label)
                    options_map[label] = key
            else:
                label = next((name for name, val in options_map.items() if val == key), "")
            if not label:
                return
            # Wybór z drzewka nie jest filtrem i nie podmienia innych powiązań.
            previous_id = options_map.get(var_object_display.get())
            var_object_search.set("")
            cb_object.configure(values=all_labels)
            var_object_display.set(label)
            if previous_id != key:
                _refresh_general_qty()
            _refresh_object_panel()

        open_order_picker(win, groups=picker_groups, whole=var_general_scope.get() == GENERAL_SCOPES[1],
                          query=var_object_search.get(), selected_id=options_map.get(var_object_display.get()),
                          callback=apply_choice, compact=wizard_mode)

    tree_button = ttk.Button(target_controls, text="Wybierz z drzewka…", command=_open_order_tree)
    tree_button.grid(row=2, column=2, sticky="w", padx=(10, 0), pady=4)
    tree_button.grid_remove()

    equipment_box = ttk.Frame(for_target) if wizard_mode else None
    equipment_search = None
    equipment_targets = ()

    def _equipment_changed(targets):
        nonlocal equipment_targets
        equipment_targets = targets

    def _equipment_overlap():
        whole = {oid for oid, entry in equipment_targets if entry is None}
        return any(oid in whole and entry is not None for oid, entry in equipment_targets)

    def _equipment_label(object_id):
        return next((name for name, val in options_map.items() if val == object_id), "")

    def _apply_equipment_choice(object_id, entry):
        label = _equipment_label(object_id)
        if not label:
            var_object_display.set("")
            _refresh_specific_entries()
            _refresh_object_panel()
            return
        var_object_display.set(label)
        _refresh_specific_entries()
        if entry is not None:
            exact_label = next((name for name, val in link_options.items()
                                if (val.kind, val.id) == (entry.kind, entry.id)), None)
            if exact_label is None:
                var_object_display.set("")
                var_link.set(link_none)
                _refresh_object_panel()
                messagebox.showwarning("Dyspozycje", "Wybrany wpis nie jest już aktywny. Wybierz inny wpis.", parent=win)
                return
            var_link.set(exact_label)
        _refresh_object_panel()

    def _mount_equipment():
        nonlocal equipment_search, equipment_targets
        equipment_targets = ()
        if equipment_box is None:
            return
        typ = var_type.get()
        for child in equipment_box.winfo_children():
            child.destroy()
        equipment_search = None
        if typ not in {"maszyna", "narzedzie"}:
            equipment_box.grid_remove()
            target_controls.grid()
            for_target.rowconfigure(8, weight=0)
            for_target.rowconfigure(9, weight=1)
            return
        from dyspozycje_equipment_picker import embed_equipment_picker

        target_controls.grid_remove()
        equipment_box.grid(row=8, column=0, columnspan=3, sticky="nsew")
        for_target.rowconfigure(8, weight=1)
        for_target.rowconfigure(9, weight=0)
        module = "maszyny" if typ == "maszyna" else "narzedzia"
        allows = getattr(root, "_wm_dysp_source_allowed", None)
        if callable(allows) and not allows(module):
            ttk.Label(equipment_box, text="Nie masz dostępu do modułu źródłowego.").grid(
                row=0, column=0, padx=10, pady=10, sticky="w")
            return
        selected_id = options_map.get(var_object_display.get())
        entry = link_options.get(var_link.get())
        if selected_id and entry:
            selected_id = (selected_id, (entry.kind, entry.id))
        equipment_search = embed_equipment_picker(
            equipment_box, typ=typ, choices=[(oid, label) for label, oid in options_map.items()],
            query=var_object_search.get(), selected_id=selected_id, callback=_apply_equipment_choice,
            selection_callback=_equipment_changed,
        )

    def _refresh_object_choices(*_args) -> None:
        nonlocal options_map, all_labels
        general = var_type.get() == "zlecenie_ogolne"
        scope_frame.grid() if general else scope_frame.grid_remove()
        general_contexts.clear()
        picker_groups.clear()
        picker_semi.clear()
        picker_colors.clear()
        tree_button.grid_remove()
        if general:
            scope = var_general_scope.get()
            describe = scope in GENERAL_SCOPES[:2]
            picker_rows = []
            general_contexts.update(general_targets(scope, include_completed=edit_mode, describe_position=describe,
                                                    picker_rows=picker_rows if describe else None))
            if describe:
                from dyspozycje_order_picker import group_rows, order_hint, semi_targets

                if wizard_mode:
                    from gui_planista_panel import order_row_presentation
                    from planista_modern_ui import ORDER_ROW_COLORS, ROW_COLORS

                    for row, rec in picker_rows:
                        title, tag = order_row_presentation(row, rec["ilosc"], rec["ilosc"] - rec["pozostalo"])
                        rec["picker_status"] = title
                        picker_colors[_display_order_choice(rec)] = ROW_COLORS[ORDER_ROW_COLORS[tag]]
                grouped = group_rows(picker_rows)
                # Historyczne ID całego zlecenia ma wspólny format dla obu przypadków.
                # Nie przypisujemy razem zamówień, jeśli realny numer i techniczne ID kolidują.
                counts = {number for numbered, number in grouped if (not numbered, number) in grouped and numbered}
                for identity, rows in grouped.items():
                    numbered, number = identity
                    key = f"ogolne:calosc:{number}"
                    semis = {target["id"]: semi_targets(row, target) for row, target in rows}
                    picker_groups[identity] = {"target": key if number not in counts else None, "rows": rows, "semis": semis}
                    for items in semis.values():
                        picker_semi.update(items)
                    if scope == GENERAL_SCOPES[1] and key in general_contexts and number not in counts:
                        name = f"Nr wew. {number}" if numbered else f"Bez nr wew. · ID {number}"
                        hint = order_hint(rows)
                        desc = f"{name} · {len(rows)} poz." + (f" · {hint}" if hint else "")
                        compact = f"{number} · {len(rows)} poz." + (f" · {hint}" if hint else "")
                        general_contexts[key].update(picker_label=desc, compact_label=compact)
                if scope == GENERAL_SCOPES[1]:
                    for number in counts:
                        general_contexts.pop(f"ogolne:calosc:{number}", None)
                elif str(ctx.get("obiekt_id") or "") in picker_semi:
                    key = str(ctx["obiekt_id"])
                    general_contexts[key] = picker_semi[key]
                tree_button.grid()
                cb_object.configure(postcommand=lambda: _style_position_popup(
                    cb_object, colors=picker_colors if wizard_mode else None,
                ))
            else:
                cb_object.configure(postcommand="")
                if hasattr(cb_object, "_wm_position_popup_options"):
                    _style_position_popup(cb_object, enabled=False)
            options = [(key, _display_order_choice(rec)) for key, rec in general_contexts.items()]
            source_key, label_text = "dyspozycje", "Powiązanie:"
            saved_id = str(ctx.get("obiekt_id") or "")
            saved_meta = ctx.get("meta") or {}
            if edit_mode and saved_id and saved_meta.get("zakres_ogolny") == var_general_scope.get():
                label = str(saved_meta.get("object_label") or saved_id)
                if saved_id not in general_contexts:
                    general_contexts[saved_id] = {"label": label, **saved_meta}
                    options.append((saved_id, label))
        else:
            cb_object.configure(postcommand="")
            if hasattr(cb_object, "_wm_position_popup_options"):
                _style_position_popup(cb_object, enabled=False)
            source_key, label_text, options = _options_for_type(var_type.get())
            if saved_link and ctx.get("obiekt_id"):
                linked_id = str(ctx["obiekt_id"])
                saved_label = str((ctx.get("meta") or {}).get("object_label") or linked_id)
                if not any(str(key) == linked_id for key, _label in options):
                    options = [*options, (linked_id, saved_label)]
        source_module["value"] = source_key
        var_object_label.set(label_text)
        options_map = {label: object_id for object_id, label in options}
        all_labels = [label for _object_id, label in options]
        labels = list(all_labels)
        cb_object.configure(values=labels)
        var_object_search.set("")
        if source_key in {"narzedzia", "maszyny", "zlecenia"} or general:
            lbl_object_search.grid()
            ent_object_search.grid()
        else:
            lbl_object_search.grid_remove()
            ent_object_search.grid_remove()

        ctx_object_id = str(ctx.get("obiekt_id") or "").strip()
        picked = ""
        if ctx_object_id:
            for object_id, label in options:
                if str(object_id) == ctx_object_id:
                    picked = label
                    break
        if not picked and labels and ((not wizard_mode and (not general or not describe))
                                     or (general and not describe)):
            picked = labels[0]
        var_object_display.set(picked)
        if general:
            _refresh_general_qty()
        elif source_key == 'zlecenia':
            exec_qty_frame.grid()
            selected_id = options_map.get(picked, '')
            selected_ctx = load_zlecenie_wykonania_context(selected_id) or {}
            execution_context['value'] = selected_ctx
            if not edit_mode and not execution_qty_touched['value']:
                var_exec_qty.set(str(selected_ctx.get('ilosc_domyslna') or 1))
        else:
            exec_qty_frame.grid_remove()
        _refresh_specific_entries()
        _refresh_object_panel()
        _mount_equipment()

    def _refresh_general_qty(_event=None):
        if var_type.get() != "zlecenie_ogolne":
            return
        target = general_contexts.get(options_map.get(var_object_display.get(), ""), {})
        if var_general_scope.get() == GENERAL_SCOPES[0]:
            exec_qty_frame.grid()
            qty_caption.configure(text="Półproduktów do wykonania:" if target.get("polprodukt_kod") else "Produktów do wykonania:")
            ent_exec_qty.configure(state="normal")
            if target and options_map.get(var_object_display.get()) != ctx.get("obiekt_id"):
                left = target.get("pozostalo")
                var_exec_qty.set("" if left is None else str(left))
            elif not target and not edit_mode:
                var_exec_qty.set("")
        else:
            exec_qty_frame.grid_remove()

    _toggle_assigned()
    var_all.trace_add("write", _toggle_assigned)
    def _on_type_selected(*_args) -> None:
        var_type.set(_dysp_type_value(var_type_display.get()))
        _refresh_object_choices()

    cb_type.bind("<<ComboboxSelected>>", _on_type_selected)
    cb_general_scope.bind("<<ComboboxSelected>>", _refresh_object_choices)
    _refresh_object_choices()

    def _filter_objects(*_args) -> None:
        if source_module["value"] not in {"narzedzia", "maszyny", "zlecenia"} and var_type.get() != "zlecenie_ogolne":
            return
        previous = var_object_display.get()
        query = var_object_search.get().strip().lower()
        if not query:
            filtered = list(all_labels)
        else:
            filtered = [
                label
                for label in all_labels
                if query in label.lower() or (wizard_mode and var_type.get() == "zlecenie_ogolne" and
                   query in str(general_contexts.get(options_map.get(label), {}).get("picker_label", "")).lower())
            ]
        cb_object.configure(values=filtered)
        order_scope = var_type.get() == "zlecenie_ogolne" and var_general_scope.get() in GENERAL_SCOPES[:2]
        if not order_scope:
            if filtered:
                if var_object_display.get().strip() not in filtered:
                    var_object_display.set(filtered[0])
            else:
                var_object_display.set("")
        if previous != var_object_display.get():
            _refresh_general_qty()
            _refresh_specific_entries()
        _refresh_object_panel()

    def _mark_exec_qty(*_args):
        execution_qty_touched['value'] = True
        if var_type.get().strip().lower() == 'zlecenie_wykonania':
            _refresh_object_panel()

    var_exec_qty.trace_add('write', _mark_exec_qty)
    var_object_search.trace_add("write", _filter_objects)
    cb_object.bind("<<ComboboxSelected>>", _refresh_object_panel)
    cb_object.bind("<<ComboboxSelected>>", _refresh_general_qty, add="+")
    cb_object.bind("<<ComboboxSelected>>", _refresh_specific_entries, add="+")
    _refresh_object_panel()

    btns = ttk.Frame(win, padding=(12, 0, 12, 12))
    btns.pack(fill="x")

    def _event_updated() -> None:
        try:
            win.winfo_toplevel().event_generate("<<DyspozycjeUpdated>>", when="tail")
        except Exception:
            pass

    def _actor_login() -> str:
        for candidate in (
            getattr(root, "active_login", ""),
            getattr(root, "_wm_login", ""),
            getattr(root, "login", ""),
            autor,
            ctx.get("autor"),
        ):
            text = str(candidate or "").strip()
            if text:
                return text
        return ""

    def _close_current() -> None:
        if not edit_mode or not existing_id:
            return
        if var_type.get().strip().lower() == 'zlecenie_wykonania':
            messagebox.showinfo(
                'Dyspozycje',
                'Dyspozycję wykonania zamknij z głównej listy Dyspozycji. Tam WM rozliczy ilość wykonaną i naddatek półproduktu.',
                parent=win,
            )
            return
        if not messagebox.askyesno(
            "Dyspozycje",
            "Zamknąć tę dyspozycję?",
            parent=win,
        ):
            return
        if var_type.get() == "zlecenie_ogolne":
            from dyspozycje_store import get_dyspozycja, set_dyspozycja_status
            current = get_dyspozycja(existing_id) or {}
            if current.get("status") == "nowa":
                set_dyspozycja_status(existing_id, "w_toku", changed_by=_actor_login())
        changed = close_dyspozycja(existing_id, closed_by=_actor_login())
        if not changed:
            messagebox.showerror(
                "Dyspozycje",
                "Nie udało się zamknąć Dyspozycji.",
                parent=win,
            )
            return
        try:
            sync_machine_review_from_dyspozycja(
                changed, actor=_actor_login()
            )
        except Exception:
            pass
        _event_updated()
        messagebox.showinfo("Dyspozycje", "Dyspozycja została zamknięta.", parent=win)
        win.destroy()

    def _save_equipment_batch(deadline, assigned, for_all, description):
        typ = var_type.get()
        module = "maszyny" if typ == "maszyna" else "narzedzia"
        allows = getattr(root, "_wm_dysp_source_allowed", None)
        if callable(allows) and not allows(module):
            messagebox.showwarning("Dyspozycje", "Nie masz już dostępu do modułu źródłowego.", parent=win)
            return
        if _equipment_overlap():
            messagebox.showwarning("Dyspozycje", "Zaznacz cały sprzęt albo jego wpisy, nie oba jednocześnie.", parent=win)
            return
        live_objects = dict(load_machine_choices() if typ == "maszyna" else load_tool_choices())
        entries_by_object = {}
        records = []
        try:
            for object_id, requested in equipment_targets:
                label = _equipment_label(object_id)
                if not label or object_id not in live_objects:
                    raise ValueError(f"{label or object_id}: nie ma już tego sprzętu w kartotece.")
                entry = None
                if requested is not None:
                    if object_id not in entries_by_object:
                        entries_by_object[object_id] = {
                            (entry.kind, entry.id): entry for entry in load_exact_entries(typ, object_id)
                        }
                    entry = entries_by_object[object_id].get((requested.kind, requested.id))
                    if entry is None:
                        raise ValueError(f"{label} · {requested.title}: wpis nie jest już aktywny.")
                meta = {}
                if entry is not None:
                    meta.update(entry.cycle_meta or {})
                    meta["source_entry"] = entry.metadata()
                meta["object_label"] = label
                records.append(make_dyspozycja(
                    typ_dyspozycji=typ, tytul=entry.title if entry else label,
                    opis=description or (entry.details if entry else ""), autor=_actor_login(),
                    przypisane_do=assigned, dla_wszystkich=for_all, termin=deadline,
                    priorytet=var_priority.get().strip(), modul_zrodlowy=module,
                    obiekt_id=object_id, meta=meta,
                ))
        except (OSError, RuntimeError, ValueError) as exc:
            messagebox.showwarning("Dyspozycje", f"Nic nie zapisano. {exc}", parent=win)
            show_step(1)
            return
        try:
            stored = add_dyspozycje_batch(records)
        except DispatchStorageError as exc:
            messagebox.showerror("Dyspozycje", str(exc), parent=win)
            return
        except DispatchBatchConflict as exc:
            messagebox.showwarning("Dyspozycje", f"Nic nie zapisano. {exc} Odznacz ten wpis i spróbuj ponownie.", parent=win)
            show_step(1)
            return
        except (OSError, RuntimeError, ValueError, TypeError):
            messagebox.showerror("Dyspozycje", "Nie zapisano żadnej dyspozycji. Sprawdź plik danych i spróbuj ponownie.", parent=win)
            return
        _event_updated()
        messagebox.showinfo("Dyspozycje", f"Zapisano dyspozycje: {len(stored)}.", parent=win)
        win.destroy()

    def _save() -> None:
        try:
            _save_impl()
        except DispatchStorageError as exc:
            messagebox.showerror("Dyspozycje", str(exc), parent=win)

    def _safe_close_current() -> None:
        try:
            _close_current()
        except DispatchStorageError as exc:
            messagebox.showerror("Dyspozycje", str(exc), parent=win)

    def _save_impl() -> None:
        selected_label = var_object_display.get().strip()
        object_id = options_map.get(selected_label, "").strip()
        if wizard_mode and var_type.get() == "zlecenie_ogolne" and var_general_scope.get() == GENERAL_SCOPES[4]:
            object_id = "ogolne:inne"
        batch = wizard_mode and var_type.get() in {"maszyna", "narzedzie"} and len(equipment_targets) > 1
        if not object_id and not batch:
            messagebox.showwarning(
                "Dyspozycje",
                "Wybierz obiekt z listy.",
                parent=win,
            )
            return

        try:
            deadline_iso = _deadline_to_iso(var_deadline.get())
        except ValueError:
            messagebox.showwarning(
                "Dyspozycje",
                "Termin musi mieć format DD-MM-RR, np. 27-08-26.",
                parent=win,
            )
            ent_deadline.focus_set()
            return

        assigned = var_assigned.get().strip()
        if wizard_mode and not assigned:
            var_all.set(True)
        general = var_type.get() == "zlecenie_ogolne"
        if (general or wizard_mode) and not var_all.get() and assigned.casefold() not in {login.casefold() for login in _load_user_logins()}:
            messagebox.showwarning("Dyspozycje", "Wybierz istniejącego użytkownika WM albo zaznacz dla wszystkich.", parent=win)
            return
        linked_position = wizard_mode and general and _linked_order_position(object_id, general_contexts.get(object_id))
        needs_description = (any(entry is None for _oid, entry in equipment_targets) if batch
                             else not linked_position if general else (wizard_mode and var_link.get() not in link_options))
        description = txt_desc.get("1.0", "end").strip()
        if needs_description and not description:
            messagebox.showwarning("Dyspozycje", ("Bez konkretnego wpisu podaj, co trzeba zrobić w polu Opis."
                                                   if wizard_mode else "Wpisz polecenie pracy w polu Opis."), parent=win)
            txt_desc.focus_set()
            return
        for_all = bool(var_all.get()) or not assigned
        if for_all:
            assigned = ""
            if not var_all.get():
                var_all.set(True)

        if batch:
            _save_equipment_batch(deadline_iso, assigned, for_all, description)
            return

        meta_payload = dict(ctx.get("meta") or {}) if isinstance(ctx.get("meta"), dict) else {}
        meta_payload["object_label"] = selected_label
        entry = link_options.get(var_link.get())
        if entry is not None:
            try:
                entry = next((
                    current for current in load_exact_entries(var_type.get(), object_id)
                    if current.kind == entry.kind and current.id == entry.id
                ), None)
            except (OSError, ValueError, RuntimeError):
                entry = None
            if entry is None:
                messagebox.showwarning(
                    "Dyspozycje", "Ten wpis nie jest już aktywny. Wybierz inny wpis.", parent=win,
                )
                _refresh_specific_entries()
                if wizard_mode:
                    show_step(1)
                return
            if entry.cycle_meta:
                meta_payload.update(entry.cycle_meta)
                meta_payload["object_label"] = selected_label
            meta_payload["source_entry"] = entry.metadata()
        exec_level = ""
        if general:
            from dyspozycje_pracownicze import general_task_meta
            try:
                target = general_contexts.get(object_id, {})
                if object_id.startswith("ogolne:polprodukt:"):
                    import zlecenia_logika as ZL
                    from dyspozycje_order_picker import semi_targets

                    current = next((row for row in ZL.list_zlecenia()
                                    if str(row.get("id") or "") == str(target.get("id") or "")), None)
                    if current is None:
                        raise ValueError("Nie ma już zlecenia tego półproduktu. Wybierz powiązanie ponownie.")
                    remaining = max(0, float(current.get("ilosc") or 0) - float(current.get("wykonano") or 0))
                    target = semi_targets(current, {**target, "pozostalo": remaining,
                                                     "ilosc": float(current.get("ilosc") or 0)}).get(object_id, {})
                if wizard_mode and object_id.startswith(("ogolne:pozycja:", "ogolne:calosc:")):
                    from dyspozycje_pracownicze import recheck_order_target

                    target = recheck_order_target(var_general_scope.get(), object_id, target)
                new_meta = general_task_meta(var_general_scope.get(), target, var_exec_qty.get())
                meta_payload = {**{k: val for k, val in (ctx.get("meta") or {}).items() if k == "historia_statusow"}, **new_meta}
            except ValueError as exc:
                messagebox.showwarning("Dyspozycje", str(exc), parent=win)
                return
        if var_type.get().strip().lower() == "zlecenie_wykonania":
            try:
                exec_qty = float(var_exec_qty.get().strip().replace(",", "."))
            except ValueError:
                messagebox.showwarning("Dyspozycje", "Ilość do wykonania musi być liczbą.", parent=win)
                return
            if exec_qty <= 0:
                messagebox.showwarning("Dyspozycje", "Ilość do wykonania musi być większa od zera.", parent=win)
                return
            if exec_qty.is_integer():
                exec_qty = int(exec_qty)
            exec_ctx, req = _execution_requirements(object_id, str(exec_qty))
            meta_payload.update(exec_ctx)
            meta_payload["ilosc_do_wykonania"] = exec_qty
            exec_level = str(exec_ctx.get("poziom_wykonania") or "")
            if isinstance(req, dict):
                meta_payload["zapotrzebowanie"] = list(req.get("rows") or [])
                meta_payload["zapotrzebowanie_uwagi"] = list(req.get("warnings") or [])

        title = str(ctx.get("tytul") or "").strip()
        if not title and var_type.get().strip().lower() == "zlecenie_wykonania":
            if exec_level == "zlecenie":
                title = f"Wykonaj Zlecenie {meta_payload.get('nr_zlecenia') or ''}".strip()
            elif exec_level == "produkt":
                title = f"Wykonaj produkt {meta_payload.get('product_code') or ''}".strip()
            elif exec_level == "polprodukt":
                title = f"Wykonaj półprodukt {meta_payload.get('polprodukt_code') or ''}".strip()
        if general:
            if linked_position and not description:
                description = _order_position_instruction(target, meta_payload)
            title = description.splitlines()[0][:160] if description else ""
        title = title or (entry.title if entry else "") or selected_label or var_type.get().strip()
        payload = {
            "typ_dyspozycji": var_type.get().strip(),
            "tytul": title,
            "opis": description or (entry.details if entry else ""),
            "autor": _actor_login(),
            "przypisane_do": assigned,
            "dla_wszystkich": for_all,
            "termin": deadline_iso,
            "priorytet": var_priority.get().strip(),
            "modul_zrodlowy": source_module["value"],
            "obiekt_id": object_id,
            "meta": meta_payload,
        }

        if edit_mode and existing_id:
            changed = update_dyspozycja(existing_id, payload)
            if not changed:
                messagebox.showerror(
                    "Dyspozycje",
                    "Nie udało się zapisać zmian Dyspozycji.",
                    parent=win,
                )
                return
        else:
            item = make_dyspozycja(**payload)
            stored = add_dyspozycja(item)
            if isinstance(stored, dict) and stored.get("id") != item["id"]:
                dysp_id = stored["id"]
                if messagebox.askyesno(
                    "Istniejąca dyspozycja",
                    f"Ten wpis ma już dyspozycję {dysp_id}. Nie dodano drugiej.\n"
                    "Przejść do istniejącej?",
                    default=messagebox.YES, parent=win,
                ):
                    win.destroy()
                    opener = getattr(root, "_wm_open_module", None)
                    if not callable(opener) or not opener("zlecenia", dysp_id, exact=True):
                        messagebox.showinfo(
                            "Dyspozycje", f"Nie można otworzyć dyspozycji {dysp_id} na tej liście.",
                            parent=root,
                        )
                return

        _event_updated()
        messagebox.showinfo(
            "Dyspozycje",
            "Dyspozycja została zaktualizowana." if edit_mode else "Dyspozycja została zapisana.",
            parent=win,
        )
        win.destroy()

    if wizard_mode:
        pages = (for_type, for_target, for_details)
        step_titles = ("Co dodajesz?", "Czego dotyczy?", "Komu i na kiedy?")
        step = 0
        # Cztery drogi, ale „Inne zadanie” zapisuje ten sam stary typ i zakres.
        initial_choice = ("inne" if var_general_scope.get() == GENERAL_SCOPES[4] else var_type.get())
        picked_type = tk.StringVar(win, value=initial_choice)
        type_buttons = {}
        chooser = ttk.Frame(for_type)
        chooser.place(relx=.5, rely=.46, anchor="center")
        chooser.columnconfigure(0, uniform="dispatch", weight=1)
        chooser.columnconfigure(1, uniform="dispatch", weight=1)
        style = ttk.Style(win)
        style.configure("WM.DispatchType.TButton", font=("Segoe UI", 16, "bold"), padding=(16, 20))
        style.configure("WM.DispatchNav.TButton", font=("Segoe UI", 13, "bold"), padding=(16, 10))

        def choose_type(key):
            picked_type.set(key)
            move_next()

        for i, (key, name, hint) in enumerate((
            ("zlecenie_ogolne", "Zlecenie", "Całość, produkt albo półprodukt"),
            ("maszyna", "Maszyna", "Przegląd, serwis lub awaria"),
            ("narzedzie", "Narzędzie", "Zadanie z kartoteki lub własne"),
            ("inne", "Inne zadanie", "Polecenie bez powiązania"),
        )):
            tile = ttk.Frame(chooser, padding=(7, 8))
            tile.grid(row=i//2, column=i%2, sticky="nsew")
            control = ttk.Button(tile, text=name, width=18, style="WM.DispatchType.TButton",
                                 command=lambda value=key: choose_type(value))
            control.pack(fill="x")
            description = ttk.Label(tile, text=hint, anchor="center", justify="center", wraplength=250)
            description.pack(fill="x", pady=(6, 0))
            description.bind("<Button-1>", lambda _event, value=key: choose_type(value))
            type_buttons[key] = control

        summary = tk.StringVar(win)
        review_box = ttk.LabelFrame(for_details, text="Podgląd przed zapisem", padding=12)
        review_box.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        ttk.Label(review_box, textvariable=summary, justify="left", wraplength=760).pack(anchor="w")
        review_list = ttk.Frame(review_box)
        review_targets = ttk.Treeview(review_list, columns=("obiekt", "zakres"), show="headings",
                                      height=4, selectmode="none", style="WM.Treeview")
        for key, title in (("obiekt", "Sprzęt"), ("zakres", "Wpis lub zakres")):
            review_targets.heading(key, text=title)
            review_targets.column(key, width=320)
        review_targets.pack(side="left", fill="both", expand=True)
        review_scroll = ttk.Scrollbar(review_list, orient="vertical", command=review_targets.yview)
        review_scroll.pack(side="right", fill="y")
        review_targets.configure(yscrollcommand=review_scroll.set)
        step_hint = ttk.Label(for_target, wraplength=820, justify="left",
                              text="Przy zleceniu wybierz zakres w polu „Dotyczy”. Wyszukuj także po nazwie lub symbolu.")
        step_hint.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
        footer_center = ttk.Frame(btns)
        footer_center.pack(anchor="center")
        back_button = ttk.Button(footer_center, text="« Cofnij", width=12, style="WM.DispatchNav.TButton")
        back_button.grid(row=0, column=0, padx=4)
        ttk.Button(footer_center, text="Anuluj", width=12, style="WM.DispatchNav.TButton",
                   command=win.destroy).grid(row=0, column=1, padx=4)
        next_button = ttk.Button(footer_center, text="Dalej »", width=12, style="WM.DispatchNav.TButton")
        next_button.grid(row=0, column=2, padx=4)

        def update_summary(*_args):
            batch = var_type.get() in {"maszyna", "narzedzie"} and len(equipment_targets) > 1
            if batch:
                desc = ("Wspólny opis (wymagany):" if any(entry is None for _oid, entry in equipment_targets)
                        else "Wspólny opis (opcjonalny):")
            else:
                oid = options_map.get(var_object_display.get())
                linked_position = (var_type.get() == "zlecenie_ogolne"
                                   and _linked_order_position(oid, general_contexts.get(oid)))
                desc = ("Opis (opcjonalny):" if linked_position or var_link.get() in link_options else "Opis (wymagany):")
            description_label.configure(text=desc)
            item = var_object_display.get().strip() or "Nie wybrano powiązania"
            if picked_type.get() == "inne":
                item = "Bez powiązania z kartoteką"
            link = link_options.get(var_link.get())
            title = "Inne zadanie" if picked_type.get() == "inne" else _dysp_type_label(var_type.get())
            if var_type.get() == "zlecenie_ogolne" and picked_type.get() != "inne":
                target = general_contexts.get(options_map.get(item), {})
                scope_text = ("Półprodukt" if target.get("polprodukt_kod") else
                              "Całe zlecenie" if var_general_scope.get() == GENERAL_SCOPES[1] else "Produkt")
                title = f"{title} · {scope_text}"
                if var_general_scope.get() == GENERAL_SCOPES[0] and var_exec_qty.get().strip():
                    item += f" · Do wykonania: {var_exec_qty.get()} szt."
            person = "Wszyscy" if var_all.get() else var_assigned.get().strip() or "Nie wybrano"
            lines = [f"{title}: {item}"]
            if link:
                lines.append(f"Wpis: {link.title}" + (f" · {_deadline_to_display(link.when[:10])}" if link.when else ""))
            lines.append(f"Dla: {person}   ·   Termin: {var_deadline.get()}   ·   Priorytet: {var_priority.get()}")
            if batch:
                lines = [f"Powstaną osobne dyspozycje: {len(equipment_targets)}", lines[-1]]
            summary.set(chr(10).join(lines))
            if batch:
                review_targets.delete(*review_targets.get_children())
                for oid, entry in equipment_targets:
                    review_targets.insert("", "end", values=(
                        _equipment_label(oid) or oid, entry.label if entry else "Cały sprzęt"))
                review_list.pack(fill="x", pady=(6, 0))
            else:
                review_list.pack_forget()

        def show_step(index):
            nonlocal step
            for page in pages:
                page.pack_forget()
            step = index
            pages[step].pack(fill="both", expand=True)
            header.set(f"{step+1}/3  ·  {step_titles[step]}")
            back_button.configure(state="normal" if step else "disabled")
            next_button.configure(text="Zapisz" if step == 2 else "Dalej »", state="disabled" if step == 0 else "normal")
            if step == 1:
                equipment = var_type.get() in {"maszyna", "narzedzie"}
                step_hint.configure(text=("Wybierz cały sprzęt lub konkretny wpis. Shift zaznacza zakres, Ctrl pojedyncze pozycje. Zmiana filtra usuwa zaznaczenia spoza wyników."
                                          if equipment else
                                          "Wybierz zakres i wyszukaj produkt, symbol lub numer zlecenia."))
                if equipment and equipment_search is not None:
                    equipment_search.focus_set()
                elif not equipment:
                    ent_object_search.focus_set()
            elif step == 2:
                update_summary()
                cb_assigned.focus_set()
            else:
                type_buttons.get(picked_type.get(), type_buttons["zlecenie_ogolne"]).focus_set()

        def move_next():
            if step == 2:
                _save()
                return
            if step == 0:
                selected = picked_type.get()
                actual = "zlecenie_ogolne" if selected == "inne" else selected
                changed = actual != var_type.get()
                if selected == "inne":
                    if var_general_scope.get() != GENERAL_SCOPES[4]:
                        var_general_scope.set(GENERAL_SCOPES[4])
                        changed = True
                elif actual == "zlecenie_ogolne" and var_general_scope.get() == GENERAL_SCOPES[4]:
                    var_general_scope.set(GENERAL_SCOPES[0])
                    changed = True
                if changed:
                    var_type.set(actual)
                    var_type_display.set(_dysp_type_label(actual))
                    _refresh_object_choices()
                show_step(2 if selected == "inne" else 1)
                return
            selected = options_map.get(var_object_display.get().strip(), "")
            equipment = var_type.get() in {"maszyna", "narzedzie"}
            if equipment and _equipment_overlap():
                messagebox.showwarning("Dyspozycje", "Zaznacz cały sprzęt albo jego wpisy, nie oba jednocześnie.", parent=win)
                return
            if (equipment and not equipment_targets) or (not selected and len(equipment_targets) < 2):
                messagebox.showwarning("Dyspozycje", "Wybierz powiązanie przed przejściem dalej.", parent=win)
                return
            show_step(2)

        next_button.configure(command=move_next)
        back_button.configure(command=lambda: show_step(0 if picked_type.get() == "inne" else max(0, step-1)))
        for var in (var_all, var_assigned, var_deadline, var_link, var_object_display, var_exec_qty, var_priority):
            var.trace_add("write", update_summary)
        show_step(0)
    else:
        ttk.Button(btns, text="Anuluj", command=win.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(btns, text="Zapisz", command=_save).pack(side="right")
        if edit_mode and existing_id:
            ttk.Button(btns, text="Zamknij dyspozycję", command=_safe_close_current).pack(side="left")
        cb_object.focus_set()

    win.transient(root)
    win.grab_set()
    return win
