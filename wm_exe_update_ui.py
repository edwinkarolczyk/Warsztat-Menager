"""Footer action. Network lookup never blocks Tk or launches an installer."""
from __future__ import annotations

from queue import Empty, SimpleQueue
import threading
import tkinter as tk
from tkinter import ttk, messagebox
import webbrowser

from services.wm_exe_updates import BUILDS_URL, latest_installer, version_key


def mount_installer_check(footer, root, local_version):
    label = "Sprawdź aktualizację"
    button = ttk.Button(footer, text=label, style="WM.Side.TButton")
    button.pack(side="left", padx=(10, 0))

    busy = False
    timer = None

    def open_page(url):
        try:
            if webbrowser.open_new_tab(url):
                return
        except (OSError, webbrowser.Error):
            pass
        messagebox.showwarning("Aktualizacje WM", f"Otwórz ten adres w przeglądarce:\n{url}", parent=root)

    def result_window(info, failed):
        window = tk.Toplevel(root)
        window.title("Aktualizacje Warsztat Menager")
        window.transient(root)
        frame = ttk.Frame(window, style="WM.TFrame", padding=(18, 14))
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=f"Uruchomiona wersja WM: {local_version}",
                  style="WM.H1.TLabel").pack(anchor="w")
        if failed:
            status = "Nie udało się sprawdzić instalatorów. Spróbuj ponownie lub otwórz GitHub."
        elif info is None:
            status = "Nie znaleziono gotowego, niewygasłego instalatora."
        elif version_key(info.version) > version_key(local_version):
            status = f"Dostępna aktualizacja: {info.version}"
        elif version_key(info.version) < version_key(local_version):
            status = f"Najnowszy dostępny instalator: {info.version}. Uruchomiona wersja jest nowsza."
        else:
            status = f"Masz aktualną wersję. Instalator {info.version} jest dostępny."
        ttk.Label(frame, text=status, wraplength=480, justify="left",
                  style="WM.Muted.TLabel").pack(anchor="w", pady=(8, 6))

        if info is not None:
            ttk.Label(frame, wraplength=480, justify="left", style="WM.Muted.TLabel",
                      text=f"Pobierz pakiet „{info.artifact}” i uruchom plik: "
                           f"WarsztatMenager_Setup_{info.version}.exe.").pack(anchor="w", pady=(0, 8))
        actions = ttk.Frame(frame, style="WM.TFrame")
        actions.pack(fill="x", pady=(7, 0))
        url = info.url if info is not None else BUILDS_URL
        action = "Otwórz instalator na GitHub" if info is not None else "Otwórz instalatory na GitHub"
        ttk.Button(actions, text=action, command=lambda: open_page(url)).pack(side="left")
        ttk.Button(actions, text="Zamknij", command=window.destroy).pack(side="right")
        window.bind("<Escape>", lambda _event: window.destroy())

    def start():
        nonlocal busy, timer
        if busy:
            return
        busy = True
        button.configure(text="Sprawdzam…", state="disabled")
        result = SimpleQueue()

        def worker():
            try:
                result.put((latest_installer(), False))
            except Exception:
                result.put((None, True))

        def poll():
            nonlocal busy, timer
            timer = None
            try:
                info, failed = result.get_nowait()
            except Empty:
                timer = button.after(100, poll)
                return
            busy = False
            button.configure(text=label, state="normal")
            result_window(info, failed)

        threading.Thread(target=worker, name="WM-installer-check", daemon=True).start()
        timer = button.after(100, poll)

    def stop(_event):
        if timer is not None:
            button.after_cancel(timer)

    button.bind("<Destroy>", stop, add="+")
    button.configure(command=start)
    return button
