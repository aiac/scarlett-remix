"""Scarlett 1st Gen control on Windows through the stock Focusrite driver (no WinUSB/Zadig).

Transport (reverse engineered from Scarlett MixControl + FocusritePal64.dll, driver 4.150):
  open   \\\\?\\ROOT#FOCUSRITEUSBNEW#0000#{ac4d0455-50d7-4498-b3cd-9a41d130b759}\\PAL  (shared, no admin)
  IOCTL  0x222008, METHOD_BUFFERED, overlapped
  in  = u64 device_handle | u16be category | u16le opcode | u32 0 | payload
  out = u32 status (0 = OK) | u32 length | data

  category 0x0004 op 0x0004 : enumerate -> device handle at out[8:16]
  category 0x0104 op 0x0017 : get USB descriptor (payload: u8 type, u8 index, u16 langid)
  category 0x0104 op 0x0016 : USB class control transfer to the audio control interface
        payload = u8 dir (0 OUT / 1 IN) | u8 entity (wIndex >> 8) | u8 wValue_hi | u8 wValue_lo
                  | u8 bRequest | data (OUT) or N placeholder bytes (IN, N = bytes to read)

The control requests themselves are the Gen 1 requests documented in Linux sound/usb/mixer_scarlett.c.
"""
import ctypes as C
import ctypes.wintypes as W
import struct
import sys

PAL = r"\\?\ROOT#FOCUSRITEUSBNEW#0000#{ac4d0455-50d7-4498-b3cd-9a41d130b759}\PAL"
IOCTL_TRANSACT = 0x222008

k32 = C.WinDLL("kernel32", use_last_error=True)
k32.CreateFileW.restype = W.HANDLE
k32.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
k32.DeviceIoControl.argtypes = [W.HANDLE, W.DWORD, C.c_void_p, W.DWORD, C.c_void_p, W.DWORD,
                                C.POINTER(W.DWORD), C.c_void_p]
k32.GetOverlappedResultEx.argtypes = [W.HANDLE, C.c_void_p, C.POINTER(W.DWORD), W.DWORD, W.BOOL]
k32.CreateEventW.restype = W.HANDLE
k32.CancelIoEx.argtypes = [W.HANDLE, C.c_void_p]
k32.CloseHandle.argtypes = [W.HANDLE]


class OVERLAPPED(C.Structure):
    _fields_ = [("Internal", C.c_void_p), ("InternalHigh", C.c_void_p),
                ("Offset", W.DWORD), ("OffsetHigh", W.DWORD), ("hEvent", W.HANDLE)]


class DriverError(Exception):
    pass


