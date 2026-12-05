"""Windows tray icon + global low-level keyboard hook (pure ctypes, one thread with a message loop)."""
import ctypes as C
import ctypes.wintypes as W
import os
import struct
import sys
import threading
import time
import winreg

user32 = C.WinDLL("user32", use_last_error=True)
shell32 = C.WinDLL("shell32")
kernel32 = C.WinDLL("kernel32")

LRESULT = C.c_ssize_t
WNDPROC = C.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
HOOKPROC = C.WINFUNCTYPE(LRESULT, C.c_int, W.WPARAM, W.LPARAM)

user32.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.CallNextHookEx.argtypes = [W.HHOOK, C.c_int, W.WPARAM, W.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.SetWindowsHookExW.argtypes = [C.c_int, HOOKPROC, W.HINSTANCE, W.DWORD]
user32.SetWindowsHookExW.restype = W.HHOOK
user32.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int, C.c_int, C.c_int,
                                   W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
user32.CreateWindowExW.restype = W.HWND
user32.LoadImageW.argtypes = [W.HINSTANCE, W.LPCWSTR, W.UINT, C.c_int, C.c_int, W.UINT]
user32.LoadImageW.restype = W.HANDLE
user32.AppendMenuW.argtypes = [W.HMENU, W.UINT, C.c_size_t, W.LPCWSTR]
user32.TrackPopupMenu.argtypes = [W.HMENU, W.UINT, C.c_int, C.c_int, C.c_int, W.HWND, C.c_void_p]
user32.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user32.SetTimer.argtypes = [W.HWND, C.c_size_t, W.UINT, C.c_void_p]
user32.SetTimer.restype = C.c_size_t
user32.KillTimer.argtypes = [W.HWND, C.c_size_t]
user32.ShutdownBlockReasonCreate.argtypes = [W.HWND, W.LPCWSTR]
user32.ShutdownBlockReasonDestroy.argtypes = [W.HWND]
kernel32.GetModuleHandleW.restype = W.HMODULE

WM_DESTROY, WM_CLOSE, WM_COMMAND, WM_APP, WM_TIMER = 0x0002, 0x0010, 0x0111, 0x8000, 0x0113
WM_QUERYENDSESSION, WM_ENDSESSION, WM_POWERBROADCAST, PBT_APMSUSPEND = 0x0011, 0x0016, 0x0218, 0x0004
CLICK_TIMER, STATE_TIMER = 1, 2
WM_LBUTTONDBLCLK, WM_RBUTTONUP, WM_LBUTTONUP = 0x0203, 0x0205, 0x0202
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
MF_STRING, MF_SEPARATOR, MF_GRAYED, MF_CHECKED = 0, 0x800, 1, 8
TPM_RETURNCMD, TPM_RIGHTBUTTON = 0x100, 0x2
WM_TRAY = WM_APP + 1
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_NAME = "Scarlett ReMix"
LEGACY_NAMES = ("ScarlettCustom",)


class WNDCLASSW(C.Structure):
    _fields_ = [("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", C.c_int), ("cbWndExtra", C.c_int),
                ("hInstance", W.HINSTANCE), ("hIcon", W.HICON), ("hCursor", W.HANDLE), ("hbrBackground", W.HBRUSH),
                ("lpszMenuName", W.LPCWSTR), ("lpszClassName", W.LPCWSTR)]


class NOTIFYICONDATAW(C.Structure):
    _fields_ = [("cbSize", W.DWORD), ("hWnd", W.HWND), ("uID", W.UINT), ("uFlags", W.UINT),
                ("uCallbackMessage", W.UINT), ("hIcon", W.HICON), ("szTip", W.WCHAR * 128),
                ("dwState", W.DWORD), ("dwStateMask", W.DWORD), ("szInfo", W.WCHAR * 256),
                ("uVersion", W.UINT), ("szInfoTitle", W.WCHAR * 64), ("dwInfoFlags", W.DWORD),
                ("guidItem", C.c_byte * 16), ("hBalloonIcon", W.HICON)]


class KBDLLHOOKSTRUCT(C.Structure):
    _fields_ = [("vkCode", W.DWORD), ("scanCode", W.DWORD), ("flags", W.DWORD), ("time", W.DWORD),
                ("dwExtraInfo", C.c_size_t)]


shell32.Shell_NotifyIconW.argtypes = [W.DWORD, C.POINTER(NOTIFYICONDATAW)]


# ------------------------------------------------------------------ icon
def make_icon(path, paused=False):
    """32x32 icon: three fader lines with caps (same motif as web/icon.svg).
    paused: faders greyed out and an amber pause badge in the corner (the audio watcher is paused)."""
    n = 32
    px = [[(0, 0, 0, 0)] * n for _ in range(n)]
    bg, fg, red = (0x15, 0x12, 0x10, 255), (0xF3, 0xED, 0xE8, 255), (0x4D, 0x48, 0xE5, 255)  # BGRA
    if paused:
        fg, red = (0x80, 0x7C, 0x78, 255), (0x80, 0x7C, 0x78, 255)
    for y in range(n):
        for x in range(n):
            cx, cy = min(x, n - 1 - x), min(y, n - 1 - y)
            if not (cx < 6 and cy < 6 and (6 - cx) ** 2 + (6 - cy) ** 2 > 36):
                px[y][x] = bg
    caps = ((17, red), (9, fg), (6 if paused else 13, fg))     # paused: the badge covers the third cap's spot
    for x0, (y0, col) in zip((8, 15, 22), caps):
        for y in range(6, 26):
            px[y][x0 + 1] = fg
        for y in range(y0, y0 + 4):
            for x in range(x0 - 2, x0 + 5):
                px[y][x] = col
    if paused:
        amber = (0x2C, 0xA6, 0xF5, 255)
        for y in range(14, n):
            for x in range(14, n):
                px[y][x] = bg
        for y in range(16, n):
            for x in range(16, n):
                corner = (x in (16, n - 1)) and (y in (16, n - 1))
                if not corner:
                    px[y][x] = amber
        for x0 in (19, 25):
            for y in range(19, 29):
                for x in range(x0, x0 + 4):
                    px[y][x] = bg
    xor = b"".join(bytes(px[y][x]) for y in reversed(range(n)) for x in range(n))
    andmask = b"\x00" * (4 * n)
    bih = struct.pack("<IiiHHIIiiII", 40, n, n * 2, 1, 32, 0, len(xor) + len(andmask), 0, 0, 0, 0)
    img = bih + xor + andmask
    with open(path, "wb") as f:
        f.write(struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", n, n, 0, 0, 1, 32, len(img), 22) + img)


# ------------------------------------------------------------------ autostart
def autostart_command():
    if getattr(sys, "frozen", False):          # packaged exe: start itself
        return f'"{sys.executable}"'
    exe = sys.executable
    w = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(w):
        exe = w
    return f'"{exe}" "{os.path.abspath(os.path.join(os.path.dirname(__file__), "server.py"))}"'


def autostart_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False


def set_autostart(on):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except OSError:
                pass


def migrate_autostart():
    """An autostart entry under the app's former name is moved to the current name."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as k:
            for old in LEGACY_NAMES:
                try:
                    winreg.QueryValueEx(k, old)
                except OSError:
                    continue
                winreg.DeleteValue(k, old)
                winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, autostart_command())
    except OSError:
        pass


# ------------------------------------------------------------------ tray thread
class Tray(threading.Thread):
    """menu: list of (label, callback) | None (separator) | callable returning such a list."""

    def __init__(self, tooltip, icon_path, on_open, menu, on_key=None, on_key_up=None,
                 on_click=None, click_toggles=None, status=None, paused_icon_path=None,
                 on_session_end=None, on_suspend=None):
        """on_click: single left click, called only while click_toggles() is true (otherwise a single click
        opens the panel). status() -> paused (bool) is polled to swap the icon.
        on_session_end: Windows is shutting down or logging off (called before the process is ended).
        on_suspend: the computer is going to sleep."""
        super().__init__(daemon=True)
        self.tooltip, self.icon_path, self.on_open, self.menu, self.on_key = tooltip, icon_path, on_open, menu, on_key
        self.on_key_up = on_key_up
        self.on_click, self.click_toggles, self.status = on_click, click_toggles, status
        self.paused_icon_path = paused_icon_path
        self.on_session_end, self.on_suspend = on_session_end, on_suspend
        self.hicon = None
        self.paused = False
        self.skip_up = False
        self.opened_at = 0.0
        self.hwnd = None
        self.suppressed = set()
        self._wndproc = WNDPROC(self._proc)
        self._hookproc = HOOKPROC(self._hook)
        self.ready = threading.Event()

    def _nid(self):
        nid = NOTIFYICONDATAW()
        nid.cbSize = C.sizeof(NOTIFYICONDATAW)
        nid.hWnd, nid.uID = self.hwnd, 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self.hicon
        nid.szTip = self.tooltip[:127]
        return nid

    def set_tooltip(self, text):
        self.tooltip = text
        if self.hwnd and self.hicon:            # not before run() has added the icon
            shell32.Shell_NotifyIconW(NIM_MODIFY, C.byref(self._nid()))

    def stop(self):
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def _show_menu(self):
        items = self.menu() if callable(self.menu) else self.menu
        hm = user32.CreatePopupMenu()
        actions = {}
        for i, it in enumerate(items, start=1):
            if it is None:
                user32.AppendMenuW(hm, MF_SEPARATOR, 0, None)
                continue
            label, cb, *flags = it
            f = MF_STRING | (MF_GRAYED if cb is None else 0) | (MF_CHECKED if flags and flags[0] else 0)
            user32.AppendMenuW(hm, f, i, label)
            actions[i] = cb
        pt = W.POINT()
        user32.GetCursorPos(C.byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        cmd = user32.TrackPopupMenu(hm, TPM_RETURNCMD | TPM_RIGHTBUTTON, pt.x, pt.y, 0, self.hwnd, None)
        user32.DestroyMenu(hm)
        if cmd and actions.get(cmd):
            threading.Thread(target=actions[cmd], daemon=True).start()

    def _open(self):
        self.opened_at = time.monotonic()
        threading.Thread(target=self.on_open, daemon=True).start()

    def _toggles(self):
        try:
            return bool(self.on_click and self.click_toggles and self.click_toggles())
        except Exception:
            return False

    def _update_state(self):
        try:
            paused = bool(self.status())
        except Exception:
            return
        if paused != self.paused:
            self.paused = paused
            self.hicon = self.hicon_paused if paused and self.hicon_paused else self.hicon_normal
            shell32.Shell_NotifyIconW(NIM_MODIFY, C.byref(self._nid()))

    def _proc(self, hwnd, msg, wp, lp):
        if msg == WM_TRAY:
            if lp == WM_LBUTTONUP:
                if self.skip_up:                    # the second release of a double click
                    self.skip_up = False
                elif self._toggles():               # wait: a double click opens the panel instead
                    user32.SetTimer(hwnd, CLICK_TIMER, user32.GetDoubleClickTime(), None)
                elif self.on_click:                 # watcher switched off: one click opens the panel
                    self._open()
            elif lp == WM_LBUTTONDBLCLK:
                user32.KillTimer(hwnd, CLICK_TIMER)
                self.skip_up = True
                if time.monotonic() - self.opened_at > user32.GetDoubleClickTime() / 1000 + 0.2:
                    self._open()
            elif lp == WM_RBUTTONUP:
                self._show_menu()
            return 0
        if msg == WM_TIMER:
            if wp == CLICK_TIMER:
                user32.KillTimer(hwnd, CLICK_TIMER)
                threading.Thread(target=self._click, daemon=True).start()
            elif wp == STATE_TIMER:
                self._update_state()
            return 0
        if msg == self.taskbar_created:
            shell32.Shell_NotifyIconW(NIM_ADD, C.byref(self._nid()))
            return 0
        if msg == WM_QUERYENDSESSION:
            return 1
        if msg == WM_ENDSESSION:
            if wp and self.on_session_end:          # the session really ends: the process dies after we return
                user32.ShutdownBlockReasonCreate(hwnd, "Turning the speakers off")
                try:
                    self.on_session_end()
                except Exception as e:
                    print("session end:", e)
                user32.ShutdownBlockReasonDestroy(hwnd)
            return 0
        if msg == WM_POWERBROADCAST:
            if wp == PBT_APMSUSPEND and self.on_suspend:
                try:
                    self.on_suspend()
                except Exception as e:
                    print("suspend:", e)
            return 1
        if msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            shell32.Shell_NotifyIconW(NIM_DELETE, C.byref(self._nid()))
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    def _click(self):
        try:
            self.on_click()
        except Exception as e:
            print("tray click:", e)
        if self.hwnd:                              # show the new icon right away
            user32.PostMessageW(self.hwnd, WM_TIMER, STATE_TIMER, 0)

    def _hook(self, code, wp, lp):
        if code == 0 and self.on_key:
            kb = C.cast(lp, C.POINTER(KBDLLHOOKSTRUCT)).contents
            vk = kb.vkCode
            if wp in (WM_KEYDOWN, WM_SYSKEYDOWN):
                try:
                    if self.on_key(vk, kb.scanCode):
                        self.suppressed.add(vk)
                        return 1
                except Exception:
                    pass
            elif wp in (WM_KEYUP, WM_SYSKEYUP):
                if self.on_key_up:
                    try:
                        self.on_key_up(vk)
                    except Exception:
                        pass
                if vk in self.suppressed:
                    self.suppressed.discard(vk)
                    return 1
        return user32.CallNextHookEx(None, code, wp, lp)

    def run(self):
        try:   # be told about shutdown early, while the network is still up
            kernel32.SetProcessShutdownParameters(0x3FF, 0)
        except (AttributeError, OSError):
            pass
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = "ScarlettReMixTray"
        user32.RegisterClassW(C.byref(wc))
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self.hwnd = user32.CreateWindowExW(0, wc.lpszClassName, "Scarlett ReMix", 0, 0, 0, 0, 0, None, None, hinst, None)
        self.hicon = self.hicon_normal = user32.LoadImageW(None, self.icon_path, 1, 0, 0, 0x10 | 0x40)  # IMAGE_ICON, LOADFROMFILE|DEFAULTSIZE
        self.hicon_paused = (user32.LoadImageW(None, self.paused_icon_path, 1, 0, 0, 0x10 | 0x40)
                             if self.paused_icon_path else None)
        shell32.Shell_NotifyIconW(NIM_ADD, C.byref(self._nid()))
        if self.status:
            self._update_state()
            user32.SetTimer(self.hwnd, STATE_TIMER, 400, None)
        hook = user32.SetWindowsHookExW(13, self._hookproc, hinst, 0) if self.on_key else None  # WH_KEYBOARD_LL
        self.ready.set()
        msg = W.MSG()
        while user32.GetMessageW(C.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(C.byref(msg))
            user32.DispatchMessageW(C.byref(msg))
        if hook:
            user32.UnhookWindowsHookEx(hook)
