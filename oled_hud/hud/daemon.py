"""HUD daemon entrypoint (Phase H3 lifecycle + Phase H1 content).

Owns process lifecycle -- singleton lock, hardware reset before touching
GDDRAM, `force_full()` so the first flush establishes known state, and a
clean shutdown on either stop signal -- SIGTERM through a handler, SIGINT as
the KeyboardInterrupt it already arrives as -- and drives a Store, a producer
thread and (Phase H2) a `Scheduler` rotating over several views on top of it.

The lifecycle half exists because of the orphaned-`ticker.py` incident in
PROGRESS.md session 5: two processes on the I2C bus corrupted the panel
silently, and only a hardware reset (not a plain `fill(0)`) cleared it.
Singleton-by-flock and reset-on-startup are the two things that make that
unrepeatable.

The frame loop re-renders when `Scheduler.frame()` says to -- a data change
(the H1 `store.version` check, still the common case), a view's own refresh
cadence (a clock), a dwell timer expiring (rotation) or an alert appearing or
clearing (preemption). Producers run on multi-second cadences while the
panel runs at 60fps, so re-rendering every frame would rebuild an identical
framebuffer hundreds of times per update; gating on the scheduler's decision
keeps most frames in the Compositor's push-nothing path, though H2's
rotation and slide transitions spend some of that -- see `scheduler.py` and
`transition.py` for the accounting. Nothing in the loop touches PIL -- text
comes from the vendored bitmap fonts in `oled_hud.hud.font`, which is what
keeps the handoff's "zero Pillow/font calls in the frame path" criterion true
here and not just in the ticker.
"""

import argparse
import dataclasses
import fcntl
import math
import os
import signal
import sys
import threading
from collections.abc import Callable

import board
import busio
import digitalio

from oled_hud import effects
from oled_hud.clock import FrameClock
from oled_hud.driver import PartialSSD1305
from oled_hud.hud import HEIGHT, WIDTH
from oled_hud.hud.alerts import Alerts
from oled_hud.hud.button import Debouncer
from oled_hud.hud.compositor import Compositor
from oled_hud.hud.font import Font, load as load_font, names as font_names
from oled_hud.hud.portfolio import CoinbasePortfolio
from oled_hud.hud.producers import Producer, ProducerThread, dedupe_factories, default_producers
from oled_hud.hud.scenes import Scene, SceneError, add_scene_args, load_scenes, resolve
from oled_hud.hud.scheduler import Scheduler
from oled_hud.hud.sky import load_location
from oled_hud.hud.store import Store
from oled_hud.hud.switcher import SceneSwitcher
from oled_hud.hud.views import (AlertView, ClockView, ForecastView, HourlyView, PortfolioView,
                                SceneCardView, SkyView, SysView, View, WeatherNowView)
from oled_hud.hud.weather import OpenMeteoWeather

FPS = 60.0
DEFAULT_LOCK_PATH = os.path.expanduser("~/.oled-hud.lock")

#: Rotation views selectable by name on `--views`. A plain dict rather than
#: letting views.py register themselves -- there's no runtime reason a view
#: needs to know its own CLI name, and keeping the mapping here means adding
#: a view never means touching views.py just to make it reachable.
VIEW_FACTORIES: dict[str, Callable[[Font], View]] = {
    "sys": SysView,
    "clock": ClockView,
    "portfolio": PortfolioView,
    "sky": lambda font: SkyView(font, load_location()),
    "now": WeatherNowView,
    "hourly": lambda font: HourlyView(),
    "forecast": ForecastView,
}

#: Producers a view needs beyond the always-on local-system set, started only
#: when that view is in the rotation -- so a daemon without `portfolio` never
#: imports the Coinbase SDK, reads credentials or touches the network.
def _weather() -> Producer:
    return OpenMeteoWeather(load_location())


# Every weather view maps to this one function object, so `build_producers`
# can dedupe by identity and a scene rotating all four starts one poller.
VIEW_PRODUCERS: dict[str, Callable[[], Producer]] = {
    "portfolio": CoinbasePortfolio,
    "sky": _weather,
    "now": _weather,
    "hourly": _weather,
    "forecast": _weather,
}


def build_producers(names: list[str]) -> list[Producer]:
    factories = dedupe_factories(VIEW_PRODUCERS[n] for n in names if n in VIEW_PRODUCERS)
    return default_producers() + [factory() for factory in factories]


def build_views(names: list[str], font: Font) -> list[View]:
    views = []
    for name in names:
        if name not in VIEW_FACTORIES:
            raise ValueError(f"unknown view {name!r}, have {sorted(VIEW_FACTORIES)}")
        views.append(VIEW_FACTORIES[name](font))
    return views


