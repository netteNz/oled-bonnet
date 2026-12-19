"""Open-Meteo weather: one request feeds the sky, now, hourly and forecast views.

The request asks for the current conditions, the next 12 hours and the next
3 days at once. One poll every 10 minutes is a quarter of Open-Meteo's
courtesy budget and, more to the point, means every weather view reads the
same moment of the same model run -- four producers polling at staggered
times could show a "now" that disagrees with the hourly strip beside it.

Parsers are pure functions over the decoded JSON (design rule 4), so the
tests run against a fixture file with no network. A JSON `null` -- common
for precipitation probability -- becomes `None` and the view draws "--"; a
missing *section* raises, which the producer thread counts as an error and
lets the old values age out via the TTL instead of showing half a forecast.

Icons are 10x10 bool bitmaps built from string literals and numpy only: no
PIL anywhere under `hud/`.
"""

import json
import urllib.parse
import urllib.request
from typing import TYPE_CHECKING

import numpy as np

from oled_hud.hud.producers import Producer

if TYPE_CHECKING:  # sky.py imports this module (re-export); avoid the cycle
    from oled_hud.hud.sky import Location

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

# 13 samples, not 12: Open-Meteo's hourly series starts at the *current* hour
# (index 0, timestamped at the top of the hour), so index 12 is "+12h". With
# 12 samples the last would be +11h and the "+12h" label would lie.
HOURLY_COUNT = 13
DAILY_COUNT = 3


def _opt(value: object) -> float | None:
    """JSON null -> None, anything else -> float."""
    return None if value is None else float(value)


# -- Parsers -----------------------------------------------------------------

def parse_current(data: dict) -> dict[str, object]:
    """`current=` block -> Store values. `wx.temp` keeps its old meaning."""
    cur = data["current"]
    return {
        "wx.temp": float(cur["temperature_2m"]),
        "wx.feels": float(cur["apparent_temperature"]),
        "wx.rh": float(cur["relative_humidity_2m"]),
        "wx.wind": float(cur["wind_speed_10m"]),
        "wx.wind_dir": float(cur["wind_direction_10m"]),
        "wx.code": int(cur["weather_code"]),
    }


def parse_hourly(data: dict) -> dict[str, object]:
    """`hourly=` block -> `wx.hourly`: tuple of
    (iso_time, temp, pop | None, code | None).

    `iso_time` is local (the request says `timezone=auto`), so the hour label
    needs no conversion. A null *temperature* would make a hole in the
    polyline, so it is an error (raises) rather than a gap; pop and code may
    be null and simply draw "--" / no icon.
    """
    h = data["hourly"]
    out = tuple(
        (str(t), float(temp), _opt(pop), None if code is None else int(code))
        for t, temp, pop, code in zip(
            h["time"], h["temperature_2m"], h["precipitation_probability"],
            h["weather_code"])
    )
    if not out:
        raise ValueError("empty hourly series")
    return {"wx.hourly": out}


def parse_daily(data: dict) -> dict[str, object]:
    """`daily=` block -> `wx.daily`: tuple of (iso_date, code, hi, lo, pop | None)."""
    d = data["daily"]
    out = tuple(
        (str(date), int(code), float(hi), float(lo), _opt(pop))
        for date, code, hi, lo, pop in zip(
            d["time"], d["weather_code"], d["temperature_2m_max"],
            d["temperature_2m_min"], d["precipitation_probability_max"])
    )
    if not out:
        raise ValueError("empty daily series")
    return {"wx.daily": out}


def parse_all(data: dict) -> dict[str, object]:
    return {**parse_current(data), **parse_hourly(data), **parse_daily(data)}


# -- WMO codes ---------------------------------------------------------------

def _codes(*groups: tuple[range | tuple[int, ...], str, str | None]) -> dict[int, tuple[str, str | None]]:
    return {c: (word, icon) for codes, word, icon in groups for c in codes}


#: weather code -> (word of at most 6 chars, icon key)
WMO = _codes(
    ((0,), "clear", "sun"),
    ((1, 2), "partly", "partly"),
    ((3,), "cloudy", "cloud"),
    ((45, 48), "fog", "fog"),
    (range(51, 58), "drizl", "drizzle"),
    (list(range(61, 68)) + [80, 81, 82], "rain", "rain"),
    (list(range(71, 78)) + [85, 86], "snow", "snow"),
    (range(95, 100), "storm", "storm"),
)


def describe(code: float) -> tuple[str, str | None]:
    return WMO.get(int(code), ("?", None))


# -- Icons -------------------------------------------------------------------

