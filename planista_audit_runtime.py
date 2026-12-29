# WM-VERSION: 0.1
# Plik: planista_audit_runtime.py
# version: 1.3
"""Domknięcie problemów spójności wykrytych w drugim audycie Planisty."""
from __future__ import annotations

import copy
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from threading import local


_warehouse_transaction_state = local()


@contextmanager
def warehouse_full_operation():
    """Keep one cross-process warehouse lock for the whole multi-file operation.

    LM mutators already use the same file lock individually. Their wrappers
    skip reacquiring it only in this thread while the outer lock is held.
    """
    from machine_file_guard import warehouse_transaction_lock
    import logika_magazyn as LM

    if getattr(_warehouse_transaction_state, "depth", 0):
        _warehouse_transaction_state.depth += 1
        try:
            yield
        finally:
            _warehouse_transaction_state.depth -= 1
        return

    with warehouse_transaction_lock(LM._warehouse_path()):
        _warehouse_transaction_state.depth = 1
        try:
            yield
        finally:
            _warehouse_transaction_state.depth = 0


def _canonical_warehouse_snapshot():
    import logika_magazyn as LM

    return copy.deepcopy(LM.load_magazyn(include_external=False))


def _restore_canonical_warehouse(snapshot) -> None:
    import logika_magazyn as LM

    data = copy.deepcopy(snapshot)
    LM.save_magazyn(data)
    try:
        LM.zapisz_stan_magazynu(copy.deepcopy(data))
    except Exception:
        pass


def _file_snapshot(path: Path):
    path = Path(path)
    return (path.exists(), path.read_bytes() if path.exists() else b"")


def _restore_file(path: Path, snapshot) -> None:
    existed, payload = snapshot
    path = Path(path)
    if existed:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    elif path.exists():
        path.unlink()


def _restore_changed_settlement_file(path: Path, snapshot) -> None:
    if _file_snapshot(path) == snapshot:
        return
    existed, data = snapshot
    if not existed:
        path.unlink(missing_ok=True)
        return
    # Readers not taking the write lock must never see a partially restored JSON.
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


@contextmanager
def settlement_rollback(order_path: Path):
    """Restore only files changed by a failed settlement, under the shared lock."""
    import logika_magazyn as LM

    from magazyn_io import HISTORY_PATH

    canonical = Path(LM._warehouse_path())
    # A failed settlement must not leave a phantom movement in the audit view.
    files = (canonical, canonical.with_name("stany.json"), Path(HISTORY_PATH), order_path)
    snapshots = [(path, _file_snapshot(path)) for path in files]
    try:
        yield
    except Exception:
        for path, snapshot in snapshots:
            _restore_changed_settlement_file(path, snapshot)
        raise


def _disposition_snapshot():
    try:
        import dyspozycje_store as DS

        path = Path(DS.get_dyspozycje_path())
        return path, _file_snapshot(path)
    except Exception:
        return None, None


def _restore_disposition_snapshot(path, snapshot) -> None:
    if path is None or snapshot is None:
        return
    try:
        _restore_changed_settlement_file(path, snapshot)
    except Exception:
        pass


def _is_reserved_product_json(path: Path) -> bool:
    """Pliki techniczne w katalogu produktów nie są kartami produktów."""

    return Path(path).name.casefold() == "bom.json"


def _install_active_product_loader() -> None:
    import gui_magazyn_bom as GMB
    import zlecenia_logika as ZL

    Model = GMB.WarehouseModel
    current = Model._load_dir
    if not getattr(current, "_wm_active_products_only", False):
        def load_dir(folder: Path):
            out = {}
            folder = Path(folder)
            for pth in folder.glob("*.json"):
                if folder.name == "produkty" and (
                    "__v" in pth.stem or _is_reserved_product_json(pth)
                ):
                    continue
                rec = GMB._load_json(pth, None)
                if isinstance(rec, dict):
                    key = rec.get("kod") or rec.get("symbol") or pth.stem
                    out[str(key)] = rec
            return out
        load_dir._wm_active_products_only = True
        Model._load_dir = staticmethod(load_dir)

    current_delete = Model.delete_produkt
    if not getattr(current_delete, "_wm_reserved_product_guard", False):
        def delete_product(self, symbol):
            if str(symbol or "").strip().casefold() == "bom":
                raise ValueError(
                    "Nie można usunąć technicznego pliku BOM. "
                    "bom.json nie jest kartą produktu."
                )
            return current_delete(self, symbol)

        delete_product._wm_reserved_product_guard = True
        delete_product._wm_original = current_delete
        Model.delete_produkt = delete_product

    if not getattr(ZL.list_produkty, "_wm_active_products_only", False):
        def list_products():
            ZL._ensure_dirs()
            out = []
            for path in ZL._paths()[1].glob("*.json"):
                if "__v" in path.stem or _is_reserved_product_json(path):
                    continue
                try:
                    rec = ZL._read_json(path)
                except Exception:
                    continue
                out.append({
                    "kod": rec.get("kod") or rec.get("symbol") or path.stem,
                    "nazwa": rec.get("nazwa") or path.stem,
                    "version": rec.get("version"),
                    "revision": rec.get("revision", rec.get("rewizja")),
                })
            return out
        list_products._wm_active_products_only = True
        ZL.list_produkty = list_products


