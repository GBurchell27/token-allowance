import os
from contextlib import contextmanager


@contextmanager
def primary_window(title, *, restore_existing=True):
    if os.name != "nt":
        yield True
        return

    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    mutex = kernel.CreateMutexW(None, False, r"Local\AIQuotaMeter.Widget")
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    already_open = ctypes.get_last_error() == 183
    try:
        if already_open and restore_existing:
            user = ctypes.WinDLL("user32")
            user.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
            user.FindWindowW.restype = wintypes.HWND
            user.ShowWindowAsync.argtypes = (wintypes.HWND, ctypes.c_int)
            user.SetForegroundWindow.argtypes = (wintypes.HWND,)
            window = user.FindWindowW(None, title)
            if window:
                user.ShowWindowAsync(window, 9)  # SW_RESTORE
                user.SetForegroundWindow(window)
        yield not already_open
    finally:
        kernel.CloseHandle(mutex)
