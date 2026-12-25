"""Terminal commands: permission-gated (category ``terminal``, default: ask) with hard safety blocks."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import time
from typing import Any

from ..core.tools import TaskCancelled, ToolContext, ToolRegistry, ToolSpec
from ..secrets import scrub_env
from .files import FileSandbox


class TerminalError(RuntimeError):
    """A terminal command was rejected or failed to run."""


# Best-effort guard against catastrophic commands. This is NOT a sandbox: the real
# boundary is the user approval prompt and the fact that commands run in the workspace.
BLOCKED_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"\brm\s+(?:-[a-zA-Z]+\s+)*(?:-[a-zA-Z]*(?:rf|fr)[a-zA-Z]*|--recursive\s+--force)\s+"
            r"(?:--no-preserve-root\s+)?(?:/|/\*|~|~/\*|\$HOME|\$\{HOME\}|/etc|/usr|/bin|/sbin|/lib|/boot|/dev|/proc|/sys|/var|/home|/root|/opt)(?:\s|$|/)",
            re.I,
        ),
        "recursive deletion of a system directory",
    ),
    (re.compile(r"\brm\s+.*--no-preserve-root\b", re.I), "recursive deletion of the filesystem root"),
    (re.compile(r"\b(?:mkfs(?:\.\w+)?|fdisk|parted|wipefs|diskpart|sfdisk)\b", re.I), "disk formatting or partitioning"),
    (re.compile(r"\bdd\b[^|;&]*\bof=/dev/(?:sd|nvme|hd|mmcblk|vd)", re.I), "raw write to a disk device"),
    (re.compile(r"\b(?:shutdown|reboot|poweroff|halt|Stop-Computer|Restart-Computer|logoff)\b", re.I), "powering off or rebooting the machine"),
    (re.compile(r"\binit\s+[06]\b"), "powering off or rebooting the machine"),
    (re.compile(r"\bformat\s+[a-zA-Z]:", re.I), "formatting a drive"),
    (re.compile(r"\b(?:rd|rmdir)\s+/s\s+/q\s+[a-zA-Z]:\\\s*$", re.I), "recursive deletion of a drive root"),
    (re.compile(r"\bdel\s+/[fsq]\s+[^|;&]*[a-zA-Z]:\\\s*$", re.I), "recursive deletion of a drive root"),
    (re.compile(r"\b(?:Remove-Item|ri|del|rmdir)\b[^|;&]*-Recurse[^|;&]*(?:[a-zA-Z]:\\|/)(?:\s|$|\*)", re.I), "recursive deletion of a drive root"),
    (re.compile(r"\b(?:bcdedit|cipher\s+/w|takeown\s+/r|icacls\s+[a-zA-Z]:\\)", re.I), "modifying boot or system files"),
    (re.compile(r"\breg\s+(?:delete|add)\s+(?:HKLM|HKEY_LOCAL_MACHINE|HKCR|HKEY_CLASSES_ROOT|HKU|HKEY_USERS)\b", re.I), "modifying system registry keys"),
    (re.compile(r"\b(?:reg\s+delete|sc\s+(?:delete|config)|net\s+stop)\b", re.I), "changing system services"),
    (re.compile(r"\b(?:useradd|userdel|usermod|passwd|net\s+user\s+\S+\s+.*/(?:add|delete))\b", re.I), "modifying user accounts"),
    (re.compile(r"\b(?:chmod\s+(?:-R\s+)?777\s+/(?:\s|$)|chown\s+-R\s+\S+\s+/(?:\s|$))", re.I), "changing permissions of the system root"),
    (re.compile(r"\btaskkill\b[^|;&]*\b(?:/im\s+)?(?:explorer|csrss|lsass|winlogon|svchost|services|system|smss)\.?exe?\b", re.I), "killing critical system processes"),
    (re.compile(r"(?:curl|wget)\b[^|;&]*\|\s*(?:sudo\s+)?(?:ba|z|da|k)?sh\b", re.I), "piping a download straight into a shell"),
    (re.compile(r"\b(?:iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b[^|;&]*\|\s*(?:iex|Invoke-Expression)\b", re.I), "piping a download straight into PowerShell"),
    (re.compile(r"\b(?:iex|Invoke-Expression)\s*[\(\s]", re.I), "evaluating downloaded PowerShell code"),
    (re.compile(r"\bpowershell(?:\.exe)?\b[^|;&]*\s-(?:enc|encodedcommand|e)\s", re.I), "encoded PowerShell commands"),
    (re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"), "fork bomb"),
    (re.compile(r">\s*/dev/(?:sd|nvme|hd|mmcblk)", re.I), "raw write to a disk device"),
]


def check_command(command: str) -> str | None:
    """Return a block reason, or None when the command may be offered for execution."""
    if not isinstance(command, str):
        return "command must be text"
    cmd = command.strip()
    if not cmd:
        return "command is empty"
    if len(cmd) > 2000:
        return "command is too long (max 2000 characters)"
    if any(ch in cmd for ch in ("\x00", "\n", "\r")):
        return "multi-line commands are not allowed; run one command at a time"
    for pattern, reason in BLOCKED_PATTERNS:
        if pattern.search(cmd):
            return f"Blocked for safety: {reason}."
    return None


def validate_args(args: dict[str, Any]) -> str | None:
    return check_command(args.get("command", ""))


def _kill_tree(proc: subprocess.Popen[str]) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True,
            timeout=10,
            check=False,
        )
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.kill()
            except OSError:
                pass


def _clip(output: str, max_chars: int) -> str:
    if len(output) <= max_chars:
        return output
    head = int(max_chars * 0.7)
    tail = max(0, max_chars - head - 32)
    return output[:head] + "\n...[output truncated]...\n" + (output[-tail:] if tail else "")


def run_command(command: str, ctx: ToolContext, *, timeout: float | None = None, cwd: str | None = None) -> str:
    cfg = ctx.config.terminal
    if not cfg.enabled:
        raise TerminalError("Terminal access is disabled in settings (terminal.enabled=false).")
    reason = check_command(command)
    if reason:
        raise TerminalError(reason)
    sandbox = FileSandbox(ctx.config.files.workspace)
    workdir = sandbox.resolve(cwd or ".", must_exist=True)
    if not workdir.is_dir():
        raise TerminalError(f"Working directory does not exist: {cwd}")
    env = scrub_env() if cfg.scrub_env else dict(os.environ)
    env["IBI_WORKSPACE"] = str(sandbox.root)
    timeout = float(timeout or cfg.timeout_sec)
    popen_kwargs: dict[str, Any] = {
        "shell": True,
        "cwd": str(workdir),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "stdin": subprocess.DEVNULL,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "env": env,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kwargs["start_new_session"] = True
    started = time.monotonic()
    try:
        proc = subprocess.Popen(command, **popen_kwargs)
    except OSError as exc:
        raise TerminalError(f"Could not start command: {exc}") from exc
    timed_out = False
    cancelled = False
    deadline = started + timeout
    while True:
        if proc.poll() is not None:
            break
        if ctx.cancel_event is not None and ctx.cancel_event.is_set():
            cancelled = True
            _kill_tree(proc)
            break
        if time.monotonic() >= deadline:
            timed_out = True
            _kill_tree(proc)
            break
        time.sleep(0.05)
    try:
        output, _ = proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            output, _ = proc.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            output = ""
    elapsed = time.monotonic() - started
    if cancelled:
        raise TaskCancelled("Command cancelled by user.")
    if timed_out:
        raise TerminalError(
            f"Command timed out after {timeout:g}s and was stopped.\n{_clip((output or '').strip(), cfg.max_output_chars)}"
        )
    text = _clip((output or "").strip(), cfg.max_output_chars)
    header = f"[exit code {proc.returncode}, {elapsed:.1f}s]"
    return f"{header}\n{text}" if text else f"{header}\n(no output)"


def _run(args: dict[str, Any], ctx: ToolContext) -> str:
    return run_command(args["command"], ctx, timeout=args.get("timeout"), cwd=args.get("cwd") or None)


def register(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            name="terminal_run",
            description=(
                "Run a single shell command in the workspace folder and return its combined output and exit code. "
                "Always asks the user for approval. Destructive system commands are refused outright."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "maxLength": 2000},
                    "timeout": {"type": "integer", "minimum": 1, "maximum": 120},
                    "cwd": {"type": "string", "maxLength": 500},
                },
                "required": ["command"],
            },
            handler=_run,
            category="terminal",
            risk="confirm",
            keywords=("run", "terminal", "shell", "command", "execute", "bash", "cmd", "powershell", "install", "pip", "git", "test"),
            validator=validate_args,
        )
    )
