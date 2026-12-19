"""Open-Meteo parsers, WMO table, icons and compass -- fixture only, no network."""

import copy
import json
import urllib.parse
from pathlib import Path

import numpy as np
import pytest

from oled_hud.hud.sky import Location
from oled_hud.hud.weather import (
    ICONS,
    ICONS_LARGE,
    WMO,
    OpenMeteoWeather,
    compass,
    describe,
    parse_all,
    parse_current,
    parse_daily,
    parse_hourly,
    wind_arrow,
)

FIXTURE = Path(__file__).parent / "fixtures" / "open_meteo.json"


@pytest.fixture
def data():
    return json.loads(FIXTURE.read_text())


def test_parse_current(data):
    assert parse_current(data) == {
        "wx.temp": 54.3, "wx.feels": 51.2, "wx.rh": 62.0,
        "wx.wind": 11.4, "wx.wind_dir": 250.0, "wx.code": 3,
    }


def test_parse_hourly_keeps_null_pop_as_none(data):
    hourly = parse_hourly(data)["wx.hourly"]
    assert len(hourly) == 13
    assert hourly[0] == ("2026-10-05T13:00", 54.3, 5.0, 3)
    assert hourly[7] == ("2026-10-05T20:00", 48.0, None, 61)


def test_parse_daily_keeps_null_pop_as_none(data):
    daily = parse_daily(data)["wx.daily"]
    assert daily[0] == ("2026-10-05", 3, 56.4, 45.8, 70.0)
    assert daily[2] == ("2026-10-07", 0, 58.9, 41.3, None)


def test_parse_all_merges_the_three_sections(data):
    assert set(parse_all(data)) == {
        "wx.temp", "wx.feels", "wx.rh", "wx.wind", "wx.wind_dir", "wx.code",
        "wx.hourly", "wx.daily"}


@pytest.mark.parametrize("section", ["current", "hourly", "daily"])
def test_a_missing_section_raises(data, section):
    broken = copy.deepcopy(data)
    del broken[section]
    with pytest.raises(KeyError):
        parse_all(broken)


def test_a_null_weather_code_is_kept_as_none(data):
    data["hourly"]["weather_code"][2] = None
    assert parse_hourly(data)["wx.hourly"][2][3] is None


def test_a_null_temperature_raises_rather_than_leaving_a_hole(data):
    data["hourly"]["temperature_2m"][3] = None
    with pytest.raises(TypeError):
        parse_hourly(data)


def test_wmo_groups():
    expect = {0: "clear", 1: "partly", 2: "partly", 3: "cloudy", 45: "fog", 48: "fog",
              51: "drizl", 57: "drizl", 61: "rain", 67: "rain", 80: "rain", 82: "rain",
              71: "snow", 77: "snow", 85: "snow", 86: "snow", 95: "storm", 99: "storm"}
    for code, word in expect.items():
        assert describe(code)[0] == word, code
    assert describe(1234) == ("?", None)
    assert all(len(word) <= 6 for word, _ in WMO.values())


def test_every_icon_key_has_a_10x10_bitmap():
    assert {icon for _, icon in WMO.values()} == set(ICONS)
    for bmp in ICONS.values():
        assert bmp.shape == (10, 10) and bmp.dtype == bool and bmp.any()


def test_large_icons_cover_every_icon_key_at_20x20():
    assert set(ICONS_LARGE) == set(ICONS)
    for key, bmp in ICONS_LARGE.items():
        assert bmp.shape == (20, 20) and bmp.dtype == bool, key
        assert 30 < bmp.sum() < 300, key  # drawn, but not a filled block
        # Hand-drawn, not an upscale of the small one.
        assert not np.array_equal(bmp, np.repeat(np.repeat(ICONS[key], 2, 0), 2, 1)), key


@pytest.mark.parametrize("deg,name", [
    (0, "N"), (22.4, "N"), (22.5, "NE"), (45, "NE"), (67.4, "NE"), (67.5, "E"),
    (180, "S"), (250, "W"), (337.4, "NW"), (337.5, "N"), (360, "N"),
])
def test_compass_boundaries(deg, name):
    assert compass(deg) == name


def test_wind_arrow_points_where_the_wind_blows_toward():
    # Wind from the west (270) blows east: the head is on the right half.
    arrow = wind_arrow(270)
    assert arrow.shape == (7, 7)
    assert arrow[:, 4:].sum() > arrow[:, :3].sum()
    # Wind from the north blows south: weight on the bottom.
    south = wind_arrow(0)
    assert south[4:, :].sum() > south[:3, :].sum()
    # Every direction draws something distinct.
    assert len({wind_arrow(d * 45).tobytes() for d in range(8)}) == 8


def test_url_carries_every_parameter():
    url = OpenMeteoWeather(Location(40.7128, -74.0060)).url
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert q["latitude"] == ["40.7128"] and q["longitude"] == ["-74.0060"]
    assert q["current"][0].split(",") == [
        "temperature_2m", "apparent_temperature", "relative_humidity_2m",
        "wind_speed_10m", "wind_direction_10m", "weather_code"]
    assert q["hourly"] == ["temperature_2m,precipitation_probability,weather_code"]
    assert q["forecast_hours"] == ["13"]  # index 0 is the current hour, so +12h needs 13
    assert q["daily"][0].split(",") == [
        "weather_code", "temperature_2m_max", "temperature_2m_min",
        "precipitation_probability_max"]
    assert q["forecast_days"] == ["3"]
    assert q["temperature_unit"] == ["fahrenheit"]
    assert q["wind_speed_unit"] == ["mph"] and q["timezone"] == ["auto"]


def test_poll_parses_the_response(data, monkeypatch):
    import io
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda url, timeout: io.BytesIO(json.dumps(data).encode()))
    out = OpenMeteoWeather(Location(1.0, 2.0)).poll()
    assert out["wx.temp"] == 54.3 and len(out["wx.hourly"]) == 13
