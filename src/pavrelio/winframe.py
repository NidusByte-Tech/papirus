"""Our own window frame on Windows.

pywebview's frameless mode removes the whole frame, and with it the sizing border
that Windows needs for Snap, Win+arrow keys and edge resizing; it then moves the
window from JavaScript. Instead, the borderless window gets its sizing border back
(``WS_THICKFRAME``) and a small window procedure answers ``WM_NCCALCSIZE`` so that
the border is never drawn: the page covers the whole window. The title bar and the
edge handles in the page then ask Windows to run its own move or resize loop
(``WM_NCLBUTTONDOWN``), exactly as a native caption or border would.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

ENABLED = sys.platform == "win32"

WM_NCCALCSIZE = 0x0083
WM_NCLBUTTONDOWN = 0x00A1
HTCAPTION = 2
HIT_TESTS = {
    "left": 10,
    "right": 11,
    "top": 12,
    "top-left": 13,
    "top-right": 14,
    "bottom": 15,
    "bottom-left": 16,
    "bottom-right": 17,
}
GWL_STYLE = -16
GWLP_WNDPROC = -4
WS_THICKFRAME = 0x00040000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_SYSMENU = 0x00080000
SWP_FRAMECHANGED = 0x0020
SWP_NOMOVE_NOSIZE_NOZORDER_NOACTIVATE = 0x0001 | 0x0002 | 0x0004 | 0x0010
MONITOR_DEFAULTTONEAREST = 2
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2

LRESULT = ctypes.c_ssize_t
# WINFUNCTYPE exists only on Windows; elsewhere the module is imported but never used.
WNDPROC = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(
    LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


_procs: list = []  # keep the callbacks alive as long as their windows


def _user32():
    user32 = ctypes.windll.user32
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    user32.SetWindowLongPtrW.restype = ctypes.c_void_p
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_void_p
    user32.CallWindowProcW.argtypes = [
        ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    ]
    user32.CallWindowProcW.restype = LRESULT
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    return user32


def _hwnd(window) -> int | None:
    form = getattr(window, "native", None)
    return form.Handle.ToInt32() if form is not None else None


def _on_ui_thread(window, func) -> None:
    """Run ``func`` on the window's UI thread without waiting for it."""
    from System import Action  # pythonnet, loaded by pywebview on Windows

    window.native.BeginInvoke(Action(func))


def _hide_sizing_border(hwnd: int) -> None:
    """Keep the sizing border's behaviour but give its area to the page."""
    user32 = _user32()
    previous = user32.GetWindowLongPtrW(hwnd, GWLP_WNDPROC)

    def procedure(handle, message, wparam, lparam):
        if message == WM_NCCALCSIZE and wparam:
            if user32.IsZoomed(handle):
                # A maximized window hangs over the screen edges by its border, and a
                # borderless one would cover the taskbar: give the page exactly the
                # work area of its monitor.
                monitor = user32.MonitorFromWindow(handle, MONITOR_DEFAULTTONEAREST)
                info = MONITORINFO()
                info.cbSize = ctypes.sizeof(MONITORINFO)
                if user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                    rect = ctypes.cast(lparam, ctypes.POINTER(wintypes.RECT)).contents
                    work = info.rcWork
                    rect.left, rect.top, rect.right, rect.bottom = (
                        work.left, work.top, work.right, work.bottom,
                    )
            return 0
        return user32.CallWindowProcW(previous, handle, message, wparam, lparam)

    callback = WNDPROC(procedure)
    _procs.append(callback)
    user32.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, ctypes.cast(callback, ctypes.c_void_p))
    user32.GetWindowLongW.restype = wintypes.LONG
    style = user32.GetWindowLongW(hwnd, GWL_STYLE)
    user32.SetWindowLongW(
        hwnd, GWL_STYLE, style | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU
    )
    user32.SetWindowPos(
        hwnd, None, 0, 0, 0, 0, SWP_FRAMECHANGED | SWP_NOMOVE_NOSIZE_NOZORDER_NOACTIVATE
    )


def prepare(window, width: int, height: int) -> None:
    """Give the borderless window the behaviour of a normal one.

    Dropping the frame keeps the client area, so the window has shrunk by the
    border and caption sizes: give it back the size it was created with.
    """
    hwnd = _hwnd(window)
    if not ENABLED or hwnd is None:
        return
    preference = ctypes.c_int(DWMWCP_ROUND)  # Windows 11 rounded corners; ignored on 10
    ctypes.windll.dwmapi.DwmSetWindowAttribute(
        wintypes.HWND(hwnd),
        DWMWA_WINDOW_CORNER_PREFERENCE,
        ctypes.byref(preference),
        ctypes.sizeof(preference),
    )
    _on_ui_thread(window, lambda: _hide_sizing_border(hwnd))
    if not is_maximized(window):
        window.resize(width, height)


def _system_loop(window, hit_test: int) -> None:
    hwnd = _hwnd(window)
    if hwnd is None:
        return

    def run() -> None:
        user32 = ctypes.windll.user32
        user32.ReleaseCapture()
        user32.SendMessageW(hwnd, WM_NCLBUTTONDOWN, hit_test, 0)

    _on_ui_thread(window, run)


def start_move(window) -> None:
    _system_loop(window, HTCAPTION)


def start_resize(window, edge: str) -> None:
    hit_test = HIT_TESTS.get(edge)
    if hit_test is not None and not is_maximized(window):
        _system_loop(window, hit_test)


def is_maximized(window) -> bool:
    hwnd = _hwnd(window)
    return bool(hwnd and ctypes.windll.user32.IsZoomed(hwnd))


def toggle_maximize(window) -> bool:
    """Maximize or restore; returns whether the window ends up maximized."""
    if is_maximized(window):
        window.restore()
        return False
    window.maximize()
    return True
