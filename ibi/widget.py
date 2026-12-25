"""Floating desktop widget built with Tkinter (``ibi widget``).

The widget is a small always-on-top chat window that reuses the same local
Services as the web UI and CLI: it calls the agent directly in worker threads
and shows approval buttons inline when a tool needs permission.
"""

from __future__ import annotations

import queue
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from typing import Any

from . import APP_NAME, APP_TAGLINE

THEMES: dict[str, dict[str, str]] = {
    "light": {
        "bg": "#f8fafc",
        "panel": "#ffffff",
        "border": "#e2e8f0",
        "text": "#0f172a",
        "muted": "#64748b",
        "accent": "#4f46e5",
        "accent_fg": "#ffffff",
        "user": "#1e293b",
        "error": "#b91c1c",
        "warn_bg": "#fef3c7",
        "warn_fg": "#92400e",
        "select": "#e0e7ff",
    },
    "dark": {
        "bg": "#0f172a",
        "panel": "#1e293b",
        "border": "#334155",
        "text": "#f1f5f9",
        "muted": "#94a3b8",
        "accent": "#818cf8",
        "accent_fg": "#0f172a",
        "user": "#e2e8f0",
        "error": "#f87171",
        "warn_bg": "#422006",
        "warn_fg": "#fde68a",
        "select": "#3730a3",
    },
}

WELCOME = (
    "Hi! Ask me anything, or try:\n"
    "• What time is it?\n"
    "• Give me a quick system info summary\n"
    "• Remind me in 10 minutes to take a break\n"
    "• Take a screenshot of my screen"
)


def _pick_theme(setting: str) -> str:
    if setting in ("light", "dark"):
        return setting
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if value else "dark"
        except Exception:
            return "light"
    return "light"


