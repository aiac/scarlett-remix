"""Scarlett ReMix web control server.

    python server.py            # real device through the Focusrite driver
    python server.py --sim      # simulated device (UI development)
    python server.py --port 8018

Serves the web UI on all interfaces so phones/tablets on the same network can connect.
"""
import argparse
import json
import mimetypes
import os
import queue
import socket
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import paths  # noqa: E402
WEB = paths.res("web")

import mixer_engine  # noqa: E402
import device_model  # noqa: E402
import controls as controls_mod  # noqa: E402
import auth as auth_mod  # noqa: E402

engine = None
controls = None
auth = auth_mod.Auth()
VERSION = "1.0.1"
CONTROL_OPS = {"learn", "learn_cancel", "binding_delete", "binding_mode", "controls"}
WATCHER_OPS = {"watcher", "watcher_sources", "watcher_on", "watcher_off", "watcher_test", "watcher_devices", "ha",
               "backup_restore"}
watcher = None
ha = None
WATCHER_NUM = {"threshold": (0, 100, float), "check_ms": (20, 60000, int), "off_delay_ms": (0, 3600000, int),
               "vol_interval_ms": (0, 60000, int)}
WLED_NUM = {"port": (1, 65535, int), "led_count": (1, 490, int), "interval_ms": (0, 5000, int), "mode": (0, 6, int),
            "decay_ms": (50, 500, int), "norm_min": (0, 100, int), "norm_max": (0, 100, int), "falloff_ms": (0, 500, int)}


def watcher_command(c):
    """Watcher (SoundWatcher port) and Home Assistant settings."""
    op = c["op"]
    cfg = engine.cfg
    if op == "backup_restore":
        data = c["data"]
        new = data.get("config", data) if isinstance(data, dict) else None
        if not isinstance(new, dict) or "mixes" not in new or "routing" not in new:
            raise ValueError("Not a Scarlett ReMix backup file")
        engine.restore(new)
        watcher.reconfigure()
        ha.restart()
        controls.open_midi()
        return {"ok": True}
    with engine.lock:
        if op == "watcher":
            w, f, v = cfg["watcher"], c["field"], c["value"]
            if f.startswith("wled."):
                f = f[5:]
                wl = w["wled"]
                if f in WLED_NUM:
                    lo, hi, t = WLED_NUM[f]
                    wl[f] = t(max(lo, min(hi, t(v))))
                elif f in ("enabled",):
                    wl[f] = bool(v)
                elif f in ("host", "color"):
                    wl[f] = str(v).strip()[:100]
                else:
                    raise ValueError("bad field")
            elif f in WATCHER_NUM:
                lo, hi, t = WATCHER_NUM[f]
                w[f] = t(max(lo, min(hi, t(v))))
            elif f in ("active", "enabled", "on_enabled", "off_enabled", "vol_enabled", "startup_on", "exit_off"):
                w[f] = bool(v)
            elif f in ("on_urls", "off_urls"):
                w[f] = [str(u).strip() for u in v if str(u).strip()][:20]
            elif f == "vol_url":
                w[f] = str(v).strip()[:500]
            elif f.startswith("target."):          # target.<i>.<name|on_urls|off_urls|auto>
                _, i, tf = f.split(".")
                t = w["targets"][int(i)]
                if tf in ("on_urls", "off_urls"):
                    t[tf] = [str(u).strip() for u in v if str(u).strip()][:20]
                elif tf == "name":
                    t[tf] = str(v).strip()[:30] or t[tf]
                elif tf == "auto":
                    t[tf] = bool(v)
                else:
                    raise ValueError("bad field")
            else:
                raise ValueError("bad field")
            watcher.reconfigure()
        elif op == "watcher_sources":
            src = []
            for s in c["sources"]:
                if s.get("type") == "wasapi":
                    src.append({"type": "wasapi", "id": str(s["id"]), "name": str(s.get("name", ""))[:100], "flow": s.get("flow", "render")})
                elif s.get("type") == "scarlett" and s.get("meter") in ("in", "daw", "mix"):
                    src.append({"type": "scarlett", "meter": s["meter"], "index": int(s["index"])})
            cfg["watcher"]["sources"] = src
            watcher.reconfigure()
        elif op == "ha":
            h, f, v = cfg["ha"], c["field"], c["value"]
            if f in ("mqtt_enabled", "expose_mixes", "expose_outputs", "expose_level"):
                h[f] = bool(v)
            elif f == "port":
                h[f] = int(max(1, min(65535, int(v))))
            elif f in ("host", "username", "password", "device_name", "base", "prefix"):
                h[f] = str(v).strip()[:120]
            else:
                raise ValueError("bad field")
        engine._changed(dirty=False)
    if op == "ha":
        ha.restart()
    elif op == "watcher_on":
        watcher.turn_on(c.get("target"))
    elif op == "watcher_off":
        watcher.turn_off(c.get("target"))
    elif op == "watcher_test":
        watcher.test_urls(c["kind"], c.get("target", 0))
    elif op == "watcher_devices":
        watcher.refresh_devices()
    return {"ok": True}


