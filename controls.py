"""Keyboard (global hook) and MIDI control: learning and dispatching to the mixer engine.

Targets (strings shared with the web UI):
  g:<mix>:<ch>   channel fader       m:<mix>   mix master       p:<mix>:<ch>  pan
  lv             monitor level (software; switches the monitor to software control)
  lv+ / lv-      monitor level step up / down (keys, relative knobs, buttons)
  mute:<mix>:<ch>  solo:<mix>:<ch>  pfl:<ch>  mixmute:<mix>
  mon:dim mon:mute mon:mono mon:l_mute mon:r_mute mon:alt mon:hw  talk
MIDI sources: cc:<chan>:<num>, note:<chan>:<num>, pb:<chan>   (chan 1..16)
"""
import ctypes as C
import queue
import threading
import time

import mixer_engine as E

LEARN_TIMEOUT = 20.0
FADER_PTS = [(-128, 0), (-60, 0.06), (-48, 0.12), (-36, 0.2), (-24, 0.32), (-18, 0.42), (-12, 0.54),
             (-6, 0.68), (0, 0.84), (6, 1)]
VK_NAMES = {0xAD: "Volume Mute", 0xAE: "Volume Down", 0xAF: "Volume Up", 0xB0: "Next Track",
            0xB1: "Prev Track", 0xB2: "Stop", 0xB3: "Play/Pause", 0x21: "Page Up", 0x22: "Page Down"}
KEY_TARGETS = ("lv+", "lv-", "mon:mute", "mon:dim", "mon:mono", "mon:l_mute", "mon:r_mute", "mon:alt", "talk")
# Shift, Ctrl, Alt (generic + left/right) and Win. Never learned, dispatched or suppressed: a shortcut such as
# Ctrl+Alt+F13 presses the modifiers first, and swallowing Ctrl/Alt globally breaks AltGr (Polish letters).
MODIFIER_VKS = frozenset({0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C})
# modifiers in a binding: "C+S:65" = Ctrl+Shift+A; a plain key is just "65" (older settings stay valid)
MODS = (("C", 0x11, "Ctrl"), ("A", 0x12, "Alt"), ("S", 0x10, "Shift"), ("W", (0x5B, 0x5C), "Win"))
MEDIA_VKS = frozenset(range(0xAD, 0xB8))           # volume/media keys work whatever modifiers are held
_GetAsyncKeyState = C.windll.user32.GetAsyncKeyState
_GetAsyncKeyState.restype = C.c_short


def held_mods():
    """Modifiers held right now (asynchronous state, so a missed key-up can never leave one stuck)."""
    out = []
    for code, vks, _ in MODS:
        if any(_GetAsyncKeyState(v) & 0x8000 for v in (vks if isinstance(vks, tuple) else (vks,))):
            out.append(code)
    return "+".join(out)


def bind_id(vk, mods):
    return f"{mods}:{vk}" if mods else str(vk)


def mods_label(mods):
    names = {code: name for code, _, name in MODS}
    return "".join(names[m] + "+" for m in mods.split("+") if m in names)


def pos_to_db(p, top=6.0):
    if p <= 0.004:
        return E.GAIN_MIN
    for (d0, p0), (d1, p1) in zip(FADER_PTS, FADER_PTS[1:]):
        if p <= p1:
            return min(top, round((d0 + (d1 - d0) * (p - p0) / (p1 - p0)) * 2) / 2)
    return top


def db_to_pos(db):
    if db <= E.GAIN_MIN:
        return 0.0
    for (d0, p0), (d1, p1) in zip(FADER_PTS, FADER_PTS[1:]):
        if db <= d1:
            return p0 + (p1 - p0) * (db - d0) / (d1 - d0)
    return 1.0


def _step_db(cur, delta, floor):
    """Relative change in dB; below `floor` the level snaps to -inf (and comes back at `floor`)."""
    if cur <= E.GAIN_MIN:
        return floor if delta > 0 else E.GAIN_MIN
    v = cur + delta
    return E.GAIN_MIN if v < floor else v


def step_level(cur, clicks, ctl, top=0.0, floor=-80.0):
    """One or more key presses / encoder clicks on a level.
    curve "log" (default): every click moves the same distance along the fader (the panel's fader taper), so
    near the bottom a click covers many dB and near 0 dB a fine step, like the Windows volume.
    curve "linear": every click is the same number of dB."""
    if ctl.get("curve", "log") == "linear":
        return _step_db(cur, clicks * ctl["step"], floor)
    p = db_to_pos(cur) + clicks * ctl.get("step_pct", 2.0) / 100
    if p <= 0.004:
        return E.GAIN_MIN
    v = pos_to_db(min(p, db_to_pos(top)), top=top)
    if v == cur and cur < top and clicks > 0 or v == cur and clicks < 0:   # never get stuck on the 0.5 dB grid
        v = cur + (0.5 if clicks > 0 else -0.5)
    return min(v, top)


