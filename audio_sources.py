"""Windows audio endpoints (WASAPI) for the watcher: device list, peak meters, sample capture, spectrum.

Pure ctypes, no dependencies. All COM calls must stay on one thread (the watcher thread).
Render devices are captured in loopback mode, capture devices are opened in shared mode
(this also activates their peak meter, like SoundWatcher's "silent capture").
"""
import cmath
import ctypes as C
import ctypes.wintypes as W
import math
import struct

ole32 = C.OleDLL("ole32")
ole32.CoCreateInstance.argtypes = [C.c_void_p, C.c_void_p, W.DWORD, C.c_void_p, C.POINTER(C.c_void_p)]
ole32.PropVariantClear.argtypes = [C.c_void_p]
ole32.CoTaskMemFree.argtypes = [C.c_void_p]
ole32.CoTaskMemFree.restype = None


class GUID(C.Structure):
    _fields_ = [("d1", C.c_uint32), ("d2", C.c_uint16), ("d3", C.c_uint16), ("d4", C.c_ubyte * 8)]

    def __init__(self, s):
        import uuid
        u = uuid.UUID(s)
        super().__init__(u.fields[0], u.fields[1], u.fields[2], (C.c_ubyte * 8)(*u.bytes[8:]))


class PROPERTYKEY(C.Structure):
    _fields_ = [("fmtid", GUID), ("pid", W.DWORD)]


CLSID_MMDeviceEnumerator = GUID("BCDE0395-E52F-467C-8E3D-C4579291692E")
IID_IMMDeviceEnumerator = GUID("A95664D2-9614-4F35-A746-DE8DB63617E6")
IID_IAudioMeterInformation = GUID("C02216F6-8C67-4B5B-9D00-D008E73E0064")
IID_IAudioClient = GUID("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2")
IID_IAudioCaptureClient = GUID("C8ADBD64-E71E-48a0-A4DE-185C395CD317")
PKEY_FriendlyName = PROPERTYKEY(GUID("a45c254e-df1c-4efd-8020-67d146a850e0"), 14)
CLSCTX_ALL = 0x17
E_RENDER, E_CAPTURE, DEVICE_STATE_ACTIVE = 0, 1, 1
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x20000
AUDCLNT_BUFFERFLAGS_SILENT = 0x2


def _m(ptr, index, restype, *argtypes):
    vtbl = C.cast(C.cast(ptr, C.POINTER(C.c_void_p))[0], C.POINTER(C.c_void_p))
    return C.WINFUNCTYPE(restype, C.c_void_p, *argtypes)(vtbl[index])


def _release(ptr):
    if ptr:
        _m(ptr, 2, C.c_ulong)(ptr)


def com_init():
    try:
        ole32.CoInitializeEx(None, 0)   # COINIT_MULTITHREADED
    except OSError:
        pass


def _enumerator():
    enum = C.c_void_p()
    ole32.CoCreateInstance(C.byref(CLSID_MMDeviceEnumerator), None, CLSCTX_ALL, C.byref(IID_IMMDeviceEnumerator), C.byref(enum))
    return enum


def _dev_name(dev):
    store = C.c_void_p()
    _m(dev, 4, C.HRESULT, W.DWORD, C.POINTER(C.c_void_p))(dev, 0, C.byref(store))
    pv = (C.c_byte * 24)()
    _m(store, 5, C.HRESULT, C.POINTER(PROPERTYKEY), C.c_void_p)(store, C.byref(PKEY_FriendlyName), pv)
    name = C.wstring_at(C.cast(pv, C.POINTER(C.c_void_p))[1]) if C.cast(pv, C.POINTER(C.c_ushort))[0] == 31 else ""
    ole32.PropVariantClear(pv)
    _release(store)
    return name


def _dev_id(dev):
    p = C.c_wchar_p()
    _m(dev, 5, C.HRESULT, C.POINTER(C.c_wchar_p))(dev, C.byref(p))
    s = p.value
    ole32.CoTaskMemFree(p)
    return s


