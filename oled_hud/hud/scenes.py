"""Scenes: named presets for what the HUD rotates through.

A scene bundles a view list, a dwell per view, alerts on/off and a panel
contrast, and lives in a TOML file *outside* the repo
(`~/.config/oled-hud/scenes.toml` by default) so changing what the panel shows
never means editing `systemd/oled-hud.service`. The daemon picks one scene
at startup (`--scene NAME`) and the GPIO17 button cycles to the next one at
runtime (`next_scene`) -- no time windows.

Pure on purpose: stdlib only, no `board`/driver/effects/daemon imports. The
daemon module can't even be imported off the Pi (`fcntl`, `board`), so
anything that lives there is untestable on the dev machine; this module
holds all the scene *logic* and the daemon only wires it in. For the same
reason the set of valid view names is passed in (`known_views`) instead of
imported from the daemon's view factories.

Parse errors are a `SceneError` that names the scene and the key. Typos in
key names are errors too, not silently ignored: a misspelled `dwel` would
otherwise quietly fall back to the default and look like a working config.
"""

import argparse
import dataclasses
import math
import tomllib
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

DEFAULT_SCENES_FILE = "~/.config/oled-hud/scenes.toml"
DEFAULT_VIEWS = "sys,clock"
DEFAULT_DWELL = 8.0

_TOP_KEYS = {"default", "scene"}
_SCENE_KEYS = {"views", "dwell", "dwell_by_view", "alerts", "contrast"}


class SceneError(ValueError):
    """Bad scenes config or an unresolvable scene selection."""


@dataclass(frozen=True)
class Scene:
    name: str
    views: tuple[str, ...]
    dwell: float
    dwell_by_view: Mapping[str, float]
    alerts: bool
    #: None = leave the panel at whatever the reset/init left it at.
    contrast: int | None

    def dwell_for(self, view_name: str) -> float:
        """Per-view override if the scene has one, else the scene default."""
        return self.dwell_by_view.get(view_name, self.dwell)


# -- parsing ----------------------------------------------------------------

def _is_number(x: Any) -> bool:
    # bool is an int subclass; `dwell = true` should be an error, not 1.0s.
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _positive(scene: str, key: str, value: Any) -> float:
    # isfinite too: TOML allows nan/inf, and `nan <= 0` is False, so a nan
    # dwell would pass a plain > 0 check and then never let the view rotate.
    if not _is_number(value) or not math.isfinite(value) or value <= 0:
        raise SceneError(f"scene {scene!r}: {key} must be a finite number > 0, got {value!r}")
    return float(value)


def _parse_scene(name: str, raw: Any, known_views: Collection[str]) -> Scene:
    if not isinstance(raw, dict):
        raise SceneError(f"scene {name!r}: expected a table, got {type(raw).__name__}")
    extra = set(raw) - _SCENE_KEYS
    if extra:
        raise SceneError(f"scene {name!r}: unknown key(s) {sorted(extra)}, "
                         f"allowed {sorted(_SCENE_KEYS)}")

    views = raw.get("views")
    if (not isinstance(views, list) or not views
            or not all(isinstance(v, str) for v in views)):
        raise SceneError(f"scene {name!r}: views must be a non-empty list of names")
    bad = [v for v in views if v not in known_views]
    if bad:
        raise SceneError(f"scene {name!r}: unknown view(s) {bad}, have {sorted(known_views)}")

    dwell = _positive(name, "dwell", raw.get("dwell", DEFAULT_DWELL))

    by_view_raw = raw.get("dwell_by_view", {})
    if not isinstance(by_view_raw, dict):
        raise SceneError(f"scene {name!r}: dwell_by_view must be a table")
    by_view = {}
    for view, secs in by_view_raw.items():
        if view not in views:
            raise SceneError(f"scene {name!r}: dwell_by_view names {view!r}, "
                             f"which is not in its views {views}")
        by_view[view] = _positive(name, f"dwell_by_view.{view}", secs)

    alerts = raw.get("alerts", True)
    if not isinstance(alerts, bool):
        raise SceneError(f"scene {name!r}: alerts must be true or false, got {alerts!r}")

    contrast = raw.get("contrast")
    if contrast is not None and (
            not isinstance(contrast, int) or isinstance(contrast, bool)
            or not 0 <= contrast <= 255):
        raise SceneError(f"scene {name!r}: contrast must be an int 0..255, got {contrast!r}")

    return Scene(name=name, views=tuple(views), dwell=dwell,
                 dwell_by_view=MappingProxyType(by_view), alerts=alerts,
                 contrast=contrast)