def _icon(*rows: str) -> np.ndarray:
    assert len(rows) == 10 and all(len(r) == 10 for r in rows), rows
    return np.array([[c == "#" for c in r] for r in rows], dtype=bool)


_CLOUD = ("....##....",
          "..######..",
          ".########.",
          "##########",
          ".########.")

ICONS: dict[str, np.ndarray] = {
    "sun": _icon("....##....",
                 ".#......#.",
                 "...####...",
                 "..######..",
                 "#.######.#",
                 "#.######.#",
                 "..######..",
                 "...####...",
                 ".#......#.",
                 "....##...."),
    "partly": _icon("..#.......",
                    "#.###.#...",
                    ".#####....",
                    "#.###.##..",
                    "..#.######",
                    "..########",
                    "..########",
                    "...######.",
                    "..........",
                    ".........."),
    "cloud": _icon("..........", "..........", *_CLOUD, "..........", "..........", ".........."),
    "fog": _icon("..........",
                 "..######..",
                 ".########.",
                 "..........",
                 "##########",
                 "..........",
                 ".########.",
                 "..........",
                 "##########",
                 ".........."),
    "drizzle": _icon("..........",
                     "....##....",
                     "..######..",
                     ".########.",
                     "##########",
                     ".########.",
                     "..........",
                     ".#..#..#..",
                     "..........",
                     "..#..#..#."),
    "rain": _icon("..........",
                  "....##....",
                  "..######..",
                  ".########.",
                  "##########",
                  ".########.",
                  "..........",
                  ".#..#..#..",
                  "#..#..#...",
                  ".........."),
    "snow": _icon("..........",
                  "....##....",
                  "..######..",
                  ".########.",
                  "##########",
                  ".########.",
                  "..........",
                  ".#..#..#..",
                  "..........",
                  "#..#..#..."),
    "storm": _icon("....##....",
                   "..######..",
                   ".########.",
                   "##########",
                   ".########.",
                   "....##....",
                   "...##.....",
                   "..####....",
                   "....#.....",
                   "...#......"),
}


# -- Large icons (20x20, for the `now` view) ---------------------------------
# Hand-drawn for the 20px grid rather than upscaled from the 10x10 set: a 2x
# repeat of those turns every curve into a staircase of 2px blocks.

def _icon20(*rows: str) -> np.ndarray:
    assert len(rows) == 20 and all(len(r) == 20 for r in rows), [len(r) for r in rows]
    return np.array([[c == "#" for c in r] for r in rows], dtype=bool)


# Cloud body shared by rain/drizzle/snow/fog (10 rows, cols 1-18).
_CLOUD20 = (
    "......######........",
    ".....########.#####.",
    "....###############.",
    "..#################.",
    ".##################.",
    ".##################.",
    ".##################.",
    ".##################.",
    "..################..",
    "....############....",
)

ICONS_LARGE: dict[str, np.ndarray] = {
    "sun": _icon20(
        ".........##.........",
        ".........##.........",
        "..#......##......#..",
        "...#............#...",
        ".......######.......",
        ".....##########.....",
        "....############....",
        "....############....",
        "....############....",
        "###.############.###",
        "###.############.###",
        "....############....",
        "....############....",
        "....############....",
        ".....##########.....",
        ".......######.......",
        "...#............#...",
        "..#......##......#..",
        ".........##.........",
        ".........##.........",
    ),
    "partly": _icon20(
        "......##............",
        ".#....##....#.......",
        "..#........#........",
        ".....####...........",
        "....######..........",
        "##.########.##......",
        "##.########.........",
        "....######..........",
        ".....####.....####..",
        "...........########.",
        ".........###########",
        ".......#############",
        "......##############",
        "......##############",
        "......##############",
        ".......#############",
        "........############",
        ".........#########..",
        "....................",
        "....................",
    ),
    # Layered: a second cloud peeks out behind the front one, with a 1px
    # gap between them so the two read as separate shapes.
    "cloud": _icon20(
        "............###.....",
        "..........#######...",
        ".........#########..",
        "........###########.",
        "........############",
        "...........#########",
        "..............######",
        "......######........",
        ".....########.#####.",
        "....###############.",
        "..#################.",
        ".##################.",
        ".##################.",
        ".##################.",
        ".##################.",
        "..################..",
        "....############....",
        "....................",
        "....................",
        "....................",
    ),
    "fog": _icon20(
        "......######........",
        ".....########.#####.",
        "....###############.",
        "..#################.",
        ".##################.",
        "..################..",
        "....................",
        "....................",
        "..################..",
        "..################..",
        "....................",
        "....................",
        "....################",
        "....################",
        "....................",
        "....................",
        "..############......",
        "..############......",
        "....................",
        "....................",
    ),
    "drizzle": _icon20(
        *_CLOUD20,
        "....................",
        "...#...#...#...#....",
        "...#...#...#...#....",
        "....................",
        "....................",
        ".....#...#...#...#..",
        ".....#...#...#...#..",
        "....................",
        "....................",
        "....................",
    ),
    "rain": _icon20(
        *_CLOUD20,
        "....................",
        ".....#...#...#...#..",
        "....#...#...#...#...",
        "...#...#...#...#....",
        "....................",
        ".......#...#...#....",
        "......#...#...#.....",
        ".....#...#...#......",
        "....................",
        "....................",
    ),
    "snow": _icon20(
        *_CLOUD20,
        "....................",
        "....#.....#.....#...",
        "...###...###...###..",
        "....#.....#.....#...",
        "....................",
        ".......#.....#......",
        "......###...###.....",
        ".......#.....#......",
        "....................",
        "....................",
    ),
    "storm": _icon20(
        "......######........",
        ".....########.#####.",
        "....###############.",
        "..#################.",
        ".##################.",
        ".##################.",
        ".##################.",
        "..################..",
        "....############....",
        "....................",
        ".........#####......",
        "........#####.......",
        ".......#####........",
        "......##########....",
        "..........#####.....",
        ".........#####......",
        "........#####.......",
        ".......####.........",
        "......###...........",
        ".....##.............",
    ),
}


