"""Cross-platform desktop operations (open apps, media keys, volume, brightness, typing, screenshots).

Windows uses only the standard library (``ctypes`` Win32 calls and PowerShell
for WMI/screen capture). Linux uses common desktop CLIs when installed
(``amixer``/``pactl``, ``brightnessctl``, ``playerctl``, ``xdotool``,
``gnome-screenshot``/``scrot``/``grim``).
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import webbrowser
from pathlib import Path


class DesktopError(RuntimeError):
    """A desktop action could not be performed (missing tool, unsupported device, …)."""


WIN_APP_ALIASES: dict[str, str] = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "paint": "mspaint.exe",
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "vs code": "code",
    "vscode": "code",
    "code": "code",
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "spotify": "spotify:",
    "settings": "ms-settings:",
    "control panel": "control.exe",
    "task manager": "taskmgr.exe",
    "word": "winword.exe",
    "excel": "excel.exe",
    "powerpoint": "powerpnt.exe",
    "youtube": "https://www.youtube.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
    "whatsapp": "whatsapp:",
    "discord": "discord:",
    "telegram": "tg://",
}
LINUX_APP_ALIASES: dict[str, str] = {
    "calculator": "gnome-calculator",
    "calc": "gnome-calculator",
    "files": "nautilus",
    "file explorer": "nautilus",
    "text editor": "gedit",
    "notepad": "gedit",
    "terminal": "x-terminal-emulator",
    "settings": "gnome-control-center",
    "vs code": "code",
    "vscode": "code",
    "code": "code",
    "chrome": "google-chrome",
    "google chrome": "google-chrome",
    "chromium": "chromium",
    "firefox": "firefox",
    "edge": "microsoft-edge",
    "spotify": "spotify",
    "youtube": "https://www.youtube.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
}
_URL_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
_WIN_URI_RE = re.compile(r"^[a-z][a-z0-9+.-]*:$")


# --------------------------------------------------------------------- helpers
def _run(cmd: list[str], timeout: float = 10.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)


def _powershell(script: str, timeout: float = 15.0) -> subprocess.CompletedProcess[str]:
    return _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=timeout)


def _win_press_vk(vk: int, times: int = 1, delay: float = 0.05) -> None:
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    for _ in range(times):
        user32.keybd_event(vk, 0, 0, 0)
        time.sleep(0.01)
        user32.keybd_event(vk, 0, 2, 0)
        if times > 1:
            time.sleep(delay)


def _win_type_text(text: str) -> None:
    from ctypes import wintypes

    ulong_ptr = ctypes.c_size_t

    class KeybdInput(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ulong_ptr),
        ]

    class MouseInput(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ulong_ptr),
        ]

    class HardwareInput(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class InputUnion(ctypes.Union):
        _fields_ = [("ki", KeybdInput), ("mi", MouseInput), ("hi", HardwareInput)]

    class Input(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", InputUnion)]

    keyboard = 1
    key_up = 0x0002
    unicode_flag = 0x0004
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]

    def send(scan: int, flags: int) -> None:
        inp = Input()
        inp.type = keyboard
        inp.ki.wVk = 0
        inp.ki.wScan = scan
        inp.ki.dwFlags = flags
        inp.ki.time = 0
        inp.ki.dwExtraInfo = 0
        sent = user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(Input))
        if sent != 1:
            raise DesktopError("Windows blocked synthetic keyboard input (SendInput failed).")

    for ch in text:
        if ch == "\n":
            send(0x0D, 0)
            send(0x0D, key_up)
            continue
        code = ord(ch)
        if code > 0xFFFF:
            code -= 0x10000
            units = [0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF)]
        else:
            units = [code]
        for unit in units:
            send(unit, unicode_flag)
            send(unit, unicode_flag | key_up)


def open_url(url: str) -> tuple[bool, str]:
    url = (url or "").strip()
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise DesktopError("Only http:// and https:// URLs can be opened.")
    try:
        opened = webbrowser.open(url)
    except Exception as exc:
        raise DesktopError(f"Could not open the browser: {exc}") from exc
    if not opened:
        raise DesktopError("No web browser is available to open the link.")
    return True, f"Opened {url} in the default browser."


def open_app(name: str) -> tuple[bool, str]:
    raw = re.sub(r"\s+", " ", str(name or "")).strip(" .,!?:;\"'")
    if not raw:
        raise DesktopError("Please tell me which app to open.")
    lower = re.sub(r"^(the|app)\s+", "", raw.lower()).strip()

    if lower.startswith(("http://", "https://")):
        return open_url(lower)

    if sys.platform == "win32":
        target = WIN_APP_ALIASES.get(lower, raw)
        if target.startswith(("http://", "https://")):
            return open_url(target)
        if target.endswith(":") or _WIN_URI_RE.match(target):
            try:
                os.startfile(target)  # type: ignore[attr-defined]  # noqa: S606
            except OSError as exc:
                raise DesktopError(f"Could not open '{raw}': {exc}") from exc
            return True, f"Opened {raw}."
        exe = shutil.which(target) or shutil.which(target + ".exe")
        if exe:
            try:
                subprocess.Popen([exe], close_fds=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError as exc:
                raise DesktopError(f"Could not start '{raw}': {exc}") from exc
            return True, f"Opened {raw}."
        if lower in WIN_APP_ALIASES:
            try:
                os.startfile(target)  # type: ignore[attr-defined]  # noqa: S606
            except OSError as exc:
                raise DesktopError(f"Could not open '{raw}': {exc}") from exc
            return True, f"Opened {raw}."
        raise DesktopError(f"I couldn't find an app named '{raw}'. Try its executable name (e.g. 'notepad') or add it to the alias table.")

    target = LINUX_APP_ALIASES.get(lower, raw)
    if target.startswith(("http://", "https://")):
        return open_url(target)
    exe = shutil.which(target)
    if not exe:
        raise DesktopError(f"I couldn't find an app named '{raw}' on this system.")
    try:
        subprocess.Popen(
            [exe],
            close_fds=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        raise DesktopError(f"Could not start '{raw}': {exc}") from exc
    return True, f"Opened {raw}."


def set_volume(action: str) -> tuple[bool, str]:
    action = (action or "").lower()
    if sys.platform == "win32":
        vk = {"up": 0xAF, "down": 0xAE, "mute": 0xAD}.get(action)
        if vk is None:
            raise DesktopError("Unknown volume action (use up, down or mute).")
        _win_press_vk(vk, times=5 if action in ("up", "down") else 1)
        return True, {"up": "Volume increased.", "down": "Volume decreased.", "mute": "Toggled mute."}[action]

    pactl = shutil.which("pactl")
    amixer = shutil.which("amixer")
    if pactl:
        arg = {"up": "+5%", "down": "-5%", "mute": "toggle"}.get(action)
        if arg is None:
            raise DesktopError("Unknown volume action (use up, down or mute).")
        cmd = ["pactl", "set-sink-volume", "@DEFAULT_SINK@", arg] if action != "mute" else ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"]
        proc = _run(cmd)
        if proc.returncode == 0:
            return True, {"up": "Volume increased.", "down": "Volume decreased.", "mute": "Toggled mute."}[action]
    if amixer:
        arg = {"up": "5%+", "down": "5%-", "mute": "toggle"}.get(action)
        if arg is None:
            raise DesktopError("Unknown volume action (use up, down or mute).")
        proc = _run(["amixer", "-q", "sset", "Master", arg])
        if proc.returncode == 0:
            return True, {"up": "Volume increased.", "down": "Volume decreased.", "mute": "Toggled mute."}[action]
    raise DesktopError("No volume control tool found (install pulseaudio-utils or alsa-utils).")


def set_brightness(action: str) -> tuple[bool, str]:
    action = (action or "").lower()
    if action not in ("up", "down"):
        raise DesktopError("Unknown brightness action (use up or down).")
    if sys.platform == "win32":
        current = _powershell(
            "(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightness | Select-Object -First 1).CurrentBrightness",
            timeout=8,
        )
        raw = (current.stdout or "").strip()
        if current.returncode != 0 or not raw.isdigit():
            raise DesktopError("Screen brightness control is not supported by this display (common on external monitors).")
        new_value = min(100, int(raw) + 20) if action == "up" else max(10, int(raw) - 20)
        result = _powershell(
            f"(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightnessMethods | Select-Object -First 1).WmiSetBrightness(1,{new_value})",
            timeout=8,
        )
        if result.returncode != 0:
            raise DesktopError("Windows refused to change the brightness on this display.")
        return True, f"Brightness set to {new_value}%."

    brightnessctl = shutil.which("brightnessctl")
    if brightnessctl:
        proc = _run([brightnessctl, "set", "10%+" if action == "up" else "10%-"])
        if proc.returncode == 0:
            return True, "Brightness " + ("increased." if action == "up" else "decreased.")
    raise DesktopError("No brightness tool found (install brightnessctl).")


MEDIA_KEYS = {"play": 0xB3, "pause": 0xB3, "next": 0xB0, "prev": 0xB1, "stop": 0xB2}


def media_control(action: str) -> tuple[bool, str]:
    action = (action or "play").lower()
    if action not in MEDIA_KEYS:
        raise DesktopError("Unknown media action (use play, pause, next, prev or stop).")
    if sys.platform == "win32":
        _win_press_vk(MEDIA_KEYS[action])
        return True, f"Media {action} sent."
    playerctl = shutil.which("playerctl")
    if not playerctl:
        raise DesktopError("playerctl is not installed (install playerctl to control media on Linux).")
    mapping = {"play": "play-pause", "pause": "play-pause", "next": "next", "prev": "previous", "stop": "stop"}
    proc = _run([playerctl, mapping[action]])
    if proc.returncode != 0:
        raise DesktopError(f"playerctl failed: {(proc.stderr or '').strip()[:200]}")
    return True, f"Media {action} sent."


def type_text(text: str) -> tuple[bool, str]:
    text = str(text or "")
    if not text:
        raise DesktopError("No text to type.")
    if len(text) > 5000:
        raise DesktopError("Text is too long to type (max 5000 characters).")
    if sys.platform == "win32":
        _win_type_text(text)
        return True, f"Typed {len(text)} characters."
    xdotool = shutil.which("xdotool")
    if not xdotool:
        raise DesktopError("xdotool is not installed (install xdotool to type text on Linux).")
    proc = _run([xdotool, "type", "--delay", "15", "--", text], timeout=max(10, len(text) / 20))
    if proc.returncode != 0:
        raise DesktopError(f"xdotool failed: {(proc.stderr or '').strip()[:200]}")
    return True, f"Typed {len(text)} characters."


def screenshot(path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        safe = str(path).replace("'", "''")
        script = (
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
            "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;"
            "$bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
            "$g=[System.Drawing.Graphics]::FromImage($bmp);"
            "$g.CopyFromScreen($b.Left,$b.Top,0,0,$bmp.Size);"
            f"$bmp.Save('{safe}',[System.Drawing.Imaging.ImageFormat]::Png);"
            "$g.Dispose();$bmp.Dispose()"
        )
        proc = _powershell(script, timeout=20)
        if proc.returncode != 0 or not path.exists():
            raise DesktopError(f"Screenshot failed: {(proc.stderr or '').strip()[:200]}")
        return path

    candidates: list[list[str]] = []
    if shutil.which("gnome-screenshot"):
        candidates.append(["gnome-screenshot", "-f", str(path)])
    if shutil.which("scrot"):
        candidates.append(["scrot", "-o", str(path)])
    if shutil.which("grim"):
        candidates.append(["grim", str(path)])
    if shutil.which("import"):
        candidates.append(["import", "-window", "root", str(path)])
    for cmd in candidates:
        proc = _run(cmd, timeout=15)
        if proc.returncode == 0 and path.exists():
            return path
    raise DesktopError("No screenshot tool found (install gnome-screenshot, scrot or grim).")
