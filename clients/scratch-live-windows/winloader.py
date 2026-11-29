"""Find Scratch Live on Windows and hand it a file by performing a real drag and drop.

Scratch Live registers an OLE drop target on its main window, and the only reliable
way to reach it from another process is a genuine drag. We start the drag from our
own track table and drive the mouse with SendInput so the user never has to.
"""

import ctypes
import os
import time
from ctypes import wintypes as w

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
GA_ROOT = 2
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD), ("dwFlags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT)]
    _anonymous_ = ("u",)
    _fields_ = [("type", w.DWORD), ("u", _U)]


user32.WindowFromPoint.argtypes = [w.POINT]
user32.WindowFromPoint.restype = w.HWND
user32.GetAncestor.argtypes = [w.HWND, w.UINT]
user32.GetAncestor.restype = w.HWND
user32.SendInput.argtypes = [w.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
kernel32.OpenProcess.restype = w.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]


def _process_name(pid):
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = w.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(1024)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return os.path.basename(buffer.value).lower()
        return ""
    finally:
        kernel32.CloseHandle(handle)


def find_scratch_live():
    """Return (hwnd, (left, top, right, bottom)) for the visible Scratch Live window, or None."""
    found = []
    callback_type = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    def visit(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        pid = w.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if _process_name(pid.value) == "scratchlive.exe":
            title = ctypes.create_unicode_buffer(64)
            user32.GetWindowTextW(hwnd, title, 64)
            if title.value.startswith("Scratch Live"):
                rect = w.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
                found.append((int(hwnd), (rect.left, rect.top, rect.right, rect.bottom)))
        return True

    user32.EnumWindows(callback_type(visit), 0)
    return found[0] if found else None


def root_window_at(point):
    """Top-level window handle under a physical screen point, or 0."""
    top = user32.WindowFromPoint(w.POINT(int(point[0]), int(point[1])))
    return int(user32.GetAncestor(top, GA_ROOT) or 0) if top else 0


def scratch_live_visible_at(hwnd, point):
    """True when the topmost window at the screen point belongs to Scratch Live."""
    return root_window_at(point) == hwnd


def bring_to_front(hwnd):
    user32.ShowWindow(hwnd, 9)   # SW_RESTORE
    # A tap of Alt lets a background process take the foreground.
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.15)


def _screen():
    return (user32.GetSystemMetrics(SM_XVIRTUALSCREEN), user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
            user32.GetSystemMetrics(SM_CXVIRTUALSCREEN), user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))


def _mouse(flags, x=None, y=None):
    dx = dy = 0
    if x is not None:
        left, top, width, height = _screen()
        dx = int((x - left) * 65535 / max(width - 1, 1))
        dy = int((y - top) * 65535 / max(height - 1, 1))
        flags |= MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    event = INPUT(type=0, mi=MOUSEINPUT(dx, dy, 0, flags, 0, 0))
    user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT))


def cursor_position():
    point = w.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    return point.x, point.y


def drag_between(start, target, restore=None):
    """Press at start, drag to target and release. All coordinates are physical screen pixels."""
    sx, sy = start
    tx, ty = target
    try:
        _mouse(0, sx, sy)
        time.sleep(0.08)
        _mouse(MOUSEEVENTF_LEFTDOWN)
        time.sleep(0.08)
        # Leave the drag threshold quickly so the table starts its drag.
        _mouse(0, sx + 12, sy + 6)
        time.sleep(0.12)
        _mouse(0, sx + 28, sy + 10)
        time.sleep(0.15)
        steps = 30
        for step in range(1, steps + 1):
            fraction = step / steps
            _mouse(0, sx + 28 + (tx - sx - 28) * fraction, sy + 10 + (ty - sy - 10) * fraction)
            time.sleep(0.012)
        time.sleep(0.35)   # let the drop target see DragOver
        _mouse(0, tx + 1, ty)
        time.sleep(0.1)
    finally:
        _mouse(MOUSEEVENTF_LEFTUP)
        time.sleep(0.15)
        if restore:
            _mouse(0, restore[0], restore[1])
