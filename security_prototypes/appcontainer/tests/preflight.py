"""Fail-closed host/runtime checks for the AppContainer feasibility prototype."""
from __future__ import annotations

import ctypes
import json
import os
import platform
import struct
import sys
import winreg
from pathlib import Path


def windows_details() -> dict:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
            edition, _ = winreg.QueryValueEx(key, "EditionID")
            display_version, _ = winreg.QueryValueEx(key, "DisplayVersion")
            build_number, _ = winreg.QueryValueEx(key, "CurrentBuildNumber")
            build_revision, _ = winreg.QueryValueEx(key, "UBR")
            major, _ = winreg.QueryValueEx(key, "CurrentMajorVersionNumber")
            minor, _ = winreg.QueryValueEx(key, "CurrentMinorVersionNumber")
    except OSError as exc:
        raise RuntimeError(f"Cannot read Windows edition/build details: {exc}") from exc

    machine = platform.machine().upper()
    # Query the native OS machine, not only the interpreter process machine.
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    class ProcessorInfo(ctypes.Structure):
        _fields_ = [("architecture", ctypes.c_ushort), ("reserved", ctypes.c_ushort)]

    class SystemInfoUnion(ctypes.Union):
        _fields_ = [("oem_id", ctypes.c_uint32), ("processor", ProcessorInfo)]

    class SystemInfo(ctypes.Structure):
        _anonymous_ = ("union",)
        _fields_ = [("union", SystemInfoUnion), ("page_size", ctypes.c_uint32),
                    ("minimum_application_address", ctypes.c_void_p),
                    ("maximum_application_address", ctypes.c_void_p),
                    ("active_processor_mask", ctypes.c_size_t),
                    ("number_of_processors", ctypes.c_uint32),
                    ("processor_type", ctypes.c_uint32),
                    ("allocation_granularity", ctypes.c_uint32),
                    ("processor_level", ctypes.c_ushort),
                    ("processor_revision", ctypes.c_ushort)]

    system_info = SystemInfo()
    kernel32.GetNativeSystemInfo.argtypes = [ctypes.POINTER(SystemInfo)]
    kernel32.GetNativeSystemInfo.restype = None
    kernel32.GetNativeSystemInfo(ctypes.byref(system_info))
    native_arch = {9: "x64", 12: "ARM64", 0: "x86"}.get(
        system_info.processor.architecture,
        f"unknown-0x{system_info.processor.architecture:04X}")
    release = "Windows 11" if int(build_number) >= 22000 else "Windows 10"
    return {"version": f"{major}.{minor}.{build_number}", "release": release,
            "build": int(build_number), "revision": int(build_revision),
            "edition": edition, "display_version": display_version,
            "architecture": native_arch, "process_machine": machine}


def python_details() -> dict:
    base = Path(sys.base_prefix)
    dependencies = {
        "python.exe": base / "python.exe",
        "python3.dll": base / "python3.dll",
        "python313.dll": base / "python313.dll",
        "Lib": base / "Lib",
        "DLLs": base / "DLLs",
    }
    system_root_value = os.environ.get("SystemRoot")
    if not system_root_value:
        raise RuntimeError("SystemRoot is unavailable; cannot verify Python runtime dependencies")
    system_root = Path(system_root_value)
    for runtime_dll in ("vcruntime140.dll", "vcruntime140_1.dll"):
        dependencies[runtime_dll] = next(
            (candidate for candidate in (base / runtime_dll, system_root / "System32" / runtime_dll)
             if candidate.is_file()),
            base / runtime_dll,
        )
    missing = [name for name, path in dependencies.items()
               if not (path.is_dir() if name in {"Lib", "DLLs"} else path.is_file())]
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full") as key:
            dotnet_release, _ = winreg.QueryValueEx(key, "Release")
    except OSError:
        dotnet_release = 0
    if int(dotnet_release) < 378389:
        missing.append(".NET Framework 4.5+ Full runtime for the launcher")
    return {
        "implementation": sys.implementation.name,
        "version": platform.python_version(),
        "architecture": platform.machine().upper(),
        "pointer_bits": struct.calcsize("P") * 8,
        "missing_dependencies": missing,
        "dotnet_framework_release": int(dotnet_release),
    }


def validate_environment(os_info: dict, py_info: dict) -> list[str]:
    errors = []
    edition_ok = os_info["edition"] in {
        "Core", "CoreSingleLanguage", "CoreCountrySpecific", "CoreN",
        "Professional", "ProfessionalN",
    }
    if os_info["version"].split(".")[0] != "10" or os_info["build"] < 10240:
        errors.append("Only Windows 10/11 client builds are eligible for this prototype.")
    if os_info["architecture"] != "x64":
        errors.append(f"Only x64 Windows is eligible; detected {os_info['architecture']}.")
    if not edition_ok:
        errors.append(f"Only detected Home or Pro edition IDs are eligible; detected {os_info['edition']}.")
    if py_info["implementation"] != "cpython":
        errors.append(f"CPython is required; detected {py_info['implementation']}.")
    if py_info["version"] != "3.13.14":
        errors.append(f"Only CPython 3.13.14 has been tested; detected {py_info['version']}.")
    if py_info["pointer_bits"] != 64 or py_info["architecture"] not in {"AMD64", "X86_64"}:
        errors.append("Only x64 CPython is eligible.")
    if py_info["missing_dependencies"]:
        errors.append("Missing runtime dependencies: " + ", ".join(py_info["missing_dependencies"]))
    return errors


def main() -> int:
    if sys.platform != "win32":
        print("Preflight failed: this prototype requires Windows.", file=sys.stderr)
        return 2
    try:
        os_info = windows_details()
        py_info = python_details()
        report = {"os": os_info, "python": py_info}
        errors = validate_environment(os_info, py_info)
        report["verified_configuration"] = (
            os_info["version"] == "10.0.26300" and os_info["revision"] == 9974 and
            os_info["edition"] == "CoreSingleLanguage" and
            os_info["architecture"] == "x64" and
            py_info["version"] == "3.13.14" and py_info["architecture"] == "AMD64"
        )
        report["eligible"] = not errors
        report["preflight_errors"] = errors
        print(json.dumps(report, sort_keys=True))
        if errors:
            for error in errors:
                print(f"Preflight failed: {error}", file=sys.stderr)
            return 3
        return 0
    except Exception as exc:
        print(f"Preflight failed: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
