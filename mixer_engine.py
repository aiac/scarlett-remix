"""Mixer engine: user-facing mixer model -> Scarlett 1st Gen hardware registers (model in device_model).

The hardware only offers an 18x8 matrix, routing muxes and meters. Everything a
modern control app offers (stereo mixes, pan, mute/solo, links, mix master,
dim/mute/mono, speaker switching, talkback, presets) is computed here and
rendered into matrix gains + mux values.

Safety: only registers seen in Scarlett MixControl traffic are used (see
docs/PROTOCOL.md). Unverified reads can hang the driver's control path.
"""
import copy
import json
import math
import os
import struct
import threading
import time
import traceback

import device_model as M

HERE = os.path.dirname(os.path.abspath(__file__))
import paths  # noqa: E402
STATE_FILE = paths.data("state.json")
MIXCONTROL_PRESET = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Focusrite", "Scarlett 18i20",
                                 "Default800c.18i20")
GAIN_MIN, GAIN_MAX = -128.0, 6.0


def n_stereo():
    return M.N_MIXES // 2


# settings that do not depend on the interface model (kept when a different model is connected)
GLOBAL_KEYS = ("prefs", "controls", "watcher", "ha", "theme", "presets")


def saved_model():
    """The model the saved settings belong to (None when there are none)."""
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f).get("model", "18i20")
    except (OSError, ValueError):
        return None
METER_HZ = 20
PRESET_KEYS = ("routing", "split", "channels", "mixes", "output_names", "monitor", "talkback", "theme")
THEMES = ("graphite", "midnight", "redline", "daylight")


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def db_to_lin(db):
    return 0.0 if db <= GAIN_MIN else 10 ** (db / 20)


def lin_to_db(x):
    return GAIN_MIN if x <= 1e-7 else 20 * math.log10(x)


def knob_db(status):
    """Front-panel Monitor knob from status bytes 0-1: attenuation, big-endian, 1/256 dB (127,0 = -127 dB)."""
    return -((status[0] << 8) | status[1]) / 256.0


def meter_db(v):
    return -120.0 if v <= 0 else round(20 * math.log10(v / 0xFFFF), 1)


def new_strip():
    return {"gain": GAIN_MIN, "pan": 0.0, "mute": False, "solo": False}


