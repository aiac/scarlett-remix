"""Optional panel password.

Stored in its own file (auth.json) so it never travels with presets or backups. The browser keeps a
cookie that is an HMAC of the password hash: it survives restarts, and changing or removing the
password logs every device out. API clients (the Home Assistant integration) may send
"Authorization: Bearer <password>" instead.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

import paths

FILE = paths.data("auth.json")
COOKIE = "srm_session"
ITERATIONS = 200_000


class Auth:
    def __init__(self):
        self.lock = threading.Lock()
        self.d = {"hash": "", "salt": "", "secret": "", "local_free": True}
        try:
            with open(FILE, encoding="utf-8") as f:
                self.d.update(json.load(f))
        except (OSError, ValueError):
            pass
        self._bearer_ok = None            # sha256 of the last bearer password that matched

    # ------------------------------------------------------------ state
    @property
    def enabled(self):
        return bool(self.d["hash"])

    def status(self, local):
        return {"enabled": self.enabled, "local_free": self.d["local_free"], "local": local}

    def _save(self):
        tmp = FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.d, f)
        os.replace(tmp, FILE)

    def _hash(self, pw, salt):
        return hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), ITERATIONS).hex()

    # ------------------------------------------------------------ changes
    def set_password(self, pw):
        pw = str(pw or "")
        if pw and len(pw) < 4:
            raise ValueError("Use at least 4 characters")
        with self.lock:
            if pw:
                salt = secrets.token_hex(16)
                self.d.update(hash=self._hash(pw, salt), salt=salt, secret=secrets.token_hex(32))
            else:
                self.d.update(hash="", salt="", secret="")
            self._bearer_ok = None
            self._save()

    def set_local_free(self, on):
        with self.lock:
            self.d["local_free"] = bool(on)
            self._save()

    # ------------------------------------------------------------ checks
    def check_password(self, pw):
        if not self.enabled:
            return True
        return hmac.compare_digest(self._hash(str(pw), self.d["salt"]), self.d["hash"])

    def token(self):
        return hmac.new(bytes.fromhex(self.d["secret"]), self.d["hash"].encode(), hashlib.sha256).hexdigest()

    def cookie_header(self, clear=False):
        if clear or not self.enabled:
            return f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"
        return f"{COOKIE}={self.token()}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax"

    @staticmethod
    def is_local(handler):
        return handler.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def allowed(self, handler):
        if not self.enabled:
            return True
        if self.d["local_free"] and self.is_local(handler):
            return True
        for part in (handler.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE and hmac.compare_digest(v, self.token()):
                return True
        bearer = handler.headers.get("Authorization") or ""
        if bearer.startswith("Bearer "):
            pw = bearer[7:]
            digest = hashlib.sha256(pw.encode("utf-8")).digest()
            if self._bearer_ok and hmac.compare_digest(digest, self._bearer_ok):
                return True
            if self.check_password(pw):
                self._bearer_ok = digest
                return True
        return False

    def login(self, pw):
        """True on success; a failed attempt costs a second (no brute force over the network)."""
        if self.check_password(pw):
            return True
        time.sleep(1.0)
        return False
