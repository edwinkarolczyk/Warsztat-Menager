"""Drzewko istniejących zleceń dla ręcznych poleceń pracy."""
from __future__ import annotations

from collections import defaultdict
from math import isfinite
import tkinter as tk
from tkinter import ttk
from urllib.parse import quote


def _text(value):
    return " ".join(str(value or "").split())


def semi_targets(order, product_target):
    """Tylko półprodukty z zapisanego planu; brak danych nie oznacza zera."""
    order_id = product_target["id"]
    saved_plan = order.get("plan_polprodukty") or {}
    if not isinstance(saved_plan, dict):
        return {}
    made = order.get("wykonano_polprodukty") or {}
    settled = bool(order.get("archiwum")) or product_target["pozostalo"] <= 0 or _text(
        order.get("status")).casefold() in {"anulowane", "zakończone", "zamknięte", "do akceptacji"}
    # Po przeliczeniu plan obejmuje już tylko część pozostałą. Bez zapisanego
    # bilansu wykonania nie zgaduj, ile z planu zdążono zużyć lub wykonać.
    done_products = float(order.get("wykonano") or 0)
    full_plan = float(order.get("pozostalo", product_target["ilosc"]) or 0) == product_target["ilosc"]
    uncertain = (not isinstance(made, dict) or bool(order.get("materialy_oczekujace")) or
                 (done_products > 0 and not (full_plan and order.get("sledzenie_polproduktow"))))
    result = {}
    for raw_code, row in saved_plan.items():
        code = _text(raw_code)
        if not code or not isinstance(row, dict):
            continue
        name = _text(row.get("nazwa")) or code
        left = None
        try:
            to_make = float(row["do_wykonania"])
            done = float(made.get(raw_code, 0) or 0)
            if not uncertain and all(isfinite(x) and x >= 0 for x in (to_make, done)):
                left = max(0.0, to_make - done)
        except (KeyError, ValueError, TypeError, AttributeError):
            pass
        key = f"ogolne:polprodukt:{quote(order_id, safe='')}:{quote(code, safe='')}"
        scope_name = f"Półprodukt: {name}" + (f" [{code}]" if name != code else "")
        result[key] = {
            "label": f"{scope_name} · ID {order_id}",
            "picker_label": f"{scope_name} · {product_target['picker_label']}",
            "compact_label": f"{product_target.get('compact_label') or order_id} · {scope_name}",
            "picker_due": product_target.get("picker_due", ""), "picker_status": product_target.get("picker_status", ""),
            "powiazanie_id": order_id, "id": order_id, "produkt": product_target["produkt"],
            "polprodukt_kod": code, "polprodukt_nazwa": name, "pozostalo": left,
            "selectable": not settled and left is not None and left > 0,
        }
    return result


def group_rows(rows):
    groups = defaultdict(list)
    for row, rec in rows:
        number = str(row.get("zlec_wew") or "").strip()
        groups[(bool(number), number or rec["id"])].append((row, rec))
    return groups


def order_hint(ordered):
    from planista_production_timing import deadline

    labels = list(dict.fromkeys(rec.get("produkt_opis") or rec["produkt"] for _row, rec in ordered))
    labels = [label for label in labels if label]
    hint = ", ".join(labels[:2])
    if len(labels) > 2:
        hint += f" +{len(labels)-2}"
    dates = sorted({day for row, _rec in ordered if (day := deadline(row.get("termin")))})
    if dates:
        hint += (" · " if hint else "") + dates[0].strftime("%d.%m.%Y")
        if len(dates) > 1:
            hint += "–" + dates[-1].strftime("%d.%m.%Y")
    return hint