def key_name(vk, scan):
    if vk in VK_NAMES:
        return VK_NAMES[vk]
    if 0x7C <= vk <= 0x87:                           # F13..F24: GetKeyNameText has no names for them
        return f"F{vk - 0x6F}"
    buf = C.create_unicode_buffer(64)
    if C.windll.user32.GetKeyNameTextW(scan << 16, buf, 64):
        return buf.value
    return f"VK {vk:#04x}"


def src_label(src):
    t, *rest = src.split(":")
    if t == "cc":
        return f"CC {rest[1]}, channel {rest[0]}"
    if t == "note":
        return f"Note {rest[1]}, channel {rest[0]}"
    if t == "pb":
        return f"Pitch bend, channel {rest[0]}"
    return src


class Controls:
    def __init__(self, engine):
        self.engine = engine
        self.learn = None              # {"target": str, "until": t}
        self.last_learned = None
        self.q = queue.Queue()
        self.cc_last = {}
        self.midi = None
        self.midi_error = None
        self.keys_down = {}            # vk -> binding id pressed with it (key-up finds the same binding)
        keys = self.cfg.get("keys", {})
        for k in [k for k in keys if k.isdigit() and int(k) in MODIFIER_VKS]:   # left over from older versions
            print(f"controls: dropping modifier key binding {keys[k].get('name', k)!r} -> {keys[k].get('target')}")
            del keys[k]
        threading.Thread(target=self._worker, daemon=True).start()

    @property
    def cfg(self):
        return self.engine.cfg["controls"]

    # ------------------------------------------------------------ status for the UI
    def status(self):
        try:
            import midi_in
            devices = midi_in.list_inputs()
        except Exception:
            devices = []
        learn = self.learn["target"] if self.learn and time.monotonic() < self.learn["until"] else None
        return {"controls_rt": {"learn": learn, "midi_devices": devices,
                                "midi_open": self.midi.name if self.midi else None,
                                "midi_error": self.midi_error, "last_learned": self.last_learned}}

    def _emit(self):
        self.engine._emit("controls", self.status()["controls_rt"])

    # ------------------------------------------------------------ commands from the web UI
    def command(self, c):
        op = c["op"]
        with self.engine.lock:
            cfg = self.cfg
            if op == "learn":
                self.learn = {"target": str(c["target"]), "until": time.monotonic() + LEARN_TIMEOUT}
                self.last_learned = None
            elif op == "learn_cancel":
                self.learn = None
            elif op == "binding_delete":
                if c["kind"] == "key":
                    cfg["keys"].pop(str(c["src"]), None)
                else:
                    cfg["midi"]["map"].pop(str(c["src"]), None)
                self.engine._changed(dirty=False)
            elif op == "binding_mode":
                b = cfg["midi"]["map"][str(c["src"])]
                if c["mode"] in ("abs", "rel", "toggle"):
                    b["mode"] = c["mode"]
                self.engine._changed(dirty=False)
            elif op == "controls":
                f, v = c["field"], c["value"]
                if f == "suppress":
                    cfg["suppress"] = bool(v)
                elif f == "step":
                    cfg["step"] = E.clamp(float(v), 0.25, 6)
                elif f == "step_pct":
                    cfg["step_pct"] = E.clamp(float(v), 0.5, 10)
                elif f == "curve":
                    if v not in ("log", "linear"):
                        raise ValueError("bad curve")
                    cfg["curve"] = v
                elif f == "midi_device":
                    cfg["midi"]["device"] = str(v)
                elif f == "midi_channel":
                    cfg["midi"]["channel"] = int(E.clamp(int(v), 0, 16))
                else:
                    raise ValueError("bad field")
                self.engine._changed(dirty=False)
                if f == "midi_device":
                    self.open_midi()
            else:
                raise ValueError(f"unknown op {op!r}")
        self._emit()
        return {"ok": True}

    # ------------------------------------------------------------ MIDI
    def open_midi(self):
        try:
            import midi_in
            if self.midi is None:
                self.midi = midi_in.MidiInput(self.on_midi)
            name = self.cfg["midi"]["device"]
            self.midi_error = None
            if name and not self.midi.open(name):
                self.midi_error = f"Cannot open \"{name}\""
            elif not name:
                self.midi.close()
        except Exception as e:
            self.midi_error = str(e)
        self._emit()

    def on_midi(self, status, d1, d2):
        kind, chan = status & 0xF0, (status & 0x0F) + 1
        want = self.cfg["midi"]["channel"]
        if want and chan != want:
            return
        if kind == 0xB0:
            src, val = f"cc:{chan}:{d1}", d2
        elif kind == 0x90 and d2 > 0:
            src, val = f"note:{chan}:{d1}", 127
        elif kind == 0x80 or kind == 0x90:          # note off (push-to-talk release)
            src, val = f"note:{chan}:{d1}", 0
        elif kind == 0xE0:
            src, val = f"pb:{chan}", ((d2 << 7) | d1) / 16383 * 127
        else:
            return
        self.q.put(("midi", src, val))

    # ------------------------------------------------------------ keyboard (called on the hook thread: be fast)
    def on_key(self, vk, scan):
        if vk in MODIFIER_VKS:                       # learn the key after the modifiers, never swallow them
            return False
        mods = held_mods()
        if self.learn and time.monotonic() < self.learn["until"] and self.learn["target"] in KEY_TARGETS:
            self.q.put(("keylearn", vk, scan, mods))
            return True
        keys = self.cfg["keys"]
        bid = vk in self.keys_down and self.keys_down[vk] or bind_id(vk, mods)
        b = keys.get(bid)
        if not b and mods and vk in MEDIA_VKS:       # volume knobs: modifiers don't matter
            bid = str(vk)
            b = keys.get(bid)
        if b:
            if vk in self.keys_down:                 # auto-repeat: only knobs/level keys repeat
                if b["target"] not in ("lv+", "lv-"):
                    return bool(self.cfg["suppress"])
            self.keys_down[vk] = bid
            self.q.put(("key", b["target"], None))
            return bool(self.cfg["suppress"])
        return False

    def on_key_up(self, vk):
        bid = self.keys_down.pop(vk, None)
        b = self.cfg["keys"].get(bid) if bid else None
        if b and b["target"] == "talk" and self._momentary():
            self.q.put(("keyup", "talk", None))

    def _momentary(self):
        return self.engine.cfg["talkback"].get("mode") == "momentary"

    # ------------------------------------------------------------ worker: learning + actions
    def _worker(self):
        while True:
            items = [self.q.get()]
            time.sleep(0.01)
            while True:
                try:
                    items.append(self.q.get_nowait())
                except queue.Empty:
                    break
            # coalesce absolute MIDI moves: keep only the last value per source
            last = {}
            for it in items:
                if it[0] == "midi":
                    last[it[1]] = it
            for it in items:
                if it[0] == "midi" and last.get(it[1]) is not it and self._mode(it[1]) == "abs":
                    continue
                try:
                    self._handle(it)
                except Exception as e:
                    print("control error:", e)

    def _mode(self, src):
        b = self.cfg["midi"]["map"].get(src)
        return b["mode"] if b else None

    def _handle(self, it):
        kind = it[0]
        if kind == "keylearn":
            _, vk, scan, mods = it
            with self.engine.lock:
                if not self.learn:
                    return
                tgt = self.learn["target"]
                keys = self.cfg["keys"]
                for k in [k for k, v in keys.items() if v["target"] == tgt]:
                    del keys[k]
                bid = bind_id(vk, mods)
                keys[bid] = {"target": tgt, "name": mods_label(mods) + key_name(vk, scan)}
                self.last_learned = {"target": tgt, "src": keys[bid]["name"]}
                self.learn = None
                self.engine._changed(dirty=False)
            self._emit()
            return
        if kind == "key":
            if it[1] == "talk" and self._momentary():
                self.set_talk(True)
            else:
                self.execute(it[1], step=1)
            return
        if kind == "keyup":
            self.set_talk(False)
            return
        _, src, val = it
        if self.learn and time.monotonic() < self.learn["until"]:
            if not (src.startswith("note") and val == 0):   # ignore note releases while learning
                self._learn_midi(src, val)
            return
        b = self.cfg["midi"]["map"].get(src)
        if not b:
            return
        mode = b["mode"]
        prev = self.cc_last.get(src)
        self.cc_last[src] = val
        if mode == "toggle" and b["target"] == "talk" and self._momentary():
            self.set_talk(val >= 64)                         # push to talk: press = on, release = off
        elif mode == "toggle":
            if val >= 64 and (prev is None or prev < 64 or src.startswith("note")):
                self.execute(b["target"], step=1)
        elif mode == "rel":
            delta = val if val < 64 else val - 128          # two's complement encoders
            if delta:
                self.execute(b["target"], step=delta)
        else:
            self.execute(b["target"], absolute=val / 127)

    def _learn_midi(self, src, val):
        tgt = self.learn["target"]
        button = tgt.startswith(("mute:", "solo:", "pfl:", "mixmute:", "mon:", "talk")) or tgt in ("lv+", "lv-")
        if button:
            mode = "toggle"
        elif src.startswith("cc:") and (val in (1, 2, 3, 125, 126, 127) or 60 <= val <= 68 and val != 64):
            mode = "rel"      # typical endless-encoder values; can be changed in Settings
        else:
            mode = "abs"
        with self.engine.lock:
            m = self.cfg["midi"]["map"]
            for k in [k for k, v in m.items() if v["target"] == tgt]:
                del m[k]
            m[src] = {"target": tgt, "mode": mode}
            self.last_learned = {"target": tgt, "src": src_label(src), "mode": mode}
            self.learn = None
            self.engine._changed(dirty=False)
        self._emit()

    # ------------------------------------------------------------ actions
    def set_talk(self, on):
        if self.engine.cfg["talkback"]["on"] != on:
            self.engine.command({"op": "talkback", "field": "on", "value": on})

    def execute(self, target, absolute=None, step=0):
        eng, cfg = self.engine, self.engine.cfg
        parts = target.split(":")
        t = parts[0]
        if t in ("lv", "lv+", "lv-"):
            mon = cfg["monitor"]
            if mon["hw_control"]:
                if not cfg["prefs"].get("auto_sw", True):
                    return                      # the knob has the volume and takeover is off
                eng.command({"op": "monitor", "field": "hw_control", "value": False})
            if absolute is not None and t == "lv":
                v = pos_to_db(absolute * db_to_pos(0), top=0.0)
            else:
                v = step_level(mon["level"], (-1 if t == "lv-" else 1) * step, self.cfg, top=0.0, floor=-80.0)
            eng.command({"op": "monitor", "field": "level", "value": E.clamp(v, E.GAIN_MIN, 0.0)})
        elif t in ("g", "m", "p"):
            k = int(parts[1])
            if t == "p":
                ch = int(parts[2])
                cur = cfg["mixes"][k]["strips"][ch]["pan"]
                v = absolute * 2 - 1 if absolute is not None else cur + step * 0.05
                if abs(v) < 0.03:
                    v = 0.0
                eng.command({"op": "strip", "mix": k, "ch": ch, "field": "pan", "value": E.clamp(v, -1, 1)})
                return
            cur = cfg["mixes"][k]["master"] if t == "m" else cfg["mixes"][k]["strips"][int(parts[2])]["gain"]
            v = pos_to_db(absolute) if absolute is not None else step_level(cur, step, self.cfg, top=E.GAIN_MAX, floor=-60.0)
            v = E.clamp(v, E.GAIN_MIN, E.GAIN_MAX)
            if t == "m":
                eng.command({"op": "mix", "mix": k, "field": "master", "value": v})
            else:
                eng.command({"op": "strip", "mix": k, "ch": int(parts[2]), "field": "gain", "value": v})
        elif t in ("mute", "solo"):
            k, ch = int(parts[1]), int(parts[2])
            eng.command({"op": "strip", "mix": k, "ch": ch, "field": t, "value": not cfg["mixes"][k]["strips"][ch][t]})
        elif t == "pfl":
            ch = int(parts[1])
            base = ch & ~1 if cfg["channels"][ch & ~1]["link"] else ch
            eng.command({"op": "channel", "ch": ch, "field": "pfl", "value": not cfg["channels"][base].get("pfl")})
        elif t == "mixmute":
            k = int(parts[1])
            eng.command({"op": "mix", "mix": k, "field": "mute", "value": not cfg["mixes"][k]["mute"]})
        elif t == "mon":
            f = parts[1]
            if f == "alt":                                  # next speaker set
                mon = cfg["monitor"]
                n = max(1, len(mon["speaker_sets"]))
                if not mon["speaker_switching"]:
                    eng.command({"op": "monitor", "field": "speaker_switching", "value": True})
                eng.command({"op": "monitor", "field": "speaker_set", "value": (mon["speaker_set"] + 1) % n})
                return
            if f == "hw":
                eng.command({"op": "monitor", "field": "hw_control", "value": not cfg["monitor"]["hw_control"]})
            else:
                eng.command({"op": "monitor", "field": f, "value": not cfg["monitor"][f]})
        elif t == "talk":
            eng.command({"op": "talkback", "field": "on", "value": not cfg["talkback"]["on"]})
