"""Capture a visible Windows application window using physical pixel bounds."""
import ctypes
from ctypes.wintypes import RECT


def capture_visible_window(handle):
    """Return a Pillow image or None when the target is hidden or overlaps the foreground."""
    from PIL import ImageGrab

    user = ctypes.windll.user32
    user.GetForegroundWindow.restype = ctypes.wintypes.HWND
    if user.IsIconic(handle) or not user.IsWindowVisible(handle):
        return None

    def bounds(window):
        rect = RECT()
        if ctypes.windll.dwmapi.DwmGetWindowAttribute(window, 9, ctypes.byref(rect), ctypes.sizeof(rect)):
            return None
        return rect.left, rect.top, rect.right, rect.bottom

    target = bounds(handle)
    if not target or target[0] >= target[2] or target[1] >= target[3]:
        return None
    user.GetAncestor.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.UINT]
    user.GetAncestor.restype = ctypes.wintypes.HWND
    active = user.GetForegroundWindow()
    foreground = (user.GetAncestor(active, 3) or active) if active else None
    if foreground and foreground != handle:
        box = bounds(foreground)
        if box is None or (max(target[0], box[0]) < min(target[2], box[2])
                           and max(target[1], box[1]) < min(target[3], box[3])):
            return None
    return ImageGrab.grab(bbox=target, all_screens=True)