def list_devices():
    """[{id, name, flow: 'render'|'capture'}] of active endpoints."""
    com_init()
    enum = _enumerator()
    out = []
    try:
        for flow, label in ((E_RENDER, "render"), (E_CAPTURE, "capture")):
            coll = C.c_void_p()
            _m(enum, 3, C.HRESULT, C.c_int, W.DWORD, C.POINTER(C.c_void_p))(enum, flow, DEVICE_STATE_ACTIVE, C.byref(coll))
            n = C.c_uint()
            _m(coll, 3, C.HRESULT, C.POINTER(C.c_uint))(coll, C.byref(n))
            for i in range(n.value):
                dev = C.c_void_p()
                _m(coll, 4, C.HRESULT, C.c_uint, C.POINTER(C.c_void_p))(coll, i, C.byref(dev))
                try:
                    out.append({"id": _dev_id(dev), "name": _dev_name(dev), "flow": label})
                finally:
                    _release(dev)
            _release(coll)
    finally:
        _release(enum)
    return out


class Endpoint:
    """One monitored endpoint: peak meter + (optional) sample capture for the spectrum."""

    def __init__(self, dev_id, flow, capture=True):
        self.id, self.flow = dev_id, flow
        self.dev = self.meter = self.client = self.cap = None
        self.channels, self.rate, self.fmt = 2, 48000, "f32"
        enum = _enumerator()
        try:
            dev = C.c_void_p()
            _m(enum, 5, C.HRESULT, C.c_wchar_p, C.POINTER(C.c_void_p))(enum, dev_id, C.byref(dev))
            self.dev = dev
        finally:
            _release(enum)
        # capture devices need an active stream for their meter; render devices are captured in loopback
        if capture or flow == "capture":
            try:
                self._open_capture()
            except OSError:
                self.client = self.cap = None
        m = C.c_void_p()
        _m(self.dev, 3, C.HRESULT, C.POINTER(GUID), W.DWORD, C.c_void_p, C.POINTER(C.c_void_p))(
            self.dev, C.byref(IID_IAudioMeterInformation), CLSCTX_ALL, None, C.byref(m))
        self.meter = m

    def _open_capture(self):
        cl = C.c_void_p()
        _m(self.dev, 3, C.HRESULT, C.POINTER(GUID), W.DWORD, C.c_void_p, C.POINTER(C.c_void_p))(
            self.dev, C.byref(IID_IAudioClient), CLSCTX_ALL, None, C.byref(cl))
        self.client = cl
        fmt = C.c_void_p()
        _m(cl, 8, C.HRESULT, C.POINTER(C.c_void_p))(cl, C.byref(fmt))
        raw = C.string_at(fmt, 40)
        tag, ch, rate = struct.unpack_from("<HHI", raw, 0)
        bits = struct.unpack_from("<H", raw, 14)[0]
        if tag == 0xFFFE:   # WAVE_FORMAT_EXTENSIBLE: subformat GUID at 24, first dword 3 = float, 1 = PCM
            tag = struct.unpack_from("<I", raw, 24)[0]
        self.channels, self.rate = ch, rate
        self.fmt = "f32" if tag == 3 and bits == 32 else "i16" if bits == 16 else "i32" if bits == 32 else "i24" if bits == 24 else "?"
        flags = AUDCLNT_STREAMFLAGS_LOOPBACK if self.flow == "render" else 0
        _m(cl, 3, C.HRESULT, C.c_int, W.DWORD, C.c_longlong, C.c_longlong, C.c_void_p, C.c_void_p)(
            cl, 0, flags, 2_000_000, 0, fmt, None)                      # shared, 200 ms buffer
        ole32.CoTaskMemFree(fmt)
        cap = C.c_void_p()
        _m(cl, 14, C.HRESULT, C.POINTER(GUID), C.POINTER(C.c_void_p))(cl, C.byref(IID_IAudioCaptureClient), C.byref(cap))
        self.cap = cap
        _m(cl, 10, C.HRESULT)(cl)                                       # Start

    def peak(self):
        v = C.c_float()
        _m(self.meter, 3, C.HRESULT, C.POINTER(C.c_float))(self.meter, C.byref(v))
        return v.value

    def read_mono(self, limit=8192):
        """Drain the capture buffer; returns mono samples (floats -1..1)."""
        if not self.cap or self.fmt == "?":
            return []
        out = []
        size = C.c_uint()
        get_next = _m(self.cap, 5, C.HRESULT, C.POINTER(C.c_uint))
        get_buf = _m(self.cap, 3, C.HRESULT, C.POINTER(C.c_void_p), C.POINTER(C.c_uint), C.POINTER(W.DWORD), C.c_void_p, C.c_void_p)
        rel = _m(self.cap, 4, C.HRESULT, C.c_uint)
        get_next(self.cap, C.byref(size))
        ch = self.channels
        while size.value:
            data, frames, flags = C.c_void_p(), C.c_uint(), W.DWORD()
            get_buf(self.cap, C.byref(data), C.byref(frames), C.byref(flags), None, None)
            n = frames.value
            if flags.value & AUDCLNT_BUFFERFLAGS_SILENT or not data:
                out.extend([0.0] * n)
            elif self.fmt == "f32":
                s = (C.c_float * (n * ch)).from_address(data.value)
                out.extend(sum(s[i * ch:(i + 1) * ch]) / ch for i in range(n))
            elif self.fmt == "i16":
                s = (C.c_int16 * (n * ch)).from_address(data.value)
                out.extend(sum(s[i * ch:(i + 1) * ch]) / ch / 32768 for i in range(n))
            elif self.fmt == "i32":
                s = (C.c_int32 * (n * ch)).from_address(data.value)
                out.extend(sum(s[i * ch:(i + 1) * ch]) / ch / 2147483648 for i in range(n))
            else:
                out.extend([0.0] * n)
            rel(self.cap, n)
            get_next(self.cap, C.byref(size))
        return out[-limit:]

    def close(self):
        if self.client:
            try:
                _m(self.client, 11, C.HRESULT)(self.client)            # Stop
            except OSError:
                pass
        for p in (self.cap, self.client, self.meter, self.dev):
            _release(p)
        self.cap = self.client = self.meter = self.dev = None


