"""Scenes: TOML parsing/validation and CLI-vs-file precedence. Pure, so it
collects on the dev machine (unlike test_daemon.py)."""

import argparse
from types import SimpleNamespace

import pytest

from oled_hud.hud.scenes import (
    DEFAULT_DWELL, Scene, SceneError, add_scene_args, load_scenes, next_scene, parse_scenes,
    resolve,
)

KNOWN = {"sys", "clock", "portfolio", "sky"}

EXAMPLE = {
    "default": "day",
    "scene": {
        "day": {"views": ["sys", "clock", "portfolio", "sky"], "dwell": 8.0,
                "alerts": True, "contrast": 255, "dwell_by_view": {"clock": 20.0}},
        "night": {"views": ["clock", "sky"], "dwell": 30.0, "alerts": True, "contrast": 16},
    },
}


def args(**kw):
    base = dict(scene=None, views=None, dwell=8.0, no_alerts=False)
    base.update(kw)
    return SimpleNamespace(**base)


def one(**scene_kw):
    return {"scene": {"s": {"views": ["sys"], **scene_kw}}}


# -- parsing -------------------------------------------------------------

def test_the_valid_example_parses():
    scenes, default = parse_scenes(EXAMPLE, KNOWN)
    assert default == "day"
    day = scenes["day"]
    assert day.views == ("sys", "clock", "portfolio", "sky")
    assert day.dwell_for("clock") == 20.0
    assert day.dwell_for("sys") == 8.0
    assert scenes["night"].contrast == 16


def test_defaults_when_keys_are_omitted():
    scene = parse_scenes(one(), KNOWN)[0]["s"]
    assert (scene.dwell, scene.alerts, scene.contrast) == (DEFAULT_DWELL, True, None)


@pytest.mark.parametrize("data, needle", [
    (one(views=["nope"]), "unknown view"),
    (one(views=[]), "non-empty"),
    ({"scene": {"s": {}}}, "non-empty"),
    (one(dwell=0), "dwell"),
    (one(dwell=-1), "dwell"),
    (one(dwell=True), "dwell"),
    (one(dwell=float("nan")), "finite"),
    (one(dwell=float("inf")), "finite"),
    (one(dwell_by_view={"clock": 5.0}), "not in its views"),
    (one(dwell_by_view={"sys": 0}), "dwell_by_view.sys"),
    (one(contrast=256), "contrast"),
    (one(contrast=-1), "contrast"),
    (one(contrast=1.5), "contrast"),
    (one(contrast=True), "contrast"),
    (one(alerts="yes"), "alerts"),
    (one(dwel=3), "unknown key"),
    ({"scenes": {}}, "unknown top-level"),
    ({"default": "ghost", **one()}, "names no scene"),
    ({"default": [1], **one()}, "names no scene"),
])
def test_validation_errors(data, needle):
    with pytest.raises(SceneError, match=needle):
        parse_scenes(data, KNOWN)


def test_errors_name_the_scene():
    with pytest.raises(SceneError, match="scene 's'"):
        parse_scenes(one(contrast=999), KNOWN)


# -- loading -------------------------------------------------------------

def test_a_missing_file_means_no_scenes(tmp_path):
    assert load_scenes(tmp_path / "absent.toml", KNOWN) == ({}, None)


def test_load_reads_toml(tmp_path):
    p = tmp_path / "scenes.toml"
    p.write_text('default = "a"\n[scene.a]\nviews = ["sys"]\ncontrast = 9\n')
    scenes, default = load_scenes(p, KNOWN)
    assert default == "a" and scenes["a"].contrast == 9


def test_load_reports_bad_toml_and_bad_content_with_the_path(tmp_path):
    p = tmp_path / "scenes.toml"
    p.write_text("this is = not [toml")
    with pytest.raises(SceneError, match="scenes.toml"):
        load_scenes(p, KNOWN)
    p.write_text('[scene.a]\nviews = ["bogus"]\n')
    with pytest.raises(SceneError, match="scenes.toml.*unknown view"):
        load_scenes(p, KNOWN)


# -- precedence ----------------------------------------------------------

@pytest.fixture
def scenes():
    return parse_scenes(EXAMPLE, KNOWN)


def test_explicit_scene_wins(scenes):
    table, default = scenes
    assert resolve(args(scene="night"), table, default).name == "night"


def test_unknown_scene_lists_the_available_ones(scenes):
    table, default = scenes
    with pytest.raises(SceneError, match="available: day, night"):
        resolve(args(scene="dusk"), table, default)


def test_unknown_scene_with_no_file():
    with pytest.raises(SceneError, match="none"):
        resolve(args(scene="x"), {}, None)


def test_explicit_views_beat_the_file_default(scenes):
    table, default = scenes
    s = resolve(args(views="clock,sys", dwell=3.0), table, default)
    assert (s.name, s.views, s.dwell, s.contrast) == ("(cli)", ("clock", "sys"), 3.0, None)


def test_file_default_is_used_when_nothing_is_passed(scenes):
    table, default = scenes
    assert resolve(args(), table, default).name == "day"


def test_no_file_means_todays_defaults():
    s = resolve(args(), {}, None)
    assert s.views == ("sys", "clock") and s.dwell == 8.0
    assert s.alerts is True and s.contrast is None


def test_adhoc_rejects_empty_views_and_bad_dwell():
    with pytest.raises(SceneError):
        resolve(args(views=","), {}, None)
    with pytest.raises(SceneError):
        resolve(args(dwell=0.0), {}, None)


def test_no_alerts_overrides_a_scene_without_mutating_it(scenes):
    table, default = scenes
    s = resolve(args(scene="night", no_alerts=True), table, default)
    assert s.alerts is False
    assert table["night"].alerts is True


def test_no_alerts_on_the_adhoc_scene():
    assert resolve(args(no_alerts=True), {}, None).alerts is False


# -- argparse ------------------------------------------------------------

def make_parser():
    p = argparse.ArgumentParser()
    add_scene_args(p, known_views=KNOWN)
    return p


def test_parser_defaults_leave_views_unset():
    ns = make_parser().parse_args([])
    assert ns.views is None and ns.scene is None and ns.dwell == 8.0


def test_scene_and_views_together_are_rejected(capsys):
    with pytest.raises(SystemExit):
        make_parser().parse_args(["--scene", "day", "--views", "sys"])
    assert "not allowed with" in capsys.readouterr().err


def test_scene_is_a_frozen_dataclass():
    s = parse_scenes(one(), KNOWN)[0]["s"]
    with pytest.raises(Exception):
        s.dwell = 1.0
    assert isinstance(s, Scene)
    with pytest.raises(TypeError):
        s.dwell_by_view["x"] = 1.0


# -- next_scene ----------------------------------------------------------

def three():
    return parse_scenes({"scene": {n: {"views": ["sys"]} for n in ("a", "b", "c")}}, KNOWN)[0]


def test_next_scene_follows_file_order_and_wraps():
    scenes = three()
    assert next_scene(scenes, "a").name == "b"
    assert next_scene(scenes, "b").name == "c"
    assert next_scene(scenes, "c").name == "a"


def test_next_scene_from_the_adhoc_scene_goes_to_the_first():
    assert next_scene(three(), "(cli)").name == "a"


def test_next_scene_with_no_scenes_raises():
    with pytest.raises(SceneError):
        next_scene({}, "a")