def _refresh_model_from_disk(model) -> None:
    import gui_magazyn_bom as GMB

    fresh = GMB.WarehouseModel()
    model.surowce = fresh.surowce
    model.raw_kinds = fresh.raw_kinds
    model.polprodukty = fresh.polprodukty
    model.produkty = fresh.produkty
    model.data_dir = fresh.data_dir
    model.src_file = fresh.src_file
    model.raw_kinds_file = fresh.raw_kinds_file
    model.pol_dir = fresh.pol_dir
    model.prd_dir = fresh.prd_dir


def _install_fresh_dependency_checks() -> None:
    import gui_magazyn_bom as GMB

    Model = GMB.WarehouseModel
    for name in ("delete_surowiec", "delete_polprodukt", "delete_produkt"):
        current = getattr(Model, name)
        if getattr(current, "_wm_fresh_dependencies", False):
            continue

        def make_wrapper(fn):
            def wrapped(self, *args, **kwargs):
                _refresh_model_from_disk(self)
                return fn(self, *args, **kwargs)
            wrapped._wm_fresh_dependencies = True
            wrapped._wm_original = fn
            return wrapped

        setattr(Model, name, make_wrapper(current))


def _install_cached_editor_refresh() -> None:
    import gui_magazyn_bom as GMB
    import gui_planista_panel as GPP

    current = GPP.PlanistaPanel._load_catalog
    if getattr(current, "_wm_fresh_model", False):
        return

    def load_catalog(self, label):
        cache = getattr(self, "_wm_catalog_editors", {}) or {}
        editor = cache.get(label)
        if editor is not None:
            try:
                if editor.winfo_exists():
                    editor.model = GMB.WarehouseModel()
                    editor._refresh_raw_dimension_catalog()
            except Exception:
                pass
        return current(self, label)

    load_catalog._wm_fresh_model = True
    load_catalog._wm_original = current
    GPP.PlanistaPanel._load_catalog = load_catalog


def _install_warehouse_write_transactions() -> None:
    from machine_file_guard import warehouse_transaction_lock
    import logika_magazyn as LM

    mutators = (
        "add_item_type",
        "remove_item_type",
        "set_order",
        "upsert_item",
        "delete_item",
        "zuzyj",
        "zwrot",
        "rezerwuj",
        "zwolnij_rezerwacje",
        "rezerwuj_materialy",
    )

    def make_wrapper(fn):
        def wrapped(*args, **kwargs):
            if getattr(_warehouse_transaction_state, "depth", 0):
                return fn(*args, **kwargs)
            with warehouse_transaction_lock(LM._warehouse_path()):
                return fn(*args, **kwargs)

        wrapped._wm_warehouse_write_transaction = True
        wrapped._wm_original = fn
        return wrapped

    for name in mutators:
        current = getattr(LM, name, None)
        if current is None:
            continue
        if getattr(current, "_wm_warehouse_write_transaction", False):
            continue
        setattr(LM, name, make_wrapper(current))


def _install_live_reservation_state() -> None:
    import logika_magazyn as LM
    import planista_safety_runtime as PSR

    def reservation_state(order: dict):
        raw_need = order.get("zapotrzebowanie_surowce") or {}
        raw_reserved = order.get("rezerwacje_surowce") or {}
        plan = order.get("plan_polprodukty") or {}
        semi_reserved = order.get("rezerwacje_polprodukty") or {}
        pairs = []

        def effective(code, own):
            try:
                rec = LM.get_item(code) or {}
                total_now = max(0.0, float(rec.get("rezerwacje", 0) or 0))
            except Exception:
                total_now = 0.0
            return min(max(0.0, float(own or 0)), total_now)

        for code, rec in raw_need.items():
            if not isinstance(rec, dict):
                continue
            need = max(0.0, float(rec.get("ilosc", 0) or 0))
            if need > 1e-9:
                pairs.append((need, effective(code, raw_reserved.get(code, 0))))
        for code, rec in plan.items():
            if not isinstance(rec, dict):
                continue
            need = max(0.0, float(rec.get("z_magazynu", 0) or 0))
            if need > 1e-9:
                pairs.append((need, effective(code, semi_reserved.get(code, 0))))

        if not pairs:
            return True, "nie dotyczy"
        if all(have + 1e-9 >= need for need, have in pairs):
            return True, "pełne"
        if any(have > 1e-9 for _, have in pairs):
            return False, "częściowe"
        return False, "brak"

    PSR._reservation_state = reservation_state