def default_config():
    d = M.default_state()
    channels = [{"name": "", "link": False, "hidden": False} for _ in range(M.N_MIX_IN)]
    channels[16]["link"] = True  # DAW playback pair linked by default (like FC2)
    mixes = [{"name": f"Mix {'ABCD'[k]}", "color": ["#f2545b", "#3fb6f2", "#f5b93a", "#7bd88f"][k],
              "master": 0.0, "mute": False, "strips": [new_strip() for _ in range(M.N_MIX_IN)]}
             for k in range(n_stereo())]
    n_out = M.N_ANALOG_OUT
    return {
        "version": 2,
        "model": M.KEY,
        "routing": {"mix_in": d["mix_in"], "capture": d["capture"], "outputs": d["outputs"]},
        "split": [False] * (M.N_OUTPUTS // 2),   # output pair shown as two mono outputs
        "channels": channels,
        "mixes": mixes,
        "output_names": {},
        "monitor": {"dim": False, "dim_db": -18.0, "mute": False, "mono": False,
                     "speaker_switching": False, "alt": False,
                     # front-panel Monitor knob vs software level (MixControl "HW control")
                     "hw_control": M.HW_MONITOR, "level": -20.0,
                     "controlled": [b < 2 for b in range(n_out)],
                     # hardware output mutes (MixControl monset -1) and L/R mute of the monitor outputs
                     "out_mute": [False] * n_out, "l_mute": False, "r_mute": False,
                     # speaker sets: analogue output pairs (0..4) unmuted when the set is active
                     "speaker_sets": [{"name": "Main", "pairs": [0]}, {"name": "Alt", "pairs": [1]}],
                     "speaker_set": 0},
        "talkback": {"on": False, "channel": 7, "mixes": [], "level": 0.0, "dim_others_db": -12.0,
                     "mode": "toggle"},          # toggle | momentary (push to talk)
        "prefs": {"meter_mode": "post", "clip_hold": 3, "meter_release": 36, "auto_sw": True, "osd": True,
                  "hw_monitor_exp": False},   # front-panel monitor section on models where it is unverified
        "theme": "graphite",
        "presets": {},
        "preset": {"name": None, "dirty": False},
        # keyboard / MIDI control (not part of presets)
        "controls": {"keys": {}, "suppress": True, "step": 1.0, "curve": "log", "step_pct": 2.0,
                     "midi": {"device": "", "channel": 0, "map": {}}},
        "watcher": {},          # SoundWatcher port (watcher.py fills defaults)
        "ha": {},               # Home Assistant / MQTT (ha.py fills defaults)
    }


class Engine:
    def __init__(self, device_factory):
        self.device_factory = device_factory
        self.dev = None
        self.lock = threading.RLock()
        self.dev_lock = threading.Lock()
        self.cfg = self._load()
        if not self.hw_monitor():
            self.cfg["monitor"]["hw_control"] = False      # no knob to follow on this model
        self.hw_gains = None        # raw s16 matrix values as known on the device
        self.hw_mux = {}
        self.hw_mon = {}            # monitor-section registers as last written
        self.last_panel_write = 0.0
        self.meters = {"inputs": [-120.0] * M.N_INPUTS, "mixes": [-120.0] * M.N_MIXES,
                       "outputs": [-120.0] * M.N_OUTPUTS, "daw": [-120.0] * M.N_PCM_PLAY}
        self.extra_snapshot = None   # callable adding runtime info (controls) to snapshots
        self.need_meters = False     # watcher / HA use Scarlett meters even without web clients
        self.fast_panel = False      # the on-screen display follows the knob: read the front panel often
        self.info = {"connected": False, "sample_rate": None, "sync": None, "clock": None, "error": None,
                     "pending": False}
        self.listeners = set()
        self.listeners_lock = threading.Lock()
        self.rev = 0
        threading.Thread(target=self._device_loop, daemon=True).start()

    # ------------------------------------------------------------ persistence
    def _load(self):
        cfg = default_config()
        state_mtime = 0
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                saved = json.load(f)
            if saved.get("version") == cfg["version"] and saved.get("model", "18i20") != M.KEY:
                print(f"settings were for the Scarlett {saved.get('model', '18i20')}: mixer and routing start fresh "
                      f"for the {M.NAME}; presets, controls, watcher and Home Assistant are kept")
                merge_cfg(cfg, {k: v for k, v in saved.items() if k in GLOBAL_KEYS})
                cfg["preset"] = {"name": None, "dirty": False}
            elif saved.get("version") == cfg["version"]:
                merge_cfg(cfg, saved)
                cfg["model"] = M.KEY
                state_mtime = os.path.getmtime(STATE_FILE)
                if "out_mute" not in saved.get("monitor", {}):   # older state: take output mutes from MixControl
                    imp = import_mixcontrol_preset(MIXCONTROL_PRESET) if os.path.exists(MIXCONTROL_PRESET) else None
                    if imp and "monitor" in imp:
                        cfg["monitor"]["out_mute"] = imp["monitor"]["out_mute"]
        except FileNotFoundError:
            pass
        except Exception:
            traceback.print_exc()
        for ch in cfg["channels"]:
            ch["pfl"] = False           # PFL is momentary, never restored
        # MixControl was used after us (or first run): its routing is what the device runs now
        try:
            if M.KEY == "18i20" and os.path.exists(MIXCONTROL_PRESET) and os.path.getmtime(MIXCONTROL_PRESET) > state_mtime:
                imp = import_mixcontrol_preset(MIXCONTROL_PRESET)
                if imp:
                    merge_cfg(cfg, imp)
                    print("imported routing/mixes from Scarlett MixControl preset")
        except Exception:
            traceback.print_exc()
        return cfg

    def _save(self):
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.cfg, f, indent=1)
        os.replace(tmp, STATE_FILE)

    # ------------------------------------------------------------ events
    def subscribe(self, q):
        with self.listeners_lock:
            self.listeners.add(q)

    def unsubscribe(self, q):
        with self.listeners_lock:
            self.listeners.discard(q)

    def _emit(self, kind, data, droppable=False):
        with self.listeners_lock:
            for q in list(self.listeners):
                if droppable and q.qsize() > 8:
                    continue
                q.put_nowait((kind, data))

    def snapshot(self):
        with self.lock:
            snap = {"config": copy.deepcopy(self.cfg), "info": dict(self.info), "rev": self.rev,
                    "meters": self.meters, "model": model_description()}
        if self.extra_snapshot:
            snap.update(self.extra_snapshot())
        return snap

    def _changed(self, dirty=True):
        self.rev += 1
        if dirty and self.cfg["preset"]["name"]:
            self.cfg["preset"]["dirty"] = True
        self._save()
        self._emit("state", {"config": self.cfg, "rev": self.rev})

    # ------------------------------------------------------------ commands
    def command(self, c):
        op = c.get("op")
        with self.lock:
            cfg = self.cfg
            dirty = True
            if op == "strip":                       # {mix, ch, field, value}
                m = cfg["mixes"][int(c["mix"])]
                ch = int(c["ch"])
                f = c["field"]
                v = c["value"]
                if f == "gain":
                    v = clamp(float(v), GAIN_MIN, GAIN_MAX)
                elif f == "pan":
                    v = clamp(float(v), -1, 1)
                elif f in ("mute", "solo"):
                    v = bool(v)
                else:
                    raise ValueError("bad field")
                targets = [ch]
                if cfg["channels"][ch & ~1]["link"]:
                    targets = [ch & ~1, (ch & ~1) + 1]
                for t in targets:
                    m["strips"][t][f] = v
                    if f == "mute" and v:              # last clicked wins (FC2 behaviour)
                        m["strips"][t]["solo"] = False
                    if f == "solo" and v:
                        m["strips"][t]["mute"] = False
            elif op == "mix":                       # {mix, field, value}
                m = cfg["mixes"][int(c["mix"])]
                f = c["field"]
                if f == "master":
                    m["master"] = clamp(float(c["value"]), GAIN_MIN, GAIN_MAX)
                elif f == "mute":
                    m["mute"] = bool(c["value"])
                elif f == "name":
                    m["name"] = str(c["value"]).strip()[:24] or m["name"]
                elif f == "color":
                    m["color"] = str(c["value"])[:9]
                elif f == "paste":                  # value = source mix index
                    src = cfg["mixes"][int(c["value"])]
                    m["strips"] = copy.deepcopy(src["strips"])
                    m["master"] = src["master"]
                else:
                    raise ValueError("bad field")
            elif op == "mix_destinations":          # {mix, outputs:[pair indexes]} like FC2 "Routed to"
                k = int(c["mix"])
                want = {int(p) for p in c["pairs"]}
                outs = cfg["routing"]["outputs"]
                for p in range(M.N_OUTPUTS // 2):
                    cur_is_this = outs[2 * p] in (M.MIX + 2 * k, M.MIX + 2 * k + 1)
                    if p in want:
                        outs[2 * p], outs[2 * p + 1] = M.MIX + 2 * k, M.MIX + 2 * k + 1
                        cfg["split"][p] = False
                    elif cur_is_this:
                        outs[2 * p] = outs[2 * p + 1] = M.OFF
            elif op == "channel":                   # {ch, field, value}
                ch = int(c["ch"])
                f = c["field"]
                if f == "link":
                    base = ch & ~1
                    on = bool(c["value"])
                    cfg["channels"][base]["link"] = on
                    if on:
                        for m in cfg["mixes"]:
                            l, r = m["strips"][base], m["strips"][base + 1]
                            r.update(gain=l["gain"], mute=l["mute"], solo=l["solo"])
                            l["pan"] = 0.0
                elif f == "name":
                    cfg["channels"][ch]["name"] = str(c["value"]).strip()[:24]
                elif f == "hidden":
                    cfg["channels"][ch]["hidden"] = bool(c["value"])
                elif f == "pfl":                    # pre-fader listen on the main monitor outputs
                    base = ch & ~1 if cfg["channels"][ch & ~1]["link"] else ch
                    cfg["channels"][base]["pfl"] = bool(c["value"])
                    dirty = False
                else:
                    raise ValueError("bad field")
            elif op == "route":                     # {kind, index, source, stereo}
                kind = c["kind"]
                if kind not in ("outputs", "capture", "mix_in"):
                    raise ValueError("bad kind")
                src = int(c["source"])
                if not 0 <= src <= M.OFF or (kind != "outputs" and M.MIX <= src < M.OFF):
                    raise ValueError("bad source")
                i = int(c["index"])
                if c.get("stereo"):
                    i &= ~1
                    second = M.OFF if src == M.OFF else src + 1
                    cfg["routing"][kind][i] = src
                    cfg["routing"][kind][i + 1] = second
                else:
                    cfg["routing"][kind][i] = src
            elif op == "split":                     # {pair, value}
                cfg["split"][int(c["pair"])] = bool(c["value"])
            elif op == "output_name":
                cfg["output_names"][str(int(c["bus"]))] = str(c["value"]).strip()[:24]
            elif op == "monitor":
                f = c["field"]
                mon = cfg["monitor"]
                if f == "alt":                      # legacy: Main/Alt = speaker sets 0/1
                    f, c = "speaker_set", {"value": 1 if c["value"] else 0}
                if f in ("dim", "mute", "mono", "speaker_switching", "hw_control", "l_mute", "r_mute"):
                    if f == "hw_control" and c["value"] and not self.hw_monitor():
                        raise ValueError(f"The {M.NAME} has no software-controlled Monitor knob "
                                         "(see Settings, experimental front-panel control)")
                    if f == "hw_control" and c["value"] and not mon["hw_control"]:
                        # back to the knob: bring the level to the knob position first (the firmware only
                        # hands over when knob and level meet), then replay MixControl's masks B, C, A
                        try:
                            self._knob_handoff()
                        except Exception as e:
                            print("knob handoff:", e)
                        for wv in (0x000B, 0x000C, 0x000A):
                            self.hw_mon.pop(("mem4", wv), None)
                    if f == "hw_control" and not c["value"] and mon["hw_control"]:
                        self._to_software(mon)
                    mon[f] = bool(c["value"])
                    if f in ("dim", "mute"):
                        self.last_panel_write = time.monotonic()
                elif f == "out_mute":               # {bus: 0..9, value}
                    mon["out_mute"][int(clamp(int(c["bus"]), 0, M.N_ANALOG_OUT - 1))] = bool(c["value"])
                elif f == "dim_db":
                    mon[f] = clamp(float(c["value"]), -60, 0)
                elif f == "level":
                    if mon["hw_control"]:
                        # moving the volume while the knob has it: take over in software (Settings option)
                        if not cfg["prefs"].get("auto_sw", True) and not c.get("takeover"):
                            raise ValueError("The Monitor knob controls the volume. Switch to software, "
                                             "or turn on automatic takeover in Settings.")
                        self._to_software(mon)
                    mon[f] = clamp(float(c["value"]), GAIN_MIN, 0.0)
                elif f == "speaker_set":
                    mon[f] = int(clamp(int(c["value"]), 0, max(0, len(mon["speaker_sets"]) - 1)))
                elif f == "speaker_sets":           # [{name, pairs: [0..4]}]
                    sets = []
                    for it in c["value"][:8]:
                        sets.append({"name": str(it.get("name", "")).strip()[:20] or f"Set {len(sets) + 1}",
                                     "pairs": sorted({int(p) for p in it.get("pairs", []) if 0 <= int(p) < M.N_ANALOG_OUT // 2})})
                    mon[f] = sets or [{"name": "Main", "pairs": [0]}]
                    mon["speaker_set"] = min(mon["speaker_set"], len(mon[f]) - 1)
                elif f == "controlled":             # value: list of analogue output pair indexes 0..4
                    pairs = {int(p) for p in c["value"] if 0 <= int(p) < M.N_ANALOG_OUT // 2}
                    mon[f] = [(b // 2) in pairs for b in range(M.N_ANALOG_OUT)]
                else:
                    raise ValueError("bad field")
                dirty = f in ("speaker_switching", "dim_db", "controlled", "out_mute", "speaker_sets")
            elif op == "talkback":
                f = c["field"]
                tb = cfg["talkback"]
                if f == "on":
                    tb["on"] = bool(c["value"])
                    dirty = False
                elif f == "channel":
                    tb[f] = int(clamp(int(c["value"]), 0, M.N_MIX_IN - 1))
                elif f == "mixes":
                    tb[f] = sorted({int(x) for x in c["value"] if 0 <= int(x) < n_stereo()})
                elif f in ("level", "dim_others_db"):
                    tb[f] = clamp(float(c["value"]), -60, 6)
                elif f == "mode" and c["value"] in ("toggle", "momentary"):
                    tb[f] = c["value"]
                else:
                    raise ValueError("bad field")
            elif op == "theme":                     # colour theme of the panel, saved with presets
                if c["value"] not in THEMES:
                    raise ValueError("unknown theme")
                cfg["theme"] = c["value"]
            elif op == "prefs":
                f = c["field"]
                if f == "meter_mode" and c["value"] in ("pre", "post"):
                    cfg["prefs"][f] = c["value"]
                elif f == "clip_hold":
                    cfg["prefs"][f] = int(clamp(int(c["value"]), 0, 60))
                elif f in ("auto_sw", "osd"):
                    cfg["prefs"][f] = bool(c["value"])
                elif f == "osd_pos":
                    if c["value"] not in ("bottom", "top", "left", "right"):
                        raise ValueError("unknown position")
                    cfg["prefs"][f] = c["value"]
                elif f == "hw_monitor_exp":
                    cfg["prefs"][f] = bool(c["value"]) and not M.HW_MONITOR
                    if not cfg["prefs"][f]:
                        cfg["monitor"]["hw_control"] = M.HW_MONITOR and cfg["monitor"]["hw_control"]
                    self.hw_mon = {}
                elif f == "meter_release":          # dB per second, 0 = no smoothing
                    cfg["prefs"][f] = int(clamp(int(c["value"]), 0, 200))
                else:
                    raise ValueError("bad field")
                dirty = False
            elif op == "preset_save":               # {name, overwrite}
                name = str(c["name"]).strip()[:40]
                if not name:
                    raise ValueError("Enter a preset name")
                if name in cfg["presets"] and not c.get("overwrite"):
                    raise ValueError("A preset with this name already exists")
                cfg["presets"][name] = {"t": time.time(), "model": M.KEY,
                                        "data": {k: copy.deepcopy(cfg[k]) for k in PRESET_KEYS}}
                cfg["preset"] = {"name": name, "dirty": False}
                dirty = False
            elif op == "preset_load":
                p = cfg["presets"][str(c["name"])]
                if p.get("model", "18i20") != M.KEY:
                    raise ValueError(f"This preset is for the Scarlett {p.get('model', '18i20')}, "
                                     f"not the {M.NAME}")
                keep = {k: cfg["monitor"][k] for k in ("hw_control", "level")}  # never jump the speaker level
                merge_cfg(cfg, {k: copy.deepcopy(v) for k, v in p["data"].items() if k in PRESET_KEYS})
                cfg["monitor"].update(keep)
                cfg["monitor"].update(dim=False, mute=False, mono=False)
                cfg["talkback"]["on"] = False
                cfg["preset"] = {"name": str(c["name"]), "dirty": False}
                dirty = False
            elif op == "preset_rename":
                old, new = str(c["name"]), str(c["new"]).strip()[:40]
                if not new or new in cfg["presets"]:
                    raise ValueError("Invalid or existing name")
                cfg["presets"][new] = cfg["presets"].pop(old)
                if cfg["preset"]["name"] == old:
                    cfg["preset"]["name"] = new
                dirty = False
            elif op == "preset_delete":
                cfg["presets"].pop(str(c["name"]), None)
                if cfg["preset"]["name"] == str(c["name"]):
                    cfg["preset"] = {"name": None, "dirty": False}
                dirty = False
            elif op == "preset_import":             # {name, data}
                name = str(c["name"]).strip()[:40] or "Import"
                data = c["data"]
                if not isinstance(data, dict) or "mixes" not in data:
                    raise ValueError("Not a preset file")
                base, n = name, 2
                while name in cfg["presets"]:
                    name, n = f"{base} ({n})", n + 1
                cfg["presets"][name] = {"t": time.time(), "model": str(c.get("model") or M.KEY),
                                        "data": {k: data[k] for k in PRESET_KEYS if k in data}}
                dirty = False
            elif op == "import_mixcontrol":         # MixControl's last state as a preset
                imp = import_mixcontrol_preset(MIXCONTROL_PRESET) if M.KEY == "18i20" else None
                if not imp:
                    raise ValueError("Scarlett MixControl preset not found")
                data = {k: copy.deepcopy(cfg[k]) for k in PRESET_KEYS}
                merge_cfg(data, imp)
                cfg["presets"]["MixControl (last state)"] = {"t": time.time(), "model": M.KEY, "data": data}
                dirty = False
            elif op == "save_to_hardware":
                self._hw(lambda d: d.ctl_write(0x3C, 0x005A, b"\xa5", request=0x03))
                return {"ok": True}
            else:
                raise ValueError(f"unknown op {op!r}")
            self._changed(dirty)
            self._apply_safe()
            return {"ok": True, "rev": self.rev}

    def restore(self, new):
        """Replace all settings and presets with a backup (keeps the version, re-sends everything)."""
        keys = [k for k in self.cfg if k != "version" and k in new]
        with self.lock:
            fresh = default_config()
            merge_cfg(fresh, {k: copy.deepcopy(new[k]) for k in keys})
            for ch in fresh["channels"]:
                ch["pfl"] = False
            fresh["preset"]["dirty"] = False
            self.cfg.clear()
            self.cfg.update(fresh)
            self.hw_mux = {}
            self.hw_mon = {}
            self._changed(dirty=False)
            self._apply_safe()

    # ------------------------------------------------------------ model -> hardware
    def _main_mixes(self):
        """Stereo mixes heard on the main monitor outputs (Output 1-2, and 3-4 when switching)."""
        outs = self.cfg["routing"]["outputs"]
        res = set()
        for b in (0, 1):
            if M.MIX <= outs[b] < M.OFF:
                res.add((outs[b] - M.MIX) // 2)
        return res

    def compute_gains(self):
        cfg = self.cfg
        mon, tb = cfg["monitor"], cfg["talkback"]
        main = self._main_mixes()
        pfl = any(c.get("pfl") for c in cfg["channels"])
        g = [[GAIN_MIN] * M.N_MIXES for _ in range(M.N_MIX_IN)]
        for k, mix in enumerate(cfg["mixes"]):
            any_solo = any(s["solo"] for s in mix["strips"])
            master = mix["master"]
            talk = tb["on"] and k in tb["mixes"]
            if talk:
                master += tb["dim_others_db"]
            lin = [[0.0, 0.0] for _ in range(M.N_MIX_IN)]
            if not mix["mute"] and master > GAIN_MIN:
                for ch in range(M.N_MIX_IN):
                    base = ch & ~1
                    st = mix["strips"][ch]
                    if st["mute"] or (any_solo and not st["solo"]) or st["gain"] <= GAIN_MIN:
                        continue
                    level = db_to_lin(st["gain"] + master)
                    if cfg["channels"][base]["link"]:
                        bal = mix["strips"][base]["pan"]          # balance lives on the left channel
                        side = ch - base
                        lin[ch][side] = level * (min(1.0, 1 - bal) if side == 0 else min(1.0, 1 + bal))
                    else:
                        p = st["pan"]                             # 0 dB centre, like MixControl
                        lin[ch][0] = level * min(1.0, 1 - p)
                        lin[ch][1] = level * min(1.0, 1 + p)
            if talk:
                lvl = db_to_lin(tb["level"])
                lin[tb["channel"]] = [lvl, lvl]
            if k in main and pfl:
                # PFL: the main monitor hears only the PFL channels, pre-fader at unity (ignores fader/mute/solo)
                lin = [[0.0, 0.0] for _ in range(M.N_MIX_IN)]
                for ch in range(M.N_MIX_IN):
                    base = ch & ~1
                    if cfg["channels"][base]["link"]:
                        if cfg["channels"][base].get("pfl"):
                            lin[ch][ch - base] = 1.0
                    elif cfg["channels"][ch].get("pfl"):
                        lin[ch] = [1.0, 1.0]
            if k in main and mon["mono"]:
                for ch in range(M.N_MIX_IN):
                    a = (lin[ch][0] + lin[ch][1]) / 2
                    lin[ch] = [a, a]
            for ch in range(M.N_MIX_IN):
                g[ch][2 * k] = clamp(lin_to_db(lin[ch][0]), GAIN_MIN, GAIN_MAX)
                g[ch][2 * k + 1] = clamp(lin_to_db(lin[ch][1]), GAIN_MIN, GAIN_MAX)
        return g

    def effective_outputs(self):
        cfg = self.cfg
        mon = cfg["monitor"]
        return list(cfg["routing"]["outputs"])   # speaker sets use hardware output mutes, not routing

    def speaker_set_mutes(self):
        """Pairs muted by speaker switching: every pair used by some set but not by the active one."""
        mon = self.cfg["monitor"]
        if not mon["speaker_switching"] or not mon["speaker_sets"]:
            return set()
        used = {p for st in mon["speaker_sets"] for p in st["pairs"]}
        active = set(mon["speaker_sets"][min(mon["speaker_set"], len(mon["speaker_sets"]) - 1)]["pairs"])
        return used - active

    def compute_mux(self):
        r = self.cfg["routing"]
        mux = {}
        for i, s in enumerate(r["mix_in"]):
            mux[(0x32, 0x0600 | i)] = s
        for i, s in enumerate(self.effective_outputs()):
            mux[(0x33, i)] = s
        for i, s in enumerate(r["capture"]):
            mux[(0x34, i)] = s
        return mux

    def hw_monitor(self):
        """Front-panel monitor section (knob, Dim/Mute LEDs, masks): verified on the 18i20, experimental elsewhere."""
        return M.HW_MONITOR or bool(self.cfg["prefs"].get("hw_monitor_exp"))

    @staticmethod
    def _raw(db):
        return -0x8000 if db <= GAIN_MIN else int(round(db * 256))

    def compute_monitor_hw(self):
        """Monitor section registers, written exactly like Scarlett MixControl does.

        0x0a/0x01nn  output mute (bus 1..10): own output mute, or L/R mute of a monitor output
        0x3c/0x000b, 0x000c  masks of outputs affected by the monitor section (Dim / Mute)
        0x3c/0x000a  mask of outputs following the front-panel knob (0 = software level)
        0x0a/0x02nn  software level: monitor outputs get `level` in SW mode, other outputs 0 dB
        0x3c/0x0005  hardware Mute (front-panel LED), 0x3c/0x0006 hardware Dim (LED)
        """
        mon = self.cfg["monitor"]
        n = M.N_ANALOG_OUT
        ctl = [bool(x) for x in mon["controlled"]][:n]
        hw = self.hw_monitor()
        # without the hardware section, Mute and Dim are done here: output mutes and a lower software level
        sw_mute = not hw and mon["mute"]
        sw_dim = mon["dim_db"] if (not hw and mon["dim"]) else 0.0
        mutes = {}
        spk = self.speaker_set_mutes()
        for b in range(n):
            side = mon["l_mute"] if b % 2 == 0 else mon["r_mute"]
            mutes[b + 1] = 1 if mon["out_mute"][b] or (b // 2) in spk or (ctl[b] and (side or sw_mute)) else 0
        mask_ctl = sum(1 << b for b in range(n) if ctl[b])
        vols = {}
        for b in range(n):
            if not ctl[b]:
                vols[b + 1] = 0
            elif not (hw and mon["hw_control"]):
                vols[b + 1] = self._raw(max(GAIN_MIN, mon["level"] + sw_dim) if mon["level"] > GAIN_MIN else GAIN_MIN)
        res = {"mutes": mutes, "vols": vols, "hw": hw}
        if hw:
            res.update(mask_bc=mask_ctl, mask_a=mask_ctl if mon["hw_control"] else 0,
                       regs={0x0005: int(mon["mute"]), 0x0006: int(mon["dim"])})
        return res

    def _to_software(self, mon):
        """Knob -> software level: start from where the knob is (no jump) and rewrite all levels."""
        kd = self.info.get("knob_db")
        if kd is not None:
            mon["level"] = clamp(round(kd * 2) / 2, GAIN_MIN, 0.0)
        for b in range(1, M.N_ANALOG_OUT + 1):
            self.hw_mon.pop(("vol", b), None)
        mon["hw_control"] = False

    def _knob_handoff(self):
        """Software -> knob without the "pickup" gap.

        The front-panel status (0x3c/0x0004) holds two bytes: the level currently applied and the knob
        position; the firmware gives control to the knob only when they meet. While still in software
        mode, find which byte follows our level, then steer the level until it equals the knob byte.
        """
        mon = self.cfg["monitor"]
        buses = [b + 1 for b in range(M.N_ANALOG_OUT) if mon["controlled"][b]]
        if not buses or self.dev is None:
            return False

        def run(d):
            def setlvl(db):
                raw = self._raw(db)
                for bus in buses:
                    d.ctl_write(0x0A, 0x0200 | bus, struct.pack("<h", raw))
                    self.hw_mon[("vol", bus)] = raw

            def status():
                time.sleep(0.07)
                p = d.ctl_read(0x3C, 0x0004, 4, request=0x03)
                return p[0], p[1]

            # status bytes 0-1 = knob position as attenuation, big-endian, 1/256 dB (e.g. 20,154 = -20.6 dB)
            s0 = status()
            target = knob_db(s0)
            setlvl(target)                      # still in software mode: level := knob -> instant takeover
            self.handoff_log = {"status": s0, "level": target}
            print(f"knob handoff: level set to the knob position {target:.2f} dB")
            return True
            p1 = clamp(mon["level"], -90.0, -12.0)
            p2 = p1 - 6.0
            setlvl(p1)
            s1 = status()
            setlvl(p2)
            s2 = status()
            moved = [s2[i] - s1[i] for i in (0, 1)]
            self.handoff_log = {"s0": s0, "s1": s1, "s2": s2, "p1": p1, "p2": p2}
            if (moved[0] == 0) == (moved[1] == 0):
                print(f"knob handoff: status did not follow the level ({s0} {s1} -> {s2}), skipped")
                setlvl(mon["level"])
                return False
            ai = 0 if moved[0] else 1
            k = moved[ai] / (p2 - p1)                       # status units per dB
            cur = s2
            target = p2 + (cur[1 - ai] - cur[ai]) / k
            for _ in range(10):
                target = clamp(round(target * 2) / 2, -127.5, 0.0)
                setlvl(target)
                cur = status()
                if cur[ai] == cur[1 - ai]:
                    break
                step = (cur[1 - ai] - cur[ai]) / k
                target += step if abs(step) >= 0.5 else (0.5 if step > 0 else -0.5)
            self.handoff_log.update(final=cur, target=target, byte=ai, k=k)
            print(f"knob handoff: level {target:.1f} dB, status {cur}, applied byte {ai}, {k:.2f}/dB")
            return True
        return self._hw(run)

    def _monitor_writes(self):
        h, mh = self.compute_monitor_hw(), self.hw_mon
        w = [("omute", bus, v) for bus, v in h["mutes"].items() if mh.get(("omute", bus)) != v]
        vols = [("vol", bus, v) for bus, v in h["vols"].items() if mh.get(("vol", bus)) != v]
        if not h["hw"]:                     # no front-panel section: output mutes and levels only
            return w + vols
        w += [("mem4", wv, h["mask_bc"]) for wv in (0x000B, 0x000C) if mh.get(("mem4", wv)) != h["mask_bc"]]
        mask_a = [("mem4", 0x000A, h["mask_a"])] if mh.get(("mem4", 0x000A)) != h["mask_a"] else []
        # knob -> software: levels first, then release the knob; software -> knob: knob first
        if self.cfg["monitor"]["hw_control"]:
            w += mask_a + vols
        else:   # MixControl: levels, release the knob, levels again
            w += vols + mask_a + ([("vol", bus, v) for bus, v in h["vols"].items()] if mask_a else [])
        w += [("mem1", wv, v) for wv, v in h["regs"].items() if mh.get(("mem1", wv)) != v]
        return w

    def _apply(self):
        gains = self.compute_gains()
        mux = self.compute_mux()
        writes = self._monitor_writes()
        writes += [("mux", ent, wv, s) for (ent, wv), s in mux.items() if self.hw_mux.get((ent, wv)) != s]
        for ch in range(M.N_MIX_IN):
            for mx in range(M.N_MIXES):
                raw = self._raw(gains[ch][mx])
                if self.hw_gains is None or self.hw_gains[ch][mx] != raw:
                    writes.append(("gain", ch, mx, raw))
        if not writes:
            return

        def do(d):
            for w in writes:
                kind = w[0]
                if kind == "vol":
                    d.ctl_write(0x0A, 0x0200 | w[1], struct.pack("<h", w[2]))
                elif kind == "omute":
                    d.ctl_write(0x0A, 0x0100 | w[1], struct.pack("<H", w[2]))
                elif kind == "mem4":
                    d.ctl_write(0x3C, w[1], struct.pack("<I", w[2]), request=0x03)
                elif kind == "mem1":
                    d.ctl_write(0x3C, w[1], bytes([w[2]]), request=0x03)
                if kind in ("vol", "omute", "mem4", "mem1"):
                    self.hw_mon[(kind, w[1])] = w[2]
                elif kind == "mux":
                    _, ent, wv, s = w
                    d.ctl_write(ent, wv, struct.pack("<H", s))
                    self.hw_mux[(ent, wv)] = s
                else:
                    _, ch, mx, raw = w
                    d.ctl_write(0x3C, 0x0100 | M.matrix_node(ch, mx), struct.pack("<h", raw))
                    self.hw_gains[ch][mx] = raw
        self._hw(do)

    def _apply_safe(self):
        try:
            self._apply()
            if self.info["pending"]:
                self.info["pending"] = False
                self._emit("info", self.info)
        except Exception as e:
            # device offline: config is kept and pushed on reconnect
            if not self.info["pending"]:
                self.info.update(pending=True, error=str(e))
                self._emit("info", self.info)

    # ------------------------------------------------------------ hardware -> model
    def _adopt_hw_matrix(self, raw):
        """The device runs a different mixer than our config (e.g. MixControl was used): adopt it."""
        cfg = self.cfg
        for k, mix in enumerate(cfg["mixes"]):
            master = mix["master"] if mix["master"] > GAIN_MIN else 0.0
            mix["master"], mix["mute"] = master, False
            for ch in range(M.N_MIX_IN):
                st = mix["strips"][ch]
                l = raw[ch][2 * k] / 256.0 if raw[ch][2 * k] != -0x8000 else GAIN_MIN
                r = raw[ch][2 * k + 1] / 256.0 if raw[ch][2 * k + 1] != -0x8000 else GAIN_MIN
                st["mute"] = st["solo"] = False
                base = ch & ~1
                if cfg["channels"][base]["link"]:
                    side = ch - base
                    own = l if side == 0 else r
                    st["gain"] = GAIN_MIN if own <= GAIN_MIN else clamp(own - master, GAIN_MIN, GAIN_MAX)
                    continue
                top = max(l, r)
                if top <= GAIN_MIN:
                    st["gain"] = GAIN_MIN
                    continue
                st["gain"] = clamp(top - master, GAIN_MIN, GAIN_MAX)
                ll, rl = db_to_lin(l), db_to_lin(r)
                st["pan"] = round((1 - ll / rl) if rl >= ll else -(1 - rl / ll), 3)
        cfg["monitor"].update(dim=False, mute=False, mono=False)
        cfg["talkback"]["on"] = False

    def _output_meters(self, m):
        """The Gen 1 has no output meters: an output shows the level of the source routed to it."""
        res = []
        hm = self.compute_monitor_hw()["mutes"]
        for b, s in enumerate(self.effective_outputs()):
            if b < M.N_ANALOG_OUT and hm[b + 1] or s == M.OFF:
                res.append(-120.0)
            elif M.ANALOG <= s < M.MIX:
                res.append(m["inputs"][s - M.ANALOG])
            elif M.PCM <= s < M.ANALOG:
                res.append(m["daw"][s - M.PCM])
            elif M.MIX <= s < M.OFF:
                res.append(m["mixes"][s - M.MIX])
            else:
                res.append(-120.0)
        return res

    def _sync_panel(self, panel):
        """Front-panel status 0x3c/0x0004: byte 2 = Mute, byte 3 = Dim (LED state)."""
        if len(panel) < 4:
            return
        knob = [panel[0], panel[1]]
        if knob != self.info.get("knob"):
            self.info["knob"] = knob
            self.info["knob_db"] = round(knob_db(knob), 2)
            self._emit("info", self.info)
        if time.monotonic() - self.last_panel_write < 1.0:
            return
        mute, dim = bool(panel[2] & 1), bool(panel[3] & 1)
        with self.lock:
            mon = self.cfg["monitor"]
            if (mute, dim) == (mon["mute"], mon["dim"]):
                return
            mon["mute"], mon["dim"] = mute, dim
            self.hw_mon[("mem1", 0x0005)], self.hw_mon[("mem1", 0x0006)] = int(mute), int(dim)
            self._changed(dirty=False)

    # ------------------------------------------------------------ device thread
    def _hw(self, fn):
        with self.dev_lock:
            if self.dev is None:
                raise RuntimeError("device not connected")
            return fn(self.dev)

    def _connect(self):
        d = self.device_factory()
        pid = d.product_id() if hasattr(d, "product_id") else M.PID
        if pid != M.PID:
            other = M.model_for_pid(pid)
            d.close()
            raise RuntimeError(f"a Scarlett {other or hex(pid)} is connected; restart Scarlett ReMix to switch "
                               f"from the {M.NAME}")
        info = {"connected": True, "error": None, "pending": False}
        try:
            info["sample_rate"] = d.sample_rate()
            info["sync"] = d.sync_locked()
            info["clock"] = {1: "Internal", 2: "S/PDIF", 3: "ADAT"}.get(d.clock_source(), "?")
        except Exception as e:
            info["error"] = str(e)
        raw = [[struct.unpack("<h", d.ctl_read(0x3C, 0x0100 | M.matrix_node(ch, mx), 2))[0]
                for mx in range(M.N_MIXES)] for ch in range(M.N_MIX_IN)]
        with self.lock:
            with self.dev_lock:
                self.dev = d
            self.hw_gains = raw
            self.hw_mux = {}
            self.hw_mon = {}
            want = [[self._raw(v) for v in row] for row in self.compute_gains()]
            # adopt only real differences (someone else changed the mixer), not rounding of pan/gain (< 0.1 dB)
            if any(abs(w - r) > 26 for wr, rr in zip(want, raw) for w, r in zip(wr, rr)):
                print("device mixer differs from saved state -> adopting device mixer")
                self._adopt_hw_matrix(raw)
                self._changed(dirty=True)
            self.info.update(info)
            self._apply()       # pushes routing (same as MixControl does on start)
        self._emit("info", self.info)

    def _device_loop(self):
        last_info = last_panel = 0
        while True:
            try:
                if self.dev is None:
                    self._connect()
                t0 = time.monotonic()
                with self.listeners_lock:
                    active = bool(self.listeners) or self.need_meters
                if active:
                    with self.dev_lock:
                        d = self.dev
                        ins = d.ctl_read(0x3C, 0x0000, 2 * M.N_INPUTS, request=0x03)
                        mixes = d.ctl_read(0x3C, 0x0001, 2 * M.N_MIXES, request=0x03)
                        outs = d.ctl_read(0x3C, 0x0003, 2 * M.N_PCM_PLAY, request=0x03)
                    m = {   # block 0 = physical inputs, 1 = mixes, 3 = DAW playback (ASIO included)
                        "inputs": [meter_db(v) for v in struct.unpack(f"<{len(ins) // 2}H", ins)],
                        "mixes": [meter_db(v) for v in struct.unpack(f"<{len(mixes) // 2}H", mixes)],
                        "daw": [meter_db(v) for v in struct.unpack(f"<{len(outs) // 2}H", outs)],
                    }
                    m["outputs"] = self._output_meters(m)
                    self.meters = m
                    self._emit("meters", self.meters, droppable=True)
                now = time.monotonic()
                if self.hw_monitor() and now - last_panel > (0.12 if self.fast_panel else 0.15 if active else 0.5):   # knob / Dim / Mute (MixControl polls it too)
                    last_panel = now
                    with self.dev_lock:
                        panel = self.dev.ctl_read(0x3C, 0x0004, 4, request=0x03)
                    self._sync_panel(panel)
                if now - last_info > 1.0:
                    last_info = now
                    with self.dev_lock:
                        sync, sr = self.dev.sync_locked(), self.dev.sample_rate()
                    if (sync, sr) != (self.info.get("sync"), self.info.get("sample_rate")):
                        self.info.update(sync=sync, sample_rate=sr)
                        self._emit("info", self.info)
                time.sleep(max(0.005, 1 / METER_HZ - (time.monotonic() - t0)) if active else 0.25)
            except Exception as e:
                if str(e) != self.info.get("error"):
                    print("device error:", e)
                with self.dev_lock:
                    try:
                        if self.dev:
                            self.dev.close()
                    except Exception:
                        pass
                    self.dev = None
                self.info.update(connected=False, error=str(e))
                self._emit("info", self.info)
                time.sleep(5)


def merge_cfg(cfg, new):
    """Overlay saved/imported settings; flat dicts are merged so older files keep new defaults."""
    for k, v in new.items():
        if k not in cfg:
            continue
        if k in ("monitor", "talkback", "prefs", "controls", "watcher", "ha") and isinstance(v, dict):
            cfg[k].update(v)
        else:
            cfg[k] = v


def model_description():
    def grp(include_mixes):
        out = []
        for g, vs in M.source_groups(include_mixes):
            out.append({"group": g, "items": [{"v": v, "name": M.source_name(v)} for v in vs]})
        return out
    return {
        **M.describe(),
        "outputs": M.OUTPUTS, "off": M.OFF, "mix_base": M.MIX,
        "sources": grp(True), "inputs": grp(False),
        "n_mix_in": M.N_MIX_IN, "n_capture": M.N_CAPTURE, "hw_monitor_verified": M.HW_MONITOR,
        "ranges": {"pcm": [M.PCM, M.ANALOG], "analog": [M.ANALOG, M.SPDIF], "spdif": [M.SPDIF, M.ADAT],
                   "adat": [M.ADAT, M.MIX], "mix": [M.MIX, M.OFF]},
    }


# ------------------------------------------------------------ MixControl preset import
def import_mixcontrol_preset(path):
    """Routing + mixer from a Scarlett MixControl .18i20 snapshot (18i20 only)."""
    if M.KEY != "18i20":
        return None
    import xml.etree.ElementTree as ET
    try:
        root = ET.parse(path).getroot()
    except Exception:
        return None
    # xp: "srcType srcIdx dstType dstIdx"; types: 0 analogue, 1 adat, 2 spdif, 3 daw, 5 mix, 6 off
    base = {0: M.ANALOG, 1: M.ADAT, 2: M.SPDIF, 3: M.PCM, 5: M.MIX}

    def src(t, i):
        return base[t] + i if t in base else M.OFF

    d = M.default_state()
    routing = {"mix_in": list(d["mix_in"]), "capture": list(d["capture"]), "outputs": list(d["outputs"])}
    for xp in root.iter("xp"):
        st, si, dt, di = (int(x) for x in xp.text.split())
        s = src(st, si)
        if dt == 0 and di < 10:
            routing["outputs"][di] = s
        elif dt == 2 and di < 2:
            routing["outputs"][10 + di] = s
        elif dt == 1 and di < 8:
            routing["outputs"][12 + di] = s
        elif dt == 3 and di < 18:
            routing["capture"][di] = s
        elif dt == 5 and di < 18:
            routing["mix_in"][di] = s
    cfg = default_config()
    for mix in root.iter("mix"):
        m = int(mix.get("m"))
        if m % 2 or m // 2 >= n_stereo():
            continue
        k = m // 2
        g = float(mix.get("gain") or 1)
        cfg["mixes"][k]["master"] = clamp(lin_to_db(g), GAIN_MIN, GAIN_MAX) if g > 0 else GAIN_MIN
        cfg["mixes"][k]["mute"] = mix.get("mute") == "1"
        for ch in mix.iter("chan"):
            c = int(ch.get("c"))
            if c >= M.N_MIX_IN:
                continue
            gl = float(ch.get("g") or 0)
            st = cfg["mixes"][k]["strips"][c]
            st["gain"] = clamp(lin_to_db(gl), GAIN_MIN, GAIN_MAX) if gl > 0 else GAIN_MIN
            st["pan"] = clamp(float(ch.get("p") or 0.5) * 2 - 1, -1, 1)
            st["mute"] = ch.get("m") == "1"
            st["solo"] = ch.get("s") == "1"
    out = {"routing": routing, "mixes": cfg["mixes"]}
    # Monitor section: <hwc> knob on/off, <monset> per analogue output (1 = follows monitor), <gain> software level
    mon = root.find(".//USB18i20Monitor")
    if mon is not None:
        try:
            monset = [int(x) for x in (mon.findtext("monset") or "").split()][:10]
            out["monitor"] = {
                "hw_control": (mon.findtext("hwc") or "1").strip() == "1",
                "level": clamp(float(mon.find("gain").text), GAIN_MIN, 0.0),
                "controlled": [v == 1 for v in monset] + [False] * (10 - len(monset)),
                "out_mute": [v == -1 for v in monset] + [False] * (10 - len(monset)),   # -1 = output muted
            }
        except Exception:
            pass
    return out
