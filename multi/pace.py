"""Rate and recovery limits for optional public-directory discovery."""

import json
import threading
import time
from email.utils import parsedate_to_datetime
from math import ceil


def cooldown(value, minimum):
    now = time.time()
    value = str(value or "")
    if value.isdigit() and len(value) < 12:
        return max(minimum, int(value))
    if value:
        try:
            return max(minimum, ceil(parsedate_to_datetime(value).timestamp() - now))
        except (TypeError, ValueError, OverflowError):
            pass
    return minimum


class Budget:
    """One public service and one private discovery folder, across command invocations."""

    def __init__(self, rate, folder):
        self.interval = 1 / rate
        self.next = 0.0
        self.lock = threading.Lock()
        self.spacing = threading.Lock()
        self.path = folder / ".pause-until"
        self.until = json.loads(self.path.read_bytes())["until"] if self.path.is_file() else 0
        self.failures = 0

    def allowed(self):
        # Keep the spacing lock separate so a server pause received during
        # this wait is visible before the next request starts.
        with self.spacing:
            if time.time() < self.until:
                return False
            wait = self.next - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            if time.time() < self.until:
                return False
            self.next = time.monotonic() + self.interval
            return True

    def pause(self, seconds):
        with self.lock:
            self.until = max(self.until, ceil(time.time()) + seconds)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"until": self.until}))
            tmp.replace(self.path)

    def result(self, code, headers=None):
        headers = headers or {}
        retry = headers.get("Retry-After")
        remaining = str(headers.get("X-RateLimit-Remaining", ""))
        if retry or code == 429 or (remaining.isdigit() and int(remaining) < 10):
            self.pause(cooldown(retry, 3600))
        elif code in (500, 502, 503, 504, 0):
            with self.lock:
                self.failures += 1
                stop = self.failures >= 4
            if stop:
                self.pause(180)
        else:
            with self.lock:
                self.failures = 0
        return code in (429, 500, 502, 503, 504, 0) or bool(retry) or remaining == "0"
