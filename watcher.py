"""Audio watcher: a port of SoundWatcher running inside Scarlett ReMix.

- sources: Windows endpoints (WASAPI render loopback / capture) and Scarlett hardware meters
  (18 inputs, 20 DAW playback channels, 8 mixes)
- detection with threshold, check interval and OFF delay; manual ON/OFF; pause
- HTTP: ON / OFF URL lists, peak URL with {VOL} (averaged), ON at startup, OFF at exit
- WLED realtime UDP (DRGB): gradient, left-to-right, center-out, brightness, spectrum (normal,
  reversed, center mirror), VU ballistics, normalisation range, LED fall-off
- state is pushed to the web UI and to Home Assistant (ha.py)
"""
import math
import queue
import socket
import threading
import time
import traceback
import urllib.request

import device_model as M

DEFAULTS = {
    "active": True,                     # the whole feature (Settings); off = no audio capture, no URLs, tab hidden
    "enabled": True,                    # monitoring on (SoundWatcher "Pause Monitoring" = False)
    "sources": [],                      # [{"type": "wasapi", "id", "name", "flow"} | {"type": "scarlett", "meter": "in|daw|mix", "index"}]
    "threshold": 2.0,                   # % of full scale (linear peak), like SoundWatcher
    "check_ms": 1000,
    "off_delay_ms": 30000,
    "on_urls": [], "off_urls": [], "on_enabled": True, "off_enabled": True,     # legacy (moved to targets)
    # two independent ON/OFF URL pairs (e.g. monitors + subwoofer); "auto" = follows audio detection
    "targets": [{"name": "Speakers", "on_urls": [], "off_urls": [], "auto": True},
                {"name": "Device 2", "on_urls": [], "off_urls": [], "auto": True}],
    "vol_url": "", "vol_enabled": True, "vol_interval_ms": 0,
    "startup_on": False, "exit_off": False,
    "wled": {"enabled": False, "host": "", "port": 21324, "led_count": 60, "interval_ms": 0, "mode": 0,
             "color": "#FF0000", "decay_ms": 150, "norm_min": 30, "norm_max": 90, "falloff_ms": 100},
}
WLED_MODES = ["Gradient (colour = level)", "VU left → right", "VU centre → out", "Brightness",
              "Spectrum", "Spectrum reversed", "Spectrum centre mirror"]


def fill_defaults(cfg):
    w = cfg.setdefault("watcher", {})
    for k, v in DEFAULTS.items():
        if k == "wled":
            wd = w.setdefault("wled", {})
            for k2, v2 in v.items():
                wd.setdefault(k2, v2)
        elif k == "targets":
            if "targets" not in w:
                w["targets"] = [dict(t, on_urls=list(t["on_urls"]), off_urls=list(t["off_urls"])) for t in v]
                # migrate the old single URL lists into the first pair
                w["targets"][0]["on_urls"] = list(w.get("on_urls") or [])
                w["targets"][0]["off_urls"] = list(w.get("off_urls") or [])
            while len(w["targets"]) < 2:
                w["targets"].append({"name": f"Device {len(w['targets']) + 1}", "on_urls": [], "off_urls": [], "auto": True})
        else:
            w.setdefault(k, list(v) if isinstance(v, list) else v)
    return w


# ------------------------------------------------------------------ WLED (port of WledUdpSender + VuMeterBallistics)
class VuBallistics:
    def __init__(self, decay_ms=150):
        self.decay = max(50, min(500, decay_ms))
        self.level, self.t = 0.0, time.monotonic()

    def update(self, peak):
        now = time.monotonic()
        dt, self.t = (now - self.t) * 1000, now
        if peak > self.level:
            self.level = peak
        else:
            self.level = max(0.0, self.level - 100.0 / self.decay * dt, peak)
        return self.level


