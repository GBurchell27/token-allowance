import ctypes
import os
import queue
import threading
from ctypes import wintypes


WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_USER = 0x0400
WM_NULL = 0x0000
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_TRAY = WM_USER + 20

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100
TPM_NONOTIFY = 0x0080

CMD_TOGGLE = 1001
CMD_REFRESH = 1002
CMD_DETAILS = 1003
CMD_QUIT = 1004


def virtual_screen_bounds(fallback_w, fallback_h):
    if os.name != "nt":
        return 0, 0, fallback_w, fallback_h
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    x = user32.GetSystemMetrics(76)
    y = user32.GetSystemMetrics(77)
    w = user32.GetSystemMetrics(78)
    h = user32.GetSystemMetrics(79)
    if w > 0 and h > 0:
        return x, y, w, h
    return 0, 0, fallback_w, fallback_h


def clamp_window_position(x, y, width, height, fallback_w, fallback_h):
    vx, vy, vw, vh = virtual_screen_bounds(fallback_w, fallback_h)
    clamped_x = min(max(vx, int(x)), max(vx, vx + vw - max(120, width)))
    clamped_y = min(max(vy, int(y)), max(vy, vy + vh - max(80, height)))
    return clamped_x, clamped_y


if os.name == "nt":
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HANDLE),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", ctypes.c_wchar * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", ctypes.c_wchar * 256),
            ("uTimeoutOrVersion", wintypes.UINT),
            ("szInfoTitle", ctypes.c_wchar * 64),
            ("dwInfoFlags", wintypes.DWORD),
        ]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class ICONINFO(ctypes.Structure):
        _fields_ = [
            ("fIcon", wintypes.BOOL),
            ("xHotspot", wintypes.DWORD),
            ("yHotspot", wintypes.DWORD),
            ("hbmMask", wintypes.HBITMAP),
            ("hbmColor", wintypes.HBITMAP),
        ]


def create_meter_icon():
    if os.name != "nt":
        return None
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    user32.LoadIconW.argtypes = (wintypes.HINSTANCE, wintypes.LPCWSTR)
    user32.LoadIconW.restype = wintypes.HICON
    try:
        return build_bgra_icon(user32, gdi32)
    except (OSError, ValueError):
        return user32.LoadIconW(None, ctypes.cast(32512, wintypes.LPCWSTR))


