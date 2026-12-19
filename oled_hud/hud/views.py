"""HUD views (Phase H1 local-system view; Phase H2 the rest).

A view turns a `Store` snapshot into pixels and nothing else: it owns no
timer, no polling and no panel. That keeps the H2 scheduler free to decide
*when* a view is drawn without the view having an opinion, and keeps this
module testable against a dict with no hardware anywhere. `View.refresh` is
the one exception -- a hook for a view whose pixels depend on wall-clock time
rather than any `Reading`, so it still has no polling and no panel, just a
cadence the scheduler honors alongside `store.version`.

Layout is computed from the font rather than hardcoded, because the two
vendored fonts give different budgets -- Spleen 5x8 fits 4 lines of 25
characters, Tom Thumb 4x6 fits 5 lines of 32 -- and the point of shipping
both was to be able to choose on the panel. Rows marked optional are dropped
first when the font only affords four lines.

Every value goes through `fmt()`, which is the single place a stale or
missing reading becomes "--" -- including the ones that need a conversion
first, which is what `fmt`'s `transform` hook is for. Scattering that check
through the layout is how a HUD ends up displaying one field's last-known
number forever.
"""

import datetime
import math
import time
from collections.abc import Callable

import numpy as np

from oled_hud.hud import HEIGHT, WIDTH
from oled_hud.hud.font import Font, load as load_font, upscale
from oled_hud.hud.producers import format_uptime
from oled_hud.hud.sky import Location, MoonPhase, moon_phase, sun_times
from oled_hud.hud.store import Snapshot
from oled_hud.hud.weather import DAILY_COUNT, ICONS, ICONS_LARGE, compass, describe, wind_arrow
from oled_hud.pack import pack_bits

MISSING = "--"

_WEEKDAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]


def fmt(snap: Snapshot, key: str, spec: str = "{:.1f}", *, now: float,
        transform: Callable[[object], object] | None = None) -> str:
    """Format one reading, or MISSING if it is absent or aged out.

    `transform` runs between the reading and the spec, for values that need
    a conversion rather than a format -- uptime seconds into "5h18m". It is
    deliberately applied *after* the freshness check, so a stale reading
    costs nothing and can never reach a transform expecting a live value.
    """
    reading = snap.get(key)
    if reading is None or not reading.fresh(now):
        return MISSING
    value = transform(reading.value) if transform is not None else reading.value
    return spec.format(value)


def row(fields: list[str], cols: int) -> str:
    """Spread `fields` across `cols`: first flush left, last flush right,
    any middle ones evenly spaced between.

    Packing several fields per line is what lets the 4-line font carry the
    same content as the 5-line one. A two-field row on a 25-column panel
    leaves a dozen dead columns in the middle of every line; three fields
    use that space instead of buying a fifth line of smaller type.

    If the fields can't all fit, the first is truncated: the later ones are
    measurements (a temperature, a percentage) and the first is the label
    that introduces them, and a clipped label still reads.
    """
    fields = [f for f in fields if f]
    if not fields:
        return ""
    if len(fields) == 1:
        return fields[0][:cols]

    gaps = len(fields) - 1
    space = cols - sum(len(f) for f in fields)
    if space < gaps:
        fields = [fields[0][: max(0, len(fields[0]) + space - gaps)]] + fields[1:]
        space = cols - sum(len(f) for f in fields)
    base, extra = divmod(space, gaps)

    out = fields[0]
    for i, field in enumerate(fields[1:]):
        out += " " * (base + (1 if i < extra else 0)) + field
    # Truncating the first field can still leave an over-long line if a
    # single measurement is wider than the panel; clamp rather than let it
    # run off the edge and rely on the font's clipping to hide the bug.
    return out[:cols]