class WledSender:
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addr = None
        self.cfg = None
        self.vu = VuBallistics()
        self.bright = [0.0] * 1024
        self.t = time.monotonic()
        self.error = None

    def configure(self, wc):
        self.cfg = dict(wc)
        self.vu = VuBallistics(wc["decay_ms"])
        try:
            self.addr = (socket.gethostbyname(wc["host"]), int(wc["port"])) if wc["host"] else None
            self.error = None
        except OSError as e:
            self.addr, self.error = None, f"cannot resolve {wc['host']}: {e}"

    def _norm(self, v):
        lo, hi = self.cfg["norm_min"], max(self.cfg["norm_max"], self.cfg["norm_min"] + 1)
        return 0.0 if v <= lo else 100.0 if v >= hi else (v - lo) / (hi - lo) * 100

    @staticmethod
    def _rgb(hexcol):
        try:
            h = hexcol.lstrip("#")
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        except Exception:
            return 255, 0, 0

    @staticmethod
    def _peak_color(p):
        p = max(0, min(100, p))
        if p < 25:
            return 0, int(p / 25 * 255), 255
        if p < 50:
            return 0, 255, int(255 * (1 - (p - 25) / 25))
        if p < 75:
            return int((p - 50) / 25 * 255), 255, 0
        return 255, int(255 * (1 - (p - 75) / 25)), 0

    def _led(self, pkt, i, rgb, target, dt):
        fall = self.cfg["falloff_ms"]
        cur = self.bright[i]
        if fall <= 0 or target > cur:
            cur = target
        else:
            cur = max(target, cur - 100.0 / fall * dt)
        self.bright[i] = cur
        o = 2 + i * 3
        pkt[o], pkt[o + 1], pkt[o + 2] = (int(c * cur / 100) for c in rgb)

    def send(self, peak, bands=None):
        if not self.addr:
            return
        c = self.cfg
        n, mode = max(1, min(490, int(c["led_count"]))), int(c["mode"])
        now = time.monotonic()
        dt, self.t = (now - self.t) * 1000, now
        pkt = bytearray(2 + n * 3)
        pkt[0], pkt[1] = 2, 1                       # DRGB, 1 s timeout
        rgb = self._rgb(c["color"])
        if mode <= 3 or not bands:
            lvl = self._norm(self.vu.update(peak))
            if mode == 0:
                col = self._peak_color(lvl)
                for i in range(n):
                    self._led(pkt, i, col, 100, dt)
            elif mode == 1:
                lit = 0 if lvl == 0 else 1 if lvl <= 30 else 1 + round((n - 1) * (lvl - 30) / 70)
                for i in range(n):
                    self._led(pkt, i, rgb, 100 if i < lit else 0, dt)
            elif mode == 2:
                center = n // 2
                side = -1 if lvl == 0 else 0 if lvl <= 30 else round(n / 2 * (lvl - 30) / 70)
                for i in range(n):
                    self._led(pkt, i, rgb, 100 if abs(i - center) <= side else 0, dt)
            else:
                for i in range(n):
                    self._led(pkt, i, rgb, lvl, dt)
        else:
            nb, center = len(bands), n // 2
            for i in range(n):
                if mode == 4:
                    b = min(int(i / n * nb), nb - 1)
                elif mode == 5:
                    b = min(int((n - 1 - i) / n * nb), nb - 1)
                else:
                    b = min(int(abs(i - center) / (n / 2) * nb), nb - 1)
                self._led(pkt, i, rgb, self._norm(bands[b]), dt)
        try:
            self.sock.sendto(pkt, self.addr)
            self.error = None
        except OSError as e:
            self.error = str(e)


