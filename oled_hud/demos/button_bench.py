"""Bench test for a normally-open push button on GPIO17 (pin 11) to GND,
shown live on the OLED (and echoed to the terminal).

Not wired into the HUD daemon. It answers three questions before the
daemon's frame loop depends on the button:

1. Is it wired right? Internal pull-up, so idle reads 1 and pressed reads 0.
2. How bouncy is the switch? Each debounced press reports how many raw edges
   the poller saw. Several edges per press is normal for a cheap tactile.
3. What does one pin read cost? The daemon will poll once per 16.7ms frame,
   so the read has to be a rounding error in that budget.

Polling, not edge interrupts, on purpose: RPi.GPIO 0.7.1's add_event_detect
fails on recent kernels, and polling at the frame rate doubles as debounce
(`--stable` matching samples = stable * period ms) with no callback thread.
The debounce/long-press rules here are the ones planned for the daemon, so
what you feel on the bench is what the HUD will do.

The panel path takes the daemon's singleton lock and does its hardware
reset, so it refuses to start while the HUD is running (two processes on the
bus is the session-5 corruption). Stop the HUD first, or pass --no-oled to
watch the button from the terminal alongside a running HUD.

    .env/bin/python3 -m oled_hud.demos.button_bench
    .env/bin/python3 -m oled_hud.demos.button_bench --no-oled
    .env/bin/python3 -m oled_hud.demos.button_bench --stable 3 --long-s 0.8
"""
import argparse
import statistics
import time
from dataclasses import dataclass

import board
import digitalio
import numpy as np

from oled_hud.hud import HEIGHT, WIDTH
from oled_hud.hud.font import Font, load as load_font
from oled_hud.pack import pack_bits


@dataclass
class State:
    pressed: bool = False
    last: str = "press the button"   # last debounced event, panel line 2
    shorts: int = 0
    longs: int = 0
    read_cost: str = ""              # panel line 4, filled by bench_reads


def bench_reads(pin: digitalio.DigitalInOut, n: int) -> str:
    """Time n back-to-back reads. Per-read timings, not one total, so the
    tail (p99/max) shows up -- a GC pause or a scheduler hiccup is what would
    actually cost the frame loop, not the mean."""
    samples = []
    for _ in range(n):
        t0 = time.perf_counter_ns()
        pin.value
        samples.append(time.perf_counter_ns() - t0)
    samples.sort()
    med, p99, mx = (statistics.median(samples) / 1000, samples[int(n * 0.99)] / 1000,
                    samples[-1] / 1000)
    print(f"read cost over {n} reads: median {med:.1f}us, p99 {p99:.1f}us, "
          f"max {mx:.1f}us (frame budget at 60fps: 16667us)")
    return f"rd {med:.0f}/{p99:.0f}/{mx:.0f}us"  # med/p99/max, fits 25 cols


class Panel:
    """Four Spleen text lines through the Compositor. Redraws the canvas only
    when State changes; flush() every tick is then nearly free because the
    Compositor's diff finds nothing to push."""

    def __init__(self, display, font: Font):
        from oled_hud.hud.compositor import Compositor
        self.comp = Compositor(display)
        self.comp.force_full()  # GDDRAM unknown after reset
        self.font = font
        self._shown: tuple | None = None

    def update(self, s: State) -> None:
        key = (s.pressed, s.last, s.shorts, s.longs, s.read_cost)
        if key != self._shown:
            self._shown = key
            lines = [
                f"GPIO17  {'PRESSED' if s.pressed else 'idle'}",
                s.last,
                f"short {s.shorts}  long {s.longs}",
                s.read_cost,
            ]
            canvas = np.zeros((HEIGHT, WIDTH), dtype=bool)
            for i, text in enumerate(lines):
                self.font.draw(canvas, text, 0, i * self.font.height)
            if s.pressed:  # invert line 1 while held: visible at a glance
                canvas[0:self.font.height] ^= True
            self.comp.fb[...] = pack_bits(canvas)
        self.comp.flush()


