"""Privacy-conscious opaque device identifier for desktop activation binding."""

from __future__ import annotations

import getpass
import hashlib
import platform
import sys
from functools import lru_cache


def _read_machine_source() -> str:
    """Read a non-PII machine identifier using Windows MachineGuid or OS fallback."""
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
            ) as key:
                value, _ = winreg.QueryValueEx(key, "MachineGuid")
                if isinstance(value, str) and value.strip():
                    return f"win-guid:{value.strip()}"
        except OSError:
            pass
    return f"host:{platform.node()}:{getpass.getuser()}:{platform.machine()}"


@lru_cache(maxsize=1)
def get_device_identity() -> tuple[str, str]:
    """Return (opaque_sha256_device_id, non_sensitive_device_label)."""
    source = _read_machine_source()
    opaque_id = hashlib.sha256(f"practicevision-device-v1:{source}".encode()).hexdigest()
    system_name = platform.system() or "Desktop"
    label = f"{system_name} Workstation"
    return opaque_id, label[:128]