# ------------------------------------------------------------------ watcher
class Watcher:
    def __init__(self, engine, log=print):
        self.engine = engine
        self.log = log
        self.cfg = fill_defaults(engine.cfg)
        self.on_state = False                 # what was sent (ON/OFF) — SoundWatcher's notion of "on"
        self.playing = False                  # audio above threshold right now
        self.level = 0.0                      # 0..100 (max over sources)
        self.off_at = None
        self.last_http = ""
        self.cmdq = queue.Queue()
        self.listeners = []                   # callables(on_state, playing) for HA
        self.devices = []
        self.wled = WledSender()
        self.target_state = {}
        self._reconfigure = True
        threading.Thread(target=self._run, daemon=True).start()

    # ------------------------------------------------------------ API
    def status(self):
        return {"active": self.cfg["active"], "enabled": self.cfg["enabled"], "on": self.on_state, "playing": self.playing,
                "level": round(self.level, 1),
                "off_in": max(0, round(self.off_at - time.monotonic(), 1)) if self.off_at else None,
                "last_http": self.last_http, "wled_error": self.wled.error,
                "targets": [{"name": t["name"], "configured": bool(t["on_urls"] or t["off_urls"]),
                             "state": self.target_state.get(i)} for i, t in enumerate(self.cfg["targets"])],
                "devices": self.devices, "wled_modes": WLED_MODES}

    def reconfigure(self):
        self._reconfigure = True

    def turn_on(self, target=None):
        self.cmdq.put(("on", target))

    def turn_off(self, target=None):
        self.cmdq.put(("off", target))

    def set_paused(self, paused):
        self.cfg["enabled"] = not paused
        self.engine._changed(dirty=False)

    def refresh_devices(self):
        self.cmdq.put("devices")

    def shutdown(self, reason="exit"):
        """Exit OFF: the app quits, Windows shuts down or logs off, or the computer goes to sleep.
        Waits for the requests (a few seconds at most): Windows ends the process right after this returns."""
        if self.cfg.get("active") and self.cfg.get("exit_off"):
            self.log(f"[WATCHER] OFF ({reason}) {time.strftime('%Y-%m-%d %H:%M:%S')}")
            for i, t in enumerate(self.cfg["targets"]):
                self._send_target(i, False, f"OFF ({reason})", wait=True, timeout=3)
            self.on_state = False       # after sleep, the next sound turns the speakers on again

    # ------------------------------------------------------------ helpers
    def _http(self, urls, label, wait=False, timeout=10):
        urls = [u.strip() for u in urls if u and u.strip()]
        if not urls:
            return

        def go(u):
            try:
                with urllib.request.urlopen(u, timeout=timeout) as r:
                    r.read(256)
                self.last_http = f"{label}: {u} → {r.status}"
            except Exception as e:
                self.last_http = f"{label}: {u} → {e}"
                self.log(f"[WATCHER] {self.last_http}")
        ts = [threading.Thread(target=go, args=(u,), daemon=True) for u in urls]
        for t in ts:
            t.start()
        if wait:
            end = time.monotonic() + timeout
            for t in ts:
                t.join(max(0.0, end - time.monotonic()))

    def _send_target(self, i, on, label, wait=False, timeout=10):
        t = self.cfg["targets"][i]
        urls = t["on_urls"] if on else t["off_urls"]
        if urls:
            self.target_state[i] = on
            self._http(urls, f"{t['name']} {label}", wait=wait, timeout=timeout)

    def test_urls(self, kind, target=0):
        c = self.cfg
        if kind in ("on", "off"):
            self._send_target(int(target), kind == "on", f"test {kind.upper()}")
        elif kind == "vol" and c["vol_url"]:
            self._http([c["vol_url"].replace("{VOL}", "50")], "test peak")

    def _set_on(self, on, reason):
        if on == self.on_state:
            return
        self.on_state = on
        self.log(f"[WATCHER] {'ON' if on else 'OFF'} ({reason})")
        for i, t in enumerate(self.cfg["targets"]):
            if t.get("auto", True):
                self._send_target(i, on, "ON" if on else "OFF")
        for cb in self.listeners:
            try:
                cb()
            except Exception:
                pass

    def _scarlett_peak(self, s):
        m = self.engine.meters
        key = {"in": "inputs", "daw": "daw", "mix": "mixes"}.get(s.get("meter"))
        try:
            db = m[key][int(s["index"])]
        except (KeyError, IndexError, TypeError, ValueError):
            return 0.0
        return 0.0 if db <= -119 else 10 ** (db / 20)

    def _close_endpoints(self):
        for ep in getattr(self, "eps", []):
            try:
                ep.close()
            except Exception:
                pass
        self.eps = []

    def _open_endpoints(self):
        import audio_sources as A
        self._close_endpoints()
        wc = self.cfg["wled"]
        spec = wc["enabled"] and wc["mode"] >= 4 and wc["interval_ms"] > 0
        for s in self.cfg["sources"]:
            if s.get("type") != "wasapi":
                continue
            try:
                # sample capture only for the first device and only when a spectrum mode needs it;
                # capture devices always get a (silent) stream so that their meter is active
                self.eps.append(A.Endpoint(s["id"], s.get("flow", "render"), capture=spec and not self.eps))
            except Exception as e:
                self.log(f"[WATCHER] cannot open {s.get('name')}: {e}")

    # ------------------------------------------------------------ thread
    def _run(self):
        try:
            import audio_sources as A
            A.com_init()
            self.devices = A.list_devices()
        except Exception as e:
            self.log(f"[WATCHER] WASAPI unavailable: {e}")
            A = None
        self.eps = []
        spectrum = A.Spectrum(2048) if A else None
        samples, last_check, last_vol, last_wled, last_status, last_dev = [], 0, 0, 0, 0, time.monotonic()
        startup_done = False
        while True:
            try:
                now = time.monotonic()
                c = self.cfg
                if self._reconfigure:
                    self._reconfigure = False
                    self.cfg = c = fill_defaults(self.engine.cfg)
                    if not c["active"]:
                        self._close_endpoints()
                        self.engine.need_meters = False
                    else:
                        if A:
                            self._open_endpoints()
                        self.wled.configure(c["wled"])
                        self.engine.need_meters = any(s.get("type") == "scarlett" for s in c["sources"])
                if not c["active"]:              # switched off in Settings: idle, ignore commands
                    while not self.cmdq.empty():
                        self.cmdq.get_nowait()
                    if self.playing or self.on_state or self.off_at:
                        self.playing, self.on_state, self.off_at, self.level = False, False, None, 0.0
                        for cb in self.listeners:
                            try:
                                cb()
                            except Exception:
                                pass
                    startup_done = True
                    time.sleep(0.25)
                    continue
                while not self.cmdq.empty():
                    cmd = self.cmdq.get_nowait()
                    cmd, target = cmd if isinstance(cmd, tuple) else (cmd, None)
                    if cmd in ("on", "off") and target is not None:
                        self._send_target(int(target), cmd == "on", "manual " + cmd.upper())
                        for cb in self.listeners:
                            cb()
                    elif cmd == "on":
                        self.off_at = None
                        if self.on_state:      # already on: still resend, like SoundWatcher's menu
                            for i in range(len(c["targets"])):
                                self._send_target(i, True, "manual ON")
                        self._set_on(True, "manual")
                    elif cmd == "off":
                        self.off_at = None
                        if not self.on_state:
                            for i in range(len(c["targets"])):
                                self._send_target(i, False, "manual OFF")
                        self._set_on(False, "manual")
                    elif cmd == "devices" and A:
                        self.devices = A.list_devices()
                if A and now - last_dev > 10:          # hotplug: refresh the device list
                    last_dev = now
                    self.devices = A.list_devices()
                # ---- level
                peak = 0.0
                for ep in self.eps:
                    try:
                        peak = max(peak, ep.peak())
                    except OSError:
                        self._reconfigure = True
                for s in c["sources"]:
                    if s.get("type") == "scarlett":
                        peak = max(peak, self._scarlett_peak(s))
                self.level = min(100.0, peak * 100)
                samples.append(self.level)
                wc = c["wled"]
                need_spec = wc["enabled"] and wc["mode"] >= 4 and wc["interval_ms"] > 0
                if need_spec and self.eps:
                    if not self.eps[0].cap:
                        self._reconfigure = True        # spectrum just enabled: reopen with sample capture
                    try:
                        spectrum.push(self.eps[0].read_mono())
                    except OSError:
                        pass
                # ---- detection (SoundWatcher: check interval, faster while sending peaks)
                fast = (c["vol_interval_ms"] > 0 and c["vol_enabled"] and c["vol_url"]) or (wc["enabled"] and wc["interval_ms"] > 0)
                check_ms = c["check_ms"] if not (self.playing and fast) else min(c["check_ms"], 120)
                if c["enabled"] and (now - last_check) * 1000 >= check_ms:
                    last_check = now
                    playing = self.level > c["threshold"]
                    if playing != self.playing:
                        self.playing = playing
                        for cb in self.listeners:
                            try:
                                cb()
                            except Exception:
                                pass
                    if playing:
                        self.off_at = None
                        self._set_on(True, "audio")
                    elif self.on_state and self.off_at is None:
                        self.off_at = now + c["off_delay_ms"] / 1000
                if not c["enabled"]:
                    self.playing, self.off_at = False, None
                if self.off_at and now >= self.off_at:
                    self.off_at = None
                    self._set_on(False, "silence")
                if not startup_done:
                    startup_done = True
                    if c["startup_on"]:
                        self._set_on(True, "startup")
                        if not self.playing:
                            self.off_at = now + c["off_delay_ms"] / 1000
                # ---- peak URL (averaged), only while playing
                if c["vol_enabled"] and c["vol_url"] and c["vol_interval_ms"] > 0 and (now - last_vol) * 1000 >= c["vol_interval_ms"]:
                    last_vol = now
                    if self.playing and samples:
                        avg = int(sum(samples) / len(samples))
                        self._http([c["vol_url"].replace("{VOL}", str(avg))], "peak")
                    samples = []
                if len(samples) > 1000:
                    samples = samples[-100:]
                # ---- WLED, only while playing (its 1 s timeout returns the strip to its own effect)
                if wc["enabled"] and wc["interval_ms"] > 0 and (now - last_wled) * 1000 >= wc["interval_ms"]:
                    last_wled = now
                    if self.playing and c["enabled"]:
                        bands = spectrum.bands(60, self.eps[0].rate) if need_spec and self.eps else None
                        self.wled.send(self.level, bands)
                # ---- status to the UI
                if now - last_status > 0.25:
                    last_status = now
                    self.engine._emit("watcher", self.status(), droppable=True)
                time.sleep(0.01)
            except Exception:
                traceback.print_exc()
                time.sleep(1)