class Scarlett1:
    def __init__(self, path=PAL, timeout_ms=2000):
        self.timeout_ms = timeout_ms
        h = k32.CreateFileW(path, 0xC0000000, 3, None, 3, 0x40000000, None)  # RW, share RW, OPEN_EXISTING, OVERLAPPED
        if h in (None, W.HANDLE(-1).value):
            raise OSError(C.get_last_error(), "CreateFile failed: " + path)
        self.h = h
        self.dev = 0
        self.transact(0, 0x0004, 0x0001, b"", 8)                 # same sequence as MixControl
        out = self.transact(0, 0x0004, 0x0004, b"", 96, raw=True)
        self.dev = struct.unpack_from("<Q", out, 8)[0]
        if not self.dev:
            raise DriverError("no Focusrite USB device enumerated")

    def close(self):
        k32.CloseHandle(self.h)

    def transact(self, dev, cat, op, payload, out_len, raw=False):
        # category is stored big-endian on the wire (bytes 00 04 / 01 04), opcode little-endian
        inb = struct.pack("<Q", dev) + struct.pack(">H", cat) + struct.pack("<HI", op, 0) + payload
        ib = C.create_string_buffer(inb, len(inb))
        ob = C.create_string_buffer(out_len)
        ov = OVERLAPPED()
        ov.hEvent = k32.CreateEventW(None, True, False, None)
        n = W.DWORD(0)
        try:
            if not k32.DeviceIoControl(self.h, IOCTL_TRANSACT, ib, len(inb), ob, out_len, C.byref(n), C.byref(ov)):
                err = C.get_last_error()
                if err != 997:  # ERROR_IO_PENDING
                    raise OSError(err, "DeviceIoControl")
                if not k32.GetOverlappedResultEx(self.h, C.byref(ov), C.byref(n), self.timeout_ms, False):
                    err = C.get_last_error()
                    k32.CancelIoEx(self.h, C.byref(ov))
                    raise OSError(err, "GetOverlappedResultEx")
        finally:
            k32.CloseHandle(ov.hEvent)
        out = ob.raw[: n.value]
        if raw:
            return out
        status, length = struct.unpack_from("<II", out, 0)
        if status != 0:
            raise DriverError(f"device status {status:#x}")
        return out[8 : 8 + length]

    # --- USB level -------------------------------------------------------------------
    def descriptor(self, dtype, index=0, langid=0, length=255):
        return self.transact(self.dev, 0x0104, 0x0017, struct.pack("<BBH", dtype, index, langid), 8 + length)

    def product_id(self):
        """USB product id from the device descriptor (0x800C = 18i20, 0x8014 = 18i8, ...)."""
        return struct.unpack_from("<H", self.descriptor(1, length=18), 10)[0]

    def ctl_read(self, entity, wvalue, n, request=0x01):
        p = struct.pack(">BBHB", 1, entity, wvalue, request) + b"\0" * n
        return self.transact(self.dev, 0x0104, 0x0016, p, 8 + n)

    def ctl_write(self, entity, wvalue, data, request=0x01):
        p = struct.pack(">BBHB", 0, entity, wvalue, request) + data
        self.transact(self.dev, 0x0104, 0x0016, p, 8)

    # --- Scarlett Gen 1 requests (mixer_scarlett.c) -----------------------------------
    def sync_locked(self):
        return self.ctl_read(0x3C, 0x0002, 1, request=0x03)[0] == 1

    def input_meters(self, channels=18):
        d = self.ctl_read(0x3C, 0x0000, 2 * channels, request=0x03)
        return list(struct.unpack(f"<{len(d)//2}H", d))

    def sample_rate(self):
        return struct.unpack("<I", self.ctl_read(0x29, 0x0100, 4))[0]

    def clock_source(self):
        return self.ctl_read(0x28, 0x0100, 1)[0]  # 1 internal, 2 S/PDIF, 3 ADAT

    def matrix_gain_read(self, node):
        return struct.unpack("<h", self.ctl_read(0x3C, 0x0100 | node, 2))[0] / 256.0

    def matrix_gain_write(self, node, db):
        v = -0x8000 if db <= -128 else int(round(db * 256))
        self.ctl_write(0x3C, 0x0100 | node, struct.pack("<h", v))

    def master_volume_read(self, bus):
        return struct.unpack("<h", self.ctl_read(0x0A, 0x0200 | bus, 2))[0] / 256.0

    def master_volume_write(self, bus, db):
        v = -0x8000 if db <= -128 else int(round(db * 256))
        self.ctl_write(0x0A, 0x0200 | bus, struct.pack("<h", v))

    def mute_write(self, bus, mute):
        self.ctl_write(0x0A, 0x0100 | bus, struct.pack("<H", 1 if mute else 0))


def _db(v):
    import math
    return -math.inf if v == 0 else 20 * math.log10(v / 0xFFFF)


if __name__ == "__main__":
    s = Scarlett1()
    print(f"device handle      {s.dev:#x}")
    d = s.descriptor(1, length=18)
    vid, pid, bcd = struct.unpack_from("<HHH", d, 8)
    print(f"USB descriptor     VID {vid:04x} PID {pid:04x} bcdDevice {bcd:04x}")
    print("product string    ", s.descriptor(3, 2, 0xFFFF).decode("utf-16le", "ignore").rstrip("\0"))
    for name, fn in [("sync locked", s.sync_locked), ("sample rate", s.sample_rate), ("clock source", s.clock_source)]:
        try:
            print(f"{name:18} {fn()}")
        except Exception as e:
            print(f"{name:18} ERROR {e}")
    m = s.input_meters()
    print("input meters (dBFS)", " ".join(f"{_db(v):6.1f}" for v in m))
    s.close()
