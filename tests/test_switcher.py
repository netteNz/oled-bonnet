"""SceneSwitcher: card, deferred commit, contrast, skip. Pure (fakes injected),
so it collects on the dev machine."""

import numpy as np

from oled_hud.hud import PAGES, WIDTH
from oled_hud.hud.button import Event
from oled_hud.hud.font import load
from oled_hud.hud.scenes import parse_scenes
from oled_hud.hud.scheduler import Scheduler
from oled_hud.hud.store import Store
from oled_hud.hud.switcher import SceneSwitcher
from oled_hud.hud.views import SceneCardView, View

KNOWN = {"sys", "clock"}


class ConstView(View):
    def __init__(self, value: int, name: str = "v"):
        self.name = name
        self.value = value

    def render_into(self, fb, snap, now):
        fb[...] = self.value


def scenes_from(**contrast):
    """Three scenes a, b, c; `contrast` maps name -> value (default None)."""
    table = {n: {"views": ["sys", "clock"]} for n in "abc"}
    for n, v in contrast.items():
        table[n]["contrast"] = v
    return parse_scenes({"scene": table}, KNOWN)[0]


class Rig:
    def __init__(self, scenes, start="a", card_s=1.0):
        self.scenes = scenes
        self.log: list = []
        self.built: list[str] = []

        def build(scene):
            self.built.append(scene.name)
            # Two views so skip() has somewhere to go; the fill value tells
            # scenes apart without decoding pixels.
            base = 0x10 * (len(self.built))
            return Scheduler([ConstView(base + 1), ConstView(base + 2)],
                             dwell=100.0, transition=0)

        self.sw = SceneSwitcher(
            scenes, scenes[start] if start in scenes else None,
            build=build,
            swap_producers=lambda s: self.log.append(("swap", s.name)),
            set_contrast=lambda v: self.log.append(("contrast", v)),
            card=SceneCardView(load("spleen")), card_s=card_s)
        self.store = Store()
        self.fb = np.zeros((PAGES, WIDTH), dtype=np.uint8)

    def frame(self, t):
        return self.sw.frame(self.fb, self.store, t)


def test_one_short_shows_the_card_then_commits_exactly_once():
    r = Rig(scenes_from())
    r.frame(0.0)
    assert r.built == ["a"]
    r.sw.on_event(Event.SHORT, 1.0)
    assert r.frame(1.1) is True and r.fb.any()  # the card, not the scene
    assert r.log == [] and r.built == ["a"]     # nothing committed yet
    assert r.frame(1.5) is False                # card already drawn, no redraw
    r.frame(2.0)                                # card_s elapsed: commit
    assert r.sw.scene.name == "b"
    assert r.built == ["a", "b"]
    assert r.log == [("contrast", 255), ("swap", "b")]
    assert r.sw.switches == 1
    r.frame(2.1)
    assert r.log.count(("swap", "b")) == 1


def test_taps_within_the_card_commit_once_to_the_scene_n_ahead():
    r = Rig(scenes_from())
    r.frame(0.0)
    for t in (1.0, 1.3, 1.6):
        r.sw.on_event(Event.SHORT, t)  # a -> b -> c -> a (wraps)
        r.frame(t + 0.01)
    r.frame(1.6 + 1.0)
    assert r.sw.scene.name == "a" and r.built == ["a", "a"]
    assert r.log == [("contrast", 255), ("swap", "a")]  # one commit, not three

    r2 = Rig(scenes_from())
    r2.frame(0.0)
    for t in (1.0, 1.3):
        r2.sw.on_event(Event.SHORT, t)
    r2.frame(3.0)
    assert r2.sw.scene.name == "c" and r2.log == [("contrast", 255), ("swap", "c")]


def test_each_tap_restarts_the_card_timer():
    r = Rig(scenes_from())
    r.frame(0.0)
    r.sw.on_event(Event.SHORT, 1.0)
    r.sw.on_event(Event.SHORT, 1.9)
    r.frame(2.0)  # 1.0s after the first tap but only 0.1s after the second
    assert r.log == []
    r.frame(2.9)
    assert r.sw.scene.name == "c"


def test_contrast_none_sends_full_and_a_value_is_sent_as_is():
    r = Rig(scenes_from(b=16))
    r.frame(0.0)
    r.sw.on_event(Event.SHORT, 1.0)
    r.frame(2.0)
    assert r.log[0] == ("contrast", 16)
    r.sw.on_event(Event.SHORT, 3.0)  # b (dim) -> c (no contrast): must restore
    r.frame(4.0)
    assert ("contrast", 255) in r.log