def acquire_singleton_lock(path: str = DEFAULT_LOCK_PATH):
    """Exclusive, non-blocking flock on `path`. Exits the process if another
    instance already holds it. The returned file object must be kept open
    for the life of the process -- the kernel releases an flock on close,
    including on a crash, which a pidfile does not give you for free.
    """
    lock = open(path, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        sys.exit("oled-hud already running")
    return lock


def reset_display() -> PartialSSD1305:
    """Toggle the reset pin and replay init_display() by constructing fresh
    -- `_SSD1305.poweron()`/`init_display()` do both as part of __init__.
    Never assume the panel is in a known state: a previous instance may
    have died mid-blit with the column window half-set (session 5).
    """
    i2c = busio.I2C(board.SCL, board.SDA)
    reset_pin = digitalio.DigitalInOut(board.D4)
    return PartialSSD1305(WIDTH, HEIGHT, i2c, reset=reset_pin)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fps", type=float, default=FPS,
                        help="frame loop rate")
    parser.add_argument("--font", choices=font_names(), default="spleen",
                        help="bitmap font; sets the line/column budget")
    parser.add_argument("--lock-path", default=DEFAULT_LOCK_PATH,
                        help="singleton flock path")
    parser.add_argument("--seconds", type=float, default=0.0,
                        help="run time; 0 runs until signalled")
    parser.add_argument("--stats", action="store_true",
                        help="print push/render counts on exit")
    # --scene/--views (mutually exclusive), --scenes-file, --dwell and
    # --no-alerts. Registered by scenes.py so the tests parse with the very
    # same parser; --views defaults to None there and resolve() applies the
    # "sys,clock" fallback.
    add_scene_args(parser, known_views=VIEW_FACTORIES.keys())
    parser.add_argument("--transition", choices=["slide", "none"], default="slide",
                        help="how the panel switches between views")
    parser.add_argument("--transition-s", type=float, default=0.3,
                        help="slide duration in seconds")
    parser.add_argument("--button-pin", type=int, default=17,
                        help="BCM GPIO of the scene button (to GND, internal pull-up)")
    parser.add_argument("--no-button", action="store_true",
                        help="don't claim the button pin; scenes stay as started")
    parser.add_argument("--long-press-s", type=float, default=0.8,
                        help="hold time for a long press (next view)")
    parser.add_argument("--card-s", type=float, default=1.0,
                        help="seconds the scene-name card shows after a short press")
    args = parser.parse_args(argv)
    # Checked here, not left to Debouncer/SceneSwitcher: those run after the
    # lock and the panel reset, and a bad flag should exit before either.
    # isfinite too: float() parses "inf"/"nan", and nan fails every
    # comparison, so a plain sign check would let both through (an inf card
    # never commits; an inf/nan long press never fires).
    if not math.isfinite(args.long_press_s) or args.long_press_s <= 0:
        parser.error(f"--long-press-s must be a finite number > 0, got {args.long_press_s}")
    if not math.isfinite(args.card_s) or args.card_s < 0:
        parser.error(f"--card-s must be a finite number >= 0, got {args.card_s}")
    return args


def run_loop(comp: Compositor, store: Store, sched: Scheduler | SceneSwitcher,
             clock: FrameClock, stopping: threading.Event, *, seconds: float = 0.0,
             button: Callable[[], bool] | None = None,
             debouncer: Debouncer | None = None) -> tuple[int, int, int]:
    """The frame loop itself, pulled out of `main()` so it's drivable against
    a fake driver and a fake clock with no hardware behind either -- the
    render-gate accounting (renders vs. pushes vs. frames actually pushing)
    is exactly the thing H2 changes and exactly the thing worth pinning with
    a regression test.

    `now` passed to `sched.frame()` is `store.now()`, not `clock.elapsed`:
    `Reading.fresh()` compares against the same clock a `Reading`'s
    timestamp was stamped with (`Store`'s, `time.monotonic` by default), and
    `clock.elapsed` is a *different* clock zeroed at `FrameClock` construction
    -- feeding that into freshness or dwell/slide timing would compare two
    unrelated origins and make every reading look either permanently fresh
    or permanently stale depending on which clock happened to be larger.

    `button` (True = pressed) and `debouncer` are given together, and then
    `sched` must be a `SceneSwitcher`: one pin read per frame (a few
    microseconds, measured in `demos/button_bench.py`) feeds the debouncer,
    and whatever event it yields goes to the switcher before the frame is
    drawn, so a press shows up on the very next frame.
    """
    renders = pushes = frames_pushing = 0
    while not stopping.is_set() and (not seconds or clock.elapsed < seconds):
        now = store.now()
        if button is not None and debouncer is not None:
            event = debouncer.update(button(), now)
            if event is not None:
                sched.on_event(event, now)
        if sched.frame(comp.fb, store, now):
            renders += 1
        made = comp.flush()
        if made:
            pushes += len(made)
            frames_pushing += 1
        clock.tick()
    return renders, pushes, frames_pushing


