"""Debounce and short/long classification for one active-low push button.

Pure on purpose: no `board`/`digitalio`, no clock of its own. The caller
reads the pin (once per frame in the daemon, once per sample in the bench)
and passes in the level and a timestamp, so the rules are testable off the Pi
and the bench and the daemon share one implementation instead of drifting.

Rules (measured on a cheap tactile switch, see `demos/button_bench.py`):

* A level change is accepted only after `stable` consecutive agreeing
  samples. At the 60Hz frame rate, 2 samples (~33ms) is enough for the
  switch on the bench; no capacitor needed.
* LONG fires once, *while still held*, when the press reaches `long_s`. A
  hold feels responsive that way -- nothing waits for the release to learn it
  was long.
* SHORT fires on release, and only if LONG did not fire for that press, so a
  long press never also counts as a short.
* A pin that reads pressed from the very first sample (miswired to GND, or a
  button held while the daemon boots) is "stuck": it produces nothing until
  it has been seen released once, instead of an event storm or a phantom
  LONG at boot.
"""

from enum import Enum


class Event(Enum):
    SHORT = "short"
    LONG = "long"


class Debouncer:
    def __init__(self, *, stable: int = 2, long_s: float = 0.8):
        if stable < 1:
            raise ValueError(f"stable must be >= 1, got {stable}")
        if long_s <= 0:
            raise ValueError(f"long_s must be > 0, got {long_s}")
        self.stable = stable
        self.long_s = long_s
        #: Debounced level (True = held down), not the raw last sample.
        self.pressed = False
        #: True while the pin has read pressed since the first sample and has
        #: not yet been released once (see module docstring).
        self.stuck = False
        self._first = True
        self._run = 0          # consecutive samples disagreeing with `pressed`
        self._down_at = 0.0
        self._long_fired = False

    def update(self, pressed: bool, now: float) -> Event | None:
        """Feed one raw sample (True = pin reads pressed). Returns the event
        this sample completes, if any."""
        if self._first:
            # Adopt the first sample as the starting level rather than
            # debouncing toward it: there's no earlier state to disagree with.
            self._first = False
            self.pressed = self.stuck = pressed
            return None

        self._run = self._run + 1 if pressed != self.pressed else 0
        event = None
        if self._run >= self.stable:
            self.pressed, self._run = pressed, 0
            if self.pressed:
                self._down_at, self._long_fired = now, False
            elif self.stuck:
                self.stuck = False  # first release: armed from here on
            elif not self._long_fired:
                event = Event.SHORT

        if (self.pressed and not self.stuck and not self._long_fired
                and now - self._down_at >= self.long_s):
            self._long_fired = True
            event = Event.LONG
        return event