def build_bgra_icon(user32, gdi32):
    size = 16
    pixels = bytearray(size * size * 4)
    cx = cy = (size - 1) / 2.0
    for y in range(size):
        for x in range(size):
            dx, dy = x - cx, y - cy
            dist = (dx * dx + dy * dy) ** 0.5
            idx = (y * size + x) * 4
            if dist <= 7.2:
                # Dark circle background (#1b2029) with teal ring/bars (#78dfbe)
                b, g, r, a = 0x29, 0x20, 0x1B, 0xFF
                if 5.5 <= dist <= 7.0:
                    b, g, r = 0xBE, 0xDF, 0x78
                elif 4 <= x <= 11 and y in (6, 9):
                    b, g, r = (0xBE, 0xDF, 0x78) if x <= (9 if y == 6 else 7) else (0x56, 0x45, 0x3A)
                pixels[idx:idx + 4] = bytes((b, g, r, a))
    bmi = BITMAPINFOHEADER()
    bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.biWidth = size
    bmi.biHeight = -size
    bmi.biPlanes = 1
    bmi.biBitCount = 32
    bits = ctypes.c_void_p()
    gdi32.CreateDIBSection.argtypes = (
        wintypes.HDC, ctypes.POINTER(BITMAPINFOHEADER), wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
    )
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.CreateBitmap.argtypes = (ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT, ctypes.c_void_p)
    gdi32.CreateBitmap.restype = wintypes.HBITMAP
    gdi32.DeleteObject.argtypes = (wintypes.HGDIOBJ,)
    user32.CreateIconIndirect.argtypes = (ctypes.POINTER(ICONINFO),)
    user32.CreateIconIndirect.restype = wintypes.HICON
    color_bmp = gdi32.CreateDIBSection(None, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    mask_bmp = gdi32.CreateBitmap(size, size, 1, 1, None)
    if not color_bmp or not mask_bmp or not bits.value:
        raise OSError("Could not create tray icon bitmaps")
    ctypes.memmove(bits.value, bytes(pixels), len(pixels))
    info = ICONINFO(True, 0, 0, mask_bmp, color_bmp)
    icon = user32.CreateIconIndirect(ctypes.byref(info))
    gdi32.DeleteObject(color_bmp)
    gdi32.DeleteObject(mask_bmp)
    if not icon:
        raise OSError("CreateIconIndirect failed")
    return icon


class WindowsTray:
    def __init__(self, tooltip="AI Quota Meter"):
        self.actions = queue.Queue()
        self.tooltip = tooltip[:127]
        self.hwnd = None
        self.icon = None
        self.thread = None
        self.ready = threading.Event()
        self.started = False
        if os.name == "nt":
            self.start()

    def start(self):
        self.thread = threading.Thread(target=self.run_loop, daemon=True)
        self.thread.start()
        self.ready.wait(timeout=2.0)

    def run_loop(self):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        self.configure_api(user32, kernel32, shell32)

        hinst = kernel32.GetModuleHandleW(None)
        class_name = f"AIQuotaMeterTray_{os.getpid()}_{id(self)}"
        wndproc = WNDPROC(lambda hwnd, msg, wp, lp: self.handle_message(user32, hwnd, msg, wp, lp))
        self._wndproc = wndproc
        wc = WNDCLASSW()
        wc.lpfnWndProc = wndproc
        wc.hInstance = hinst
        wc.lpszClassName = class_name
        user32.RegisterClassW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(0, class_name, class_name, 0, 0, 0, 0, 0, None, None, hinst, None)
        if not hwnd:
            self.ready.set()
            return
        self.hwnd = hwnd
        self.icon = create_meter_icon()
        nid = self.make_nid(hwnd, self.tooltip)
        self.started = bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))
        self.ready.set()

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        if self.started:
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            self.started = False
        if self.icon:
            user32.DestroyIcon(self.icon)
            self.icon = None
        user32.UnregisterClassW(class_name, hinst)

    def configure_api(self, user32, kernel32, shell32):
        kernel32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        user32.RegisterClassW.argtypes = (ctypes.POINTER(WNDCLASSW),)
        user32.UnregisterClassW.argtypes = (wintypes.LPCWSTR, wintypes.HINSTANCE)
        user32.CreateWindowExW.argtypes = (
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        )
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.DestroyWindow.argtypes = (wintypes.HWND,)
        user32.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
        user32.TranslateMessage.argtypes = (ctypes.POINTER(wintypes.MSG),)
        user32.DispatchMessageW.argtypes = (ctypes.POINTER(wintypes.MSG),)
        user32.PostQuitMessage.argtypes = (ctypes.c_int,)
        user32.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        user32.DefWindowProcW.restype = LRESULT
        user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        user32.DestroyIcon.argtypes = (wintypes.HICON,)
        user32.CreatePopupMenu.restype = wintypes.HMENU
        user32.AppendMenuW.argtypes = (wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR)
        user32.TrackPopupMenu.argtypes = (
            wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, wintypes.HWND, wintypes.LPVOID,
        )
        user32.TrackPopupMenu.restype = wintypes.UINT
        user32.DestroyMenu.argtypes = (wintypes.HMENU,)
        user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
        user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
        shell32.Shell_NotifyIconW.argtypes = (wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL

    def make_nid(self, hwnd, tip):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self.icon
        nid.szTip = tip[:127]
        return nid

    def handle_message(self, user32, hwnd, msg, wp, lp):
        if msg == WM_TRAY:
            event = lp & 0xFFFF
            if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                self.actions.put("toggle")
            elif event == WM_RBUTTONUP:
                self.show_menu(user32, hwnd)
            return 0
        if msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    def show_menu(self, user32, hwnd):
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        user32.AppendMenuW(menu, MF_STRING, CMD_TOGGLE, "Show / Hide")
        user32.AppendMenuW(menu, MF_STRING, CMD_REFRESH, "Refresh now")
        user32.AppendMenuW(menu, MF_STRING, CMD_DETAILS, "Details")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, CMD_QUIT, "Quit")
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        cmd = user32.TrackPopupMenu(
            menu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
            pt.x, pt.y, 0, hwnd, None,
        )
        user32.PostMessageW(hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(menu)
        mapping = {
            CMD_TOGGLE: "toggle",
            CMD_REFRESH: "refresh",
            CMD_DETAILS: "details",
            CMD_QUIT: "quit",
        }
        if cmd in mapping:
            self.actions.put(mapping[cmd])

    def update_tooltip(self, text):
        if os.name != "nt" or not self.started or not self.hwnd:
            return
        tip = text[:127]
        if tip == self.tooltip:
            return
        self.tooltip = tip
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        shell32.Shell_NotifyIconW.argtypes = (wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL
        nid = self.make_nid(self.hwnd, tip)
        nid.uFlags = NIF_TIP
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def stop(self):
        if os.name != "nt" or not self.hwnd:
            return
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=1.5)
        self.hwnd = None