def watch(pin, state: State, panel: Panel | None,
          hz: float, stable: int, long_s: float) -> None:
    period = 1.0 / hz
    raw_prev = state.pressed = not pin.value  # active-low: 0 on the pin = pressed
    run = 0                # consecutive samples disagreeing with state.pressed
    edges = 0              # raw transitions since the last debounced change
    down_at = 0.0
    long_fired = False
    origin = time.monotonic()
    nxt = origin
    print(f"polling GPIO17 at {hz:g}Hz, debounce {stable} samples "
          f"(~{stable * period * 1000:.0f}ms), long press {long_s}s; Ctrl-C to stop")
    if state.pressed:
        state.last = "stuck low: check wiring"
        print("idle level reads PRESSED -- check wiring (should go to GND, not 3V3)")
    while True:
        raw = not pin.value
        now = time.monotonic()
        t = now - origin
        if raw != raw_prev:
            edges += 1
            raw_prev = raw
        # Debounce: accept a new level only after `stable` agreeing samples.
        run = run + 1 if raw != state.pressed else 0
        if run >= stable:
            state.pressed, run = raw, 0
            if state.pressed:
                down_at, long_fired = now, False
                print(f"{t:9.3f}s  down   (raw edges: {edges})")
            else:
                held_ms = (now - down_at) * 1000
                if not long_fired:
                    state.shorts += 1
                    state.last = f"SHORT {held_ms:.0f}ms e{edges}"
                print(f"{t:9.3f}s  up     held {held_ms:.0f}ms (raw edges: {edges})"
                      f"{'' if long_fired else '  -> SHORT (next scene)'}")
            edges = 0
        # Long fires while still held, at the threshold: no waiting for
        # release to learn it was long, so a hold feels responsive.
        if state.pressed and not long_fired and now - down_at >= long_s:
            long_fired = True
            state.longs += 1
            state.last = f"LONG  >{long_s * 1000:.0f}ms"
            print(f"{t:9.3f}s  -> LONG (next view)")
        if panel is not None:
            panel.update(state)
        # Fixed-origin pacing like FrameClock: a late sample doesn't shift
        # the later ones; a big stall skips ahead rather than bursting.
        nxt += period
        delay = nxt - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        else:
            nxt = time.monotonic()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--hz", type=float, default=60.0, help="poll rate (daemon frame rate)")
    ap.add_argument("--stable", type=int, default=2, help="agreeing samples to accept a change")
    ap.add_argument("--long-s", type=float, default=0.8, help="hold time for a long press")
    ap.add_argument("--reads", type=int, default=10000, help="reads for the cost benchmark")
    ap.add_argument("--no-oled", action="store_true",
                    help="terminal only; safe alongside a running HUD")
    args = ap.parse_args()
    if args.hz <= 0 or args.stable < 1 or args.long_s <= 0 or args.reads < 1:
        ap.error("--hz and --long-s must be > 0, --stable and --reads >= 1")

    lock = display = None
    if not args.no_oled:
        # Same lock file and reset path as the daemon -- deliberately reused,
        # not copied: mutual exclusion only works if both use the same lock.
        from oled_hud.hud.daemon import acquire_singleton_lock, reset_display
        lock = acquire_singleton_lock()  # exits if the HUD is running
        display = reset_display()

    pin = digitalio.DigitalInOut(board.D17)
    pin.direction = digitalio.Direction.INPUT
    pin.pull = digitalio.Pull.UP
    try:
        state = State(read_cost=bench_reads(pin, args.reads))
        panel = Panel(display, load_font("spleen")) if display is not None else None
        watch(pin, state, panel, args.hz, args.stable, args.long_s)
    except KeyboardInterrupt:
        pass
    finally:
        pin.deinit()  # release the line so the daemon (or a rerun) can claim it
        if display is not None:
            display.fill(0)  # never leave a static frame lit (burn-in)
            display.show()
        if lock is not None:
            lock.close()


if __name__ == "__main__":
    main()
