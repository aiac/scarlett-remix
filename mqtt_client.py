"""Minimal MQTT 3.1.1 client (QoS 0 publish, QoS 0 subscribe, last will, auto reconnect). Stdlib only."""
import socket
import struct
import threading
import time


def _str(s):
    b = s.encode("utf-8") if isinstance(s, str) else s
    return struct.pack("!H", len(b)) + b


def _remaining(n):
    out = bytearray()
    while True:
        b = n % 128
        n //= 128
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


class MqttClient:
    def __init__(self, host, port=1883, client_id="scarlettremix", username="", password="",
                 will=None, keepalive=30, on_message=None, on_connect=None, log=print):
        self.host, self.port, self.client_id = host, int(port), client_id
        self.username, self.password = username, password
        self.will = will                  # (topic, payload, retain)
        self.keepalive = keepalive
        self.on_message, self.on_connect, self.log = on_message, on_connect, log
        self.sock = None
        self.connected = False
        self.error = None
        self._stop = False
        self._lock = threading.Lock()
        self._subs = set()
        self._pid = 0
        threading.Thread(target=self._run, daemon=True).start()

    # ------------------------------------------------------------ public
    def publish(self, topic, payload, retain=False):
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        pkt = _str(topic) + payload
        self._send(bytes([0x30 | (1 if retain else 0)]) + _remaining(len(pkt)) + pkt)

    def subscribe(self, topic):
        self._subs.add(topic)
        if self.connected:
            self._send_sub(topic)

    def stop(self):
        self._stop = True
        try:
            self._send(b"\xe0\x00")   # DISCONNECT
        except Exception:
            pass
        try:
            self.sock and self.sock.close()
        except OSError:
            pass

    # ------------------------------------------------------------ internals
    def _send(self, data):
        with self._lock:
            if not self.sock or not self.connected and data[0] >> 4 != 1:
                return
            self.sock.sendall(data)

    def _send_sub(self, topic):
        self._pid = self._pid % 65535 + 1
        pkt = struct.pack("!H", self._pid) + _str(topic) + b"\x00"
        self._send(b"\x82" + _remaining(len(pkt)) + pkt)

    def _connect(self):
        s = socket.create_connection((self.host, self.port), timeout=10)
        flags = 0x02   # clean session
        payload = _str(self.client_id)
        if self.will:
            t, p, r = self.will
            flags |= 0x04 | (0x20 if r else 0)
            payload += _str(t) + _str(p)
        if self.username:
            flags |= 0x80
            payload += _str(self.username)
            if self.password:
                flags |= 0x40
                payload += _str(self.password)
        var = _str("MQTT") + bytes([4, flags]) + struct.pack("!H", self.keepalive)
        body = var + payload
        s.sendall(b"\x10" + _remaining(len(body)) + body)
        hdr = self._read_exact(s, 4)
        if hdr[0] != 0x20 or hdr[3] != 0:
            s.close()
            codes = {1: "protocol", 2: "client id", 3: "server unavailable", 4: "bad username/password", 5: "not authorized"}
            raise ConnectionError(f"MQTT refused: {codes.get(hdr[3], hdr[3])}")
        s.settimeout(1.0)
        self.sock = s

    @staticmethod
    def _read_exact(s, n):
        b = b""
        while len(b) < n:
            chunk = s.recv(n - len(b))
            if not chunk:
                raise ConnectionError("connection closed")
            b += chunk
        return b

    def _read_packet(self):
        first = self._read_exact(self.sock, 1)[0]
        mult, length = 1, 0
        while True:
            d = self._read_exact(self.sock, 1)[0]
            length += (d & 0x7F) * mult
            mult *= 128
            if not d & 0x80:
                break
        self.sock.settimeout(10)
        try:
            body = self._read_exact(self.sock, length) if length else b""
        finally:
            self.sock.settimeout(1.0)
        return first, body

    def _run(self):
        delay = 2
        while not self._stop:
            try:
                self._connect()
                self.connected, self.error, delay = True, None, 2
                self.log(f"[MQTT] connected to {self.host}:{self.port}")
                for t in list(self._subs):
                    self._send_sub(t)
                if self.on_connect:
                    self.on_connect()
                last_ping = time.monotonic()
                while not self._stop:
                    if time.monotonic() - last_ping > self.keepalive / 2:
                        self._send(b"\xc0\x00")
                        last_ping = time.monotonic()
                    try:
                        first, body = self._read_packet()
                    except socket.timeout:
                        continue
                    kind = first >> 4
                    if kind == 3:                      # PUBLISH
                        tl = struct.unpack_from("!H", body)[0]
                        topic = body[2:2 + tl].decode("utf-8", "replace")
                        pos = 2 + tl
                        qos = (first >> 1) & 3
                        if qos:
                            pid = body[pos:pos + 2]
                            pos += 2
                            self._send(b"\x40\x02" + pid)   # PUBACK
                        if self.on_message:
                            try:
                                self.on_message(topic, body[pos:].decode("utf-8", "replace"))
                            except Exception as e:
                                self.log(f"[MQTT] handler error: {e}")
            except Exception as e:
                if not self._stop:
                    self.error = str(e)
                    if self.connected:
                        self.log(f"[MQTT] disconnected: {e}")
            self.connected = False
            try:
                self.sock and self.sock.close()
            except OSError:
                pass
            self.sock = None
            for _ in range(delay * 2):
                if self._stop:
                    return
                time.sleep(0.5)
            delay = min(delay * 2, 30)
