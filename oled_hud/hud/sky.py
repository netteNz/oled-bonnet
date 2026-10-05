"""Sun, moon and outdoor temperature for `views.SkyView`.

Sunrise/sunset and the moon's phase are pure functions of the date and the
location, so they're computed here on the Pi rather than fetched: nothing to
go stale, no API key, nothing that fails when the network does. Only the
temperature needs the outside world, and it comes through `OpenMeteoWeather`
-- an ordinary `Producer`, so a failed poll ages `wx.temp` out to "--" via
the TTL like every other reading.

Accuracy is HUD-grade, not almanac-grade, and that's deliberate:

- Sun: the NOAA sunrise equation (mean anomaly, equation of center, solar
  declination, -0.833 deg for refraction and the solar disc). Within a
  minute or two at mid latitudes -- below what an "H:MM" readout shows.
- Moon: Meeus's low-precision phase angle (Astronomical Algorithms ch. 48,
  the six-term correction to the mean elongation). Good to a few hours,
  which moves the illuminated percentage by at most a point or two.

The location comes from .env.secrets (SKY_LAT / SKY_LON, decimal degrees,
east and north positive) rather than a CLI flag or the systemd unit, both of
which live in the repo: a home's coordinates are exactly the kind of
personal detail the handoff's security posture says stays out of git.

Open-Meteo needs no key, and urllib keeps this free of a new dependency.
The response parser is a pure function over the decoded JSON (design rule
4), so the tests need neither the network nor a mocked HTTP layer.
"""

import json
import math
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from oled_hud.hud.portfolio import SECRETS_PATH, load_secrets
from oled_hud.hud.producers import Producer

JD_UNIX_EPOCH = 2440587.5  # Julian day of 1970-01-01 00:00 UTC
J2000 = 2451545.0

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"


@dataclass(frozen=True)
class Location:
    lat: float
    lon: float


def load_location(path: Path = SECRETS_PATH) -> Location:
    """SKY_LAT / SKY_LON from .env.secrets. Raises KeyError naming the
    missing key, so a daemon started with `sky` but no location says why."""
    values = load_secrets(path)
    return Location(float(values["SKY_LAT"]), float(values["SKY_LON"]))


def _jd(unix: float) -> float:
    return unix / 86400.0 + JD_UNIX_EPOCH


def _unix(jd: float) -> float:
    return (jd - JD_UNIX_EPOCH) * 86400.0


# -- Sun ---------------------------------------------------------------------

def sun_times(year: int, month: int, day: int,
              loc: Location) -> tuple[float, float] | None:
    """(sunrise, sunset) as unix timestamps for a calendar date at `loc`,
    or None when the sun doesn't cross the horizon that day (polar day or
    night) -- the view shows "--" rather than inventing a time.

    The date is the *local* calendar date; which UTC instants it maps to is
    handled by the longitude term, so the caller never converts timezones.
    """
    # Days since J2000 of the date's noon UTC; the 0.0008 is the NOAA
    # equation's leap-second/TT fudge.
    noon_jd = _days_from_civil(year, month, day) + JD_UNIX_EPOCH + 0.5
    n = round(noon_jd - J2000 + 0.0008)
    j_star = n - loc.lon / 360.0
    m = math.radians((357.5291 + 0.98560028 * j_star) % 360.0)
    c = 1.9148 * math.sin(m) + 0.0200 * math.sin(2 * m) + 0.0003 * math.sin(3 * m)
    lam = math.radians((math.degrees(m) + c + 180.0 + 102.9372) % 360.0)
    transit = J2000 + j_star + 0.0053 * math.sin(m) - 0.0069 * math.sin(2 * lam)
    sin_dec = math.sin(lam) * math.sin(math.radians(23.4397))
    cos_dec = math.cos(math.asin(sin_dec))
    phi = math.radians(loc.lat)
    cos_w = ((math.sin(math.radians(-0.833)) - math.sin(phi) * sin_dec)
             / (math.cos(phi) * cos_dec))
    if not -1.0 <= cos_w <= 1.0:
        return None
    w = math.degrees(math.acos(cos_w)) / 360.0
    return _unix(transit - w), _unix(transit + w)