def test_long_during_the_card_is_ignored():
    r = Rig(scenes_from())
    r.frame(0.0)
    r.sw.on_event(Event.SHORT, 1.0)
    r.sw.on_event(Event.LONG, 1.2)
    assert r.sw.skips == 0 and r.sw.ignored == 1


def test_long_otherwise_skips_the_view():
    r = Rig(scenes_from())
    r.frame(0.0)
    assert (r.fb == 0x11).all()
    r.sw.on_event(Event.LONG, 1.0)
    r.frame(1.0)
    assert (r.fb == 0x12).all()
    assert r.sw.skips == 1 and r.sw.ignored == 0


def test_long_refused_by_the_scheduler_counts_as_ignored():
    r = Rig(scenes_from())
    # Before the first frame there is nothing displayed to skip from.
    r.sw.on_event(Event.LONG, 0.0)
    assert r.sw.skips == 0 and r.sw.ignored == 1


def test_short_with_no_scenes_is_a_noop_and_long_still_skips():
    r = Rig.__new__(Rig)
    r.log, r.built = [], []
    r.scenes = {}
    cli = scenes_from()["a"]  # stand-in for the ad-hoc scene
    r.sw = SceneSwitcher({}, cli,
                         build=lambda s: Scheduler([ConstView(1), ConstView(2)],
                                                   dwell=100.0, transition=0),
                         swap_producers=lambda s: r.log.append("swap"),
                         set_contrast=lambda v: r.log.append("contrast"),
                         card=SceneCardView(load("spleen")))
    r.store, r.fb = Store(), np.zeros((PAGES, WIDTH), dtype=np.uint8)
    r.frame(0.0)
    r.sw.on_event(Event.SHORT, 1.0)
    r.frame(5.0)
    assert r.log == [] and r.sw.ignored == 1 and r.sw.switches == 0
    r.sw.on_event(Event.LONG, 6.0)
    r.frame(6.0)
    assert r.sw.skips == 1


def test_a_failing_build_keeps_the_old_scene_running_and_redraws_over_the_card():
    scenes = scenes_from()
    calls = []

    def build(scene):
        if calls:
            raise RuntimeError("boom")
        calls.append(scene.name)
        return Scheduler([ConstView(1)], dwell=100.0, transition=0)

    log = []
    sw = SceneSwitcher(scenes, scenes["a"], build=build,
                       swap_producers=lambda s: log.append("swap"),
                       set_contrast=lambda v: log.append("contrast"),
                       card=SceneCardView(load("spleen")))
    fb, store = np.zeros((PAGES, WIDTH), dtype=np.uint8), Store()
    sw.frame(fb, store, 0.0)
    sw.on_event(Event.SHORT, 1.0)
    sw.frame(fb, store, 1.5)                  # the card is drawn into fb
    assert not (fb == 1).all()
    # The failed commit must not escape (it would end run_loop and the
    # daemon), and the old scheduler must repaint over the card.
    assert sw.frame(fb, store, 3.0) is True
    assert (fb == 1).all()
    assert log == [] and sw.scene.name == "a"  # no contrast/producer side effects
    assert sw.failed == 1 and sw.switches == 0


def test_summary_reports_switches_skips_and_ignored():
    r = Rig(scenes_from())
    r.frame(0.0)
    s = r.sw.summary()
    assert "scheduler:" in s and "0 switches, 0 skips, 0 ignored" in s


# -- the card view ----------------------------------------------------------

def card_pixels(text):
    from oled_hud.hud import HEIGHT
    canvas = np.zeros((HEIGHT, WIDTH), dtype=bool)
    v = SceneCardView(load("spleen"))
    v.show(text)
    v.render(canvas, {}, 0.0)
    return canvas


def test_card_centres_a_short_name_at_double_size():
    c = card_pixels("night")
    cols = np.flatnonzero(c.any(axis=0))
    rows = np.flatnonzero(c.any(axis=1))
    assert cols.min() > 0 and cols.max() < WIDTH - 1  # centred, not flush
    assert rows.max() - rows.min() + 1 > load("spleen").height  # x2: taller than 1x text


def test_card_falls_back_to_1x_and_clips_a_long_name():
    c = card_pixels("a-very-long-scene-name-that-cannot-fit-anywhere")
    assert c.any(axis=0)[0] and c.any(axis=0)[-1]  # fills edge to edge, clipped
    assert card_pixels("").sum() == 0
