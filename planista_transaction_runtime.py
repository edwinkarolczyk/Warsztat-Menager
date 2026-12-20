# WM-VERSION: 0.1
# Plik: planista_transaction_runtime.py
# version: 1.1
"""Rollback magazynu dla wieloetapowych operacji Planisty."""
from __future__ import annotations

import copy


def _warehouse_snapshot():
    import logika_magazyn as LM
    return copy.deepcopy(LM.load_magazyn(include_external=True))


def _restore_warehouse(snapshot) -> None:
    import logika_magazyn as LM
    LM.save_magazyn(copy.deepcopy(snapshot))
    try:
        LM.zapisz_stan_magazynu(copy.deepcopy(snapshot))
    except Exception:
        pass


def install_planista_transaction_runtime() -> None:
    import zlecenia_logika as ZL
    import zlecenia_progress as ZP

    current_replan = ZP._replan_remaining
    if not getattr(current_replan, "_wm_warehouse_transaction", False):
        def transactional_replan(order, kto="system", pending_snapshot=None, **kwargs):
            snapshot = _warehouse_snapshot()
            order_snapshot = copy.deepcopy(order)
            try:
                return current_replan(
                    order,
                    kto,
                    pending_snapshot=pending_snapshot, **kwargs,
                )
            except Exception:
                try:
                    _restore_warehouse(snapshot)
                finally:
                    order.clear()
                    order.update(order_snapshot)
                raise
        transactional_replan._wm_warehouse_transaction = True
        transactional_replan._wm_original = current_replan
        ZP._replan_remaining = transactional_replan

    current_report = ZP.report_wykonano
    if not (getattr(current_report, "_wm_warehouse_transaction", False)
            or getattr(current_report, "_wm_full_transaction", False)):
        def transactional_report(zlec_id, wykonano, kto="system", **kwargs):
            from pathlib import Path
            from machine_file_guard import file_write_lock
            from planista_audit_runtime import settlement_rollback, warehouse_full_operation

            order_path = Path(ZL._order_path(zlec_id))
            with file_write_lock(order_path, label="zlecenia Planisty"):
                with warehouse_full_operation(), settlement_rollback(order_path):
                    return current_report(zlec_id, wykonano, kto=kto, **kwargs)
        transactional_report._wm_warehouse_transaction = True
        transactional_report._wm_original = current_report
        ZP.report_wykonano = transactional_report

    current_settle = ZP.rozlicz_material
    if not (getattr(current_settle, "_wm_warehouse_transaction", False)
            or getattr(current_settle, "_wm_full_transaction", False)):
        def transactional_settle(zlec_id, kto="system"):
            from pathlib import Path
            from machine_file_guard import file_write_lock
            from planista_audit_runtime import settlement_rollback, warehouse_full_operation

            order_path = Path(ZL._order_path(zlec_id))
            with file_write_lock(order_path, label="zlecenia Planisty"):
                with warehouse_full_operation(), settlement_rollback(order_path):
                    return current_settle(zlec_id, kto=kto)
        transactional_settle._wm_warehouse_transaction = True
        transactional_settle._wm_original = current_settle
        ZP.rozlicz_material = transactional_settle

    # Wszystkie starsze wejścia korzystają z tej samej implementacji.
    ZL.update_zlecenie = ZP.update_zlecenie
    ZL.report_wykonano = ZP.report_wykonano
    ZL.rozlicz_material = ZP.rozlicz_material


__all__ = ["install_planista_transaction_runtime"]