def parse_scenes(data: dict, known_views: Collection[str]) -> tuple[dict[str, Scene], str | None]:
    """Validate a parsed TOML document. Returns (scenes by name, default name)."""
    extra = set(data) - _TOP_KEYS
    if extra:
        raise SceneError(f"unknown top-level key(s) {sorted(extra)}, allowed {sorted(_TOP_KEYS)}")

    table = data.get("scene", {})
    if not isinstance(table, dict):
        raise SceneError("`scene` must be a table of [scene.NAME] sections")
    scenes = {name: _parse_scene(name, raw, known_views) for name, raw in table.items()}

    default = data.get("default")
    # isinstance first: `[1] in scenes` raises TypeError (unhashable), which
    # would escape as a traceback instead of a SceneError.
    if default is not None and (not isinstance(default, str) or default not in scenes):
        raise SceneError(f"default = {default!r} names no scene, have {sorted(scenes)}")
    return scenes, default


def load_scenes(path: str | Path,
                known_views: Collection[str]) -> tuple[dict[str, Scene], str | None]:
    """Read and validate `path`. A *missing* file is not an error -- it means
    "no scenes configured" and the daemon behaves exactly as it did before
    scenes existed. A file that exists but is malformed is an error."""
    p = Path(path).expanduser()
    try:
        with open(p, "rb") as fh:  # tomllib requires binary mode
            data = tomllib.load(fh)
    except FileNotFoundError:
        return {}, None
    except tomllib.TOMLDecodeError as exc:
        raise SceneError(f"{p}: {exc}") from exc
    try:
        return parse_scenes(data, known_views)
    except SceneError as exc:
        raise SceneError(f"{p}: {exc}") from exc


# -- selection --------------------------------------------------------------

def add_scene_args(parser: argparse.ArgumentParser, *, known_views: Collection[str] = ()) -> None:
    """Register the scene-related flags. Lives here, not in daemon.py, so the
    tests exercise the same parser the daemon builds (including the
    `--scene`/`--views` exclusion).

    `--views` defaults to None -- not "sys,clock" -- so `resolve()` can tell
    "the user asked for these views" from "nothing given"; the fallback lives
    in `resolve()`.
    """
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--scene", default=None,
                       help="named scene from the scenes file (excludes --views)")
    group.add_argument("--views", default=None,
                       help=f"comma-separated rotation order, from {sorted(known_views)}; "
                            f"default {DEFAULT_VIEWS}")
    parser.add_argument("--scenes-file", default=DEFAULT_SCENES_FILE,
                        help="TOML file defining scenes")
    parser.add_argument("--dwell", type=float, default=DEFAULT_DWELL,
                        help="seconds each view holds before rotating (ad-hoc rotation only)")
    parser.add_argument("--no-alerts", action="store_true",
                        help="disable threshold-alert preemption of the rotation")


def resolve(args: Any, scenes: Mapping[str, Scene], default: str | None) -> Scene:
    """Pick the scene to run. `args` needs `.scene`, `.views`, `.dwell`,
    `.no_alerts` (an argparse Namespace, or anything shaped like one).

    Precedence: explicit `--scene`; explicit `--views` (ad-hoc, today's
    behaviour); the file's `default`; ad-hoc from the CLI defaults. A scene
    is never mutated by CLI flags except `--no-alerts`, which always wins --
    it is an off switch, and an operator asking for silence shouldn't be
    overridden by a preset.
    """
    if args.scene is not None:
        if args.scene not in scenes:
            avail = ", ".join(sorted(scenes)) or "none (no scenes defined)"
            raise SceneError(f"unknown scene {args.scene!r}, available: {avail}")
        scene = scenes[args.scene]
    elif args.views is None and default is not None:
        scene = scenes[default]
    else:
        scene = _adhoc(args)

    if args.no_alerts and scene.alerts:
        scene = dataclasses.replace(scene, alerts=False)
    return scene


def next_scene(scenes: Mapping[str, Scene], current: str) -> Scene:
    """The scene after `current` in file order (tomllib keeps insertion
    order), wrapping at the end. A `current` that isn't in `scenes` -- the
    ad-hoc `(cli)` scene -- goes to the first one, so the button always lands
    somewhere defined."""
    if not scenes:
        raise SceneError("no scenes defined, nothing to switch to")
    names = list(scenes)
    if current not in scenes:
        return scenes[names[0]]
    return scenes[names[(names.index(current) + 1) % len(names)]]


def _adhoc(args: Any) -> Scene:
    raw = args.views if args.views is not None else DEFAULT_VIEWS
    views = tuple(n.strip() for n in raw.split(",") if n.strip())
    if not views:
        raise SceneError(f"--views {raw!r} names no views")
    if args.dwell <= 0:
        raise SceneError(f"--dwell must be > 0, got {args.dwell}")
    return Scene(name="(cli)", views=views, dwell=float(args.dwell),
                 dwell_by_view=MappingProxyType({}), alerts=True, contrast=None)
