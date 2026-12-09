"""Process-local Windows error mode for supervised Python workers."""

from __future__ import annotations

import ctypes
import os
from typing import Optional


_IS_WINDOWS = os.name == "nt"
_SUPPRESSED_DIALOG_FLAGS = 0x0001 | 0x0002 | 0x8000


def suppress_windows_crash_dialogs() -> Optional[int]:
    """Suppress Windows native-error dialogs for this process only.

    This does not recover a process from an access violation. Supervised
    workers still exit with a non-zero status, which their caller can record
    and handle through the existing timeout/fallback path.
    """
    if not _IS_WINDOWS:
        return None

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_error_mode = kernel32.GetErrorMode
    get_error_mode.restype = ctypes.c_uint32
    set_error_mode = kernel32.SetErrorMode
    set_error_mode.argtypes = [ctypes.c_uint32]
    set_error_mode.restype = ctypes.c_uint32

    mode = int(get_error_mode()) | _SUPPRESSED_DIALOG_FLAGS
    set_error_mode(mode)
    return mode