class View:
    """What the H2 scheduler needs of anything it can put on the panel.

    A base class rather than a `Protocol` (contrast `compositor.Driver`,
    which is a Protocol on purpose): there, the tests deliberately pass a
    recorder instead of real hardware and there is no shared code to give
    them. Here every view's `render_into()` is the same three lines --
    zero the canvas, call the subclass's `render()`, pack it -- so making
    that concrete and inherited is a real saving, not an accident of taste.
    """

    #: Identifies this view to the scheduler, which selects among several
    #: by name.
    name = ""

    #: Seconds between forced re-renders even if `store.version` hasn't
    #: changed. 0 means "only a data change or a scheduler event should
    #: redraw this view" -- the H1 behavior, kept as the default so a plain
    #: `SysView` costs the scheduler nothing extra. A view whose pixels
    #: depend on wall-clock time rather than on any `Reading` (a clock)
    #: sets this instead of pretending to be a producer.
    refresh: float = 0.0

    def render(self, canvas: np.ndarray, snap: Snapshot, now: float) -> None:
        raise NotImplementedError

    def render_into(self, fb: np.ndarray, snap: Snapshot, now: float) -> None:
        """Render and pack straight into a Compositor framebuffer.

        The bool canvas is the intermediate because content lands at
        arbitrary pixel offsets, not page boundaries; `pack_bits` converts it
        to the page-major layout `Compositor.fb` and `blit()` share.
        """
        canvas = np.zeros((HEIGHT, WIDTH), dtype=bool)
        self.render(canvas, snap, now)
        fb[...] = pack_bits(canvas)


class SysView(View):
    """Host, CPU, memory, disk and network from the local-system producers."""

    name = "sys"

    def __init__(self, font: Font):
        self.font = font
        self.lines = HEIGHT // font.height
        self.cols = WIDTH // font.advance
        # Center the leftover pixels when the lines don't divide 32 evenly
        # (Tom Thumb: 5 rows of 6 leaves 2).
        self.y0 = (HEIGHT - self.lines * font.height) // 2

    def rows(self, snap: Snapshot, now: float) -> list[tuple[list[str], bool]]:
        """(fields, optional) per display row.

        Grouped by what belongs together rather than one metric per line, so
        the whole set fits four readable lines instead of needing five small
        ones. Worst case ("cpu 100%", "100.0C", "ld 12.34") is 24 of 25
        columns, so nothing truncates in practice.
        """
        return [
            (
                [
                    fmt(snap, "sys.host", "{}", now=now),
                    "up " + fmt(snap, "sys.uptime", "{}", now=now,
                                transform=format_uptime),
                ],
                False,
            ),
            (
                [
                    "cpu " + fmt(snap, "cpu.usage", "{:.0f}%", now=now),
                    fmt(snap, "cpu.temp", "{:.1f}C", now=now),
                    "ld " + fmt(snap, "load.1", "{:.2f}", now=now),
                ],
                False,
            ),
            (
                [
                    "mem " + fmt(snap, "mem.used_mb", "{:.0f}", now=now) + "/"
                    + fmt(snap, "mem.total_mb", "{:.0f}M", now=now),
                    "dsk " + fmt(snap, "disk.pct", "{:.0f}%", now=now),
                ],
                False,
            ),
            (
                [
                    fmt(snap, "net.ip", "{}", now=now),
                    fmt(snap, "disk.free_gb", "{:.1f}G", now=now),
                ],
                False,
            ),
            # Only shown by a font that affords a fifth line: the 5- and
            # 15-minute load averages, which say whether the 1-minute figure
            # on row 2 is a spike or a trend.
            (
                [
                    "ld5 " + fmt(snap, "load.5", "{:.2f}", now=now),
                    "ld15 " + fmt(snap, "load.15", "{:.2f}", now=now),
                ],
                True,
            ),
        ]

    def select(self, rows: list[tuple[list[str], bool]]) -> list[list[str]]:
        """Drop optional rows, last one first, until the set fits the font."""
        kept = list(rows)
        while len(kept) > self.lines:
            drop = next((i for i in range(len(kept) - 1, -1, -1) if kept[i][1]), None)
            if drop is None:
                del kept[self.lines :]  # nothing optional left; truncate
                break
            del kept[drop]
        return [fields for fields, _ in kept]

    def render(self, canvas: np.ndarray, snap: Snapshot, now: float) -> None:
        """Draw into a (32, 128) bool canvas. Caller clears it."""
        for i, fields in enumerate(self.select(self.rows(snap, now))):
            self.font.draw(canvas, row(fields, self.cols), 0, self.y0 + i * self.font.height)


