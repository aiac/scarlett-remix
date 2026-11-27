"""On-screen volume display, like the one Windows shows for its own volume keys.

A small topmost window at the bottom of the screen that appears when the monitor level changes
(software level, front-panel knob, Mute or Dim) and fades out. It never takes focus and clicks go
through it. Pure ctypes + GDI on its own thread; it polls a state callback every 40 ms.
"""
import ctypes as C
import ctypes.wintypes as W
import threading
import time

user32 = C.WinDLL("user32", use_last_error=True)
gdi32 = C.WinDLL("gdi32")
kernel32 = C.WinDLL("kernel32")

LRESULT = C.c_ssize_t
WNDPROC = C.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)

user32.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int, C.c_int, C.c_int,
                                   W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
user32.CreateWindowExW.restype = W.HWND
user32.SetLayeredWindowAttributes.argtypes = [W.HWND, W.COLORREF, W.BYTE, W.DWORD]
user32.SetWindowPos.argtypes = [W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT]
user32.ShowWindow.argtypes = [W.HWND, C.c_int]
user32.SetTimer.argtypes = [W.HWND, C.c_size_t, W.UINT, C.c_void_p]
user32.SetTimer.restype = C.c_size_t
user32.InvalidateRect.argtypes = [W.HWND, C.c_void_p, W.BOOL]
user32.BeginPaint.argtypes = [W.HWND, C.c_void_p]
user32.BeginPaint.restype = W.HDC
user32.EndPaint.argtypes = [W.HWND, C.c_void_p]
user32.FillRect.argtypes = [W.HDC, C.POINTER(W.RECT), W.HBRUSH]
user32.DrawTextW.argtypes = [W.HDC, W.LPCWSTR, C.c_int, C.POINTER(W.RECT), W.UINT]
user32.SystemParametersInfoW.argtypes = [W.UINT, W.UINT, C.c_void_p, W.UINT]
user32.SetWindowRgn.argtypes = [W.HWND, W.HRGN, W.BOOL]
gdi32.CreateSolidBrush.argtypes = [W.COLORREF]
gdi32.CreateSolidBrush.restype = W.HBRUSH
gdi32.DeleteObject.argtypes = [W.HGDIOBJ]
gdi32.SelectObject.argtypes = [W.HDC, W.HGDIOBJ]
gdi32.SelectObject.restype = W.HGDIOBJ
gdi32.SetTextColor.argtypes = [W.HDC, W.COLORREF]
gdi32.SetBkMode.argtypes = [W.HDC, C.c_int]
gdi32.CreateFontW.argtypes = [C.c_int, C.c_int, C.c_int, C.c_int, C.c_int, W.DWORD, W.DWORD, W.DWORD, W.DWORD,
                              W.DWORD, W.DWORD, W.DWORD, W.DWORD, W.LPCWSTR]
gdi32.CreateFontW.restype = W.HFONT
gdi32.CreateRoundRectRgn.argtypes = [C.c_int] * 6
gdi32.CreateRoundRectRgn.restype = W.HRGN
gdi32.CreateCompatibleDC.argtypes = [W.HDC]
gdi32.CreateCompatibleDC.restype = W.HDC
gdi32.CreateCompatibleBitmap.argtypes = [W.HDC, C.c_int, C.c_int]
gdi32.CreateCompatibleBitmap.restype = W.HBITMAP
gdi32.BitBlt.argtypes = [W.HDC, C.c_int, C.c_int, C.c_int, C.c_int, W.HDC, C.c_int, C.c_int, W.DWORD]
gdi32.DeleteDC.argtypes = [W.HDC]
gdi32.RoundRect.argtypes = [W.HDC, C.c_int, C.c_int, C.c_int, C.c_int, C.c_int, C.c_int]
gdi32.GetStockObject.argtypes = [C.c_int]
gdi32.GetStockObject.restype = W.HGDIOBJ
kernel32.GetModuleHandleW.restype = W.HMODULE

WS_POPUP = 0x80000000
WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_NOACTIVATE = 0x8, 0x80, 0x80000, 0x20, 0x08000000
WM_PAINT, WM_TIMER, WM_ERASEBKGND = 0x000F, 0x0113, 0x0014
LWA_ALPHA = 2
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
HWND_TOPMOST = W.HWND(-1)
SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x10, 0x40
DT_LEFT, DT_CENTER, DT_RIGHT, DT_VCENTER, DT_SINGLELINE, DT_NOPREFIX = 0, 1, 2, 4, 0x20, 0x800
SPI_GETWORKAREA = 0x30
NULL_PEN = 8

SHOW_S, ALPHA, FADE_STEP = 1.5, 246, 26


def rgb(r, g, b):
    return r | (g << 8) | (b << 16)


