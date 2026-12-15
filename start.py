# WM-VERSION: 0.1
# version: 1.1.8
# Moduł: start
# Zmiany 1.1.8:
# - Po faktycznym pobraniu aktualizacji WM uruchamia świeży proces zamiast kontynuować na starych modułach w pamięci.
# - Restart po aktualizacji pomija drugi check Git w nowym procesie.
# Zmiany 1.1.7:
# - Lokalne dane runtime (data/, wydruki/, logs/, backup/, wm_root.json) nie blokują już aktualizacji kodu.
# - Przy samych zmianach runtime updater używa git pull --ff-only, który bezpiecznie odmawia przy konflikcie.
# - Lokalne zmiany plików programu nadal blokują automatyczną aktualizację.
# Zmiany 1.1.6:
# - Po faktycznej aktualizacji ekran potwierdzenia pozostaje widoczny przez 2,5 s.
# - Gdy repozytorium jest aktualne, szybkie przejście do WM pozostaje bez zmian.
# Zmiany 1.1.5:
# - Dodano ekran sprawdzania aktualizacji z dużym animowanym spinnerem przed uruchomieniem WM.
# - Status pokazuje sprawdzanie, pobieranie oraz wynik aktualizacji; operacje Git działają poza wątkiem GUI.
# Zmiany 1.1.4:
# - Przywrócono automatyczny git fetch/pull z gałęzi Rozwiniecie przy uruchomieniu WM.
# - Aktualizacja wykonywana jest tylko raz, przed main(); późniejsze wywołania Git podczas budowy logowania pozostają blokowane.
# Zmiany 1.1.3:
# - Wyłączono synchroniczne operacje Git przy starcie aplikacji, aby sieć/repozytorium nie blokowały GUI.
# - Aktualizacja repozytorium nie jest wykonywana automatycznie przed uruchomieniem okna WM.
# ⏹ KONIEC WSTĘPU

# start.py
# Zmiany względem 1.1.1:
#  - [NOWE] Ładowanie motywu zaraz po utworzeniu root (apply_theme_once(root))
#  - [NOWE] Tworzenie pliku data/user/<login>.json po udanym logowaniu (idempotentnie)
#
# Uwaga: Nie zmieniamy istniejącej logiki poza powyższymi punktami. Plik jest
# możliwie defensywny i wstecznie kompatybilny z gui_logowanie.ekran_logowania.

import os
import sys
import json
import traceback
import ctypes
import time
from datetime import datetime, timedelta
import logging
import subprocess
import shutil
import threading
import queue
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, Toplevel

BOOTSTRAP_ACTIVE = True

from utils_json import ensure_json
from utils import error_dialogs
from config.paths import get_app_root, p_config, p_settings_schema
from config_manager import ConfigManager
from wm_startup_debug import checkpoint as _wm_startup_checkpoint
try:
    from core import root_paths as wm_root_paths
except Exception:  # pragma: no cover - awaryjnie nie blokuj startu
    wm_root_paths = None

os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.*=false")


def minimize_console():
    """Minimalizuje okno konsoli jeśli program działa w trybie konsoli."""

    try:
        hWnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hWnd:
            ctypes.windll.user32.ShowWindow(hWnd, 6)  # 6 = SW_MINIMIZE
    except Exception:
        pass


def _feature_flag_enabled(value, *, default: bool = True) -> bool:
    """Return True when a loosely-typed config flag should be considered enabled."""

    if value is None:
        return default
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
        return default
    return bool(value)


def _auth_flag(config_manager, key: str, default: bool) -> bool:
    """Odczytaj flagę auth.* z ConfigManager z łagodnym fallbackiem."""

    try:
        if config_manager is None:
            return default
        return _feature_flag_enabled(config_manager.get(key, default), default=default)
    except Exception:
        return default


ROOT_SNAPSHOT = None


APP_ROOT = get_app_root()

def _default_config() -> dict:
    root = str(wm_root_paths.get_root_anchor()) if wm_root_paths is not None else str(APP_ROOT)
    data = str(wm_root_paths.get_data_root()) if wm_root_paths is not None else str(APP_ROOT / "data")
    logs = str(wm_root_paths.path_logs()) if wm_root_paths is not None else str(APP_ROOT / "logs")
    backup = str(wm_root_paths.path_backup()) if wm_root_paths is not None else str(APP_ROOT / "backup")
    assets = str(wm_root_paths.path_assets()) if wm_root_paths is not None else str(APP_ROOT / "assets")
    return {
        "paths": {
            "anchor_root": root,
            "data_root": data,
            "logs_dir": logs,
            "backup_dir": backup,
            "assets_dir": assets,
            "layout_dir": str(Path(data) / "layout"),
        },
        "machines": {
            "rel_path": "maszyny/maszyny.json",
        },
        "settings": {
            "require_reauth": True,
        },
    }


DEFAULT_CONFIG = _default_config()

CONFIG_MANAGER: ConfigManager | None = None
env_cfg = os.environ.get("WM_CONFIG_FILE")

if env_cfg:
    CONFIG_PATH = Path(env_cfg).expanduser()
else:
    CONFIG_PATH = APP_ROOT / "config.json"

CONFIG_PATH = CONFIG_PATH.resolve()
SETTINGS_SCHEMA_PATH = (APP_ROOT / "settings_schema.json").resolve()
_LOG_PATH: str | None = None

_POST_CONFIG_BOOTSTRAP_DONE = False


def _update_paths_from_manager(manager: ConfigManager) -> None:
    global CONFIG_PATH, SETTINGS_SCHEMA_PATH

    try:
        CONFIG_PATH = Path(p_config(manager))
    except Exception:
        CONFIG_PATH = Path(CONFIG_PATH)
    try:
        SETTINGS_SCHEMA_PATH = Path(p_settings_schema(manager))
    except Exception:
        SETTINGS_SCHEMA_PATH = Path(SETTINGS_SCHEMA_PATH)