def main(argv=None):
    args = parse_args(argv)

    # Scenes are loaded and resolved before the lock and the reset, so a bad
    # config exits without touching the I2C bus or blanking a panel that is
    # still showing a previous (healthy) instance's last frame.
    try:
        scenes, default = load_scenes(args.scenes_file, VIEW_FACTORIES.keys())
        scene = resolve(args, scenes, default)
    except SceneError as exc:
        sys.exit(f"scenes: {exc}")
    print(f"scene: {scene.name}")

    # Resolve the pin name before the lock/reset for the same reason as the
    # scenes: a typo'd --button-pin should exit without touching the bus.
    button_attr = None if args.no_button else getattr(board, f"D{args.button_pin}", None)
    if not args.no_button and button_attr is None:
        sys.exit(f"--button-pin: board has no D{args.button_pin}")

    lock = acquire_singleton_lock(args.lock_path)  # before any hardware I/O
    display = reset_display()

    # Everything from here on is inside the try: force_full() has already
    # been promised to the panel, so a failure while building the compositor,
    # the font, the producer thread or the scheduler must still reach the
    # finally that clears it. Setting up outside the try was how the panel
    # could be left lit with a half-drawn frame -- the exact state this
    # module exists to make impossible.
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())

    producers = None
    sched = None
    pin = None
    clock = FrameClock(args.fps)
    renders = pushes = frames_pushing = 0
    try:
        # After reset_display(): the reset replays init_display(), which puts
        # the controller's power-on contrast back, so setting it any earlier
        # would be undone. One command write; nothing in the frame loop
        # touches contrast afterwards.
        if scene.contrast is not None:
            effects.contrast(display, scene.contrast)
        comp = Compositor(display)
        comp.force_full()
        store = Store()
        view_names = list(scene.views)
        font = load_font(args.font)
        producer_list = build_producers(view_names)
        # Startup warm-up is synchronous, before clock.reset(); only runtime
        # scene swaps warm on the producer thread (see swap_producers).
        for producer in producer_list:
            try:
                producer.warm()
            except Exception as exc:  # e.g. network down; poll() retries it
                print(f"warm-up failed for {producer.name}: {exc}")
        producers = ProducerThread(store, producer_list).start()
        transition_s = 0.0 if args.transition == "none" else args.transition_s

        def build_scheduler(sc: Scene) -> Scheduler:
            # --no-alerts is an off switch that must outlive a scene change,
            # so it is re-applied here (resolve() only folded it into the
            # startup scene).
            if args.no_alerts and sc.alerts:
                sc = dataclasses.replace(sc, alerts=False)
            alerts = Alerts() if sc.alerts else None
            alert_view = AlertView(font) if sc.alerts else None
            # Per-view dwell: view.name is the key scenes use in dwell_by_view.
            # `transition_s` also applies to rebuilds.
            return Scheduler(build_views(list(sc.views), font),
                             dwell=lambda v: sc.dwell_for(v.name), alerts=alerts,
                             alert_view=alert_view, transition=transition_s)

        def swap_producers(sc: Scene) -> None:
            nonlocal producers
            # Same Store: readings both scenes use stay on screen while the
            # new thread warms. stop_nowait() because the old thread may be
            # mid-HTTP-call and a join would stall the frame loop.
            producers.stop_nowait()
            producers = ProducerThread(store, build_producers(list(sc.views)),
                                       warm=True).start()
            print(f"scene: {sc.name}")

        switcher = SceneSwitcher(
            scenes, scene, build=build_scheduler, swap_producers=swap_producers,
            set_contrast=lambda v: effects.contrast(display, v),
            card=SceneCardView(font), card_s=args.card_s)
        sched = switcher

        button = debouncer = None
        if button_attr is not None:
            # Claimed after the lock and reset so a second instance exits
            # on the lock before it can touch the pin.
            pin = digitalio.DigitalInOut(button_attr)
            pin.direction = digitalio.Direction.INPUT
            pin.pull = digitalio.Pull.UP
            button = lambda: not pin.value  # active-low: pulled up, pressed = 0
            debouncer = Debouncer(long_s=args.long_press_s)

        # Setup -- producer warm-up especially, ~1s for the Coinbase SDK --
        # happened on this clock's time. Without a reset, frame 1 is due
        # before the loop even starts and gets booked as ~60 dropped frames.
        clock.reset()
        renders, pushes, frames_pushing = run_loop(
            comp, store, switcher, clock, stopping, seconds=args.seconds,
            button=button, debouncer=debouncer)
    except KeyboardInterrupt:
        pass
    finally:
        if pin is not None:
            pin.deinit()  # release the line for the next run or the bench
        if producers is not None:
            producers.stop()
        display.fill(0)
        display.show()
        lock.close()  # releases the flock
        print(clock.summary())
        if producers is not None:
            print(producers.summary())
        if sched is not None:
            print(sched.summary())
        if args.stats:
            print(f"renders: {renders}, pushes: {pushes} over {frames_pushing}/{clock.frames} frames")


if __name__ == "__main__":
    main()
