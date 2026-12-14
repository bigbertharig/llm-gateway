"""Controller-side stop latch for CPU worker sensor streams."""

import math
import threading
import time


class TraceGuard:
    """Remember every violation, including preflight and between-batch spikes."""

    def __init__(self, *, limit=90, stale_seconds=4, clock=time.monotonic):
        if not (math.isfinite(limit) and limit > 0 and math.isfinite(stale_seconds) and stale_seconds > 0):
            raise ValueError("invalid monitor limits")
        self.limit = limit
        self.stale_seconds = stale_seconds
        self.clock = clock
        self.lock = threading.Lock()
        self.last = None
        self.failure = None
        self.samples = 0
        self.peak_c = None

    def _check_gap(self, now):
        if self.last is not None and now - self.last >= self.stale_seconds:
            self.failure = self.failure or "stale temperature stream"

    def record(self, sample):
        with self.lock:
            now = self.clock()
            self._check_gap(now)
            self.last = now
            self.samples += 1
            try:
                values = [zone["temp_millidegrees_c"] for zone in sample["thermal_zones"]
                          if zone["type"] == "cpu-thermal"]
            except (TypeError, KeyError):
                values = []
            if not values or any(type(value) is not int or not 0 <= value <= 1_000_000 for value in values):
                self.failure = self.failure or "invalid CPU temperature sample"
                return
            value = max(values) / 1000
            self.peak_c = max(value, self.peak_c or 0)
            if value >= self.limit:
                self.failure = self.failure or f"CPU temperature {value:.3f} C reached stop at sample {self.samples}"

    def status(self):
        with self.lock:
            self._check_gap(self.clock())
            return {"samples": self.samples, "peak_c": self.peak_c,
                    "failure": self.failure if self.samples else "no temperature samples"}