def _ensure_config_manager() -> ConfigManager | None:
    global CONFIG_MANAGER

    if CONFIG_MANAGER is not None:
        return CONFIG_MANAGER

    manager: ConfigManager | None = None
    try:
        manager = ConfigManager()
    except Exception:
        manager = None

    if manager is not None:
        _update_paths_from_manager(manager)

    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    try:
        ensure_json(CONFIG_PATH, _default_config())
    except Exception:
        pass

    if manager is None:
        try:
            manager = ConfigManager()
        except Exception:
            manager = None
        if manager is not None:
            _update_paths_from_manager(manager)

    CONFIG_MANAGER = manager
    return CONFIG_MANAGER


def _post_config_bootstrap() -> None:
    global _POST_CONFIG_BOOTSTRAP_DONE

    if _POST_CONFIG_BOOTSTRAP_DONE:
        return

    _wm_startup_checkpoint("BEFORE_CONFIG_MANAGER")
    manager = _ensure_config_manager()
    _wm_startup_checkpoint("AFTER_CONFIG_MANAGER", ok=manager is not None)
    if manager is None:
        return

    try:
        profiles_data = load_profiles(manager)
        reset_admin_profile_if_needed(manager, profiles_data)
    except Exception:
        pass
    try:
        zaladuj_manifest(manager)
    except Exception:
        pass

    _POST_CONFIG_BOOTSTRAP_DONE = True


def _ensure_logging() -> str:
    global _LOG_PATH

    if _LOG_PATH is not None:
        return _LOG_PATH

    manager = _ensure_config_manager()
    if manager is not None:
        _LOG_PATH = init_logging(manager)
    else:
        _LOG_PATH = init_logging(None)
    return _LOG_PATH


try:
    from ui_theme import apply_theme_once
except Exception:
    def apply_theme_once(*_a, **_k):
        return None


try:
    from ui_theme import ensure_theme_applied
except Exception:
    def ensure_theme_applied(_win):
        return False


from gui_settings import SettingsWindow
from ustawienia_systemu import panel_ustawien
from core.logging_config import init_logging
from core.crash_handler import init_crash_handler
from profile_utils import load_profiles, reset_admin_profile_if_needed
from services import profile_service
from updater import _run_git_pull, _now_stamp, _git_has_updates
import updater
from utils.moduly import zaladuj_manifest


def _print_root_diagnostics(manager) -> None:
    """Emit podstawowe informacje diagnostyczne o ścieżkach <root>."""

    _wm_startup_checkpoint("BEFORE_ROOT_BOOTSTRAP")
    if wm_root_paths is not None:
        try:
            wm_root_paths.print_root_diagnostics(ROOT_SNAPSHOT)
        except Exception as exc:
            print(f"[WM-ROOT][WARN] Diagnostyka centralnego ROOT nieudana: {exc}")

    print("[WM ROOT DIAGNOSTICS]")
    if manager is None:
        print("  path_config  : <unavailable>")
        print("  path_data()  : <unavailable>")
        print("  path_backup(): <unavailable>")
        print("  path_logs()  : <unavailable>")
        return

    try:
        print(f"  path_anchor(): {manager.path_anchor()}")
        print(f"  path_config  : {manager.config_path()}")
        print(f"  path_data()  : {manager.path_data()}")
        print(f"  path_backup(): {manager.expanded('paths.backup_dir')}")
        print(f"  path_logs()  : {manager.expanded('paths.logs_dir')}")
    except Exception as exc:
        print(f"  [DIAG] Nie udało się pobrać ścieżek ConfigManager: {exc}")
def _log_path():
    return _ensure_logging()


def _info(msg):
    _ensure_logging()
    logging.info(msg)


def _error(msg):
    _ensure_logging()
    logging.error(msg)


def _dbg(msg):
    _ensure_logging()
    logging.debug(msg)

SESSION_ID = None


# ====== AKTYWNOŚĆ UŻYTKOWNIKA ======
class _InactivityMonitor:
    """Obserwuje aktywność użytkownika i wywołuje callback po bezczynności."""

    def __init__(self, root, timeout_sec, callback):
        self.root = root
        self.timeout = timeout_sec
        self.callback = callback
        self._deadline = datetime.now() + timedelta(seconds=timeout_sec)
        self._job = None
        for seq in ("<Key>", "<Button>", "<Motion>"):
            root.bind_all(seq, self._reset, add="+")
        self._tick()

    def _reset(self, _event=None):
        self._deadline = datetime.now() + timedelta(seconds=self.timeout)

    def _tick(self):
        if datetime.now() >= self._deadline:
            if self.callback() is False:
                self._deadline = datetime.now() + timedelta(seconds=60)
                self._job = self.root.after(1000, self._tick)
            return
        self._job = self.root.after(1000, self._tick)

    def cancel(self):
        if self._job:
            try:
                self.root.after_cancel(self._job)
            except Exception:  # pragma: no cover - defensywne
                pass
            self._job = None


def logout():
    """Domyślne wylogowanie wywoływane po bezczynności."""
    _info(f"[{SESSION_ID}] Wylogowanie z powodu bezczynności")
    try:
        if tk._default_root:
            from planista_catalog_draft import confirm_planista_exit
            if not confirm_planista_exit(tk._default_root):
                return False
            tk._default_root.destroy()
    except Exception:  # pragma: no cover - defensywne
        pass


_USER_ACTIVITY_MONITOR = None