def open_order_picker(parent, *, groups, whole, query, selected_id, callback, compact=False):
    """Zwróć dokładne ID wyłącznie po świadomym zatwierdzeniu w drzewku."""
    win = tk.Toplevel(parent)
    win.title("Wybierz całe zlecenie" if whole else "Wybierz produkt lub półprodukt")
    win.transient(parent)
    win.geometry("920x500")
    win.minsize(630, 350)
    win.columnconfigure(0, weight=1)
    win.rowconfigure(2, weight=1)
    previous_grab = parent.grab_current()
    win.grab_set()
    ttk.Label(win, text="Szukaj po nr wew., ID, nazwie lub symbolu produktu albo półproduktu.").grid(
        row=0, column=0, padx=12, pady=(10, 4), sticky="w")
    value = tk.StringVar(win, value=query)
    search = ttk.Entry(win, textvariable=value)
    search.grid(row=1, column=0, padx=12, pady=(0, 8), sticky="ew")
    panel = ttk.Frame(win)
    panel.grid(row=2, column=0, padx=12, sticky="nsew")
    panel.columnconfigure(0, weight=1)
    panel.rowconfigure(0, weight=1)
    tree = ttk.Treeview(panel, columns=("termin", "stan", "ilosc"), style="WM.Treeview", selectmode="browse")
    tree.grid(row=0, column=0, sticky="nsew")
    from gui_planista_panel import order_row_presentation
    from planista_modern_ui import ORDER_ROW_COLORS, ROW_COLORS

    presentation = {}
    if compact:
        for tag, semantic in ORDER_ROW_COLORS.items():
            tree.tag_configure(tag, foreground=ROW_COLORS[semantic])
        for group in groups.values():
            for row, rec in group["rows"]:
                presentation[rec["id"]] = order_row_presentation(
                    row, rec["ilosc"], rec["ilosc"] - rec["pozostalo"],
                )
    for col, label, width, stretch in (("#0", "Zlecenie / produkt / półprodukt", 430, True),
                                        ("termin", "Termin", 96, False), ("stan", "Status", 105, False),
                                        ("ilosc", "Pozostało", 96, False)):
        tree.heading(col, text=label)
        tree.column(col, width=width, minwidth=68, stretch=stretch)
    scroll = ttk.Scrollbar(panel, orient="vertical", command=tree.yview)
    scroll.grid(row=0, column=1, sticky="ns")
    tree.configure(yscrollcommand=scroll.set)
    horizontal = ttk.Scrollbar(panel, orient="horizontal", command=tree.xview)
    horizontal.grid(row=1, column=0, sticky="ew")
    tree.configure(xscrollcommand=horizontal.set)
    banner = tk.StringVar(win)
    ttk.Label(win, textvariable=banner).grid(row=3, column=0, padx=12, pady=4, sticky="w")
    actions = ttk.Frame(win)
    actions.grid(row=4, column=0, padx=12, pady=(0, 10), sticky="ew")
    keys = {}

    def close():
        win.destroy()
        if previous_grab is not None and previous_grab.winfo_exists():
            previous_grab.grab_set()

    def advance(_event=None):
        selection = tree.selection()
        if selection and selection[0] in keys:
            key = keys[selection[0]]
            close()
            callback(key)

    def toggle(_event=None):
        button.configure(state="normal" if any(iid in keys for iid in tree.selection()) else "disabled")

    ttk.Button(actions, text="Anuluj", command=close).pack(side="right")
    button = ttk.Button(actions, text="Wybierz zakres", command=advance, state="disabled")
    button.pack(side="right", padx=(0, 8))

    def search_rows(*_args):
        from planista_production_timing import deadline, production_status

        terms = value.get().casefold().split()
        def matches(text):
            haystack = text.casefold()
            return all(term in haystack for term in terms)

        tree.delete(*tree.get_children())
        keys.clear()
        hit = None
        for (numbered, number), group in groups.items():
            ordered = group["rows"]
            title = (number if numbered else f"{number} · bez nr wew.") if compact else (
                f"Nr wew. {number}" if numbered else f"Bez nr wew. · ID {number}"
            )
            victims = []
            for row, product in ordered:
                semi = group["semis"].get(product["id"], {})
                haystack = title + " " + product["picker_label"]
                matched_semi = any(matches(haystack + " " + item["label"]) for item in semi.values())
                if matches(haystack) or matched_semi:
                    victims.append((row, product, semi, haystack))
            if not victims:
                continue
            group_status = ("Całe zlecenie" if group["target"] else "Kolizja numeru/ID") if whole else ""
            root = tree.insert("", "end", text=title, open=bool(terms),
                               values=("", group_status, f"{len(ordered)} poz."))
            if whole and group["target"]:
                keys[root] = group["target"]
                if keys[root] == selected_id:
                    hit = root
            for row, product, semi, haystack in victims:
                due = deadline(row.get("termin"))
                status = "Archiwum" if row.get("archiwum") else production_status(row)
                caption = (f"{product.get('produkt_opis') or product['produkt'] or 'Produkt'} · ID {product['id']}"
                           if not compact else f"{product['id']} · {product.get('compact_name') or product['produkt']}")
                status, tag = presentation.get(product["id"], (status, ""))
                child = tree.insert(root, "end", open=bool(terms), text=caption,
                                    values=(due.strftime("%d.%m.%Y") if due else "", status,
                                            f"{product['pozostalo']:g}/{product['ilosc']:g} szt."),
                                    tags=(tag,) if tag else ())
                key = f"ogolne:pozycja:{product['id']}"
                if not whole:
                    keys[child] = key
                if key == selected_id:
                    hit = child
                for semi_id, item in semi.items():
                    if terms and not matches(haystack) and not matches(haystack + " " + item["label"]):
                        continue
                    left = item["pozostalo"]
                    leaf = tree.insert(child, "end", text=f"{item['polprodukt_nazwa']} [{item['polprodukt_kod']}]",
                                       values=("", "Podgląd" if not item["selectable"] else "Półprodukt",
                                               f"{left:g} szt." if left is not None else "Brak danych"))
                    if not whole and item["selectable"]:
                        keys[leaf] = semi_id
                    if semi_id == selected_id:
                        hit = leaf
        if hit:
            tree.selection_set(hit)
            tree.focus(hit)
            tree.see(hit)
        banner.set(("Wskaż numer wewnętrzny, aby wybrać całe zlecenie." if whole
                    else "Wskaż produkt albo półprodukt, a ilość wpiszesz w dyspozycji.")
                   if tree.get_children() else "Brak pasujących zleceń. Spróbuj wpisać fragment nazwy lub symbolu.")
        toggle()

    value.trace_add("write", search_rows)
    tree.bind("<<TreeviewSelect>>", toggle)
    # Na grupie dwuklik nadal rozwija drzewko. Enter lub przycisk wybiera zakres.
    tree.bind("<Return>", advance)
    win.bind("<Escape>", lambda _event: close())
    win.protocol("WM_DELETE_WINDOW", close)
    search_rows()
    search.focus_set()
    return win