class ClockView(View):
    """Big-type wall clock, for a HUD scheduler rotation.

    Wall time, not the monotonic clock everything else in this package is
    built on: `Store`, `ProducerThread` and `FrameClock` all use
    `time.monotonic`/`perf_counter` because a `Reading`'s age must never jump
    backwards under an NTP step. A clock has the opposite job -- show what a
    clock on the desk would show -- so it reads `wall`/`localtime` directly
    rather than going through a `Reading`, and ignores the `now` argument
    `render()` is handed (that `now` is `store.now()`, the monotonic one).
    Both hooks are injected so a test can pin the rendered string without
    depending on the test machine's timezone (pass `localtime=time.gmtime`)
    or the wall clock actually moving.

    `refresh = 1.0` asks the scheduler to redraw this view once a second, but
    "H:MM" only changes once a minute -- so 59 of every 60 renders produce a
    canvas byte-identical to the one already on screen, and the Compositor's
    diff turns those into zero pushes. That's why the gutter next to the big
    digits carries the day of week rather than seconds: a seconds readout
    would make every one of those 60 renders genuinely different and turn a
    near-free view into one that pushes every second forever.
    """

    name = "clock"
    refresh = 1.0

    def __init__(self, font: Font, *, scale: int = 4,
                 wall: Callable[[], float] = time.time,
                 localtime: Callable[[float], time.struct_time] = time.localtime):
        self.font = font
        self.scale = scale
        self.wall = wall
        self.localtime = localtime
        self.big_h = font.height * scale
        self.y0 = (HEIGHT - self.big_h) // 2

    def render(self, canvas: np.ndarray, snap: Snapshot, now: float) -> None:
        t = self.localtime(self.wall())
        # 12-hour, no leading zero ("3:04", not "03:04"); the AM/PM marker
        # goes in the gutter below rather than widening the big digits.
        text = f"{t.tm_hour % 12 or 12}:{t.tm_min:02d}"
        big = upscale(self.font.render(text), self.scale)
        h, w = big.shape
        x0 = (WIDTH - w) // 2
        canvas[self.y0 : self.y0 + h, x0 : x0 + w] |= big

        # Whatever width is left of the centered clock carries small status
        # fields -- AM/PM along the bottom, the day of week along the top when
        # it fits. Both (like the hour and minute) are stable for the whole
        # minute, keeping the byte-identical-frame property above intact.
        gutter = WIDTH - (x0 + w)
        meridiem = "AM" if t.tm_hour < 12 else "PM"
        if gutter >= self.font.measure(meridiem):
            gx = x0 + w + (gutter - self.font.measure(meridiem)) // 2
            self.font.draw(canvas, meridiem, gx, self.y0 + h - self.font.height)
        if gutter >= self.font.advance * len(_WEEKDAYS[0]):
            day = _WEEKDAYS[t.tm_wday]
            gx = x0 + w + max(0, (gutter - self.font.measure(day)) // 2)
            self.font.draw(canvas, day, gx, self.y0)


def format_usd(value: float) -> str:
    """Cents only below $1k -- past that they aren't the digits that matter
    and every character is panel width you don't have."""
    return f"${value:,.0f}" if value >= 1000 else f"${value:,.2f}"


class PortfolioView(View):
    """Two panels split by a rule: the portfolio total on the left, a fixed
    watchlist of coins on the right. Fed by `portfolio.CoinbasePortfolio`.

    Left: whole dollars in 2x type with the cents as a small superscript,
    price-tag style, so the number you glance for is the biggest thing on
    the panel. Under it, an allocation bar -- one solid segment per watched
    coin in watchlist order, 1px gaps between, and whatever the watchlist
    doesn't cover (cash, other coins) left as a hollow outline.

    Right: one small-type row per watched coin, symbol flush left and USD
    value flush right. A coin you don't hold shows $0.00 rather than
    vanishing, so the rows never reshuffle.

    The total is the whole portfolio, cash included -- the bar is what shows
    how much of it the watchlist accounts for. Staleness is judged once on
    `pf.positions`, like every other view's single-reading rule: stale data
    shows "$--" and no rows, never a frozen number.
    """

    name = "portfolio"

    #: (asset as the API names it, label on the panel), top to bottom.
    WATCHLIST = (("SOL", "SOL"), ("BTC", "BTC"), ("XRP", "XRP"), ("JUPITER", "JUP"))

    SPLIT = 62  # x of the divider; the left panel is [0, SPLIT)

    def __init__(self, font: Font, small: Font | None = None,
                 watchlist: tuple[tuple[str, str], ...] | None = None):
        self.font = font
        self.small = small or load_font("tomthumb")
        self.watchlist = self.WATCHLIST if watchlist is None else watchlist
        self.right_x = self.SPLIT + 3
        self.right_cols = (WIDTH - self.right_x) // self.small.advance
        self.row_h = HEIGHT // len(self.watchlist)

    def holdings(self, snap: Snapshot, now: float) -> tuple[float, list[tuple[str, float]]] | None:
        """(total, [(label, usd)] in watchlist order), or None if stale."""
        reading = snap.get("pf.positions")
        total = snap.get("pf.total")
        if reading is None or not reading.fresh(now) or total is None or not total.fresh(now):
            return None
        by_asset = {asset: usd for asset, _qty, usd in reading.value}
        return float(total.value), [(label, by_asset.get(asset, 0.0)) for asset, label in self.watchlist]

    def _draw_total(self, canvas: np.ndarray, total: float | None) -> None:
        if total is None:
            dollars, cents = "$--", ""
        else:
            whole = int(total)
            dollars, cents = f"${whole:,}", f"{round((total - whole) * 100) % 100:02d}"
        width = self.SPLIT - 2
        # Drop to 1x type only when 2x can't fit (a total past ~$99,999);
        # cents are the first thing to go, before the scale does.
        for scale, text_c in ((2, cents), (2, ""), (1, cents)):
            big = upscale(self.font.render(dollars), scale)
            if big.shape[1] + self.font.measure(text_c) <= width:
                break
        h, w = big.shape
        canvas[1 : 1 + h, 1 : 1 + w] |= big
        if text_c:
            self.font.draw(canvas, text_c, 2 + w, 1)

    def _draw_bar(self, canvas: np.ndarray, total: float, values: list[float]) -> None:
        """Outline across the left panel, filled per watched coin."""
        x0, x1, y0, y1 = 1, self.SPLIT - 3, 23, 30
        canvas[y0, x0 : x1 + 1] = canvas[y1, x0 : x1 + 1] = True
        canvas[y0 : y1 + 1, x0] = canvas[y0 : y1 + 1, x1] = True
        if total <= 0:
            return
        inner = x1 - x0 - 1
        x = x0 + 1
        for usd in values:
            w = int(round(inner * min(usd, total) / total))
            if w >= 2:
                # The last column of each segment is left dark as the gap.
                canvas[y0 + 2 : y1 - 1, x : x + w - 1] = True
            x += w
            if x >= x1:
                break

    def render(self, canvas: np.ndarray, snap: Snapshot, now: float) -> None:
        held = self.holdings(snap, now)
        canvas[:, self.SPLIT] = True
        if held is None:
            self._draw_total(canvas, None)
            return
        total, rows = held
        self._draw_total(canvas, total)
        self.small.draw(canvas, "TOTAL", 1, 17)
        self._draw_bar(canvas, total, [usd for _label, usd in rows])
        y_pad = (self.row_h - self.small.height) // 2
        for i, (label, usd) in enumerate(rows):
            text = row([label, format_usd(usd)], self.right_cols)
            self.small.draw(canvas, text, self.right_x, i * self.row_h + y_pad)


def format_hm12(unix: float | None,
                localtime: Callable[[float], time.struct_time] = time.localtime) -> str:
    """"7:08a" -- one-letter meridiem, because "7:08 AM" is three columns
    the sky view's rows don't have."""
    if unix is None:
        return MISSING
    t = localtime(unix)
    return f"{t.tm_hour % 12 or 12}:{t.tm_min:02d}{'a' if t.tm_hour < 12 else 'p'}"


def moon_disc(phase: MoonPhase, size: int, *, south: bool = False) -> np.ndarray:
    """(size, size) bool bitmap of the moon at `phase`: a 1px outline (so a
    new moon is still a visible circle, not a hole in the panel) with the
    lit part filled.

    The terminator is an ellipse: on each row, at half-width w, it sits at
    x = cos(2*pi*cycle) * w -- at w (nothing lit) for a new moon, at 0 for a
    quarter, at -w (all lit) for full. Waxing light is on the right as seen
    from the northern hemisphere; `south` mirrors it.
    """
    r = size / 2.0
    c = (np.arange(size) + 0.5 - r) / r
    y, x = np.meshgrid(c, c, indexing="ij")
    d2 = x * x + y * y
    inside = d2 <= 1.0
    ring = inside & (d2 >= (1.0 - 1.5 / r) ** 2)
    w = np.sqrt(np.clip(1.0 - y * y, 0.0, None))
    edge = math.cos(2 * math.pi * phase.cycle) * w
    lit = inside & ((x > edge) if phase.waxing else (x < -edge))
    disc = ring | lit
    return disc[:, ::-1] if south else disc


def draw_temp(canvas: np.ndarray, font: Font, temp: str, x0: int) -> int:
    """Temperature in 2x type with a drawn degree ring -- the vendored fonts
    are ASCII-only, so there's no glyph for one. Returns the x just past the
    "F" so a caller can lay things out to its right."""
    big = upscale(font.render(temp), 2)
    h, w = big.shape
    canvas[0:h, x0 : x0 + w] |= big
    x = x0 + w + 1
    if temp == MISSING:
        return x
    canvas[1, x + 1 : x + 3] = canvas[4, x + 1 : x + 3] = True
    canvas[2:4, x] = canvas[2:4, x + 3] = True
    unit = upscale(font.render("F"), 2)
    canvas[0 : unit.shape[0], x + 5 : x + 5 + unit.shape[1]] |= unit
    return x + 5 + unit.shape[1]


class SkyView(View):
    """The moon at tonight's phase, outdoor temperature, sunrise and sunset.

        (moon)  54'F       waning
        (disc)  (2x)     crescent
        (    )  rise 6:58a    27%
        (    )  set  6:33p

    Everything but the temperature is computed (`sky.py`), not fetched, so
    the only thing that can go "--" is `wx.temp` -- through `fmt()` and the
    producer's TTL like any other reading. Sun times are cached per local
    date, since they only change at midnight.

    Wall time for the same reason as `ClockView`: the moon's phase and which
    day's sunrise to show are calendar facts, not `Reading` ages. Both hooks
    are injected so tests pin the date without the machine's timezone.
    `refresh = 60` re-renders once a minute -- the moon's illuminated
    percentage moves a point every few hours, so nearly every one of those
    renders is byte-identical and the Compositor pushes nothing.
    """

    name = "sky"
    refresh = 60.0

    MOON = 30  # disc diameter in px, 1px margin inside the 32px panel

    def __init__(self, font: Font, loc: Location, *,
                 wall: Callable[[], float] = time.time,
                 localtime: Callable[[float], time.struct_time] = time.localtime):
        self.font = font
        self.loc = loc
        self.wall = wall
        self.localtime = localtime
        self.x0 = self.MOON + 5  # text column, right of the disc
        self._sun_date: tuple[int, int, int] | None = None
        self._sun: tuple[float, float] | None = None

    def sun(self, t: time.struct_time) -> tuple[float, float] | None:
        date = (t.tm_year, t.tm_mon, t.tm_mday)
        if date != self._sun_date:
            self._sun_date, self._sun = date, sun_times(*date, self.loc)
        return self._sun

    def render(self, canvas: np.ndarray, snap: Snapshot, now: float) -> None:
        f = self.font
        wall = self.wall()
        t = self.localtime(wall)
        phase = moon_phase(wall)

        y_moon = (HEIGHT - self.MOON) // 2
        canvas[y_moon : y_moon + self.MOON, 1 : 1 + self.MOON] |= moon_disc(
            phase, self.MOON, south=self.loc.lat < 0)

        draw_temp(canvas, f, fmt(snap, "wx.temp", "{:.0f}", now=now), self.x0)

        # Phase name, right-flush beside the temperature, one word a line.
        for i, word in enumerate(phase.name):
            f.draw(canvas, word, WIDTH - f.measure(word), i * f.height)

        sun = self.sun(t)
        rise, set_ = (None, None) if sun is None else sun
        cols = (WIDTH - self.x0) // f.advance
        y_rise = HEIGHT - 2 * f.height
        f.draw(canvas, row(["rise " + format_hm12(rise, self.localtime),
                            f"{round(phase.lit * 100)}%"], cols), self.x0, y_rise)
        f.draw(canvas, "set  " + format_hm12(set_, self.localtime), self.x0, y_rise + f.height)


class AlertView(View):
    """Firing-alert banner, shown by the scheduler while a threshold holds.

    Takes the alert to display through `show()` rather than through
    `render()`'s signature, so it still satisfies the plain `View` contract
    everything else in the rotation is treated through -- the scheduler is
    the only thing in H2 that knows `alerts.py` exists; this view just draws
    whatever it's handed and shows nothing at all if it's handed nothing.

    The rule's own value goes through `fmt()`, exactly like `SysView`'s
    rows, so a reading that goes stale *while its own alert is on screen*
    still degrades to "--" instead of the last number that triggered it --
    the alert's existence should never make a number look more current than
    the freshness discipline everywhere else in this module allows.
    """

    name = "alert"
    refresh = 1.0  # keeps the elapsed-time readout ticking once a second

    def __init__(self, font: Font, label_font: Font | None = None):
        self.font = font
        self.label_font = label_font or font
        self._alert = None

    def show(self, alert) -> None:
        """Set the alert to display. `alert=None` blanks the view."""
        self._alert = alert

    def render(self, canvas: np.ndarray, snap: Snapshot, now: float) -> None:
        if self._alert is None:
            return
        rule = self._alert.rule

        label = upscale(self.label_font.render(rule.label), 2)
        lh, lw = label.shape
        lx = max(0, (WIDTH - lw) // 2)
        visible = min(lw, WIDTH - lx)
        canvas[:lh, lx : lx + visible] |= label[:, :visible]

        value = fmt(snap, rule.key, rule.spec, now=now)
        age = format_uptime(max(0.0, now - self._alert.since))
        line = f"{rule.key} {value}  {age}"
        y = lh + 1
        if y + self.font.height <= HEIGHT:
            self.font.draw(canvas, line, 2, y)



def _fresh_value(snap: Snapshot, key: str, now: float):
    """A reading's value, or None if absent or aged out -- the composite
    readings (hourly/daily tuples) can't go through `fmt()`, so this is the
    same freshness rule for them."""
    reading = snap.get(key)
    if reading is None or not reading.fresh(now):
        return None
    return reading.value


class WeatherNowView(View):
    """Current conditions in three blocks, each at least 2px from the next:

        54'F        (20x20)   cloudy
        feels 51    ( icon )  RH 62%
                              11mph ->W

    Left: temperature in 2x type and feels-like. Middle: a 20x20 condition
    icon, vertically centred. Right: condition word, humidity, wind. The
    icon sits at a fixed x just past the widest temperature we draw ("-10F"
    or "100F" -- 46px), so it never moves between readings.
    """

    name = "now"

    ICON_X = 48
    TEXT_X = 71  # icon ends at x=67; 3px gap

    def __init__(self, font: Font):
        self.font = font

    def render(self, canvas: np.ndarray, snap: Snapshot, now: float) -> None:
        f = self.font
        draw_temp(canvas, f, fmt(snap, "wx.temp", "{:.0f}", now=now), 0)
        f.draw(canvas, "feels " + fmt(snap, "wx.feels", "{:.0f}", now=now), 0, 18)

        x = self.TEXT_X
        code = _fresh_value(snap, "wx.code", now)
        word, icon = describe(code) if code is not None else (MISSING, None)
        f.draw(canvas, word, x, 1)
        # Unknown code or stale data: no icon rather than a misleading one.
        if icon is not None:
            y = (HEIGHT - 20) // 2
            canvas[y : y + 20, self.ICON_X : self.ICON_X + 20] |= ICONS_LARGE[icon]
        f.draw(canvas, "RH " + fmt(snap, "wx.rh", "{:.0f}%", now=now), x, 12)

        y = 23
        f.draw(canvas, fmt(snap, "wx.wind", "{:.0f}mph", now=now), x, y)
        deg = _fresh_value(snap, "wx.wind_dir", now)
        if deg is not None and _fresh_value(snap, "wx.wind", now) is not None:
            ax = x + f.measure("100mph") + 2
            canvas[y : y + 7, ax : ax + 7] |= wind_arrow(deg)
            f.draw(canvas, compass(deg), ax + 9, y)


def _polyline(canvas: np.ndarray, pts: list[tuple[int, int]]) -> None:
    """Connect integer points with 1px lines. Steps are the longer axis, so
    steep segments have no gaps."""
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        n = max(abs(x1 - x0), abs(y1 - y0), 1)
        xs = np.rint(np.linspace(x0, x1, n + 1)).astype(int)
        ys = np.rint(np.linspace(y0, y1, n + 1)).astype(int)
        canvas[ys, xs] = True


def hour_label(iso: str) -> str:
    """"2026-10-05T15:00" -> "3p". The series is already local time
    (`timezone=auto`), so this is a slice, not a conversion."""
    hour = int(iso[11:13])
    return f"{hour % 12 or 12}{'a' if hour < 12 else 'p'}"


class HourlyView(View):
    """The next 12 hours, split into a graph and a strip.

    Left 62px: temperature as a polyline with a tick at every hour, a 3px
    dot at "now", the series high/low above and "now" / "+12h" below. A
    first version put a bare 98px line and rain bars on the whole panel and
    was hard to read, so the graph is smaller and the rain chance moved to
    the strip as numbers.

    Right 64px: two 32px columns for +6h and +12h, laid out like a
    `ForecastView` column: hour, icon, temperature, rain chance.

    Open-Meteo's hourly series starts at the *current* hour (index 0), so
    index 6 is +6h and index 12 is +12h; `weather.HOURLY_COUNT` is 13 for
    that reason.

    Autoscaled to the data's min/max but never tighter than `MIN_RANGE_F`
    degrees (same idea as `MIN_RANGE_FRACTION` in demos/btc_sparkline.py): a
    flat 52-53F day would otherwise be stretched into a dramatic swing. A
    fixed degree floor rather than a fraction because a fraction of a
    Fahrenheit value near 0 is meaningless.
    """

    name = "hourly"

    MIN_RANGE_F = 8.0
    GRAPH_W = 62          # graph occupies x [0, GRAPH_W)
    DIVIDER_X = 63
    STRIP_X = 64
    COL_W = 32
    STRIP_HOURS = (6, 12)  # indices into the series == hours ahead
    X_FIRST, X_LAST = 3, 58
    Y_TOP, Y_BOTTOM = 8, 22  # temperature plot rows, inclusive

    def __init__(self, small: Font | None = None, font: Font | None = None):
        self.small = small or load_font("tomthumb")
        self.font = font or load_font("spleen")

    def _graph(self, canvas: np.ndarray, hourly: tuple) -> None:
        s = self.small
        temps = [h[1] for h in hourly]
        lo, hi = min(temps), max(temps)
        span = hi - lo
        if span < self.MIN_RANGE_F:
            mid = (hi + lo) / 2  # centre the flat stretch, don't pin it low
            lo, hi = mid - self.MIN_RANGE_F / 2, mid + self.MIN_RANGE_F / 2
            span = self.MIN_RANGE_F
        n = len(hourly)
        height = self.Y_BOTTOM - self.Y_TOP
        xs = [self.X_FIRST + round(i * (self.X_LAST - self.X_FIRST) / max(n - 1, 1))
              for i in range(n)]
        ys = [self.Y_TOP + round((hi - t) / span * height) for t in temps]
        _polyline(canvas, list(zip(xs, ys)))
        # 3px vertical tick at each hour so the sample points are visible
        # on the line; the first is replaced by a filled dot below.
        for x, y in zip(xs[1:], ys[1:]):
            canvas[y - 1 : y + 2, x] = True
        canvas[ys[0] - 1 : ys[0] + 2, xs[0] - 1 : xs[0] + 2] = True
        # Axis ticks under the 0h / 6h / 12h samples tie the graph to the strip.
        for idx in (0, *self.STRIP_HOURS):
            if idx < n:
                canvas[self.Y_BOTTOM + 2 : self.Y_BOTTOM + 4, xs[idx]] = True

        s.draw(canvas, f"H{max(temps):.0f} L{min(temps):.0f}", 0, 0)
        s.draw(canvas, "now", 0, 27)
        s.draw(canvas, "+12h", self.GRAPH_W - s.measure("+12h"), 27)

    def _strip(self, canvas: np.ndarray, hourly: tuple | None) -> None:
        f, s = self.font, self.small
        for k, idx in enumerate(self.STRIP_HOURS):
            cx = self.STRIP_X + k * self.COL_W + self.COL_W // 2

            def centered(font: Font, text: str, y: int) -> None:
                font.draw(canvas, text, cx - font.measure(text) // 2, y)

            if hourly is None or idx >= len(hourly):
                centered(f, MISSING, 14)
                continue
            iso, temp, pop, code = hourly[idx]
            centered(s, hour_label(iso), 0)
            icon = describe(code)[1] if code is not None else None
            if icon is not None:
                canvas[7:17, cx - 5 : cx + 5] |= ICONS[icon]
            centered(f, f"{temp:.0f}", 18)
            centered(s, MISSING if pop is None else f"{pop:.0f}%", 27)

    def render(self, canvas: np.ndarray, snap: Snapshot, now: float) -> None:
        hourly = _fresh_value(snap, "wx.hourly", now)
        canvas[:, self.DIVIDER_X] = True
        if hourly:
            self._graph(canvas, hourly)
        else:
            self.font.draw(canvas, MISSING, (self.GRAPH_W - self.font.measure(MISSING)) // 2, 14)
        self._strip(canvas, hourly or None)


class ForecastView(View):
    """Three day columns: label, icon, hi/lo, chance of rain."""

    name = "forecast"

    COL_W = 42

    def __init__(self, font: Font, small: Font | None = None):
        self.font = font
        self.small = small or load_font("tomthumb")

    @staticmethod
    def day_label(iso: str, index: int) -> str:
        if index == 0:
            return "TODAY"
        return _WEEKDAYS[datetime.date.fromisoformat(iso).weekday()]

    def render(self, canvas: np.ndarray, snap: Snapshot, now: float) -> None:
        f, s = self.font, self.small
        daily = _fresh_value(snap, "wx.daily", now)
        for i in range(DAILY_COUNT):
            x0 = i * self.COL_W + 1
            cx = x0 + self.COL_W // 2

            def centered(font: Font, text: str, y: int) -> None:
                font.draw(canvas, text, cx - font.measure(text) // 2, y)

            if daily is None or i >= len(daily):
                centered(f, MISSING, 14)
                continue
            iso, code, hi, lo, pop = daily[i]
            centered(s, self.day_label(iso, i), 0)
            icon = describe(code)[1]
            if icon is not None:
                canvas[7:17, cx - 5 : cx + 5] |= ICONS[icon]
            centered(f, f"{hi:.0f}/{lo:.0f}", 18)
            centered(s, MISSING if pop is None else f"{pop:.0f}%", 27)
