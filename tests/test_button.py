"""Debouncer: short/long classification of an active-low button. Pure, so it
collects on the dev machine."""

import pytest

from oled_hud.hud.button import Debouncer, Event

PERIOD = 1 / 60


def feed(deb: Debouncer, samples: str, t0: float = 0.0) -> list[tuple[float, Event]]:
    """Feed a string of '1' (pressed) / '0' at 60Hz; return (time, event)s."""
    out = []
    for i, ch in enumerate(samples):
        now = t0 + i * PERIOD
        ev = deb.update(ch == "1", now)
        if ev is not None:
            out.append((now, ev))
    return out


def test_a_clean_tap_is_one_short_on_release():
    deb = Debouncer()
    assert [e for _, e in feed(deb, "0001111000")] == [Event.SHORT]


def test_a_bouncy_press_is_still_one_short():
    # 0101111: the contact chatters for two samples before settling.
    deb = Debouncer()
    assert [e for _, e in feed(deb, "00" + "0101111" + "0000")] == [Event.SHORT]


def test_a_one_sample_glitch_is_ignored():
    assert feed(Debouncer(), "00001000000") == []


def test_long_fires_once_at_the_threshold_while_still_held():
    deb = Debouncer(long_s=0.5)
    events = feed(deb, "00" + "1" * 60)  # held ~1s, never released
    assert [e for _, e in events] == [Event.LONG]
    # Down is accepted on the 2nd pressed sample (index 3), so LONG lands
    # 0.5s after that, not after the raw edge.
    assert events[0][0] == pytest.approx(3 * PERIOD + 0.5, abs=PERIOD)


def test_release_after_long_is_not_also_a_short():
    deb = Debouncer(long_s=0.2)
    assert [e for _, e in feed(deb, "00" + "1" * 30 + "0000")] == [Event.LONG]


def test_holding_just_under_the_threshold_is_a_short():
    deb = Debouncer(long_s=1.0)
    assert [e for _, e in feed(deb, "00" + "1" * 30 + "0000")] == [Event.SHORT]


def test_stuck_low_at_startup_produces_nothing_until_released():
    deb = Debouncer(long_s=0.2)
    assert feed(deb, "1" * 60) == []  # no phantom LONG either
    assert deb.stuck and deb.pressed
    assert feed(deb, "0000", t0=1.0) == []  # the release is not a SHORT
    assert not deb.stuck
    assert [e for _, e in feed(deb, "001100", t0=2.0)] == [Event.SHORT]


def test_stable_one_accepts_a_change_on_the_first_sample():
    deb = Debouncer(stable=1)
    assert [e for _, e in feed(deb, "0010")] == [Event.SHORT]


def test_pressed_property_is_the_debounced_level():
    deb = Debouncer()
    feed(deb, "0001")
    assert not deb.pressed  # one sample isn't enough yet
    feed(deb, "1", t0=1.0)
    assert deb.pressed


@pytest.mark.parametrize("kw", [{"stable": 0}, {"long_s": 0}])
def test_bad_arguments_are_rejected(kw):
    with pytest.raises(ValueError):
        Debouncer(**kw)