class IBIWidget:
    def __init__(self, root: tk.Tk, services: Any, conversation_id: str | None = None):
        self.root = root
        self.services = services
        self.cid = conversation_id
        self.events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.bus_queue = services.bus.subscribe()
        self.busy = False
        self.pending_task: dict[str, Any] | None = None
        self.closed = False
        self.theme = THEMES[_pick_theme(services.config.ui.theme)]
        self._build()
        self._append("IBI", WELCOME, "meta")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(100, self._pump)

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        t = self.theme
        root = self.root
        family = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"
        root.title(f"{APP_NAME} — {APP_TAGLINE}")
        root.geometry("400x600")
        root.minsize(320, 420)
        root.configure(bg=t["bg"])
        try:
            root.attributes("-topmost", True)
        except tk.TclError:
            pass
        icon = Path(__file__).resolve().parent / "web" / "static" / "assets" / "icon-192.png"
        self._icon: Any = None
        if icon.is_file():
            try:
                self._icon = tk.PhotoImage(file=str(icon))
                root.iconphoto(True, self._icon)
            except tk.TclError:
                self._icon = None

        header = tk.Frame(root, bg=t["panel"], padx=12, pady=8)
        header.pack(side="top", fill="x")
        left = tk.Frame(header, bg=t["panel"])
        left.pack(side="left", fill="x", expand=True)
        tk.Label(left, text=APP_NAME, bg=t["panel"], fg=t["accent"], font=(family, 14, "bold")).pack(anchor="w")
        tk.Label(left, text=APP_TAGLINE, bg=t["panel"], fg=t["muted"], font=(family, 8)).pack(anchor="w")
        tk.Button(
            header, text="+", command=self._new_chat, bg=t["panel"], fg=t["muted"],
            activebackground=t["panel"], activeforeground=t["accent"],
            font=(family, 13, "bold"), relief="flat", bd=0, padx=6, cursor="hand2",
        ).pack(side="right")
        tk.Button(
            header, text="Open UI", command=self._open_ui, bg=t["panel"], fg=t["accent"],
            activebackground=t["panel"], activeforeground=t["accent"],
            font=(family, 9), relief="flat", bd=0, padx=6, cursor="hand2",
        ).pack(side="right")

        # Packed bottom-up so the approval bar sits directly above the composer.
        self.footer = tk.Frame(root, bg=t["bg"], padx=12, pady=4)
        self.footer.pack(side="bottom", fill="x")
        self.status_var = tk.StringVar(master=root, value="")
        tk.Label(
            self.footer, textvariable=self.status_var, bg=t["bg"], fg=t["muted"],
            font=(family, 8), anchor="w",
        ).pack(side="left")
        self._update_status()

        composer = tk.Frame(root, bg=t["panel"], padx=10, pady=8)
        composer.pack(side="bottom", fill="x")
        self.entry = tk.Entry(
            composer, bg=t["bg"], fg=t["text"], insertbackground=t["text"], relief="flat",
            highlightthickness=1, highlightbackground=t["border"], highlightcolor=t["accent"],
            font=(family, 10),
        )
        self.entry.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))
        self.entry.bind("<Return>", lambda _e: self._on_send())
        self.send_btn = tk.Button(
            composer, text="Send", command=self._on_send, bg=t["accent"], fg=t["accent_fg"],
            activebackground=t["accent"], activeforeground=t["accent_fg"], disabledforeground=t["muted"],
            font=(family, 10, "bold"), relief="flat", padx=14, pady=6, cursor="hand2",
        )
        self.send_btn.pack(side="right")

        self.approval_frame = tk.Frame(root, bg=t["warn_bg"], padx=12, pady=8)
        self.approval_label = tk.Label(
            self.approval_frame, text="", bg=t["warn_bg"], fg=t["warn_fg"], font=(family, 9),
            wraplength=200, justify="left", anchor="w",
        )
        self.approval_label.pack(side="left", fill="x", expand=True)
        tk.Button(
            self.approval_frame, text="Deny", command=self._on_deny, bg=t["warn_bg"], fg=t["warn_fg"],
            activebackground=t["warn_bg"], activeforeground=t["warn_fg"],
            font=(family, 9), relief="flat", padx=8, cursor="hand2",
        ).pack(side="right")
        tk.Button(
            self.approval_frame, text="Allow", command=self._on_approve, bg=t["warn_fg"], fg=t["warn_bg"],
            activebackground=t["warn_fg"], activeforeground=t["warn_bg"],
            font=(family, 9, "bold"), relief="flat", padx=8, cursor="hand2",
        ).pack(side="right", padx=(0, 6))

        body = tk.Frame(root, bg=t["bg"])
        body.pack(side="top", fill="both", expand=True)
        scroll = tk.Scrollbar(body)
        scroll.pack(side="right", fill="y")
        self.text = tk.Text(
            body, wrap="word", bg=t["bg"], fg=t["text"], insertbackground=t["text"],
            selectbackground=t["select"], relief="flat", padx=12, pady=10,
            font=(family, 10), state="disabled", cursor="arrow", yscrollcommand=scroll.set,
        )
        self.text.pack(side="left", fill="both", expand=True)
        scroll.configure(command=self.text.yview)
        self.text.tag_configure("role", foreground=t["muted"], font=(family, 8, "bold"), spacing1=6)
        self.text.tag_configure("user", foreground=t["user"], spacing3=4)
        self.text.tag_configure("assistant", foreground=t["text"], spacing3=4)
        self.text.tag_configure("meta", foreground=t["muted"], font=(family, 9), spacing3=4)
        self.text.tag_configure("error", foreground=t["error"], spacing3=4)
        self.text.tag_configure("reminder", foreground=t["accent"], font=(family, 10, "bold"), spacing3=4)

    # ------------------------------------------------------------------ helpers
    def _append(self, role: str, text: str, tag: str) -> None:
        self.text.configure(state="normal")
        if self.text.index("end-1c") != "1.0":
            self.text.insert("end", "\n")
        self.text.insert("end", f"{role}\n", ("role",))
        self.text.insert("end", (text or "").strip() + "\n", (tag,))
        self.text.configure(state="disabled")
        self.text.see("end")

    def _refresh_controls(self) -> None:
        locked = self.busy or self.pending_task is not None
        self.entry.configure(state="disabled" if locked else "normal")
        self.send_btn.configure(state="disabled" if locked else "normal", text="…" if self.busy else "Send")
        if not locked:
            try:
                self.entry.focus_set()
            except tk.TclError:
                pass

    def _update_status(self) -> None:
        cfg = self.services.config
        try:
            status = self.services.providers.status()
            model = status.get("model") or cfg.model.name
            provider = status.get("provider") or cfg.model.provider
            text = f"{provider}/{model}"
            if not status.get("llm_available"):
                text += " · offline"
        except Exception:
            text = cfg.model.name
        self.status_var.set(text)

    def _ui_url(self) -> str:
        host = self.services.config.server.host or "127.0.0.1"
        if host in ("0.0.0.0", "::", ""):  # nosec B104  # noqa: S104 - comparison, not a bind
            host = "127.0.0.1"
        return f"http://{host}:{self.services.config.server.port}/"

    # ------------------------------------------------------------------ actions
    def _on_send(self) -> None:
        if self.busy or self.pending_task is not None:
            return
        text = self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, "end")
        self._append("You", text, "user")
        self.busy = True
        self._refresh_controls()
        threading.Thread(target=self._worker_handle, args=(text,), daemon=True, name="ibi-widget-chat").start()

    def _worker_handle(self, text: str) -> None:
        try:
            response = self.services.agent.handle(self.cid, text, use_router=True, use_rag=True)
            self.events.put(("response", response))
        except Exception as exc:
            self.events.put(("error", str(exc)))

    def _on_approve(self) -> None:
        task = self.pending_task
        if task is None:
            return
        self._hide_approval()
        self.pending_task = None
        self.busy = True
        self._refresh_controls()
        self._append("IBI", f"Approved — running `{task.get('description') or task.get('tool')}`.", "meta")
        threading.Thread(target=self._worker_task, args=(task,), daemon=True, name="ibi-widget-task").start()

    def _worker_task(self, task: dict[str, Any]) -> None:
        try:
            self.services.tasks.approve(task["id"])
            done = self.services.tasks.wait(task["id"], timeout=180.0)
            self.events.put(("task_done", done))
        except Exception as exc:
            self.events.put(("task_done", {"status": "failed", "error": str(exc)}))

    def _on_deny(self) -> None:
        task = self.pending_task
        if task is None:
            return
        try:
            self.services.tasks.deny(task["id"], "Denied in the IBI widget.")
        except (KeyError, ValueError):
            pass
        self._hide_approval()
        self.pending_task = None
        self._refresh_controls()
        self._append("IBI", "Okay, I won't run it.", "assistant")

    def _show_approval(self, task: dict[str, Any]) -> None:
        self.approval_label.configure(text=f"Allow `{task.get('description') or task.get('tool')}`?")
        self.approval_frame.pack(side="bottom", fill="x", before=self.footer)

    def _hide_approval(self) -> None:
        self.approval_frame.pack_forget()

    def _new_chat(self) -> None:
        if self.busy or self.pending_task is not None:
            return
        self.cid = None
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")
        self._append("IBI", WELCOME, "meta")
        self._update_status()

    def _open_ui(self) -> None:
        try:
            webbrowser.open(self._ui_url())
        except Exception:
            pass

    # -------------------------------------------------------------------- pump
    def _pump(self) -> None:
        if self.closed:
            return
        try:
            while True:
                kind, payload = self.events.get_nowait()
                self._handle_event(kind, payload)
        except queue.Empty:
            pass
        try:
            while True:
                self._handle_bus(self.bus_queue.get_nowait())
        except queue.Empty:
            pass
        if not self.closed:
            self.root.after(120, self._pump)

    def _handle_event(self, kind: str, payload: Any) -> None:
        if kind == "response":
            response = payload
            self.cid = response.conversation_id
            self.busy = False
            self._append("IBI", response.message.get("content", ""), "assistant")
            if response.approval:
                self.pending_task = response.approval
                self._show_approval(response.approval)
            self._update_status()
            self._refresh_controls()
        elif kind == "error":
            self.busy = False
            self._append("IBI", f"Something went wrong: {payload}", "error")
            self._refresh_controls()
        elif kind == "task_done":
            self.busy = False
            task = payload
            if task is None:
                self._append("IBI", "(still running — check Activity in the web UI for the result)", "meta")
            elif task.get("status") == "done":
                self._append("IBI", task.get("result") or "Done.", "assistant")
            else:
                self._append("IBI", f"That failed: {task.get('error') or task.get('status')}", "error")
            self._refresh_controls()

    def _handle_bus(self, event: dict[str, Any]) -> None:
        if event.get("type") == "reminder.due":
            reminder = (event.get("data") or {}).get("reminder") or {}
            self._append("Reminder", reminder.get("text") or "(no text)", "reminder")
            try:
                self.root.bell()
            except tk.TclError:
                pass

    # ------------------------------------------------------------------- close
    def _on_close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self.services.bus.unsubscribe(self.bus_queue)
        except Exception:
            pass
        try:
            self.services.stop()
        except Exception:
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass


def run_widget(paths: Any = None, conversation_id: str | None = None) -> int:
    """Create Services, open the widget window and block until it is closed."""
    from .paths import get_paths
    from .services import Services

    services = Services(paths or get_paths())
    services.start()
    root = tk.Tk()
    IBIWidget(root, services, conversation_id=conversation_id)
    try:
        root.mainloop()
    finally:
        services.stop()
    return 0
