"""Runtime scene switching: the button's short/long events, applied.

`SceneSwitcher` stands in for the bare `Scheduler` in the daemon's frame
loop. It exposes the same `frame(fb, store, now)` and `summary()`, owns the
*current* scheduler, and rebuilds it when the scene changes.

Pure on purpose, like `scenes.py`: everything that touches the world (views,
producer threads, the panel's contrast register) is injected as a callable,
so this module imports no `board`/`daemon` and its tests run on any machine
with fakes.

A SHORT press does not switch immediately. It selects the next scene and
shows a name card for `card_s`; only when the card expires is the switch
*committed* (contrast, producers, scheduler). Tapping through four scenes to
reach the fourth therefore commits once, instead of starting four rounds of
Open-Meteo/Coinbase warm-up for scenes that were on screen for 300ms.
"""

from collections.abc import Callable, Mapping

import numpy as np

from oled_hud.hud.button import Event
from oled_hud.hud.scenes import Scene, next_scene
from oled_hud.hud.scheduler import Scheduler
from oled_hud.hud.views import SceneCardView

#: What a scene with `contrast = None` means after a switch: the Adafruit
#: init value (`effects.CONTRAST_MAX`). Restated here, not imported, to keep
#: this module free of the driver-side `effects` import chain.
DEFAULT_CONTRAST = 0xFF


class SceneSwitcher:
    def __init__(self, scenes: Mapping[str, Scene], scene: Scene, *,
                 build: Callable[[Scene], Scheduler],
                 swap_producers: Callable[[Scene], None],
                 set_contrast: Callable[[int], None],
                 card: SceneCardView, card_s: float = 1.0):
        self.scenes = scenes
        self.scene = scene            # the committed (on-panel) scene
        self.sched = build(scene)
        self._build = build
        self._swap_producers = swap_producers
        self._set_contrast = set_contrast
        self._card = card
        self.card_s = card_s

        self._pending: Scene | None = None   # selected, shown on the card, not yet committed
        self._card_until = 0.0
        self._card_dirty = False             # the card text changed and needs a redraw
        self.switches = 0
        self.skips = 0
        self.ignored = 0
        self.failed = 0                      # commits whose scheduler build raised

    def on_event(self, ev: Event, now: float) -> None:
        if ev is Event.SHORT:
            if not self.scenes:
                # (cli) ad-hoc scene: there is no file to cycle through.
                self.ignored += 1
                return
            # Advance from the pending selection, not the committed scene, so
            # repeated taps walk forward through the list.
            base = self._pending or self.scene
            self._pending = next_scene(self.scenes, base.name)
            self._card.show(self._pending.name)
            self._card_until = now + self.card_s  # every tap restarts the card
            self._card_dirty = True
        elif self._pending is not None or not self.sched.skip(now):
            # LONG while the card is up, or refused by the scheduler
            # (alert, mid-slide, one view).
            self.ignored += 1
        else:
            self.skips += 1

    def frame(self, fb: np.ndarray, store, now: float) -> bool:
        if self._pending is not None:
            if now < self._card_until:
                if not self._card_dirty:
                    return False  # card already on screen, nothing to redraw
                self._card_dirty = False
                self._card.render_into(fb, {}, now)
                return True
            self._commit()
        return self.sched.frame(fb, store, now)

    def _commit(self) -> None:
        scene, self._pending = self._pending, None
        # Build first, and contain a failure here: nothing has been changed
        # yet, so the old scene can keep running. Letting it propagate would
        # escape run_loop and take the daemon down over one bad view.
        try:
            sched = self._build(scene)
        except Exception as exc:
            self.failed += 1
            print(f"scene {scene.name!r}: build failed, staying on {self.scene.name!r}: {exc}")
            self.sched.invalidate()  # the card is still in fb; redraw over it
            return
        # Always set contrast explicitly: `None` must mean "full", or leaving
        # `night` (16) for a scene without a contrast would stay dim.
        self._set_contrast(DEFAULT_CONTRAST if scene.contrast is None else scene.contrast)
        self._swap_producers(scene)
        self.scene, self.sched = scene, sched
        self.switches += 1

    def summary(self) -> str:
        return (f"{self.sched.summary()}; switcher: {self.switches} switches, "
                f"{self.skips} skips, {self.ignored} ignored presses, "
                f"{self.failed} failed switches")