def _days_from_civil(year: int, month: int, day: int) -> int:
    """Days since 1970-01-01 for a proleptic Gregorian date, with no
    timezone involved (Howard Hinnant's algorithm) -- `time.mktime` would
    drag the machine's local offset in, and `calendar.timegm` needs a
    struct_time just to throw most of it away."""
    year -= month <= 2
    era = (year if year >= 0 else year - 399) // 400
    yoe = year - era * 400
    doy = (153 * (month + (-3 if month > 2 else 9)) + 2) // 5 + day - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


# -- Moon --------------------------------------------------------------------

@dataclass(frozen=True)
class MoonPhase:
    #: Position in the cycle: 0 new, 0.25 first quarter, 0.5 full, 0.75 last
    #: quarter. Drives the drawn terminator and the name.
    cycle: float
    #: Illuminated fraction of the disc, 0..1.
    lit: float

    @property
    def waxing(self) -> bool:
        return self.cycle < 0.5

    @property
    def name(self) -> tuple[str, str]:
        """Two words, one per panel line -- every phase name splits cleanly
        into two, and two short lines fit beside the temperature where one
        long one ("waning crescent", 15 chars) would not."""
        # The four principal phases are instants; give each about a day
        # either side (1/30 of the cycle) and call everything between them
        # by its intermediate name.
        c = self.cycle
        for center, words in ((0.0, ("new", "moon")), (0.25, ("first", "quarter")),
                              (0.5, ("full", "moon")), (0.75, ("last", "quarter")),
                              (1.0, ("new", "moon"))):
            if abs(c - center) < 1 / 30:
                return words
        side = "waxing" if self.waxing else "waning"
        shape = "crescent" if c < 0.25 or c > 0.75 else "gibbous"
        return side, shape


def moon_phase(unix: float) -> MoonPhase:
    """Meeus ch. 48 low-precision phase at a unix time."""
    t = (_jd(unix) - J2000) / 36525.0
    d = math.radians((297.8501921 + 445267.1114034 * t) % 360.0)
    m = math.radians((357.5291092 + 35999.0502909 * t) % 360.0)
    mp = math.radians((134.9633964 + 477198.8675055 * t) % 360.0)
    # Phase angle i (0 at full, 180 at new) as 180 - true elongation.
    elongation = (math.degrees(d)
                  + 6.289 * math.sin(mp)
                  - 2.100 * math.sin(m)
                  + 1.274 * math.sin(2 * d - mp)
                  + 0.658 * math.sin(2 * d)
                  + 0.214 * math.sin(2 * mp)
                  + 0.110 * math.sin(d)) % 360.0
    lit = (1.0 - math.cos(math.radians(elongation))) / 2.0
    return MoonPhase(cycle=elongation / 360.0, lit=lit)


# -- Weather -----------------------------------------------------------------

def parse_current(data: dict) -> dict[str, object]:
    """Open-Meteo `current=temperature_2m` response -> Store values."""
    return {"wx.temp": float(data["current"]["temperature_2m"])}


class OpenMeteoWeather(Producer):
    """Current outdoor temperature. Polled every 10 minutes: Open-Meteo's
    own model updates are slower than that, and a 40-minute TTL (the usual
    four intervals) rides out a flaky connection without showing a number
    from hours ago."""

    name = "weather"
    interval = 600.0

    def __init__(self, loc: Location, unit: str = "fahrenheit", *, timeout: float = 10.0):
        self.url = OPEN_METEO_URL + "?" + urllib.parse.urlencode({
            "latitude": f"{loc.lat:.4f}",
            "longitude": f"{loc.lon:.4f}",
            "current": "temperature_2m",
            "temperature_unit": unit,
        })
        self.timeout = timeout

    def poll(self) -> dict[str, object]:
        with urllib.request.urlopen(self.url, timeout=self.timeout) as resp:
            return parse_current(json.load(resp))
