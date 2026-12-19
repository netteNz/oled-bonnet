"""Sun/moon math, the weather producer and SkyView, with no network."""

import calendar
import time

import numpy as np
import pytest

from oled_hud.hud.font import load
from oled_hud.hud.sky import (
    Location,
    MoonPhase,
    OpenMeteoWeather,
    load_location,
    moon_phase,
    parse_current,
    sun_times,
)
from oled_hud.hud.store import Reading
from oled_hud.hud.views import HEIGHT, MISSING, WIDTH, SkyView, View, format_hm12, moon_disc

NOW = 1000.0
NYC = Location(40.7128, -74.0060)
EDT = 4 * 3600


def utc(text: str) -> float:
    return calendar.timegm(time.strptime(text, "%Y-%m-%d %H:%M"))


def edt(unix: float) -> time.struct_time:
    return time.gmtime(unix - EDT)


# -- Sun ---------------------------------------------------------------------

def test_nyc_sun_times_are_within_a_few_minutes_of_the_almanac():
    # USNO, New York, 2026-10-05: rise 06:58, set 18:33 EDT.
    rise, set_ = sun_times(2026, 10, 5, NYC)
    assert abs(rise - utc("2026-10-05 10:58")) < 4 * 60
    assert abs(set_ - utc("2026-10-05 22:33")) < 4 * 60


def test_days_lengthen_toward_the_june_solstice():
    def length(m, d):
        rise, set_ = sun_times(2026, m, d, NYC)
        return set_ - rise
    assert length(12, 21) < length(3, 20) < length(6, 21)


def test_polar_night_has_no_sunrise():
    assert sun_times(2026, 12, 21, Location(78.2, 15.6)) is None  # Svalbard


# -- Moon --------------------------------------------------------------------

@pytest.mark.parametrize("when, cycle", [
    ("2024-04-08 18:21", 0.0),    # the eclipse new moon
    ("2024-04-15 19:13", 0.25),   # first quarter
    ("2024-04-23 23:49", 0.5),    # full
    ("2024-05-01 11:27", 0.75),   # last quarter
])
def test_moon_phase_matches_published_instants(when, cycle):
    got = moon_phase(utc(when)).cycle
    # Wrap-aware distance; 0.005 of a cycle is ~3.5 hours.
    assert min(abs(got - cycle), 1 - abs(got - cycle)) < 0.005


def test_full_moon_is_fully_lit_and_new_moon_dark():
    assert moon_phase(utc("2024-04-23 23:49")).lit > 0.99
    assert moon_phase(utc("2024-04-08 18:21")).lit < 0.01


@pytest.mark.parametrize("cycle, words", [
    (0.01, ("new", "moon")),
    (0.1, ("waxing", "crescent")),
    (0.25, ("first", "quarter")),
    (0.4, ("waxing", "gibbous")),
    (0.5, ("full", "moon")),
    (0.6, ("waning", "gibbous")),
    (0.75, ("last", "quarter")),
    (0.9, ("waning", "crescent")),
    (0.99, ("new", "moon")),
])
def test_phase_names(cycle, words):
    assert MoonPhase(cycle, 0.5).name == words


def test_every_phase_word_fits_the_column_beside_the_temperature():
    for cycle in np.linspace(0, 1, 200):
        assert all(len(w) <= 8 for w in MoonPhase(cycle, 0.5).name)


# -- Weather / location ------------------------------------------------------

def test_weather_symbols_still_import_from_sky():
    # weather.py is the home now; sky.py re-exports so old imports keep working.
    from oled_hud.hud import weather
    assert OpenMeteoWeather is weather.OpenMeteoWeather
    assert parse_current is weather.parse_current


def test_weather_url_carries_location_and_unit():
    url = OpenMeteoWeather(NYC).url
    assert "latitude=40.7128" in url and "longitude=-74.0060" in url
    assert "temperature_unit=fahrenheit" in url and "current=temperature_2m" in url


def test_location_comes_from_the_secrets_file(tmp_path):
    secrets = tmp_path / ".env.secrets"
    secrets.write_text("CDP_API_KEY=x\nSKY_LAT=40.7\nSKY_LON=-74.0\n")
    assert load_location(secrets) == Location(40.7, -74.0)


def test_a_missing_location_names_the_key(tmp_path):
    secrets = tmp_path / ".env.secrets"
    secrets.write_text("CDP_API_KEY=x\n")
    with pytest.raises(KeyError, match="SKY_LAT"):
        load_location(secrets)


# -- Moon disc ---------------------------------------------------------------

def test_a_new_moon_is_just_an_outline():
    disc = moon_disc(MoonPhase(0.0, 0.0), 30)
    assert disc.any() and not disc[15, 15]


def test_a_full_moon_is_filled():
    disc = moon_disc(MoonPhase(0.5, 1.0), 30)
    assert disc[15, 5] and disc[15, 15] and disc[15, 25]


def test_a_waxing_moon_is_lit_on_the_right_in_the_north():
    disc = moon_disc(MoonPhase(0.25, 0.5), 30)
    assert disc[15, 22] and not disc[15, 7]


def test_a_waning_moon_is_lit_on_the_left():
    disc = moon_disc(MoonPhase(0.75, 0.5), 30)
    assert disc[15, 7] and not disc[15, 22]


def test_the_southern_hemisphere_mirrors_the_disc():
    north = moon_disc(MoonPhase(0.25, 0.5), 30)
    assert np.array_equal(moon_disc(MoonPhase(0.25, 0.5), 30, south=True), north[:, ::-1])


# -- SkyView -----------------------------------------------------------------

WALL = utc("2026-10-05 17:00")  # 1:00 PM EDT


def sky_view(font="spleen", wall=WALL):
    return SkyView(load(font), NYC, wall=lambda: wall, localtime=edt)


def snap(temp=54.3):
    return {} if temp is None else {"wx.temp": Reading("wx.temp", temp, NOW, 60.0)}


def render(view, snapshot):
    canvas = np.zeros((HEIGHT, WIDTH), dtype=bool)
    view.render(canvas, snapshot, NOW)
    return canvas


def test_skyview_is_a_view():
    assert isinstance(sky_view(), View)


@pytest.mark.parametrize("font", ["spleen", "tomthumb", "fixed4x6"])
def test_skyview_renders_on_every_font(font):
    assert render(sky_view(font), snap()).any()


def test_a_missing_temperature_renders_without_crashing():
    with_temp = render(sky_view(), snap())
    without = render(sky_view(), snap(None))
    assert without.any() and not np.array_equal(with_temp, without)


def test_the_temperature_text_differs_by_value():
    assert not np.array_equal(render(sky_view(), snap(54.0)), render(sky_view(), snap(61.0)))


def test_renders_within_the_minute_are_byte_identical():
    assert np.array_equal(render(sky_view(wall=WALL), snap()),
                          render(sky_view(wall=WALL + 59), snap()))


def test_sun_times_are_cached_per_date(monkeypatch):
    calls = []
    import oled_hud.hud.views as views
    real = views.sun_times
    monkeypatch.setattr(views, "sun_times", lambda *a: calls.append(a) or real(*a))
    view = sky_view()
    render(view, snap())
    render(view, snap())
    assert len(calls) == 1


def test_format_hm12():
    assert format_hm12(utc("2026-10-05 10:58"), edt) == "6:58a"
    assert format_hm12(utc("2026-10-05 22:33"), edt) == "6:33p"
    assert format_hm12(utc("2026-10-05 16:05"), edt) == "12:05p"
    assert format_hm12(None) == MISSING
