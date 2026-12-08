"""The tool's ceiling that moves by itself (ADR 0010): down when the tool struggles, slowly back up.

From Netflix concurrency-limits and Envoy's adaptive concurrency, keeping the part each gets right:
- each error that means "too much" (429, 503, timeouts) cuts the limit by 10% at once (AIMD's backoff
  0.9, applied per dropped sample as Netflix's AIMDLimit does): a burst of 429s arrives in milliseconds
  and must not wait for a window. Envoy and Gradient2 look only at latency, so a fast 429 would *raise*
  their limit: not here;
- latency: the median of the last window against the long-run average; above 1.5× (Gradient2's
  tolerance) the limit shrinks in proportion, never by more than half in one window;
- calm windows add one slot, only when the tool was actually busy (half the limit in use), so an idle
  night doesn't inflate the limit;
- the caller's own mistakes (a bad query, 400) are ignored: they say nothing about the tool's load;
- a `Retry-After` pauses new calls to that host for that long (Hatchet's `pause(key, until)`).
It moves between a quarter of the admin's ceiling and the ceiling itself: the admin's number is a cap.
"""

from __future__ import annotations

import statistics

WINDOW_SECONDS = 1.0
MIN_SAMPLES = 3
BACKOFF = 0.9
TOLERANCE = 1.5
LONG_WINDOWS = 20
MAX_PAUSE_SECONDS = 60.0


class AdaptiveLimit:
    def __init__(self, ceiling: int, floor: int, *, limit: float | None = None, long_rtt=None):
        self.ceiling, self.floor = ceiling, floor
        self.limit = float(min(ceiling, max(floor, limit if limit is not None else ceiling)))
        self.long_rtt: float | None = long_rtt
        self.paused_until = 0.0
        self._reset(None)

    def _reset(self, start: float | None):
        self.window_start = start
        self.samples: list[float] = []
        self.dropped = False
        self.busiest = 0

    @property
    def slots(self) -> int:
        return max(1, int(self.limit))

    def bounds(self, ceiling: int, floor: int):
        """The admin changed the ceiling: the limit stays inside the new range at once."""
        self.ceiling, self.floor = ceiling, floor
        self.limit = float(min(ceiling, max(floor, self.limit)))

    def paused(self, now: float) -> bool:
        return now < self.paused_until

    def sample(self, now: float, *, outcome: str, rtt: float | None, inflight: int, retry_after=None):
        """One finished call: outcome `ok`, `drop` (the tool pushed back) or `ignore`."""
        if outcome == "ignore":
            return
        if self.window_start is None:
            self.window_start = now
        if outcome == "drop":
            self.dropped = True
            self.limit = float(min(self.ceiling, max(self.floor, self.limit * BACKOFF)))
            if isinstance(retry_after, int | float) and retry_after > 0:
                self.paused_until = max(self.paused_until, now + min(float(retry_after), MAX_PAUSE_SECONDS))
        elif rtt is not None and rtt >= 0:
            self.samples.append(float(rtt))
        self.busiest = max(self.busiest, inflight)
        if now - self.window_start >= WINDOW_SECONDS and (self.dropped or len(self.samples) >= MIN_SAMPLES):
            self._update()
            self._reset(now)

    def _update(self):
        if self.dropped:
            # Already cut on each drop; a window with pushback never grows.
            proposed = self.limit
        else:
            short = statistics.median(self.samples)
            if self.long_rtt is None:
                self.long_rtt = short
            self.long_rtt += (short - self.long_rtt) / LONG_WINDOWS
            if self.long_rtt > short * 2:
                # The tool got faster: the long-run reference follows quickly (Gradient2 does the same).
                self.long_rtt = short * 2
            gradient = max(0.5, min(1.0, TOLERANCE * self.long_rtt / short)) if short > 0 else 1.0
            if gradient < 1.0:
                proposed = self.limit * gradient
            elif self.busiest >= self.limit / 2:
                proposed = self.limit + 1
            else:
                proposed = self.limit
        self.limit = float(min(self.ceiling, max(self.floor, proposed)))
