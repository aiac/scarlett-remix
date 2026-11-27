"""Home Assistant over MQTT (discovery, availability, two-way control).

Entities (device "Scarlett 18i20"):
  binary_sensor  audio_on (sound, with OFF delay like SoundWatcher), audio_signal (instant), connected, clock_sync
  sensor         sample_rate, audio_level (optional)
  number         monitor_level (dB; switches the monitor to software control), mix_X_master (optional)
  select         volume_control (Knob / Software), preset, speaker_set
  switch         mute, dim, l_mute, r_mute, mono, talkback, speaker_switching,
                 watcher (monitoring on/off), mix_X_mute (optional), out_N_mute (optional)
  button         watcher_on, watcher_off, save_to_device, targetN_on / targetN_off
Command topics: <base>/<key>/set
"""
import device_model as M
import json
import queue
import socket
import threading
import time

DEFAULTS = {"mqtt_enabled": False, "host": "", "port": 1883, "username": "", "password": "",
            "device_name": M.NAME, "base": "scarlettremix", "prefix": "homeassistant",
            "expose_mixes": True, "expose_outputs": True, "expose_level": True}
def out_pairs():
    """Analogue output pairs of the connected model (names as in the panel)."""
    return [p["name"] for p in M.PAIRS if p["kind"] == "analogue"]


def fill_defaults(cfg):
    h = cfg.setdefault("ha", {})
    for k, v in DEFAULTS.items():
        h.setdefault(k, v)
    return h