# ------------------------------------------------------------------ spectrum (same as SoundWatcher's AudioFftProcessor)
class Spectrum:
    def __init__(self, size=2048):
        self.size = size
        self.window = [0.5 * (1 - math.cos(2 * math.pi * i / (size - 1))) for i in range(size)]
        bits = size.bit_length() - 1
        self.rev = [int(f"{i:0{bits}b}"[::-1], 2) for i in range(size)]
        self.tw = {}
        s = 2
        while s <= size:
            self.tw[s] = [cmath.exp(-2j * math.pi * k / s) for k in range(s // 2)]
            s *= 2
        self.buf = []

    def push(self, samples):
        self.buf.extend(samples)
        if len(self.buf) > self.size * 2:
            del self.buf[: len(self.buf) - self.size * 2]

    def _fft(self, x):
        a = [x[r] for r in self.rev]
        n, s = len(a), 2
        while s <= n:
            h, tw = s // 2, self.tw[s]
            for i in range(0, n, s):
                for k in range(h):
                    u, v = a[i + k], a[i + k + h] * tw[k]
                    a[i + k], a[i + k + h] = u + v, u - v
            s *= 2
        return a

    def bands(self, count, rate=48000):
        """`count` log-spaced bands 20 Hz..20 kHz, each 0..100 (-60..0 dB)."""
        if len(self.buf) < self.size:
            return [0.0] * count
        x = self.buf[-self.size:]
        spec = self._fft([x[i] * self.window[i] for i in range(self.size)])
        half = self.size // 2
        norm = 4.0 / self.size          # full-scale sine -> ~1.0 (Hann window)
        mag = [abs(spec[i]) * norm for i in range(half)]
        lo, hi = math.log10(20.0), math.log10(min(20000.0, rate / 2))
        step = (hi - lo) / count
        out = []
        for b in range(count):
            f0, f1 = 10 ** (lo + b * step), 10 ** (lo + (b + 1) * step)
            i0 = max(0, min(int(f0 / rate * self.size), half - 1))
            i1 = max(i0, min(int(f1 / rate * self.size), half - 1))
            avg = sum(mag[i0:i1 + 1]) / (i1 - i0 + 1)
            db = 20 * math.log10(max(avg, 1e-4))
            out.append(max(0.0, min(1.0, (db + 60) / 60)) * 100)
        # keep a half-overlapping sliding window
        del self.buf[: len(self.buf) - self.size // 2]
        return out


if __name__ == "__main__":
    import time
    com_init()
    devs = list_devices()
    for d in devs:
        print(d["flow"], "|", d["name"])
    r = next((d for d in devs if d["flow"] == "render" and "Focusrite" in d["name"]), devs[0])
    ep = Endpoint(r["id"], r["flow"])
    sp = Spectrum()
    t = time.perf_counter()
    for _ in range(10):
        time.sleep(0.1)
        sp.push(ep.read_mono())
        print(round(ep.peak(), 3), [round(v) for v in sp.bands(12, ep.rate)])
    print("fmt", ep.fmt, ep.channels, ep.rate)
    ep.close()