def monitor_user_activity(root, timeout_sec=300, callback=None):
    """Rozpoczyna monitorowanie aktywności użytkownika na danym ``root``.

    Zwraca obiekt monitora, który można anulować metodą ``cancel``.
    """

    global _USER_ACTIVITY_MONITOR
    if callback is None:
        callback = logout
    if _USER_ACTIVITY_MONITOR:
        _USER_ACTIVITY_MONITOR.cancel()
    _USER_ACTIVITY_MONITOR = _InactivityMonitor(root, timeout_sec, callback)
    return _USER_ACTIVITY_MONITOR


def restart_user_activity_monitor(timeout_sec):
    """Restartuje monitor aktywności z nowym timeoutem (w sekundach)."""

    global _USER_ACTIVITY_MONITOR
    if not _USER_ACTIVITY_MONITOR:
        return None
    root = _USER_ACTIVITY_MONITOR.root
    callback = _USER_ACTIVITY_MONITOR.callback
    _USER_ACTIVITY_MONITOR.cancel()
    _USER_ACTIVITY_MONITOR = _InactivityMonitor(root, timeout_sec, callback)
    return _USER_ACTIVITY_MONITOR


def show_startup_error(e):
    """Pokazuje okno z informacją o błędzie startowym.

    Wczytuje treść aktualnego logu i udostępnia trzy przyciski:
    - "Skopiuj log" – kopiuje całą zawartość logu do schowka,
    - "Przywróć kopię" – przywraca najnowszą kopię zapasową,
    - "Zamknij" – zamyka program.
    """

    log_path = _log_path()
    try:
        with open(log_path, "r", encoding="utf-8") as f:
            log_text = f.read()
    except Exception:
        log_text = ""

    root = tk.Tk()
    ensure_theme_applied(root)
    root.title("Błąd startu")

    tk.Label(
        root,
        text=f"Wystąpił błąd: {e}\nSzczegóły w logu.",
    ).pack(padx=10, pady=10)

    text = tk.Text(root, height=20, width=80)
    text.insert("1.0", log_text)
    text.config(state="disabled")
    text.pack(padx=10, pady=10)

    def copy_log():
        root.clipboard_clear()
        root.clipboard_append(log_text)

    def restore_backup():
        try:
            backups = updater._list_backups()
            if backups:
                stamp = backups[-1]
                updater._restore_backup(stamp)
                messagebox.showinfo(
                    "Przywrócono kopię",
                    "Przywrócono kopię zapasową. Uruchom ponownie aplikację.",
                )
            else:
                messagebox.showwarning(
                    "Brak kopii", "Nie znaleziono kopii zapasowych.")
        except Exception as exc:  # pragma: no cover - defensywne
            error_dialogs.show_error_dialog("Błąd przywracania", str(exc))

    btn_frame = tk.Frame(root)
    btn_frame.pack(pady=5)

    tk.Button(btn_frame, text="Skopiuj log", command=copy_log).pack(
        side=tk.LEFT, padx=5
    )
    tk.Button(btn_frame, text="Przywróć kopię", command=restore_backup).pack(
        side=tk.LEFT, padx=5
    )
    tk.Button(btn_frame, text="Zamknij", command=root.destroy).pack(
        side=tk.LEFT, padx=5
    )

    root.mainloop()


# ====== AUTO UPDATE ======
def auto_update_on_start():
    """Automatyczna aktualizacja przy starcie jest celowo wyłączona.

    Aktualizacje Git wykonywane synchronicznie podczas startu potrafią zablokować
    główny wątek aplikacji (np. oczekiwanie na sieć, Git lub blokadę repozytorium).
    Zostawiamy updater dostępny dla późniejszego uruchomienia ręcznego/asynchronicznego.
    """
    return False

# ====== USER FILE (NOWE) ======
def _ensure_user_file(login, rola):
    """
    Tworzy plik data/user/<login>.json przy pierwszym logowaniu (idempotentnie).
    Nie nadpisuje istniejącego pliku.
    """
    try:
        if not login:
            return
        if wm_root_paths is not None:
            base = str(wm_root_paths.get_data_root() / "user")
        else:
            base = os.path.join("data", "user")
        os.makedirs(base, exist_ok=True)
        path = os.path.join(base, f"{login}.json")
        if not os.path.exists(path):
            data = {
                "login": str(login),
                "rola": str(rola or ""),
                "stanowisko": "",
                "dzial": "",
                "zmiana": "I",
                "zmiana_godz": "06:00-14:00",
                "avatar": "",
                "urlop": 0,
                "l4": 0
            }
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            print(f"[WM-ROOT][USER] file={path}")
            _info(f"[{SESSION_ID}] Utworzono plik użytkownika: {path}")
    except Exception as e:
        _error(f"[{SESSION_ID}] Błąd tworzenia pliku użytkownika: {e}")

# ====== KONTEXT PANELU ======
def _open_main_panel(root, ctx):
    """
    Uruchamia główny panel po udanym logowaniu.
    ctx: dict zawierający co najmniej: {'login': <str>, 'rola': <str>}
    """
    login = str((ctx or {}).get("login", ""))
    rola = str((ctx or {}).get("rola", ""))

    # Pobierz preferencje użytkownika
    try:
        import profile_utils
        user = profile_utils.get_user(login) or {}
    except Exception:
        traceback.print_exc()
        _error("Nie można pobrać profilu użytkownika.")
        user = {}

    pref = user.get("preferencje", {}).get("widok_startowy", "panel")
    _dbg(f"[START] widok_startowy={pref}")

    if pref == "dashboard":
        # Uruchom dashboard w osobnym głównym oknie
        try:
            root.destroy()
        except Exception:
            pass
        try:
            import dashboard_demo_fs
            dash = dashboard_demo_fs.WMDashboard(login=login, rola=rola)
            dash.mainloop()
        except Exception:
            traceback.print_exc()
            _error("Błąd uruchamiania dashboardu.")
        return

    # Domyślnie uruchom panel
    try:
        import gui_panel
    except Exception:
        traceback.print_exc()
        _error("Nie można zaimportować gui_panel.")
        return

    try:
        _dbg(f"[PANEL] uruchamiam z kontekstem {ctx}")
        gui_panel.uruchom_panel(root, login, rola)
    except Exception:
        traceback.print_exc()
        _error("Błąd uruchamiania panelu.")


