"""Our own window frame on Windows.

pywebview's frameless mode removes the whole frame, and with it the sizing border
that Windows needs for Snap, Win+arrow keys and the maximize animation. Instead, the
borderless window gets its sizing border back (``WS_THICKFRAME``) and a small window
procedure answers ``WM_NCCALCSIZE`` so that the border is never drawn: the page covers
the whole window. The title bar in the page asks Windows to run its own move loop
(``WM_NCLBUTTONDOWN``), exactly as a native caption would.

The window has a fixed size: the page offers no resize handles, and the border takes
no mouse input because the page covers it. It opens centred on the work area of its
monitor. A maximized window fills that work area (``WM_GETMINMAXINFO``), so the taskbar
stays visible: a borderless window that covers the whole monitor would be treated as a
full-screen app and hide it.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

ENABLED = sys.platform == "win32"

WM_GETMINMAXINFO = 0x0024
WM_NCCALCSIZE = 0x0083
WM_NCLBUTTONDOWN = 0x00A1
HTCAPTION = 2
GWL_STYLE = -16
GWLP_WNDPROC = -4
WS_THICKFRAME = 0x00040000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_SYSMENU = 0x00080000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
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


class MINMAXINFO(ctypes.Structure):
    _fields_ = [
        ("ptReserved", wintypes.POINT),
        ("ptMaxSize", wintypes.POINT),
        ("ptMaxPosition", wintypes.POINT),
        ("ptMinTrackSize", wintypes.POINT),
        ("ptMaxTrackSize", wintypes.POINT),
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
    user32.GetWindowLongW.restype = wintypes.LONG
    return user32


def _hwnd(window) -> int | None:
    form = getattr(window, "native", None)
    return form.Handle.ToInt32() if form is not None else None


def _on_ui_thread(window, func) -> None:
    """Run ``func`` on the window's UI thread without waiting for it."""
    from System import Action  # pythonnet, loaded by pywebview on Windows

    window.native.BeginInvoke(Action(func))


def _monitor_info(user32, hwnd) -> MONITORINFO | None:
    monitor = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    return info if user32.GetMonitorInfoW(monitor, ctypes.byref(info)) else None


def maximized_rect(monitor: tuple[int, int, int, int], work: tuple[int, int, int, int]):
    """Position (relative to the monitor) and size of a maximized window.

    It fills the work area. When the taskbar hides itself, the work area is the whole
    monitor: one pixel is left free at the bottom so that Windows does not take the window
    for a full-screen app and the taskbar can still slide in.
    """
    left, top, right, bottom = work
    if work == monitor:
        bottom -= 1
    return (left - monitor[0], top - monitor[1]), (right - left, bottom - top)


def centered_rect(work: tuple[int, int, int, int], width: int, height: int):
    """The (x, y, width, height) of a window centred on a work area, clipped to fit it."""
    left, top, right, bottom = work
    width = min(width, right - left)
    height = min(height, bottom - top)
    return left + (right - left - width) // 2, top + (bottom - top - height) // 2, width, height


def _install_procedure(user32, hwnd: int) -> None:
    """Keep the sizing border's behaviour but give its area to the page."""
    previous = user32.GetWindowLongPtrW(hwnd, GWLP_WNDPROC)

    def procedure(handle, message, wparam, lparam):
        if message == WM_NCCALCSIZE and wparam:
            if user32.IsZoomed(handle):
                # A maximized window hangs over the screen edges by its border: give the
                # page exactly the work area of its monitor.
                info = _monitor_info(user32, handle)
                if info is not None:
                    rect = ctypes.cast(lparam, ctypes.POINTER(wintypes.RECT)).contents
                    work = info.rcWork
                    rect.left, rect.top, rect.right, rect.bottom = (
                        work.left, work.top, work.right, work.bottom,
                    )
            return 0
        if message == WM_GETMINMAXINFO:
            result = user32.CallWindowProcW(previous, handle, message, wparam, lparam)
            info = _monitor_info(user32, handle)
            if info is not None:
                limits = ctypes.cast(lparam, ctypes.POINTER(MINMAXINFO)).contents
                (x, y), (width, height) = maximized_rect(
                    (info.rcMonitor.left, info.rcMonitor.top,
                     info.rcMonitor.right, info.rcMonitor.bottom),
                    (info.rcWork.left, info.rcWork.top, info.rcWork.right, info.rcWork.bottom),
                )
                limits.ptMaxPosition.x, limits.ptMaxPosition.y = x, y
                limits.ptMaxSize.x, limits.ptMaxSize.y = width, height
            return result
        return user32.CallWindowProcW(previous, handle, message, wparam, lparam)

    callback = WNDPROC(procedure)
    _procs.append(callback)
    user32.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, ctypes.cast(callback, ctypes.c_void_p))
    style = user32.GetWindowLongW(hwnd, GWL_STYLE)
    user32.SetWindowLongW(
        hwnd, GWL_STYLE, style | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU
    )
    user32.SetWindowPos(
        hwnd, None, 0, 0, 0, 0,
        SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
    )


def _center(user32, hwnd: int, width: int, height: int) -> None:
    """Give the window its size (logical pixels, scaled for the monitor) in the centre of
    the monitor's work area."""
    try:
        dpi = user32.GetDpiForWindow(hwnd) or 96
    except AttributeError:  # Windows 10 before 1607
        dpi = 96
    info = _monitor_info(user32, hwnd)
    if info is None:
        return
    work = info.rcWork
    x, y, w, h = centered_rect(
        (work.left, work.top, work.right, work.bottom),
        round(width * dpi / 96), round(height * dpi / 96),
    )
    user32.SetWindowPos(hwnd, None, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE)


def prepare(window, width: int, height: int) -> None:
    """Give the borderless window the behaviour of a normal one, centred on its monitor.

    Called from pywebview's ``before_show`` event, on the UI thread, before the window
    first appears. Dropping the frame kept only the client area, so the window gets back
    the size it was created with.
    """
    hwnd = _hwnd(window)
    if not ENABLED or hwnd is None:
        return
    user32 = _user32()
    preference = ctypes.c_int(DWMWCP_ROUND)  # Windows 11 rounded corners; ignored on 10
    ctypes.windll.dwmapi.DwmSetWindowAttribute(
        wintypes.HWND(hwnd),
        DWMWA_WINDOW_CORNER_PREFERENCE,
        ctypes.byref(preference),
        ctypes.sizeof(preference),
    )
    _install_procedure(user32, hwnd)
    if not user32.IsZoomed(hwnd):
        try:  # we place the window ourselves; WinForms must not move it again when shown
            from System.Windows.Forms import FormStartPosition

            window.native.StartPosition = FormStartPosition.Manual
        except Exception:  # noqa: BLE001 - centring by WinForms is a fine fallback
            pass
        _center(user32, hwnd, width, height)


def start_move(window) -> None:
    hwnd = _hwnd(window)
    if hwnd is None:
        return

    def run() -> None:
        user32 = ctypes.windll.user32
        user32.ReleaseCapture()
        user32.SendMessageW(hwnd, WM_NCLBUTTONDOWN, HTCAPTION, 0)

    _on_ui_thread(window, run)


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
