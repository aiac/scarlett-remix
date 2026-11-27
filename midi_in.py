"""MIDI input via winmm (pure ctypes)."""
import ctypes as C
import ctypes.wintypes as W

winmm = C.WinDLL("winmm")
MIM_DATA = 0x3C3
CALLBACK_FUNCTION = 0x30000
MidiInProc = C.WINFUNCTYPE(None, W.HANDLE, W.UINT, C.c_size_t, C.c_size_t, C.c_size_t)


class MIDIINCAPSW(C.Structure):
    _fields_ = [("wMid", W.WORD), ("wPid", W.WORD), ("vDriverVersion", W.UINT),
                ("szPname", W.WCHAR * 32), ("dwSupport", W.DWORD)]


winmm.midiInGetDevCapsW.argtypes = [C.c_size_t, C.POINTER(MIDIINCAPSW), W.UINT]
winmm.midiInOpen.argtypes = [C.POINTER(W.HANDLE), W.UINT, C.c_void_p, C.c_size_t, W.DWORD]
winmm.midiInStart.argtypes = winmm.midiInStop.argtypes = winmm.midiInClose.argtypes = [W.HANDLE]
winmm.midiInReset.argtypes = [W.HANDLE]


def list_inputs():
    res = []
    for i in range(winmm.midiInGetNumDevs()):
        caps = MIDIINCAPSW()
        if winmm.midiInGetDevCapsW(i, C.byref(caps), C.sizeof(caps)) == 0:
            res.append(caps.szPname)
    return res


class MidiInput:
    """Opens one input by name; calls on_message(status, data1, data2) from the driver thread."""

    def __init__(self, on_message):
        self.on_message = on_message
        self.handle = None
        self.name = None
        self._cb = MidiInProc(self._proc)   # keep a reference, the driver calls it

    def _proc(self, h, msg, inst, p1, p2):
        if msg == MIM_DATA:
            try:
                self.on_message(p1 & 0xFF, (p1 >> 8) & 0x7F, (p1 >> 16) & 0x7F)
            except Exception:
                pass

    def open(self, name):
        self.close()
        if not name:
            return False
        names = list_inputs()
        if name not in names:
            return False
        h = W.HANDLE()
        if winmm.midiInOpen(C.byref(h), names.index(name), C.cast(self._cb, C.c_void_p), 0, CALLBACK_FUNCTION):
            return False
        winmm.midiInStart(h)
        self.handle, self.name = h, name
        return True

    def close(self):
        if self.handle:
            winmm.midiInStop(self.handle)
            winmm.midiInReset(self.handle)
            winmm.midiInClose(self.handle)
        self.handle = self.name = None


if __name__ == "__main__":
    print(list_inputs())