def open_settings_window(root):
    print("[WM-DBG] open_settings_window()")
    _ensure_config_manager()

    def _resolve_login() -> str | None:
        for attr in ("active_login", "current_user", "username", "_wm_login"):
            value = getattr(root, attr, None)
            if value:
                return str(value)
        return None

    def _resolve_role() -> str | None:
        for attr in ("_wm_rola", "rola", "current_role", "active_role"):
            value = getattr(root, attr, None)
            if value:
                return str(value)
        return None

    container = None
    for attr in ("content", "main_content"):
        candidate = getattr(root, attr, None)
        if isinstance(candidate, tk.Misc) and candidate.winfo_exists():
            container = candidate
            break

    if container is not None:
        panel_ustawien(
            root,
            container,
            login=_resolve_login(),
            rola=_resolve_role(),
            config_path=str(CONFIG_PATH),
            schema_path=str(SETTINGS_SCHEMA_PATH),
        )
        try:
            root.update_idletasks()
        except Exception:
            pass
        return container

    win = Toplevel(root)
    win.title("Ustawienia – Warsztat Menager")
    apply_theme_once(win)
    SettingsWindow(
        win,
        config_path=str(CONFIG_PATH),
        schema_path=str(SETTINGS_SCHEMA_PATH),
    )

    try:
        win.update_idletasks()
        screen_h = win.winfo_screenheight()
        screen_w = win.winfo_screenwidth()
        req_w = win.winfo_reqwidth()
        req_h = win.winfo_reqheight()

        max_w = int(screen_w * 0.9)
        max_h = int(screen_h * 0.9)
        width = min(max(req_w, 640), max_w)
        height = min(max(req_h, 480), max_h)

        win.geometry(f"{width}x{height}")
        win.minsize(min(width, 800), min(height, 600))
    except Exception:
        win.geometry("1000x680")
    return win
# ====== TUTORIAL ======
def _show_tutorial_if_first_run(root):
    """Wyświetla instrukcje przy pierwszym uruchomieniu."""
    try:
        cfg = ConfigManager()
        if not cfg.get("tutorial_completed", False):
            steps = [
                "Witaj w Warsztat Menager!",
                "Tu zobaczysz, jak korzystać z aplikacji.",
                "Powodzenia!",
            ]
            for text in steps:
                messagebox.showinfo("Instrukcje", text, parent=root)
            cfg.set("tutorial_completed", True)
            cfg.save_all()
    except Exception as e:  # pragma: no cover - defensywne
        _error(f"Błąd tutorialu: {e}")

# ====== CALLBACK LOGOWANIA (jeśli gui_logowanie go wspiera) ======
def _on_login(root, login, rola, extra=None):
    """
    Domyślny callback przekazywany do gui_logowanie (o ile obsługuje).
    """
    try:
        _info(f"[{SESSION_ID}] Zalogowano: login={login}, rola={rola}")
        # NOWE: utwórz plik użytkownika
        _ensure_user_file(login, rola)

        # Zbuduj ctx (zachowujemy minimalny zestaw, żeby nie wprowadzać zmian)
        ctx = {"login": str(login), "rola": str(rola)}
        if isinstance(extra, dict):
            ctx.update(extra)

        _open_main_panel(root, ctx)
    except Exception:
        traceback.print_exc()
        _error("Błąd w _on_login.")


def _auto_login_if_enabled(root) -> bool:
    """Attempt automatic login if configured in settings."""

    try:
        cfg = ConfigManager()
    except Exception:
        return False

    try:
        enabled = bool(cfg.get("auth.auto_login_enabled", False))
    except Exception:
        enabled = False
    if not enabled:
        return False

    try:
        profile_id = str(cfg.get("auth.auto_login_profile", "") or "").strip()
    except Exception:
        profile_id = ""

    if not profile_id:
        _info(f"[{SESSION_ID}] Auto-logowanie pominięte – brak profilu w konfiguracji")
        return False

    try:
        user = profile_service.get_user(profile_id)
    except Exception as exc:
        _error(f"[{SESSION_ID}] Auto-logowanie nieudane (błąd pobierania profilu): {exc}")
        return False

    if not user:
        _info(f"[{SESSION_ID}] Auto-logowanie nieudane – profil '{profile_id}' nie istnieje")
        return False

    if not user.get("active", True):
        _info(f"[{SESSION_ID}] Auto-logowanie pominięte – profil '{profile_id}' jest nieaktywny")
        return False

    login = str(user.get("login", profile_id)).strip()
    rola = str(user.get("rola", "") or "")
    _info(f"[{SESSION_ID}] Auto-logowanie profilu {login} (rola={rola or 'brak'})")
    extra = {"auto_login": True}
    _on_login(root, login, rola, extra)
    return True


def _wm_git_status_paths(status_text: str) -> list[str]:
    """Wyciągnij ścieżki z `git status --porcelain`."""
    paths: list[str] = []
    for raw_line in str(status_text or "").splitlines():
        if not raw_line.strip():
            continue
        path_text = raw_line[3:] if len(raw_line) >= 4 else raw_line
        if " -> " in path_text:
            path_text = path_text.split(" -> ", 1)[-1]
        path_text = path_text.strip().strip('"').replace("\\", "/")
        if path_text:
            paths.append(path_text)
    return paths