class HaBridge:
    def __init__(self, engine, watcher, log=print):
        self.engine, self.watcher, self.log = engine, watcher, log
        self.client = None
        self.q = queue.Queue()
        self.last = {}                 # key -> last published state
        self.preset_opts = None
        self.uid = ("sc18i20_" + socket.gethostname()).lower().replace(" ", "_").replace("-", "_")
        engine.subscribe(self.q)
        watcher.listeners.append(lambda: self.q.put(("watcher", None)))
        threading.Thread(target=self._loop, daemon=True).start()
        self.restart()

    @property
    def cfg(self):
        return fill_defaults(self.engine.cfg)

    def status(self):
        c = self.client
        return {"ha_rt": {"connected": bool(c and c.connected), "error": c.error if c else None, "uid": self.uid}}

    # ------------------------------------------------------------ lifecycle
    def restart(self):
        if self.client:
            try:
                self.client.publish(f"{self.cfg['base']}/status", "offline", retain=True)
            except Exception:
                pass
            self.client.stop()
            self.client = None
        c = self.cfg
        if not (c["mqtt_enabled"] and c["host"]):
            return
        import mqtt_client
        self.last = {}
        self.preset_opts = None
        self.client = mqtt_client.MqttClient(
            c["host"], c["port"], client_id=f"{self.uid}_{int(time.time()) % 100000}",
            username=c["username"], password=c["password"],
            will=(f"{c['base']}/status", "offline", True),
            on_message=self._on_message, on_connect=lambda: self.q.put(("connect", None)), log=self.log)
        self.client.subscribe(f"{c['base']}/+/set")

    def stop(self):
        if self.client:
            self.client.publish(f"{self.cfg['base']}/status", "offline", retain=True)
            time.sleep(0.2)
            self.client.stop()

    # ------------------------------------------------------------ entity model
    def _entities(self):
        cfg = self.engine.cfg
        e = [
            ("binary_sensor", "audio_on", "Audio", {"device_class": "sound", "icon": "mdi:speaker"}),
            ("binary_sensor", "audio_signal", "Audio signal", {"device_class": "sound", "entity_category": "diagnostic"}),
            ("binary_sensor", "connected", "Interface connected", {"device_class": "connectivity", "entity_category": "diagnostic"}),
            ("binary_sensor", "clock_sync", "Clock locked", {"entity_category": "diagnostic", "icon": "mdi:sine-wave"}),
            ("sensor", "monitor_volume", "Monitor volume", {"unit_of_measurement": "dB", "icon": "mdi:volume-high",
                                                             "state_class": "measurement"}),
            ("sensor", "sample_rate", "Sample rate", {"unit_of_measurement": "Hz", "entity_category": "diagnostic", "icon": "mdi:waveform"}),
            ("number", "monitor_level", "Monitor level", {"min": -80, "max": 0, "step": 0.5, "unit_of_measurement": "dB", "mode": "slider", "icon": "mdi:volume-high"}),
            ("select", "volume_control", "Volume control", {"options": ["Knob", "Software"], "icon": "mdi:knob"}),
            ("switch", "mute", "Mute", {"icon": "mdi:volume-off"}),
            ("switch", "dim", "Dim", {"icon": "mdi:volume-low"}),
            ("switch", "l_mute", "Left mute", {"icon": "mdi:speaker"}),
            ("switch", "r_mute", "Right mute", {"icon": "mdi:speaker"}),
            ("switch", "mono", "Mono", {"icon": "mdi:circle-outline"}),
            ("switch", "talkback", "Talkback", {"icon": "mdi:microphone-message"}),
            ("select", "speaker_set", "Speakers", {"options": self._set_options(), "icon": "mdi:speaker-multiple"}),
            ("switch", "speaker_switching", "Speaker switching", {"entity_category": "config", "icon": "mdi:swap-horizontal"}),
            ("switch", "watcher", "Audio detection", {"entity_category": "config", "icon": "mdi:ear-hearing"}),
            ("button", "watcher_on", "Turn ON", {"icon": "mdi:power-plug"}),
            ("button", "watcher_off", "Turn OFF", {"icon": "mdi:power-plug-off"}),
            ("button", "save_to_device", "Save to device", {"entity_category": "config", "icon": "mdi:content-save"}),
            ("select", "preset", "Preset", {"options": self._preset_options(), "icon": "mdi:playlist-music"}),
        ]
        if cfg["watcher"].get("active", True):
            e += [("switch", "watcher", "Audio detection", {"entity_category": "config", "icon": "mdi:ear-hearing"}),
                  ("button", "watcher_on", "Turn ON", {"icon": "mdi:power-plug"}),
                  ("button", "watcher_off", "Turn OFF", {"icon": "mdi:power-plug-off"})]
            for i, t in enumerate(cfg["watcher"]["targets"]):
                e.append(("button", f"target{i}_on", f"{t['name']} ON", {"icon": "mdi:power-plug"}))
                e.append(("button", f"target{i}_off", f"{t['name']} OFF", {"icon": "mdi:power-plug-off"}))
        if self.cfg["expose_level"]:
            e.append(("sensor", "audio_level", "Audio level", {"unit_of_measurement": "%", "state_class": "measurement", "icon": "mdi:equalizer"}))
        if self.cfg["expose_mixes"]:
            for k, mix in enumerate(cfg["mixes"]):
                e.append(("number", f"mix{k}_master", f"{mix['name']} master", {"min": -60, "max": 6, "step": 0.5, "unit_of_measurement": "dB", "mode": "slider", "icon": "mdi:tune-vertical"}))
                e.append(("switch", f"mix{k}_mute", f"{mix['name']} mute", {"icon": "mdi:volume-mute"}))
        if self.cfg["expose_outputs"]:
            for p, name in enumerate(out_pairs()):
                e.append(("switch", f"out{p}_mute", f"{name} mute", {"icon": "mdi:volume-mute"}))
        return e

    def _preset_options(self):
        return ["—"] + sorted(self.engine.cfg["presets"].keys())

    def _set_options(self):
        return [st["name"] for st in self.engine.cfg["monitor"]["speaker_sets"]] or ["Main"]

    def _signature(self):
        c = self.engine.cfg
        return (tuple(self._preset_options()), tuple(self._set_options()),
                tuple(t["name"] for t in c["watcher"]["targets"]), tuple(m["name"] for m in c["mixes"]),
                self.cfg["expose_mixes"], self.cfg["expose_outputs"], self.cfg["expose_level"],
                c["watcher"].get("active", True))

    def _states(self):
        cfg, info, mon, w = self.engine.cfg, self.engine.info, self.engine.cfg["monitor"], self.watcher
        on = lambda b: "ON" if b else "OFF"
        s = {
            "audio_on": on(w.on_state), "audio_signal": on(w.playing),
            "connected": on(info.get("connected")), "clock_sync": on(info.get("sync")),
            "sample_rate": str(info.get("sample_rate") or ""),
            "monitor_volume": str(info.get("knob_db", "") if mon["hw_control"] else mon["level"]),
            "monitor_level": str(max(-80.0, mon["level"])),
            "volume_control": "Knob" if mon["hw_control"] else "Software",
            "mute": on(mon["mute"]), "dim": on(mon["dim"]), "l_mute": on(mon["l_mute"]), "r_mute": on(mon["r_mute"]),
            "mono": on(mon["mono"]), "talkback": on(cfg["talkback"]["on"]),
            "speaker_set": self._set_options()[min(mon["speaker_set"], len(self._set_options()) - 1)],
            "speaker_switching": on(mon["speaker_switching"]), "watcher": on(w.cfg["enabled"]),
            "preset": cfg["preset"]["name"] if cfg["preset"]["name"] in cfg["presets"] else "—",
        }
        if self.cfg["expose_level"]:
            s["audio_level"] = str(round(w.level))
        if self.cfg["expose_mixes"]:
            for k, mix in enumerate(cfg["mixes"]):
                s[f"mix{k}_master"] = str(max(-60.0, mix["master"]))
                s[f"mix{k}_mute"] = on(mix["mute"])
        if self.cfg["expose_outputs"]:
            for p in range(len(out_pairs())):
                s[f"out{p}_mute"] = on(mon["out_mute"][2 * p] and mon["out_mute"][2 * p + 1])
        return s

    def _device(self):
        return {"identifiers": [self.uid], "name": self.cfg["device_name"], "manufacturer": "Focusrite (Scarlett ReMix)",
                "model": f"{M.NAME} 1st Gen", "sw_version": "Scarlett ReMix 1.0"}

    def _publish_discovery(self):
        c = self.cfg
        base, pre = c["base"], c["prefix"]
        for comp, key, name, extra in self._entities():
            conf = {"name": name, "unique_id": f"{self.uid}_{key}", "object_id": f"scarlett_{key}",
                    "availability_topic": f"{base}/status", "device": self._device()}
            if comp != "button":
                conf["state_topic"] = f"{base}/{key}/state"
            if comp in ("number", "select", "switch", "button"):
                conf["command_topic"] = f"{base}/{key}/set"
            if comp == "button":
                conf["payload_press"] = "PRESS"
            conf.update(extra)
            self.client.publish(f"{pre}/{comp}/{self.uid}/{key}/config", json.dumps(conf), retain=True)
        # optional entities that are switched off: an empty retained config removes them from HA
        live = {(comp, key) for comp, key, _, _ in self._entities()}
        cfg = self.engine.cfg
        optional = [("switch", "watcher"), ("button", "watcher_on"), ("button", "watcher_off"), ("sensor", "audio_level")]
        optional += [("button", f"target{i}_{s}") for i in range(len(cfg["watcher"]["targets"])) for s in ("on", "off")]
        optional += [(comp, f"mix{k}_{s}") for k in range(len(cfg["mixes"])) for comp, s in (("number", "master"), ("switch", "mute"))]
        optional += [("switch", f"out{p}_mute") for p in range(5)]   # the 18i20 has the most pairs
        for comp, key in optional:
            if (comp, key) not in live:
                self.client.publish(f"{pre}/{comp}/{self.uid}/{key}/config", "", retain=True)
        self.preset_opts = self._signature()

    def _publish_states(self, force=False):
        for k, v in self._states().items():
            if force or self.last.get(k) != v:
                self.last[k] = v
                self.client.publish(f"{self.cfg['base']}/{k}/state", v, retain=True)

    def _loop(self):
        last_level = 0
        while True:
            try:
                kind, _ = self.q.get(timeout=2)
            except queue.Empty:
                kind = "tick"
            if kind == "meters":
                continue
            cl = self.client
            if not (cl and cl.connected):
                continue
            try:
                if kind == "connect":
                    self._publish_discovery()
                    cl.publish(f"{self.cfg['base']}/status", "online", retain=True)
                    self._publish_states(force=True)
                    continue
                if self.preset_opts != self._signature():
                    self._publish_discovery()       # preset list or mix names changed
                st = self._states()
                if self.cfg["expose_level"] and time.monotonic() - last_level < 2:
                    st.pop("audio_level", None)      # level sensor at most every 2 s
                elif self.cfg["expose_level"]:
                    last_level = time.monotonic()
                for k, v in st.items():
                    if self.last.get(k) != v:
                        self.last[k] = v
                        cl.publish(f"{self.cfg['base']}/{k}/state", v, retain=True)
            except Exception as e:
                self.log(f"[HA] publish error: {e}")

    # ------------------------------------------------------------ commands from HA
    def _on_message(self, topic, payload):
        key = topic.split("/")[-2]
        p = payload.strip()
        eng, cfg = self.engine, self.engine.cfg
        on = p.upper() in ("ON", "TRUE", "1")
        mon_fields = {"mute": "mute", "dim": "dim", "l_mute": "l_mute", "r_mute": "r_mute", "mono": "mono",
                      "speaker_switching": "speaker_switching"}
        if key == "monitor_level":
            if cfg["monitor"]["hw_control"]:
                eng.command({"op": "monitor", "field": "hw_control", "value": False})
            eng.command({"op": "monitor", "field": "level", "value": float(p), "takeover": True})
        elif key == "volume_control":
            eng.command({"op": "monitor", "field": "hw_control", "value": p == "Knob"})
        elif key in mon_fields:
            eng.command({"op": "monitor", "field": mon_fields[key], "value": on})
        elif key == "speaker_set":
            names = self._set_options()
            if p in names:
                if not cfg["monitor"]["speaker_switching"]:
                    eng.command({"op": "monitor", "field": "speaker_switching", "value": True})
                eng.command({"op": "monitor", "field": "speaker_set", "value": names.index(p)})
        elif key.startswith("target") and key[-3:] in ("_on", "off"):
            i = int(key[6])
            (self.watcher.turn_on if key.endswith("_on") else self.watcher.turn_off)(i)
        elif key == "talkback":
            eng.command({"op": "talkback", "field": "on", "value": on})
        elif key == "watcher":
            self.watcher.cfg["enabled"] = on
            eng._changed(dirty=False)
            self.q.put(("watcher", None))
        elif key == "watcher_on":
            self.watcher.turn_on()
        elif key == "watcher_off":
            self.watcher.turn_off()
        elif key == "save_to_device":
            eng.command({"op": "save_to_hardware"})
        elif key == "preset" and p in cfg["presets"]:
            eng.command({"op": "preset_load", "name": p})
        elif key.startswith("mix") and key.endswith("_master"):
            eng.command({"op": "mix", "mix": int(key[3]), "field": "master", "value": float(p)})
        elif key.startswith("mix") and key.endswith("_mute"):
            eng.command({"op": "mix", "mix": int(key[3]), "field": "mute", "value": on})
        elif key.startswith("out") and key.endswith("_mute"):
            pr = int(key[3])
            for b in (2 * pr, 2 * pr + 1):
                eng.command({"op": "monitor", "field": "out_mute", "bus": b, "value": on})