BG, TRACK, INK, MUTED_INK = rgb(32, 33, 36), rgb(64, 67, 72), rgb(236, 236, 234), rgb(150, 152, 156)
FILL, FILL_OFF, DIM = rgb(231, 176, 113), rgb(110, 113, 118), rgb(240, 200, 110)


class PAINTSTRUCT(C.Structure):
    _fields_ = [("hdc", W.HDC), ("fErase", W.BOOL), ("rcPaint", W.RECT), ("fRestore", W.BOOL),
                ("fIncUpdate", W.BOOL), ("rgbReserved", W.BYTE * 32)]


class WNDCLASSW(C.Structure):
    _fields_ = [("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", C.c_int), ("cbWndExtra", C.c_int),
                ("hInstance", W.HINSTANCE), ("hIcon", W.HICON), ("hCursor", W.HANDLE), ("hbrBackground", W.HBRUSH),
                ("lpszMenuName", W.LPCWSTR), ("lpszClassName", W.LPCWSTR)]


class Osd(threading.Thread):
    """get_state() -> None (off) or {"db": float|None, "frac": 0..1, "mute": bool, "dim": bool, "src": str}."""

    def __init__(self, get_state, title="Scarlett"):
        super().__init__(daemon=True, name="osd")
        self.get_state, self.title = get_state, title
        self.last_key = None
        self.state = None
        self.shown_at = 0.0
        self.alpha = 0
        self.pos = "bottom"
        self._wndproc = WNDPROC(self._proc)

    # ------------------------------------------------------------ window
    def run(self):
        try:   # crisp text on scaled displays: per-monitor DPI awareness for this thread only
            user32.SetThreadDpiAwarenessContext(C.c_void_p(-4))
            self.scale = user32.GetDpiForSystem() / 96
        except (AttributeError, OSError):
            self.scale = 1.0
        s = self.scale
        self.w, self.h = self._size("bottom")
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = "ScarlettReMixOsd"
        user32.RegisterClassW(C.byref(wc))
        self.hwnd = user32.CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE,
                                           wc.lpszClassName, "Scarlett ReMix volume", WS_POPUP,
                                           0, 0, self.w, self.h, None, None, hinst, None)
        self._shape()
        self.font_t = gdi32.CreateFontW(-int(13 * s), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        self.font_v = gdi32.CreateFontW(-int(15 * s), 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        user32.SetTimer(self.hwnd, 1, 40, None)
        msg = W.MSG()
        while user32.GetMessageW(C.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(C.byref(msg))
            user32.DispatchMessageW(C.byref(msg))

    def _size(self, pos):
        s = self.scale
        return (int(84 * s), int(300 * s)) if pos in ("left", "right") else (int(300 * s), int(62 * s))

    def _shape(self):
        r = int(14 * self.scale)
        user32.SetWindowRgn(self.hwnd, gdi32.CreateRoundRectRgn(0, 0, self.w + 1, self.h + 1, r, r), True)

    def _place(self):
        wa = W.RECT()
        user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, C.byref(wa), 0)
        edge = int(56 * self.scale) if self.pos == "bottom" else int(24 * self.scale)
        cx = wa.left + (wa.right - wa.left - self.w) // 2
        cy = wa.top + (wa.bottom - wa.top - self.h) // 2
        x, y = {"top": (cx, wa.top + edge), "left": (wa.left + edge, cy),
                "right": (wa.right - self.w - edge, cy)}.get(self.pos, (cx, wa.bottom - self.h - edge))
        user32.SetWindowPos(self.hwnd, HWND_TOPMOST, x, y, self.w, self.h, SWP_NOACTIVATE | SWP_SHOWWINDOW)

    def _tick(self):
        try:
            st = self.get_state()
        except Exception:
            st = None
        if st is None:
            self.last_key = None
            if self.alpha:
                self.alpha = 0
                user32.ShowWindow(self.hwnd, SW_HIDE)
            return
        pos = st.get("pos", "bottom")
        key = (None if st["db"] is None else round(st["db"], 1), st["mute"], st["dim"], st["src"], pos)
        changed = self.last_key is not None and key != self.last_key
        self.last_key = key
        now = time.monotonic()
        if changed:
            self.state = st
            self.shown_at = now
            if pos != self.pos:
                self.pos = pos
                self.w, self.h = self._size(pos)
                self._shape()
                self.alpha = 0
            if not self.alpha:
                self._place()
            self.alpha = ALPHA
            user32.SetLayeredWindowAttributes(self.hwnd, 0, self.alpha, LWA_ALPHA)
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            user32.InvalidateRect(self.hwnd, None, False)
        elif self.alpha and now - self.shown_at > SHOW_S:
            self.alpha = max(0, self.alpha - FADE_STEP)
            if self.alpha:
                user32.SetLayeredWindowAttributes(self.hwnd, 0, self.alpha, LWA_ALPHA)
            else:
                user32.ShowWindow(self.hwnd, SW_HIDE)

    def _paint(self):
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(self.hwnd, C.byref(ps))
        w, h, s, st = self.w, self.h, self.scale, self.state or {"db": None, "frac": 0, "mute": False, "dim": False, "src": ""}
        mdc = gdi32.CreateCompatibleDC(hdc)
        bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
        old_bmp = gdi32.SelectObject(mdc, bmp)

        def fill(x0, y0, x1, y1, color, radius=0):
            br = gdi32.CreateSolidBrush(color)
            if radius:
                old_b, old_p = gdi32.SelectObject(mdc, br), gdi32.SelectObject(mdc, gdi32.GetStockObject(NULL_PEN))
                gdi32.RoundRect(mdc, x0, y0, x1 + 1, y1 + 1, radius, radius)
                gdi32.SelectObject(mdc, old_b)
                gdi32.SelectObject(mdc, old_p)
            else:
                user32.FillRect(mdc, C.byref(W.RECT(x0, y0, x1, y1)), br)
            gdi32.DeleteObject(br)

        def text(t, font, color, x0, y0, x1, y1, flags):
            old = gdi32.SelectObject(mdc, font)
            gdi32.SetTextColor(mdc, color)
            user32.DrawTextW(mdc, t, -1, C.byref(W.RECT(x0, y0, x1, y1)), flags | DT_SINGLELINE | DT_VCENTER | DT_NOPREFIX)
            gdi32.SelectObject(mdc, old)

        fill(0, 0, w, h, BG)
        gdi32.SetBkMode(mdc, 1)   # transparent
        if self.pos in ("left", "right"):
            self._paint_vertical(st, fill, text)
        else:
            self._paint_horizontal(st, fill, text)
        gdi32.BitBlt(hdc, 0, 0, w, h, mdc, 0, 0, 0x00CC0020)   # SRCCOPY
        gdi32.SelectObject(mdc, old_bmp)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mdc)
        user32.EndPaint(self.hwnd, C.byref(ps))

    @staticmethod
    def _value(st):
        if st["mute"]:
            return "Muted", MUTED_INK
        if st["db"] is None or st["db"] <= -127:
            return "−∞ dB", INK
        return f"{st['db']:.1f} dB".replace("-", "−"), INK

    def _paint_vertical(self, st, fill, text):
        w, h, s = self.w, self.h, self.scale
        text(self.title, self.font_t, MUTED_INK, 0, int(8 * s), w, int(28 * s), DT_CENTER)
        val, vcol = self._value(st)
        text(val, self.font_v, vcol, 0, int(28 * s), w, int(50 * s), DT_CENTER)
        if st["dim"] and not st["mute"]:
            text("Dim", self.font_t, DIM, 0, int(50 * s), w, int(68 * s), DT_CENTER)
        elif st.get("src"):
            sub = "Knob" if "knob" in st["src"].lower() else "Software"
            text(sub, self.font_t, MUTED_INK, 0, int(50 * s), w, int(68 * s), DT_CENTER)
        tw = int(6 * s)
        tx0 = (w - tw) // 2
        ty0, ty1 = int(80 * s), h - int(16 * s)
        fill(tx0, ty0, tx0 + tw, ty1, TRACK, tw)
        frac = max(0.0, min(1.0, st.get("frac") or 0.0))
        if frac > 0:
            y0 = ty1 - int((ty1 - ty0) * frac)
            fill(tx0, min(y0, ty1 - tw), tx0 + tw, ty1, FILL_OFF if st["mute"] else FILL, tw)

    def _paint_horizontal(self, st, fill, text):
        w, s = self.w, self.scale
        pad = int(16 * s)
        top = int(9 * s), int(33 * s)
        label = self.title + (f" · {st['src']}" if st.get("src") else "")
        text(label, self.font_t, MUTED_INK, pad, top[0], w - pad, top[1], DT_LEFT)
        val, vcol = self._value(st)
        if st["dim"] and not st["mute"]:
            val = "Dim  " + val
            vcol = DIM
        text(val, self.font_v, vcol, pad, top[0], w - pad, top[1], DT_RIGHT)
        ty0, ty1 = int(42 * s), int(48 * s)
        fill(pad, ty0, w - pad, ty1, TRACK, int(6 * s))
        frac = max(0.0, min(1.0, st.get("frac") or 0.0))
        if frac > 0:
            x1 = pad + int((w - 2 * pad) * frac)
            fill(pad, ty0, max(pad + ty1 - ty0, x1), ty1, FILL_OFF if st["mute"] else FILL, int(6 * s))

    def _proc(self, hwnd, msg, wp, lp):
        if msg == WM_TIMER:
            self._tick()
            return 0
        if msg == WM_PAINT:
            self._paint()
            return 0
        if msg == WM_ERASEBKGND:
            return 1
        return user32.DefWindowProcW(hwnd, msg, wp, lp)