# -- Wind --------------------------------------------------------------------

COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")

# Unit step (dx, dy) per compass index; y grows downward, so north is -1.
_STEPS = ((0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1))


def compass_index(degrees: float) -> int:
    """8 sectors centred on N, NE, ...: 22.5-degree half-width, so 22.4 is
    still N and 22.5 tips into NE."""
    return int(((degrees % 360.0) + 22.5) // 45.0) % 8


def compass(degrees: float) -> str:
    """Where the wind comes *from*, the way forecasts name it."""
    return COMPASS[compass_index(degrees)]


def wind_arrow(degrees: float, size: int = 7) -> np.ndarray:
    """(size, size) arrow showing where the wind blows *toward*.

    Meteorological degrees say where wind comes from, so the arrow points
    the opposite way (+180). Drawn procedurally: a shaft through the centre
    plus two head pixels at +-135 degrees from the travel direction, which
    on an 8-point grid are exact integer steps (rotation by 45-degree
    multiples maps the step table onto itself).
    """
    toward = (compass_index(degrees) + 4) % 8
    dx, dy = _STEPS[toward]
    c = size // 2
    bmp = np.zeros((size, size), dtype=bool)
    for k in range(-c, c + 1):
        bmp[c + k * dy, c + k * dx] = True
    tx, ty = c + c * dx, c + c * dy
    for rot in (3, -3):  # +-135 degrees
        wx, wy = _STEPS[(toward + rot) % 8]
        bmp[ty + wy, tx + wx] = True
    return bmp


# -- Producer ----------------------------------------------------------------

class OpenMeteoWeather(Producer):
    """Current conditions, 12-hour (13-sample) and 3-day forecast. Polled every 10
    minutes: Open-Meteo's own model updates are slower than that, and a
    40-minute TTL (the usual four intervals) rides out a flaky connection
    without showing numbers from hours ago."""

    name = "weather"
    interval = 600.0

    def __init__(self, loc: "Location", unit: str = "fahrenheit", *, timeout: float = 10.0):
        self.url = OPEN_METEO_URL + "?" + urllib.parse.urlencode({
            "latitude": f"{loc.lat:.4f}",
            "longitude": f"{loc.lon:.4f}",
            "current": ",".join((
                "temperature_2m", "apparent_temperature", "relative_humidity_2m",
                "wind_speed_10m", "wind_direction_10m", "weather_code")),
            "hourly": "temperature_2m,precipitation_probability,weather_code",
            "forecast_hours": HOURLY_COUNT,
            "daily": ",".join((
                "weather_code", "temperature_2m_max", "temperature_2m_min",
                "precipitation_probability_max")),
            "forecast_days": DAILY_COUNT,
            "temperature_unit": unit,
            "wind_speed_unit": "mph",
            # Local dates: "today" in the forecast view must be the user's
            # today, not UTC's.
            "timezone": "auto",
        })
        self.timeout = timeout

    def poll(self) -> dict[str, object]:
        with urllib.request.urlopen(self.url, timeout=self.timeout) as resp:
            return parse_all(json.load(resp))
