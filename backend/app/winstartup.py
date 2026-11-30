"""'Start with Windows' toggle (HKCU Run key). Only used by the Windows desktop app."""
import sys

KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "ZofaxClipping"


def _cmd() -> str:
    return f'"{sys.executable}" --minimized'


def enabled() -> bool:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as k:
            winreg.QueryValueEx(k, NAME)
            return True
    except OSError:
        return False


def set_enabled(on: bool) -> None:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, _cmd())
        else:
            try:
                winreg.DeleteValue(k, NAME)
            except OSError:
                pass