def _install_full_transactions() -> None:
    from machine_file_guard import order_create_lock
    import planista_safety_runtime as PSR
    import planista_transaction_runtime as PTR
    import zlecenia_logika as ZL
    import zlecenia_progress as ZP

    # Snapshot rollbacku obejmuje wyłącznie kanoniczny magazyn.json, bez widoku
    # dołączonych kartotek Surowców/Półproduktów.
    PTR._warehouse_snapshot = _canonical_warehouse_snapshot
    PTR._restore_warehouse = _restore_canonical_warehouse

    # Zostaje jeden rollback: cała operacja zlecenia. Prywatny replan nie wykonuje
    # już drugiego, konkurencyjnego odtwarzania rezerwacji.
    PSR._restore_reservations = lambda *_args, **_kwargs: None
    current_replan = ZP._replan_remaining
    if getattr(current_replan, "_wm_warehouse_transaction", False):
        ZP._replan_remaining = current_replan._wm_original

    current_report = ZP.report_wykonano
    if getattr(current_report, "_wm_warehouse_transaction", False):
        current_report = current_report._wm_original

    current_settle = ZP.rozlicz_material
    if getattr(current_settle, "_wm_warehouse_transaction", False):
        current_settle = current_settle._wm_original

    current_update = ZP.update_zlecenie

    def transactional_existing(fn, *, settlement=False):
        if getattr(fn, "_wm_full_transaction", False):
            return fn

        def wrapped(zlec_id, *args, **kwargs):
            from machine_file_guard import file_write_lock

            order_path = Path(ZL._order_path(zlec_id))
            # Lock covers read/modify/write, not just the last JSON write.
            # An API retry sees the preceding completed request.
            with file_write_lock(order_path, label="zlecenia Planisty"):
                with warehouse_full_operation():
                    if settlement or kwargs.get("bom_preview_token") is not None:
                        disp_path, disp_snapshot = _disposition_snapshot()
                        try:
                            with settlement_rollback(order_path):
                                return fn(zlec_id, *args, **kwargs)
                        except Exception:
                            if disp_path is not None and disp_snapshot is not None:
                                _restore_changed_settlement_file(disp_path, disp_snapshot)
                            raise
                    warehouse = _canonical_warehouse_snapshot()
                    order_snapshot = _file_snapshot(order_path)
                    disp_path, disp_snapshot = _disposition_snapshot()
                    try:
                        return fn(zlec_id, *args, **kwargs)
                    except Exception:
                        _restore_canonical_warehouse(warehouse)
                        _restore_file(order_path, order_snapshot)
                        _restore_disposition_snapshot(disp_path, disp_snapshot)
                        raise

        wrapped._wm_full_transaction = True
        wrapped._wm_original = fn
        return wrapped

    ZP.update_zlecenie = transactional_existing(current_update)
    ZP.report_wykonano = transactional_existing(current_report, settlement=True)
    ZP.rozlicz_material = transactional_existing(current_settle, settlement=True)
    ZL.update_zlecenie = ZP.update_zlecenie
    ZL.report_wykonano = ZP.report_wykonano
    ZL.rozlicz_material = ZP.rozlicz_material

    current_create = ZL.create_zlecenie
    if not getattr(current_create, "_wm_full_transaction", False):
        def create_transaction(*args, **kwargs):
            with order_create_lock(ZL._data_dir()):
                with warehouse_full_operation():
                    warehouse = _canonical_warehouse_snapshot()
                    disp_path, disp_snapshot = _disposition_snapshot()
                    before = {p.name for p in ZL._orders_dir().glob("*.json")}
                    try:
                        return current_create(*args, **kwargs)
                    except Exception:
                        _restore_canonical_warehouse(warehouse)
                        _restore_disposition_snapshot(disp_path, disp_snapshot)
                        for path in ZL._orders_dir().glob("*.json"):
                            if path.name not in before:
                                try:
                                    path.unlink()
                                except Exception:
                                    pass
                        raise
        create_transaction._wm_full_transaction = True
        create_transaction._wm_original = current_create
        ZL.create_zlecenie = create_transaction


def install_planista_audit_runtime() -> None:
    _install_active_product_loader()
    _install_fresh_dependency_checks()
    _install_cached_editor_refresh()
    _install_warehouse_write_transactions()
    _install_live_reservation_state()
    _install_full_transactions()


__all__ = [
    "install_planista_audit_runtime",
    "_canonical_warehouse_snapshot",
    "_restore_canonical_warehouse",
    "_file_snapshot",
    "_restore_file",
    "warehouse_full_operation",
    "_is_reserved_product_json",
]