def lan_addresses():
    addrs = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addrs.add(info[4][0])
    except OSError:
        pass
    try:  # address of the default route
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        addrs.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return sorted(a for a in addrs if not a.startswith("127."))


class DualStackServer(ThreadingHTTPServer):
    """Listens on IPv6 and IPv4 at once, so "localhost" (::1 first on Windows) answers without a fallback delay."""
    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def make_server(host, port):
    if host in ("0.0.0.0", "", "::"):
        try:
            return DualStackServer(("::", port), Handler)
        except OSError as e:
            if getattr(e, "winerror", None) == 10048 or e.errno in (98, 48):   # port in use: report it
                raise
    return ThreadingHTTPServer((host, port), Handler)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ScarlettReMix/1.0"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        path = url.path
        if path == "/api/auth":
            return self._send(200, {**auth.status(auth.is_local(self)), "ok": auth.allowed(self)})
        if path.startswith("/api/") and not auth.allowed(self):
            return self._send(401, {"error": "login required"})
        if path == "/api/state":
            snap = engine.snapshot()
            snap["urls"] = [f"http://{a}:{self.server.server_address[1]}/" for a in lan_addresses()]
            snap["auth"] = auth.status(auth.is_local(self))
            snap["app"] = {"version": VERSION}
            return self._send(200, snap)
        if path == "/api/events":
            return self._events()
        if path == "/api/backup":
            import time as _t
            cfg = engine.snapshot()["config"]
            body = json.dumps({"format": "scarlettremix-backup-1", "saved": _t.strftime("%Y-%m-%d %H:%M:%S"), "config": cfg}, indent=1)
            fn = urllib.parse.quote(f"scarlettremix-backup-{_t.strftime('%Y%m%d-%H%M')}.json")
            return self._send(200, body, extra={"Content-Disposition": f"attachment; filename*=UTF-8''{fn}"})
        if path == "/api/preset":
            name = urllib.parse.parse_qs(url.query).get("name", [""])[0]
            p = engine.snapshot()["config"]["presets"].get(name)
            if not p:
                return self._send(404, {"error": "no such preset"})
            fn = urllib.parse.quote(name + ".scarlettpreset.json")
            return self._send(200, json.dumps({"name": name, "format": "scarlettremix-1", **p}, indent=1),
                              extra={"Content-Disposition": f"attachment; filename*=UTF-8''{fn}"})
        # static files
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        full = os.path.normpath(os.path.join(WEB, rel))
        if not full.startswith(WEB) or not os.path.isfile(full):
            return self._send(404, "not found", "text/plain")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            self._send(200, f.read(), ctype)

    def do_POST(self):
        if self.path not in ("/api/cmd", "/api/login", "/api/logout"):
            return self._send(404, {"error": "not found"})
        # JSON only: a page on another site cannot send that without CORS, which is never granted
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._send(415, {"error": "JSON expected"})
        try:
            n = int(self.headers.get("Content-Length", 0))
            cmd = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/api/login":
                if not auth.login(cmd.get("password", "")):
                    return self._send(401, {"error": "Wrong password"})
                return self._send(200, {"ok": True}, extra={"Set-Cookie": auth.cookie_header()})
            if self.path == "/api/logout":
                return self._send(200, {"ok": True}, extra={"Set-Cookie": auth.cookie_header(clear=True)})
            if not auth.allowed(self):
                return self._send(401, {"error": "login required"})
            if cmd.get("op") == "auth_password":           # set / change / remove the panel password
                auth.set_password(cmd.get("password", ""))
                return self._send(200, {"ok": True}, extra={"Set-Cookie": auth.cookie_header()})
            if cmd.get("op") == "auth_local":
                auth.set_local_free(cmd.get("value"))
                return self._send(200, {"ok": True})
            if cmd.get("op") in CONTROL_OPS:
                res = controls.command(cmd)
            elif cmd.get("op") in WATCHER_OPS:
                res = watcher_command(cmd)
            else:
                res = engine.command(cmd)
            self._send(200, res)
        except (KeyError, ValueError, TypeError, IndexError) as e:
            self._send(400, {"error": str(e)})
        except Exception as e:
            self._send(500, {"error": str(e)})

    def _events(self):
        q = queue.Queue()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        engine.subscribe(q)
        try:
            self.wfile.write(b"retry: 1500\n\n")
            self.wfile.flush()
            while True:
                try:
                    kind, data = q.get(timeout=15)
                    payload = f"event: {kind}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"
                except queue.Empty:
                    payload = ": ping\n\n"
                self.wfile.write(payload.encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            engine.unsubscribe(q)
            self.close_connection = True


def start_tray(port, srv):
    import subprocess
    import webbrowser
    import tray
    icon = paths.data("scarlett.ico")
    if not os.path.exists(icon):
        tray.make_icon(icon)
    icon_paused = paths.data("scarlett-paused.ico")
    try:
        tray.make_icon(icon_paused, paused=True)
    except OSError:
        icon_paused = None
    local = f"http://localhost:{port}/"
    tray.migrate_autostart()

    def copy_phone_url():
        urls = [f"http://{a}:{port}/" for a in lan_addresses()]
        if urls:
            subprocess.run(["clip"], input=urls[0].encode("ascii"), creationflags=0x08000000)

    def toggle_autostart():
        tray.set_autostart(not tray.autostart_enabled())

    def quit_app():
        t.stop()
        shutdown_hooks()
        threading.Thread(target=srv.shutdown, daemon=True).start()

    def menu():
        i = engine.info
        status = (device_model.NAME + ": " + (f"connected · {i['sample_rate'] // 1000} kHz" if i.get("connected") and i.get("sample_rate")
                                         else "not connected"))
        urls = [f"http://{a}:{port}/" for a in lan_addresses()]
        w = engine.cfg["watcher"]
        items = [("Open control panel", lambda: webbrowser.open(local)),
                 (f"Copy phone address ({urls[0]})" if urls else "No network address", copy_phone_url if urls else None),
                 None]
        if w.get("active", True):
            for ti, tg in enumerate(w["targets"]):
                if tg["on_urls"]:
                    items.append((f"Turn {tg['name']} ON", lambda ti=ti: watcher.turn_on(ti)))
                if tg["off_urls"]:
                    items.append((f"Turn {tg['name']} OFF", lambda ti=ti: watcher.turn_off(ti)))
            items.append(("Pause watcher", lambda: watcher.set_paused(w["enabled"]), not w["enabled"]))
        return items + [None, (status, None),
                ("Start with Windows", toggle_autostart, tray.autostart_enabled()),
                None, ("Quit", quit_app)]

    def watcher_on():
        return bool(engine.cfg["watcher"].get("active", True))

    def toggle_pause():
        w = engine.cfg["watcher"]
        watcher.set_paused(w["enabled"])

    def tray_status():
        return watcher_on() and not engine.cfg["watcher"]["enabled"]

    t = tray.Tray("Scarlett ReMix", icon, lambda: webbrowser.open(local), menu, on_key=controls.on_key,
                  on_key_up=controls.on_key_up, on_click=toggle_pause, click_toggles=watcher_on,
                  status=tray_status, paused_icon_path=icon_paused,
                  on_session_end=lambda: shutdown_hooks("Windows shutdown"),
                  on_suspend=lambda: watcher.shutdown("sleep"))
    t.start()

    def osd_state():
        """What the on-screen volume display shows (None = off)."""
        cfg, info = engine.cfg, engine.info
        if not cfg["prefs"].get("osd", True) or not info.get("connected"):
            engine.fast_panel = False
            return None
        mon = cfg["monitor"]
        engine.fast_panel = bool(mon["hw_control"])
        db = info.get("knob_db") if mon["hw_control"] else mon["level"]
        top = controls_mod.db_to_pos(0)
        frac = controls_mod.db_to_pos(db) / top if db is not None and db > -127 else 0.0
        return {"db": db, "frac": frac, "mute": mon["mute"], "dim": mon["dim"],
                "src": "Monitor knob" if mon["hw_control"] else "Software level",
                "pos": cfg["prefs"].get("osd_pos", "bottom")}

    import osd
    osd.Osd(osd_state, title="Scarlett").start()

    def tooltip_loop():
        import time
        last = None
        while t.is_alive():
            i, mon = engine.info, engine.cfg["monitor"]
            tip = "Scarlett ReMix · " + ("not connected" if not i.get("connected") else
                                         ("knob" if mon["hw_control"] else f"level {mon['level']:.1f} dB")
                                         + (" · MUTE" if mon["mute"] else "") + (" · DIM" if mon["dim"] else "")
                                         + (" · watcher paused" if tray_status() else ""))
            if tip != last:
                t.set_tooltip(tip)
                last = tip
            time.sleep(0.5)
    threading.Thread(target=tooltip_loop, daemon=True).start()
    return t


def detect_model(factory):
    """Ask the connected interface which model it is (USB product id from its device descriptor)."""
    if factory is None:
        return None
    try:
        d = factory()
        try:
            pid = d.product_id()
        finally:
            d.close()
    except Exception as e:
        print(f"no interface at start ({e}); using the saved model")
        return None
    key = device_model.model_for_pid(pid)
    if key is None:
        print(f"USB product id {pid:#06x} is not a Scarlett 1st Gen with a mixer; using the saved model")
    return key


def main():
    global engine, controls
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim", action="store_true", help="use a simulated device")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8018)
    ap.add_argument("--no-tray", action="store_true", help="no tray icon / keyboard hook")
    ap.add_argument("--model", choices=sorted(device_model.MODELS), help="interface model (default: detected)")
    a = ap.parse_args()
    if sys.stdout is None:   # pythonw: no console
        log = open(paths.data("server.log"), "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log
    if a.sim:
        import sim_device
        mixer_engine.STATE_FILE = paths.data("state.sim.json")
        factory = sim_device.SimDevice
    else:
        import scarlett1
        factory = scarlett1.Scarlett1
    device_model.configure(a.model or detect_model(None if a.sim else factory) or mixer_engine.saved_model()
                           or device_model.DEFAULT)
    print(f"model: {device_model.NAME} 1st Gen"
          + ("" if device_model.VERIFIED else " (not tested on hardware yet: please report how it works)"))
    engine = mixer_engine.Engine(factory)
    controls = controls_mod.Controls(engine)
    global watcher, ha
    import watcher as watcher_mod
    import ha as ha_mod
    watcher_mod.fill_defaults(engine.cfg)
    ha_mod.fill_defaults(engine.cfg)
    watcher = watcher_mod.Watcher(engine)
    ha = ha_mod.HaBridge(engine, watcher)

    def extra():
        d = controls.status()
        d["watcher_rt"] = watcher.status()
        d.update(ha.status())
        return d
    engine.extra_snapshot = extra
    controls.open_midi()
    try:
        srv = make_server(a.host, a.port)
    except OSError as e:
        print(f"port {a.port} busy ({e}) - is Scarlett ReMix already running?")
        if sys.stdout is not sys.__stdout__:
            import webbrowser
            webbrowser.open(f"http://localhost:{a.port}/")
        return
    srv.daemon_threads = True
    watch_console_close()
    if not a.no_tray:
        start_tray(a.port, srv)
    print(f"Scarlett ReMix {'(SIMULATION) ' if a.sim else ''}listening on port {a.port}")
    print(f"  this computer: http://localhost:{a.port}/")
    for addr in lan_addresses():
        print(f"  phone/tablet:  http://{addr}:{a.port}/")
    sys.stdout.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    shutdown_hooks()


_shut = False
_console_handler = None


def watch_console_close():
    """Run from a console: closing its window, logging off or shutting down still sends exit OFF."""
    global _console_handler
    import ctypes as C
    if not C.windll.kernel32.GetConsoleWindow():
        return
    reasons = {2: "console closed", 5: "logoff", 6: "Windows shutdown"}

    @C.WINFUNCTYPE(C.c_int, C.c_uint)
    def handler(event):
        if event in reasons:
            shutdown_hooks(reasons[event])
        return 0                                # let Windows (or Ctrl+C handling) carry on

    _console_handler = handler                  # keep a reference: ctypes callbacks must stay alive
    C.windll.kernel32.SetConsoleCtrlHandler(handler, 1)


def shutdown_hooks(reason="exit"):
    global _shut
    if _shut:
        return
    _shut = True
    try:
        watcher.shutdown(reason)    # SoundWatcher "exit OFF"
        ha.stop()
    except Exception as e:
        print("shutdown:", e)


if __name__ == "__main__":
    main()
