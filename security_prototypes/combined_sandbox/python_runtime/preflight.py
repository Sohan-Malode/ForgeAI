"""Fail-closed preflight for the standalone combined Python runtime probe."""
from __future__ import annotations

import ctypes
import json
import os
import platform
import struct
import sys
import winreg
from pathlib import Path


def environment() -> dict:
    if sys.platform != "win32":
        raise RuntimeError("Windows is required")
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
        edition = winreg.QueryValueEx(key, "EditionID")[0]
        build = int(winreg.QueryValueEx(key, "CurrentBuildNumber")[0])
        revision = int(winreg.QueryValueEx(key, "UBR")[0])
        display = winreg.QueryValueEx(key, "DisplayVersion")[0]
    class SYSTEM_INFO(ctypes.Structure):
        _fields_ = [("wProcessorArchitecture", ctypes.c_ushort), ("wReserved", ctypes.c_ushort),
                    ("dwPageSize", ctypes.c_uint32), ("lpMinimumApplicationAddress", ctypes.c_void_p),
                    ("lpMaximumApplicationAddress", ctypes.c_void_p), ("dwActiveProcessorMask", ctypes.c_size_t),
                    ("dwNumberOfProcessors", ctypes.c_uint32), ("dwProcessorType", ctypes.c_uint32),
                    ("dwAllocationGranularity", ctypes.c_uint32), ("wProcessorLevel", ctypes.c_ushort),
                    ("wProcessorRevision", ctypes.c_ushort)]
    system = SYSTEM_INFO()
    ctypes.WinDLL("kernel32", use_last_error=True).GetNativeSystemInfo(ctypes.byref(system))
    os_arch = {9: "x64", 12: "ARM64", 0: "x86"}.get(system.wProcessorArchitecture, "unknown")
    base = Path(sys.base_prefix)
    system_root = os.environ.get("SystemRoot", "")
    runtime_dlls = {}
    for name in ("vcruntime140.dll", "vcruntime140_1.dll"):
        choices = (base / name, Path(system_root) / "System32" / name)
        runtime_dlls[name] = next((str(p) for p in choices if p.is_file()), None)
    required = {
        "python.exe": base / "python.exe", "python3.dll": base / "python3.dll",
        "python313.dll": base / "python313.dll", "Lib": base / "Lib", "DLLs": base / "DLLs",
    }
    missing = [name for name, path in required.items()
               if not (path.is_dir() if name in {"Lib", "DLLs"} else path.is_file())]
    missing.extend(name for name, path in runtime_dlls.items() if path is None)
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full") as key:
            framework_release = int(winreg.QueryValueEx(key, "Release")[0])
    except OSError:
        framework_release = 0
    py_arch = platform.machine().upper()
    issues = []
    if build < 22000 or edition not in {"Core", "CoreSingleLanguage", "CoreCountrySpecific", "Professional", "ProfessionalN"}:
        issues.append(f"Only Windows 11 Home/Pro edition IDs are eligible; found {edition}, build {build}.")
    if os_arch != "x64":
        issues.append(f"Only Windows x64 is eligible; found {os_arch}.")
    if sys.implementation.name != "cpython" or platform.python_version() != "3.13.14":
        issues.append(f"Only CPython 3.13.14 is eligible; found {sys.implementation.name} {platform.python_version()}.")
    if struct.calcsize("P") != 8 or py_arch not in {"AMD64", "X86_64"}:
        issues.append(f"Only x64 CPython is eligible; found {py_arch}, {struct.calcsize('P') * 8}-bit.")
    if missing:
        issues.append("Missing required runtime files: " + ", ".join(missing))
    if framework_release < 378389:
        issues.append(f".NET Framework 4.5+ Full is required; Release={framework_release}.")
    return {
        "windows": {"version": f"10.0.{build}", "display_version": display, "build": build,
                    "revision": revision, "edition": edition, "architecture": os_arch},
        "python": {"implementation": sys.implementation.name, "version": platform.python_version(),
                   "architecture": py_arch, "pointer_bits": struct.calcsize("P") * 8,
                   "base_prefix": str(base), "runtime_dlls": runtime_dlls, "missing": missing},
        "dotnet_framework_release": framework_release,
        "verified_configuration": build == 26300 and revision == 9974 and edition == "CoreSingleLanguage" and
                                  os_arch == "x64" and platform.python_version() == "3.13.14" and py_arch == "AMD64",
        "eligible": not issues, "issues": issues,
    }


def main() -> int:
    try:
        report = environment()
        print(json.dumps(report, sort_keys=True))
        return 0 if report["eligible"] else 3
    except Exception as exc:
        print(json.dumps({"eligible": False, "issues": [f"Preflight failed: {type(exc).__name__}: {exc}"]}, sort_keys=True))
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
