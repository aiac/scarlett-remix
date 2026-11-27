"""Simulated Scarlett 1st Gen (the model device_model is configured for) with the interface of scarlett1.Scarlett1."""
import math
import random
import struct
import time

import device_model as M


class SimDevice:
    def __init__(self):
        self.matrix = [[-0x8000] * M.N_MIXES for _ in range(M.N_MIX_IN)]
        self.mux = {}
        self.regs = {}
        self.t0 = time.time()

    def close(self):
        pass

    def product_id(self):
        return M.PID

    def sample_rate(self):
        return 48000

    def sync_locked(self):
        return True

    def clock_source(self):
        return 1

    # a band at 120 BPM: drums, bass, guitar, keys and vocal on the analogue inputs, a synth on S/PDIF,
    # a drum machine on ADAT 1-2; the computer plays a mix on DAW 1-2, a click and a few stems
    @staticmethod
    def _pulse(phase, decay):
        return math.exp(-(phase % 1.0) * decay)

    def _inputs_lin(self):
        t = time.time() - self.t0
        beat = t * 2.0
        kick = self._pulse(beat, 7)
        snare = self._pulse(beat / 2 + 0.5, 9)
        sing = 1.0 if math.sin(t * 0.45) > -0.35 else 0.05
        lv = [0.0] * 18
        lv[0] = 0.85 * kick
        lv[1] = 0.6 * snare
        lv[2] = sing * 0.32 * (0.65 + 0.35 * abs(math.sin(t * 3.1)))
        lv[3] = 0.22 + 0.08 * math.sin(t * 5.3)
        lv[4] = 0.16 + 0.07 * math.sin(t * 1.7)
        lv[5] = 0.15 + 0.35 * self._pulse(beat * 2, 3)
        lv[6] = 0.25 * kick + 0.18 * snare + 0.03
        lv[7] = 0.22 * kick + 0.2 * snare + 0.03
        lv[8] = 0.2 + 0.12 * math.sin(t * 0.9)
        lv[9] = 0.2 + 0.12 * math.sin(t * 0.9 + 0.6)
        lv[10] = 0.45 * self._pulse(beat * 4, 10)
        lv[11] = 0.4 * self._pulse(beat * 4 + 0.5, 12)
        return [min(1.0, v * random.uniform(0.85, 1.0)) if v > 0 else random.uniform(0, 0.00004) for v in lv]

    def _daw_lin(self, i):
        t = time.time() - self.t0
        if i < 2:
            return 0.3 + 0.18 * abs(math.sin(t * 1.3 + i * 0.4)) * random.uniform(0.8, 1.0)
        if i == 2:
            return 0.5 * self._pulse(t * 2.0, 18)
        if i < 8:
            return (0.08 + 0.05 * i / 8) * (0.7 + 0.3 * math.sin(t * (0.8 + i * 0.2)))
        return 0.0

    def _source_lin(self, v, ins, mixes=None):
        if M.ANALOG <= v < M.MIX:
            return ins[v - M.ANALOG]
        if M.PCM <= v < M.ANALOG:
            return self._daw_lin(v - M.PCM)
        if mixes is not None and M.MIX <= v < M.OFF:
            return mixes[v - M.MIX]
        return 0.0

    def ctl_read(self, entity, wvalue, n, request=0x01):
        if entity == 0x3C and request == 0x03:
            ins = self._inputs_lin()
            if wvalue == 0x0002:
                return b"\x01"
            if wvalue == 0x0004:     # front panel: knob, ?, mute, dim
                return bytes([0x12, 0x00, self.regs.get(0x0005, 0), self.regs.get(0x0006, 0)])   # knob at -18 dB
            mix_src = [self._source_lin(self.mux.get((0x32, 0x0600 | i), M.OFF), ins) for i in range(M.N_MIX_IN)]
            mixes = []
            for mx in range(M.N_MIXES):
                s = sum(mix_src[ch] * (0 if self.matrix[ch][mx] == -0x8000 else 10 ** (self.matrix[ch][mx] / 256 / 20))
                        for ch in range(M.N_MIX_IN))
                mixes.append(min(1.0, s))
            if wvalue == 0x0000:
                vals = ins
            elif wvalue == 0x0001:
                vals = mixes
            elif wvalue == 0x0003:     # DAW playback 1..20
                vals = [min(1.0, self._daw_lin(i)) for i in range(M.N_PCM_PLAY)]
            else:
                raise RuntimeError("simulated hang avoided: unverified register")
            return struct.pack(f"<{len(vals)}H", *[int(v * 0xFFFF) for v in vals])[:n]
        if entity == 0x3C and (wvalue & 0xFF00) == 0x0100:
            node = wvalue & 0xFF
            return struct.pack("<h", self.matrix[node >> 3][node & 7])
        if entity == 0x29:
            return struct.pack("<I", 48000)
        if entity == 0x28:
            return b"\x01"
        raise RuntimeError("unverified register")

    def ctl_write(self, entity, wvalue, data, request=0x01):
        if entity == 0x3C and (wvalue & 0xFF00) == 0x0100:
            node = wvalue & 0xFF
            self.matrix[node >> 3][node & 7] = struct.unpack("<h", data)[0]
        elif entity in (0x32, 0x33, 0x34):
            self.mux[(entity, wvalue)] = struct.unpack("<H", data)[0]
        elif entity == 0x3C and request == 0x03:
            self.regs[wvalue] = data[0] if len(data) == 1 else struct.unpack("<I", data)[0]
        elif entity == 0x0A:
            self.regs[(entity, wvalue)] = struct.unpack("<h", data)[0]
        time.sleep(0.0005)
