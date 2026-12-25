"""Hardware information without mandatory dependencies (psutil used if present)."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from typing import Any

from .paths import get_paths


def _fallback_disk() -> dict[str, float]:
    try:
        usage = shutil.disk_usage(str(get_paths().home if get_paths().home.exists() else os.path.expanduser("~")))
        return {
            "disk_total_gb": round(usage.total / 1e9, 1),
            "disk_free_gb": round(usage.free / 1e9, 1),
        }
    except OSError:
        return {}


def _windows_info() -> dict[str, Any]:
    script = (
        "$o=Get-CimInstance Win32_OperatingSystem;"
        "$c=Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average;"
        "$b=Get-CimInstance Win32_Battery | Select-Object -First 1;"
        "@{total=$o.TotalVisibleMemorySize;free=$o.FreePhysicalMemory;cpu=$c.Average;"
        "bat=$b.EstimatedChargeRemaining;bstatus=$b.BatteryStatus} | ConvertTo-Json -Compress"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=12,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return {}
    try:
        data = json.loads(proc.stdout.strip())
    except json.JSONDecodeError:
        return {}
    total_kb = float(data.get("total") or 0)
    free_kb = float(data.get("free") or 0)
    out: dict[str, Any] = {}
    if total_kb > 0:
        out["ram_total_gb"] = round(total_kb * 1024 / 1e9, 1)
        out["ram_used_gb"] = round((total_kb - free_kb) * 1024 / 1e9, 1)
        out["ram_percent"] = round((total_kb - free_kb) / total_kb * 100, 1)
    if data.get("cpu") is not None:
        out["cpu_percent"] = round(float(data["cpu"]), 1)
    if data.get("bat") is not None:
        out["battery_percent"] = int(data["bat"])
        out["battery_plugged"] = int(data.get("bstatus") or 0) == 2
    return out


def _linux_info() -> dict[str, Any]:
    out: dict[str, Any] = {}
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            mem = {}
            for line in fh:
                key, _, rest = line.partition(":")
                parts = rest.split()
                if parts:
                    mem[key] = float(parts[0])
            total = mem.get("MemTotal", 0) * 1024
            avail = mem.get("MemAvailable", mem.get("MemFree", 0)) * 1024
            if total > 0:
                out["ram_total_gb"] = round(total / 1e9, 1)
                out["ram_used_gb"] = round((total - avail) / 1e9, 1)
                out["ram_percent"] = round((total - avail) / total * 100, 1)
    except OSError:
        pass
    try:
        load1 = os.getloadavg()[0]
        cpus = os.cpu_count() or 1
        out["cpu_percent"] = round(min(100.0, load1 / cpus * 100), 1)
    except (OSError, AttributeError):
        pass
    try:
        import glob

        for capacity_path in sorted(glob.glob("/sys/class/power_supply/BAT*/capacity")):
            with open(capacity_path, encoding="utf-8") as fh:
                out["battery_percent"] = int(fh.read().strip())
            status_path = capacity_path.replace("capacity", "status")
            try:
                with open(status_path, encoding="utf-8") as fh:
                    out["battery_plugged"] = fh.read().strip().lower() == "charging"
            except OSError:
                pass
            break
    except (OSError, ValueError):
        pass
    return out


def system_summary() -> dict[str, Any]:
    info: dict[str, Any] = {
        "platform": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
    }
    try:
        import psutil  # type: ignore

        info["cpu_percent"] = round(psutil.cpu_percent(interval=0.2), 1)
        vm = psutil.virtual_memory()
        info["ram_total_gb"] = round(vm.total / 1e9, 1)
        info["ram_used_gb"] = round((vm.total - vm.available) / 1e9, 1)
        info["ram_percent"] = round(vm.percent, 1)
        bat = psutil.sensors_battery()
        if bat is not None:
            info["battery_percent"] = round(bat.percent)
            info["battery_plugged"] = bool(bat.power_plugged)
    except Exception:
        if sys.platform == "win32":
            info.update(_windows_info())
        elif sys.platform.startswith("linux"):
            info.update(_linux_info())
    info.update(_fallback_disk())
    return info


def format_system_summary(info: dict[str, Any]) -> str:
    parts: list[str] = []
    if "cpu_percent" in info:
        parts.append(f"CPU {info['cpu_percent']}%")
    if "ram_total_gb" in info:
        parts.append(f"RAM {info['ram_used_gb']} of {info['ram_total_gb']} GB ({info['ram_percent']}%)")
    if "disk_free_gb" in info:
        parts.append(f"Disk {info['disk_free_gb']} GB free of {info['disk_total_gb']} GB")
    if "battery_percent" in info:
        plug = " (plugged in)" if info.get("battery_plugged") else ""
        parts.append(f"Battery {info['battery_percent']}%{plug}")
    if not parts:
        return "System information is unavailable on this platform."
    return " · ".join(parts)
