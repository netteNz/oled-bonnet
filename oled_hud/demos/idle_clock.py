"""Idle-screen clock through the Compositor (H0) -- big seven-segment-style
digits with a blinking colon and a date line on the left, a small round
analog face on the right, and a slow pixel-drift so the same shapes don't
sit on the same OLED cells for hours on end.

No PIL: digits are drawn straight into a bool canvas as filled rectangles
(the same "no font file, no rasterizer" approach `oled_hud.hud.font` uses for
text), the date line reuses that module's vendored Spleen font (exactly 8px
tall -- the leftover row height under the digits), and the analog face's
ring/ticks/hands are rasterized with the same `np.linspace` parametric-line
technique `wireframe.py` uses for its cube/pyramid edges.

The two faces share one clock: same hour/minute, same drift offset, so they
read as one idle display rather than two widgets bolted together. The
analog face intentionally has no second hand -- both faces already only
repaint on a minute boundary or a colon blink (see the redraw gate below),
and a sweeping second hand would force a full redraw every frame, which is
exactly the animation an OLED idle screen (see the anti-burn-in note below)
should avoid.

The whole frame only changes on a minute boundary or a colon blink, so
`render_into` is gated the same way `coinbase_ticker.py` and
`telemetry_display.py` gate theirs: skip the (cheap but non-zero) canvas
redraw when nothing that affects it has changed since the last frame.

Anti-burn-in: this project's H4 phase (buttons + burn-in) hasn't landed yet
(see PROGRESS.md), but an idle clock is exactly the display this display
would be worst at -- the same pixels lit in the same place for hours. Rather
than wait on H4, the whole composition drifts a few pixels along a slow
circular path that completes one lap roughly every 37 minutes (prime-ish, so
it doesn't resync with the hour or the half-hour). The margins are sized to
absorb the drift without ever clipping a digit or the date line.

Run with:
    .env/bin/python3 -m oled_hud.demos.idle_clock
    .env/bin/python3 -m oled_hud.demos.idle_clock --12h
    .env/bin/python3 -m oled_hud.demos.idle_clock --seconds 120
"""

import argparse
import math
from datetime import datetime

import board
import busio
import digitalio
import numpy as np

from oled_hud.clock import FrameClock
from oled_hud.driver import PartialSSD1305
from oled_hud.hud.compositor import Compositor
from oled_hud.hud.font import load as load_font
from oled_hud.pack import pack_bits

WIDTH = 128
HEIGHT = 32

# Digit geometry, unchanged from the digits-only layout: four digits + colon
# is ~70px wide, and digit height + gap + date row lands on exactly 32px
# (Spleen's row is 8px). What moved is *where* that 70px block sits -- it now
# centers inside DIGIT_AREA_W (left of the analog face) instead of the full
# panel width.
DIGIT_W, DIGIT_H, THICK = 13, 19, 3
GAP = 3
COLON_W = 6
TOP_MARGIN = 2
DATE_Y = 23

# Analog face: radius sized to clear top/bottom with SHIFT_Y + a 1px pen
# width to spare, positioned flush toward the right edge with SHIFT_X
# clearance. DIGIT_AREA_W is what's left for the digit block -- comfortably
# more than the 70px it actually needs, so the two faces never fight over
# the same drifted pixel.
ANALOG_R = 13
ANALOG_GAP = 6  # empty column between the digit block's area and the face
ANALOG_CX = WIDTH - ANALOG_R - 4
ANALOG_CY = HEIGHT // 2
DIGIT_AREA_W = ANALOG_CX - ANALOG_R - ANALOG_GAP

SHIFT_X, SHIFT_Y = 3, 1
DRIFT_PERIOD_MIN = 37  # minutes per lap; see module docstring

# Seven-segment membership per digit: a=top, b=top-right, c=bottom-right,
# d=bottom, e=bottom-left, f=top-left, g=middle.
SEGMENTS = {
    "0": "abcdef",
    "1": "bc",
    "2": "abged",
    "3": "abgcd",
    "4": "fgbc",
    "5": "afgcd",
    "6": "afgecd",
    "7": "abc",
    "8": "abcdefg",
    "9": "abcdfg",
}