def _wm_git_runtime_only_dirty(paths: list[str]) -> bool:
    """True, gdy wszystkie lokalne zmiany dotyczą wyłącznie danych runtime WM."""
    if not paths:
        return False
    runtime_prefixes = ("data/", "wydruki/", "logs/", "backup/")
    runtime_files = {"wm_root.json"}
    for value in paths:
        normalized = str(value or "").strip().replace("\\", "/").lstrip("./")
        if normalized in runtime_files:
            continue
        if any(normalized.startswith(prefix) for prefix in runtime_prefixes):
            continue
        return False
    return True


def _wm_git_check_on_start(
    preferred_branch: str | None = None,
    status_callback=None,
):
    """Automatyczny check aktualizacji z repozytorium.

    ``status_callback`` jest opcjonalny i służy wyłącznie do prezentowania
    postępu w ekranie startowym. Sama logika Git pozostaje bez zmian.
    """

    def _status(message: str) -> None:
        if callable(status_callback):
            try:
                status_callback(message)
            except Exception:
                pass

    _status("Sprawdzam aktualizacje...")

    if preferred_branch is None:
        try:
            preferred_branch = (
                CONFIG_MANAGER.get("updates.push_branch", "Rozwiniecie")
                if CONFIG_MANAGER
                else "Rozwiniecie"
            )
        except Exception:
            preferred_branch = "Rozwiniecie"

    try:
        if not shutil.which("git"):
            print("[WM-DBG][GIT] git.exe nie znaleziony – pomijam check.")
            _status("Git niedostępny — pomijam aktualizację")
            return "skipped"

        subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        subprocess.run(
            ["git", "fetch", "origin", preferred_branch],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        cp = subprocess.run(
            [
                "git",
                "rev-list",
                "--left-right",
                "--count",
                f"HEAD...origin/{preferred_branch}",
            ],
            capture_output=True,
            text=True,
        )

        ahead, behind = 0, 0
        if cp.returncode == 0 and cp.stdout.strip():
            parts = cp.stdout.strip().split()
            if len(parts) >= 2:
                ahead, behind = int(parts[0]), int(parts[1])

        print(f"[WM-DBG][GIT] ahead={ahead} behind={behind}")

        if behind > 0:
            status_proc = subprocess.run(
                ["git", "status", "--porcelain"],
                capture_output=True,
                text=True,
            )
            dirty_paths = (
                _wm_git_status_paths(status_proc.stdout)
                if status_proc.returncode == 0
                else []
            )
            runtime_only_dirty = _wm_git_runtime_only_dirty(dirty_paths)

            if dirty_paths and not runtime_only_dirty:
                print(
                    "[WM-DBG][GIT] skipped: local code/config changes "
                    f"({', '.join(dirty_paths[:8])})"
                )
                _status("Pominięto aktualizację — zmieniony kod lokalny")
                result = "skipped"
            else:
                if runtime_only_dirty:
                    print(
                        "[WM-DBG][GIT] Lokalne zmiany dotyczą tylko danych runtime; "
                        "próbuję bezpiecznego git pull --ff-only."
                    )
                    _status("Pobieram aktualizację WM — dane lokalne zostają...")
                    pull_cmd = [
                        "git", "pull", "--ff-only", "origin", preferred_branch
                    ]
                    pull_label = "git pull --ff-only"
                else:
                    print(
                        "[WM-DBG][GIT] Wykryto nowsze commity w origin, "
                        "wykonuję git pull --rebase..."
                    )
                    _status("Pobieram aktualizację WM...")
                    pull_cmd = [
                        "git", "pull", "--rebase", "origin", preferred_branch
                    ]
                    pull_label = "git pull --rebase"

                pull_proc = subprocess.run(pull_cmd, check=False)
                if pull_proc.returncode == 0:
                    print("[WM-DBG][GIT] Aktualizacja lokalnego repo zakończona.")
                    _status("Aktualizacja zakończona ✓")
                    result = "updated"
                elif runtime_only_dirty:
                    print(
                        f"[WM-DBG][GIT] {pull_label} odmówił aktualizacji "
                        f"(kod {pull_proc.returncode}) — lokalne dane pozostawione bez zmian."
                    )
                    _status("Aktualizacja zablokowana — konflikt z lokalnymi danymi")
                    result = "blocked"
                else:
                    print(
                        f"[WM-DBG][GIT] {pull_label} zakończony kodem "
                        f"{pull_proc.returncode}."
                    )
                    _status("Błąd pobierania aktualizacji")
                    result = "error"
        else:
            print("[WM-DBG][GIT] Repozytorium aktualne, brak zmian.")
            _status("WM jest aktualny ✓")
            result = "current"

        if ahead > 0:
            print(
                "[WM-DBG][GIT] Lokalny branch jest przed origin – brak automatycznych akcji."
            )

        return locals().get("result", "current")
    except Exception as exc:
        print(f"[WM-DBG][GIT] Wyjątek w _wm_git_check_on_start: {exc}")
        _status("Nie udało się sprawdzić aktualizacji")
        return "error"


def _wm_git_update_splash() -> str:
    """Pokaż prosty ekran aktualizacji i wykonaj Git poza wątkiem Tk."""

    try:
        splash = tk.Tk()
    except Exception:
        return _wm_git_check_on_start()

    splash.title("Warsztat Menager — aktualizacja")
    splash.configure(bg="#111214")
    splash.resizable(False, False)
    width, height = 520, 330
    try:
        sx = (splash.winfo_screenwidth() - width) // 2
        sy = (splash.winfo_screenheight() - height) // 2
        splash.geometry(f"{width}x{height}+{sx}+{sy}")
    except Exception:
        splash.geometry(f"{width}x{height}")

    try:
        splash.attributes("-topmost", True)
    except Exception:
        pass

    tk.Label(
        splash,
        text="Warsztat Menager",
        font=("Segoe UI", 22, "bold"),
        bg="#111214",
        fg="#f3f4f6",
    ).pack(pady=(28, 8))

    canvas = tk.Canvas(
        splash,
        width=120,
        height=120,
        bg="#111214",
        highlightthickness=0,
    )
    canvas.pack(pady=(8, 12))
    arc = canvas.create_arc(
        16,
        16,
        104,
        104,
        start=0,
        extent=260,
        style="arc",
        width=10,
        outline="#e5e7eb",
    )

    status_var = tk.StringVar(value="Sprawdzam aktualizacje...")
    tk.Label(
        splash,
        textvariable=status_var,
        font=("Segoe UI", 13),
        bg="#111214",
        fg="#d1d5db",
    ).pack(pady=(4, 4))

    tk.Label(
        splash,
        text="Nie zamykaj programu podczas pobierania zmian.",
        font=("Segoe UI", 9),
        bg="#111214",
        fg="#9ca3af",
    ).pack(pady=(0, 12))

    events: queue.Queue[tuple[str, str]] = queue.Queue()
    result_box = {"value": "current"}
    animation = {"angle": 0, "running": True}

    def _animate() -> None:
        if not animation["running"]:
            return
        animation["angle"] = (animation["angle"] - 18) % 360
        try:
            canvas.itemconfigure(arc, start=animation["angle"])
        except Exception:
            return
        splash.after(45, _animate)

    def _worker() -> None:
        result = _wm_git_check_on_start(
            status_callback=lambda message: events.put(("status", message))
        )
        events.put(("done", str(result or "current")))

    def _poll() -> None:
        try:
            while True:
                kind, value = events.get_nowait()
                if kind == "status":
                    status_var.set(value)
                elif kind == "done":
                    result_box["value"] = value
                    animation["running"] = False
                    if value == "updated":
                        status_var.set("Aktualizacja zakończona ✓")
                    elif value == "current":
                        status_var.set("WM jest aktualny ✓")
                    elif value == "skipped":
                        status_var.set("Aktualizacja pominięta — zmieniony kod lokalny")
                    elif value == "blocked":
                        status_var.set("Aktualizacja zablokowana — konflikt z lokalnymi danymi")
                    else:
                        status_var.set("Nie udało się sprawdzić aktualizacji")
                    if value == "updated":
                        close_delay_ms = 2500
                    elif value == "current":
                        close_delay_ms = 650
                    elif value in {"skipped", "blocked"}:
                        close_delay_ms = 2200
                    else:
                        close_delay_ms = 1000
                    splash.after(close_delay_ms, splash.destroy)
                    return
        except queue.Empty:
            pass
        splash.after(70, _poll)

    threading.Thread(target=_worker, name="wm-startup-git", daemon=True).start()
    _animate()
    _poll()
    try:
        splash.mainloop()
    finally:
        try:
            if splash.winfo_exists():
                splash.destroy()
        except Exception:
            pass
    return result_box["value"]


def _wm_restart_after_update() -> None:
    """Uruchom świeży proces WM po zmianie plików programu przez Git."""

    # Kontrolowany handoff: zwolnij blokadę starego procesu tuż przed restartem.
    try:
        from core.wm_single_instance import release_single_instance
        release_single_instance()
    except Exception:
        pass
    os.environ["WM_RESTARTED_AFTER_UPDATE"] = "1"
    argv = [sys.executable, *sys.argv]
    print("[WM-DBG][GIT] Restartuję WM po pobranej aktualizacji.")
    try:
        os.execv(sys.executable, argv)
    except Exception as exc:
        print(f"[WM-DBG][GIT] os.execv nieudany: {exc}; próbuję nowego procesu.")
        try:
            subprocess.Popen(argv, cwd=str(APP_ROOT))
        except Exception as spawn_exc:
            print(f"[WM-DBG][GIT] Restart WM nieudany: {spawn_exc}")
            raise SystemExit(1) from spawn_exc
        raise SystemExit(0)


# ====== MAIN ======
def main():
    _wm_startup_checkpoint("MAIN_ENTER")
    global SESSION_ID, BOOTSTRAP_ACTIVE
    init_crash_handler()
    # Opcjonalnie wycisz WARNING Qt
    # "Untested Windows version 10.0 detected!" – porządkuje logi.
    SESSION_ID = f"{datetime.now().strftime('%H%M%S')}"
    global ROOT_SNAPSHOT, CONFIG_MANAGER, CONFIG_PATH

    if wm_root_paths is not None:
        try:
            # Tu wolno pokazać wybór folderu ROOT, bo startuje właściwa aplikacja.
            ROOT_SNAPSHOT = wm_root_paths.install_environment(prompt=True)
            CONFIG_MANAGER = None
            try:
                os.environ["WM_ROOT"] = str(wm_root_paths.get_root_anchor())
                os.environ["WM_DATA_ROOT"] = str(wm_root_paths.get_data_root())
                os.environ["WM_CONFIG_FILE"] = str(wm_root_paths.path_config())
            except Exception:
                pass
            env_cfg = os.environ.get("WM_CONFIG_FILE")
            if env_cfg:
                CONFIG_PATH = Path(env_cfg).expanduser().resolve()
            try:
                print(f"[WM-ROOT][START] CONFIG_PATH={CONFIG_PATH}")
                print(f"[WM-ROOT][START] WM_ROOT={os.environ.get('WM_ROOT')}")
                print(f"[WM-ROOT][START] WM_DATA_ROOT={os.environ.get('WM_DATA_ROOT')}")
                print(
                    f"[WM-ROOT][START] WM_CONFIG_FILE={os.environ.get('WM_CONFIG_FILE')}"
                )
            except Exception:
                pass
            wm_root_paths.print_root_diagnostics(ROOT_SNAPSHOT)
        except Exception as exc:
            print(f"[WM-ROOT][WARN] Bootstrap ROOT w main() nieudany: {exc}")

    manager = _ensure_config_manager()
    _print_root_diagnostics(manager)
    _post_config_bootstrap()
    _wm_startup_checkpoint("AFTER_CONFIG_BOOTSTRAP")
    _info(f"Uzywam Pythona: {sys.executable or sys.version}")
    _info(f"Katalog roboczy: \"{os.getcwd()}\"")
    _info("Start programu Warsztat Menager (start.py 1.1.2)")
    _info(f"Log file: {_log_path()}")
    if manager is not None:
        try:
            _info(f"path_anchor(): {manager.path_anchor()}")
            _info(f"path_config  : {manager.get_config_path()}")
            _info(f"path_data()  : {manager.path_data()}")
            _info(f"path_backup(): {manager.path_backup()}")
            _info(f"path_logs()  : {manager.path_logs()}")
            for ensured_path in (
                manager.path_anchor(),
                manager.path_data(),
                manager.path_backup(),
                manager.path_logs(),
            ):
                try:
                    os.makedirs(ensured_path, exist_ok=True)
                except Exception as exc:
                    logging.warning(
                        "[PORTABLE] Nie mogę utworzyć katalogu %s: %s",
                        ensured_path,
                        exc,
                    )
        except Exception as exc:
            _error(f"Diagnostyka ścieżek nieudana: {exc}")
    _info(f"=== START SESJI: {datetime.now()} | ID={SESSION_ID} ===")

    # UWAGA: minimalizacja działa tylko w wersji .py, nie przeszkadza w EXE.
    time.sleep(0.3)
    _wm_startup_checkpoint("BEFORE_CONSOLE_MINIMIZE")
    if os.environ.get("WM_STARTUP_DEBUG", "0").strip().lower() not in {"0", "false", "off", "no"}:
        _wm_startup_checkpoint("CONSOLE_MINIMIZE_SKIPPED_DEBUG")
    else:
        minimize_console()

    updated = auto_update_on_start()

    if updated:
        try:
            import gui_changelog
            gui_changelog.show_changelog()
        except Exception as e:
            _error(f"Nie można wyświetlić changelog: {e}")

    # Nie wykonujemy sieciowego Git check podczas startu GUI.
    update_available = False

    # Wstępna inicjalizacja konfiguracji, jeśli masz ConfigManager, zostawiamy symbolicznie:
    try:
        _info("ConfigManager: OK")
        try:
            # Stary backend.bootstrap_root mieszał APP_ROOT z WM_ROOT i potrafił
            # ponownie pytać o folder albo tworzyć strukturę poza wybranym ROOT.
            # Centralnym mechanizmem ROOT jest teraz core.root_paths.install_environment().
            if wm_root_paths is not None:
                try:
                    wm_root_paths.ensure_root_tree()
                except Exception as exc:
                    _error(f"Root bootstrap ensure_root_tree failed: {exc}")
            _info("Root bootstrap: OK")
        except Exception as e:  # pragma: no cover - startup warning only
            try:
                messagebox.showwarning(
                    "Problem ze ścieżkami WM",
                    "Nie udało się przygotować głównego folderu danych WM.\n\n"
                    "Wskaż ROOT danych w ustawieniach lub usuń wm_root.json i uruchom program ponownie.\n\n"
                    f"Szczegóły: {e}",
                    parent=None,
                )
            except Exception:
                pass
            _error("Root bootstrap failed", str(e))
    except Exception:
        _error("ConfigManager: problem (pomijam)")

    _wm_startup_checkpoint("AFTER_UPDATE_CHECKS_BEFORE_JARVIS")
    jarvis_stop_fn = None
    try:
        from core.jarvis_engine import run_jarvis_background, stop_jarvis as _stop_jarvis
        from services.profile_service import ProfileService

        cfg_for_jarvis = ConfigManager()
        try:
            active_login = ProfileService.ensure_active_user_or_none()
        except Exception:
            active_login = None

        jarvis_stop_fn = _stop_jarvis
        if cfg_for_jarvis.get("jarvis.enabled", False) and active_login:
            run_jarvis_background()
    except Exception as exc:
        print("[JARVIS] init skipped:", exc)

    # === GUI start ===
    wm_background = None
    try:
        _wm_startup_checkpoint("BEFORE_TK_CREATE")
        root = tk.Tk()
        _wm_startup_checkpoint("AFTER_TK_CREATE")
        ensure_theme_applied(root)

        # [NOWE] Theme od wejścia — dokładnie to, o co prosiłeś:
        apply_theme_once(root)
        try:
            import rc1_audit_hook
        except Exception:
            pass
        try:
            cfg_manager = ConfigManager()
            hotfix_raw = cfg_manager.get("rc1.hotfix.enabled", None)
        except Exception:
            hotfix_raw = None
        if _feature_flag_enabled(hotfix_raw, default=False):
            try:
                import rc1_hotfix_actions   # RC1: akcje BOM + Audyt (dispatcher)
            except Exception:
                pass

        try:
            import rc1_theme_fix        # RC1: kontrast napisów (TButton)
        except Exception:
            pass

        try:
            import rc1_data_bootstrap   # RC1: pliki danych wg paths.* / configu (magazyn, BOM, narzędzia)
        except Exception:
            pass

        try:
            import rc1_profiles_bootstrap  # RC1: profiles.json + przypominajka o haśle admina
        except Exception:
            pass

        def _on_root_close() -> None:
            from planista_catalog_draft import confirm_planista_exit
            if not confirm_planista_exit(root):
                return
            try:
                if jarvis_stop_fn:
                    jarvis_stop_fn()
            except Exception:
                pass
            try:
                root.destroy()
            except Exception:
                pass

        try:
            root.protocol("WM_DELETE_WINDOW", _on_root_close)
        except Exception:
            pass

        _show_tutorial_if_first_run(root)
        _wm_startup_checkpoint("AFTER_TUTORIAL")

        _info(f"[{SESSION_ID}] Uruchamiam ekran logowania...")

        returned_root = root
        auto_logged = False
        try:
            auto_logged = _auto_login_if_enabled(root)
        except Exception:
            traceback.print_exc()
            _error("Błąd auto-logowania – przechodzę do standardowego ekranu logowania")

        embedded_login = _auth_flag(CONFIG_MANAGER, "auth.embedded_login", False)
        guest_start = _auth_flag(CONFIG_MANAGER, "auth.guest_start", True)

        if embedded_login and guest_start and not auto_logged:
            try:
                import gui_panel
                gui_panel.uruchom_panel(root, login="Gość", rola="guest")
            except Exception:
                traceback.print_exc()
                _error("Błąd uruchomienia trybu gościa – przechodzę do pełnego logowania")
                embedded_login = False

        if not auto_logged and not (embedded_login and guest_start):
            _wm_startup_checkpoint("BEFORE_LOGIN_IMPORT")
            import gui_logowanie
            _wm_startup_checkpoint("AFTER_LOGIN_IMPORT")

            _wm_startup_checkpoint("BEFORE_LOGIN_SCREEN")
            returned_root = gui_logowanie.ekran_logowania(
                root,
                on_login=lambda login, rola, extra=None: _on_login(
                    root, login, rola, extra
                ),
                update_available=update_available,
            )

        if returned_root is not None and returned_root is not root:
            root = returned_root

        try:
            cm = ConfigManager()
            timeout = int(cm.get("auth.session_timeout_min", 30)) * 60
        except Exception:
            timeout = 30 * 60
        monitor_user_activity(root, timeout)

        try:
            BOOTSTRAP_ACTIVE = False
        except Exception:
            pass

        # Start the same WM process as an always-on WMM API host.
        # Install only after ROOT bootstrap and final root selection.
        try:
            from services.wm_tray_runtime import install_wm_background
            wm_background = install_wm_background(root)
            _wm_startup_checkpoint(
                "WMM_API_TRAY_READY", api=wm_background.api_started,
                tray=wm_background.icon is not None,
            )
        except Exception as exc:
            _error(f"[WMM] Nie udało się zainstalować pracy w tle: {exc}")
            try:
                messagebox.showwarning(
                    "WM — WMM",
                    "API lub ikona obok zegara nie uruchomiły się. "
                    "WMM może nie mieć połączenia. Szczegóły są w logu.",
                    parent=root,
                )
            except Exception:
                pass

        # Normal window close hides WM; explicit Exit ends mainloop and API.
        _wm_startup_checkpoint("BEFORE_MAINLOOP")
        root.mainloop()
        if wm_background is not None:
            wm_background.shutdown()

        if jarvis_stop_fn:
            try:
                jarvis_stop_fn()
            except Exception:
                pass

    except Exception as e:
        if wm_background is not None:
            wm_background.shutdown()
        traceback.print_exc()
        _error(f"Błąd startu GUI:\n{traceback.format_exc()}")
        show_startup_error(e)
        sys.exit(1)

if __name__ == "__main__":
    from core.wm_single_instance import (
        acquire_single_instance,
        release_single_instance,
        show_already_running_notice,
    )

    _restart_handoff = os.environ.get("WM_RESTARTED_AFTER_UPDATE", "") == "1"
    if not acquire_single_instance(wait_seconds=8.0 if _restart_handoff else 0.0):
        show_already_running_notice()
        raise SystemExit(0)

    try:
        # --- Integracja manifestu modułów (lekka) ---
        try:
            from utils.moduly import (
                zaladuj_manifest,
                lista_modulow,
                sprawdz_reguly,
                tag_logu,
            )

            _mod_tag = tag_logu("rdzen")
            print(f"{_mod_tag} Ładuję manifest modułów…")
            _manifest = zaladuj_manifest(CONFIG_MANAGER)
            _lista = lista_modulow(_manifest)
            print(f"{_mod_tag} Moduły zdefiniowane w manifeście: {', '.join(_lista)}")
            _kom = sprawdz_reguly(_manifest)
            for k in _kom:
                print(k)
        except Exception as e:
            print(f"[ERROR] Problem z manifestem modułów: {e}")
        # --- Koniec integracji manifestu ---
        # Przywrócony automatyczny Git check/pull przy starcie.
        # Na czas tej jednej operacji wyłączamy blokadę bootstrapową z updates_utils,
        # po czym włączamy ją z powrotem przed budową GUI/logowania.
        restarted_after_update = os.environ.pop("WM_RESTARTED_AFTER_UPDATE", "") == "1"
        update_result = "current"
        if getattr(sys, "frozen", False):
            print("[WM][AKTUALIZACJE] EXE: instalator sprawdzisz w stopce. Pomijam Git.")
        elif not restarted_after_update:
            BOOTSTRAP_ACTIVE = False
            try:
                update_result = _wm_git_update_splash()
            finally:
                BOOTSTRAP_ACTIVE = True
            if update_result == "updated":
                _wm_restart_after_update()
        else:
            print("[WM-DBG][GIT] Świeży proces po aktualizacji — pomijam ponowny check Git.")
        main()
    finally:
        release_single_instance()

# ⏹ KONIEC KODU
