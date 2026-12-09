from __future__ import annotations

from types import SimpleNamespace

import ctypes

from langchain_app import windows_error_mode


def test_error_mode_is_a_noop_off_windows(monkeypatch):
    monkeypatch.setattr(windows_error_mode, "_IS_WINDOWS", False)

    assert windows_error_mode.suppress_windows_crash_dialogs() is None


def test_error_mode_preserves_existing_flags_and_suppresses_native_dialogs(monkeypatch):
    existing_mode = 0x0004
    applied_modes: list[int] = []

    def get_error_mode():
        return existing_mode

    def set_error_mode(value):
        applied_modes.append(int(value))
        return existing_mode

    kernel32 = SimpleNamespace(
        GetErrorMode=get_error_mode,
        SetErrorMode=set_error_mode,
    )
    monkeypatch.setattr(windows_error_mode, "_IS_WINDOWS", True)
    monkeypatch.setattr(
        ctypes,
        "WinDLL",
        lambda *_args, **_kwargs: kernel32,
        raising=False,
    )

    expected = existing_mode | 0x0001 | 0x0002 | 0x8000
    assert windows_error_mode.suppress_windows_crash_dialogs() == expected
    assert applied_modes == [expected]