def draw_digit(canvas: np.ndarray, digit: str, x: int, y: int,
                w: int = DIGIT_W, h: int = DIGIT_H, t: int = THICK) -> None:
    """OR one digit's lit segments into `canvas` at top-left (x, y)."""
    segs = SEGMENTS[digit]
    mid = h // 2
    if "a" in segs:
        canvas[y : y + t, x + t : x + w - t] = True
    if "d" in segs:
        canvas[y + h - t : y + h, x + t : x + w - t] = True
    if "g" in segs:
        canvas[y + mid - t // 2 : y + mid - t // 2 + t, x + t : x + w - t] = True
    if "f" in segs:
        canvas[y + t : y + mid, x : x + t] = True
    if "b" in segs:
        canvas[y + t : y + mid, x + w - t : x + w] = True
    if "e" in segs:
        canvas[y + mid : y + h - t, x : x + t] = True
    if "c" in segs:
        canvas[y + mid : y + h - t, x + w - t : x + w] = True


def draw_colon(canvas: np.ndarray, x: int, y: int, h: int = DIGIT_H,
                col_w: int = COLON_W, size: int = THICK) -> None:
    """Two `size`x`size` dots, one third and two thirds down the digit row,
    centered in a `col_w`-wide column -- `size` stays segment-thickness so
    the dots read as part of the same stroke weight as the digits."""
    cx = x + (col_w - size) // 2
    top = y + h // 3 - size // 2
    bottom = y + (2 * h) // 3 - size // 2
    canvas[top : top + size, cx : cx + size] = True
    canvas[bottom : bottom + size, cx : cx + size] = True


def draw_line(canvas: np.ndarray, x0: float, y0: float, x1: float, y1: float) -> None:
    """Rasterize a line via parametric sampling -- same technique
    `wireframe.py` uses for cube/pyramid edges, clipped to the canvas."""
    steps = int(max(abs(x1 - x0), abs(y1 - y0))) + 1
    xs = np.round(np.linspace(x0, x1, steps)).astype(np.int64)
    ys = np.round(np.linspace(y0, y1, steps)).astype(np.int64)
    in_bounds = (xs >= 0) & (xs < WIDTH) & (ys >= 0) & (ys < HEIGHT)
    canvas[ys[in_bounds], xs[in_bounds]] = True


def draw_ring(canvas: np.ndarray, cx: float, cy: float, r: float) -> None:
    """A 1px-wide circle, densely enough sampled that it has no gaps."""
    steps = max(int(2 * math.pi * r * 1.5), 40)
    theta = np.linspace(0, 2 * math.pi, steps, endpoint=False)
    xs = np.round(cx + r * np.sin(theta)).astype(np.int64)
    ys = np.round(cy - r * np.cos(theta)).astype(np.int64)
    in_bounds = (xs >= 0) & (xs < WIDTH) & (ys >= 0) & (ys < HEIGHT)
    canvas[ys[in_bounds], xs[in_bounds]] = True


def draw_hand(canvas: np.ndarray, cx: float, cy: float, angle: float, length: float,
              bold: bool = False) -> None:
    """A hand from the center out to `length` at `angle` (0 = 12 o'clock,
    clockwise). `bold` adds a second line one pixel over, perpendicular to
    the hand -- the hour hand's stand-in for stroke width on a 1-bit panel,
    same trick as the cardinal ticks."""
    s, c = math.sin(angle), math.cos(angle)
    ex, ey = cx + length * s, cy - length * c
    draw_line(canvas, cx, cy, ex, ey)
    if bold:
        draw_line(canvas, cx + c, cy + s, ex + c, ey + s)


def draw_analog_face(canvas: np.ndarray, hour: int, minute: int,
                      cx: float = ANALOG_CX, cy: float = ANALOG_CY, r: float = ANALOG_R) -> None:
    """Round dial: outer ring, cardinal ticks at 12/3/6/9 (thickened the
    same way the hour hand is), a single dot at the other 8 hours, hour and
    minute hands, center pip. No second hand -- see module docstring."""
    draw_ring(canvas, cx, cy, r)

    for i in range(12):
        angle = i * (2 * math.pi / 12)
        s, c = math.sin(angle), math.cos(angle)
        if i % 3 == 0:
            sx, sy = cx + (r - 3) * s, cy - (r - 3) * c
            ex, ey = cx + r * s, cy - r * c
            draw_line(canvas, sx, sy, ex, ey)
            draw_line(canvas, sx + c, sy + s, ex + c, ey + s)
        else:
            px, py = round(cx + (r - 1) * s), round(cy - (r - 1) * c)
            if 0 <= px < WIDTH and 0 <= py < HEIGHT:
                canvas[py, px] = True

    minute_angle = 2 * math.pi * (minute / 60)
    hour_angle = 2 * math.pi * ((hour % 12 + minute / 60) / 12)
    draw_hand(canvas, cx, cy, hour_angle, r * 0.5, bold=True)
    draw_hand(canvas, cx, cy, minute_angle, r * 0.85)

    icx, icy = round(cx), round(cy)
    canvas[icy - 1 : icy + 2, icx - 1 : icx + 2] = True


def drift(now: datetime) -> tuple[int, int]:
    """Slow (dx, dy) pixel offset, one lap every DRIFT_PERIOD_MIN minutes."""
    minute_of_day = now.hour * 60 + now.minute
    angle = 2 * math.pi * (minute_of_day % DRIFT_PERIOD_MIN) / DRIFT_PERIOD_MIN
    return round(SHIFT_X * math.cos(angle)), round(SHIFT_Y * math.sin(angle))


def render_canvas(now: datetime, blink_on: bool, use_12h: bool = False) -> np.ndarray:
    """Pure render: a (HEIGHT, WIDTH) bool canvas for `now`. No hardware, no I/O."""
    canvas = np.zeros((HEIGHT, WIDTH), dtype=bool)
    dx, dy = drift(now)

    hour = now.hour % 12 or 12 if use_12h else now.hour
    digits = f"{hour:02d}{now.minute:02d}"

    total_w = 4 * DIGIT_W + 4 * GAP + COLON_W
    x = (DIGIT_AREA_W - total_w) // 2 + dx
    y = TOP_MARGIN + dy

    for ch in digits[:2]:
        draw_digit(canvas, ch, x, y)
        x += DIGIT_W + GAP
    colon_x = x
    if blink_on:
        draw_colon(canvas, colon_x, y)
    x = colon_x + COLON_W + GAP
    for ch in digits[2:]:
        draw_digit(canvas, ch, x, y)
        x += DIGIT_W + GAP

    font = load_font("spleen")
    date_str = f"{now:%a %b} {now.day}"
    date_x = (DIGIT_AREA_W - font.measure(date_str)) // 2 + dx
    font.draw(canvas, date_str, date_x, DATE_Y + dy)

    if use_12h:
        ampm = load_font("tomthumb")
        label = "PM" if now.hour >= 12 else "AM"
        ampm.draw(canvas, label, DIGIT_AREA_W - ampm.measure(label) + dx, TOP_MARGIN + dy)

    draw_analog_face(canvas, now.hour, now.minute, ANALOG_CX + dx, ANALOG_CY + dy)

    return canvas


def render_into(comp: Compositor, now: datetime, blink_on: bool, use_12h: bool) -> None:
    comp.fb[...] = pack_bits(render_canvas(now, blink_on, use_12h))


def state_key(now: datetime) -> tuple:
    """What the frame actually depends on -- re-render only when this
    changes, not every frame the loop wakes up for."""
    blink_on = now.microsecond < 500_000
    return (now.hour, now.minute, blink_on)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fps", type=float, default=4.0, help="frame loop rate")
    parser.add_argument("--12h", dest="use_12h", action="store_true", help="12-hour clock with AM/PM")
    parser.add_argument(
        "--seconds", type=float, default=0.0, help="run time; 0 runs until Ctrl+C"
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    i2c = busio.I2C(board.SCL, board.SDA)
    reset_pin = digitalio.DigitalInOut(board.D4)
    display = PartialSSD1305(WIDTH, HEIGHT, i2c, reset=reset_pin)
    display.fill(0)
    display.show()

    comp = Compositor(display)

    clock = FrameClock(args.fps)
    last_key = None
    try:
        while not args.seconds or clock.elapsed < args.seconds:
            now = datetime.now()
            key = state_key(now)
            if key != last_key:
                render_into(comp, now, key[2], args.use_12h)
                last_key = key

            comp.flush()
            clock.tick()
    except KeyboardInterrupt:
        pass
    finally:
        display.fill(0)
        display.show()
        print(clock.summary())


if __name__ == "__main__":
    main()
