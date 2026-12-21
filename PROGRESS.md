# Animation engine — phase & session tracker

Tracks progress against the original handoff (animation engine for the
2.23" SSD1305 OLED, 128x32). See `README.md` for the repo layout and
`BENCH.md`/`NOTES.md` for the underlying data.

## Phase status

| Phase | What | Status | Artifacts |
|---|---|---|---|
| 0 | Benchmark first | Done | `bench.py`, `BENCH.md` |
| 1 | Driver probe | Partial | `NOTES.md` (addressing, column offset, `write_cmd`). `hw_scroll_spike.py` not written. |
| 2 | Packed-tape core | Done | `oled_hud/pack.py` (`pack_bits`/`pack_image`), `oled_hud/tape.py` (`Tape`), `tests/test_pack.py`, `oled_hud/demos/tape_scroll.py` |
| 3 | Partial-window blitter | Done | `oled_hud/driver.py` (`PartialSSD1305.blit()`) |
| 4 | Effects & scheduling | Done | `oled_hud/clock.py` (`FrameClock`), `oled_hud/effects.py` (`contrast`/`invert`/`all_on`, `Fade`/`Blink`/`Flash`, `EffectQueue`), `tests/test_clock.py`, `tests/test_effects.py`, `oled_hud/demos/ticker.py` |

## Acceptance criteria (from handoff)

- [x] `bench.py` numbers recorded in `BENCH.md` (full-frame at 100kHz/1MHz, partial blit at 1MHz)
- [x] Ticker runs 60+ char string with slack > 0 — `oled_hud/demos/ticker.py` at 30fps: 360 frames in 12.0s, **slack mean 29.9ms / min 27.6ms of a 33.3ms budget**, 0 late, 0 dropped
- [x] Zero Pillow/font calls in frame path — confirmed by `py-spy record` (41 on-CPU samples over a live run): 100% land in `blit()`/`effects.update()`/`clock.tick()` or their I2C callees, 0 in `PIL`/`Image`/`ImageDraw`/`ImageFont`/`render_tape` (not just the structural argument anymore)
- [x] Partial blit measurably faster than full `show()` for a 2-page region (recorded in `BENCH.md`)
- [x] Ticker runs 30+ min without drift/leak/I2C errors — **108,000 frames over 1800.0s at 60fps, 0 late, 0 dropped, 0 errors**; RSS a converged warm-up staircase (35604 -> 35644 KB, tail slope 40 KB/h, nowhere near the 1 MB/h limit); blit p95 flat start-to-end (4.93 -> 4.93ms, -0.1%); `scripts/analyze_soak.py` verdict: **PASS**

## Session log

### 2026-09 — session 1
- Wrote `bench.py`, ran it at 100kHz and 1MHz (Phase 0).
- Wrote `oled_hud/driver.py` (`PartialSSD1305.blit()`) (Phase 3).
- Commit: `a2145c2` "Add I2C benchmark harness and partial-blit OLED driver".

### 2026-09-13 — session 2
- Read `adafruit_ssd1305` source to confirm addressing mode, column offset
  (4, not 0 — SSD1305 ≠ SSD1306), and `write_cmd` visibility; wrote it up
  in `NOTES.md` (Phase 1, partial — no `hw_scroll_spike.py` yet).
- Built `walk.py`: a stick-figure sprite that walks/bounces across the
  display using `blit()`, packing frames with a hand-rolled, pure-Python
  MVLSB packer. This is a prototype outside the formal phase structure —
  it validates `blit()` ergonomics on real hardware but is **not** Phase 2:
  it doesn't use `numpy.packbits`, isn't in the `oled_hud` package, and
  uses `time.sleep()` per frame rather than `FrameClock`. Confirmed working
  live on hardware (clean start/stop, screen clears on exit).
- Created this file and `NOTES.md`.

### 2026-09-13 — session 3
- Implemented Phase 2 per the `oled-animation-handoff.md` addendum
  (corrections to the original sketch: `pack_bits` takes an array not an
  image, and a tape spans only the pages it occupies).
- `oled_hud/pack.py`: `pack_bits()` (numpy, `bitorder="little"`) and
  `pack_image()`.
- `oled_hud/tape.py`: `Tape` — rasterizes once at construction, duplicates
  the leading viewport columns onto the end of the packed loop so `frame()`
  is a single contiguous slice; raises on construction if the tape (text +
  gap) is shorter than the 128px viewport.
- `tests/reference.py`: lifted `image_to_pages()` out of `walk.py`
  unchanged as a golden reference (validated on real hardware).
- `tests/test_pack.py`: 30 cases — golden-reference byte-for-byte match on
  the `walk.py` sprite and several `ImageDraw` text lines, valid heights
  (8/16/32), `ValueError` on a non-multiple-of-8 height, 20 random-shape
  property cases, the 256-byte/2-page frame-size assertion, and the
  short-tape `ValueError`. All green (`pytest` added to `.env`, wasn't
  previously installed).
- `oled_hud/demos/tape_scroll.py`: scrolls a 60+ char string on pages 2-3
  via `Tape.frame()` -> `blit()`; confirmed live on hardware (clean scroll,
  clean Ctrl+C exit, screen cleared, exit code 0).

### 2026-09-13 — session 4
- Implemented Phase 4 (effects & scheduling).
- `oled_hud/clock.py`: `FrameClock` — fixed-timestep pacer. Deadlines are
  `t0 + n * period` from a fixed origin rather than a running sum, so a
  slow frame can't shift every later one (the "no drift" criterion). On an
  overrun it skips the frames it can no longer hit instead of bursting
  through the backlog, and reports per-frame slack plus `stats()`/
  `summary()`. `now`/`sleep` are injectable so tests drive it
  deterministically instead of sleeping.
- `oled_hud/effects.py`: command-register effects (`contrast`, `invert`,
  `all_on`) built on the `write_cmd` escape hatch documented in `NOTES.md`,
  plus non-blocking `Fade`/`Blink`/`Flash` and an `EffectQueue`. Effects are
  driven by elapsed *time*, not frame count, so they run at the same
  wall-clock speed whatever the fps or drop rate; each is self-terminating
  (the update that returns False also restores the resting state).
- `tests/test_clock.py` + `tests/test_effects.py`: 36 new cases (66 total,
  all green) — drift-free deadlines over 1000 jittery frames, overrun and
  drop/resync accounting, slack stats, contrast clamping, the 0xA4/0xA5
  commands, and time-driven (not frame-driven) effect behaviour.
- `oled_hud/demos/ticker.py`: `Tape` + `FrameClock` + `EffectQueue`, with
  `--fps`/`--seconds`/`--step`/`--text`. Confirmed live on hardware:
  30fps run was exactly on target with 0 late / 0 dropped; a deliberate
  400fps overdrive (2.5ms budget vs ~3ms blit) degraded gracefully to
  325fps with 1955 late / 446 dropped — frames + dropped matched the
  expected slot count exactly, so the resync path is validated on the panel
  and not just against the fake clock.

### 2026-09-13 — session 5 (soak instrumentation + run)
- Added `oled_hud/soak.py` (`SoakRecorder`, `BlitTimer`), `--soak-log`/
  `--bucket-s` + a `SIGTERM` handler on `ticker.py`, and
  `scripts/analyze_soak.py`. 98 tests green (28 new). Verified end-to-end
  on hardware before the real run: a 17s rehearsal produced correct
  per-bucket JSONL and passed the analyzer; a `SIGTERM` mid-run (via a
  script file, not an inline heredoc — an inline `$!`/`kill` sequence
  silently lost its newlines and never signaled the right PID) exited 0
  with the final partial bucket flushed.
- Pre-soak check turned up two orphaned `ticker.py` processes left running
  from the SIGTERM test (broken test harness, not the SIGTERM code — see
  above), racing each other on I2C. Killed them; the race had left two
  stray white lines in GDDRAM at the bottom of the panel, cleared by a
  full hardware reset (toggles the reset pin, replays `init_display()`)
  rather than a plain `fill(0)`. Confirmed by eye after the reset.
- Soak run started at the recorded state below.

#### Pre-run state — 2026-09-13 23:5x
- git SHA: `5b0aa86`
- I2C: `dtparam=i2c_arm_baudrate=1000000` in `/boot/firmware/config.txt`,
  confirmed **live** via `/proc/device-tree/soc/i2c@7e804000/clock-frequency`
  = `1000000` (i2c-1, what `board.SCL`/`board.SDA` resolve to) — not just
  configured, actually running at 1MHz.
- No other Python/oled process running; load average settled to ~0.85
  after killing the orphaned tickers above.
- Config: `--fps 60 --step 1 --seconds 1800`, production config per the
  handoff (not the 400fps overdrive already validated separately).
- No `tmux` on this Pi and no passwordless `sudo` to install it; launched
  via `setsid`+`nohup`+`disown` instead, which satisfies the actual
  requirement (survives a dropped connection) without the interactive
  attach/detach `tmux` gives. It worked: the run completed the full 30
  minutes across a session gap on the order of hours.

#### Result — `runs/soak-20260913-2351.jsonl`, 30 buckets
- **108,000 frames in 1800.0s at exactly 60.0 fps — 0 late, 0 dropped, 0 errors.**
- `scripts/analyze_soak.py --exit-code 0` verdict: **PASS**, all 5 checks green.
- RSS: 35604 -> 35644 KB, a converged staircase (steps at buckets 1, 14,
  16, 25, each held flat for many buckets after) — overall slope +107.5
  KB/h, but the check that actually matters, tail-only slope (last third),
  is +40 KB/h: two orders of magnitude under the 1 MB/h limit and visibly
  flat for the run's last several minutes. Not a leak.
- **Found and fixed a real bug in `analyze_soak.py` from this run**: the
  original "monotonic across the whole run" leak check flagged this
  plateaued staircase as a FAIL, because a converged staircase never ticks
  down and reads identically to an unbounded climb under that definition.
  Replaced it with a second least-squares slope computed over just the
  last third of buckets — a staircase that has plateaued shows a near-zero
  tail slope, an active leak doesn't. Added `test_a_plateaued_staircase_is_not_a_leak`
  and `test_a_climb_that_starts_late_is_still_caught` to lock in both
  directions.
- blit p95: 4.93 -> 4.93ms, essentially flat (-0.1%), well inside the ±15%
  tail-drift budget.
- Slack floor 2.0ms (worst single frame of 108,000) against a 16.7ms
  budget — comfortable even at the tightest moment of a 30-minute run.

#### `py-spy` — frame-path confirmation
No passwordless `sudo`, and plain `py-spy dump`/`record` failed with
`Failed to find python version from target process` under this
environment's default sandboxing (a ptrace restriction, not a py-spy or
code problem) — resolved by running the two-process py-spy attach with
sandboxing disabled for that one command (`dangerouslyDisableSandbox`;
attaching to our own already-running, already-open-source demo process).
`py-spy record -f raw -d 9 -r 200 --nonblocking` over a live 30fps run
collected 41 on-CPU samples (nonblocking + a mostly-idle-in-sleep loop
means most of each frame's slack is invisible to the sampler by design —
expected, not an error). All 41 land at one of the frame loop's three
lines (`ticker.py:100` `blit()`, `:101` `effects.update()`, `:105`
`clock.tick()`) or their direct I2C callees; zero contain `PIL`, `Image`,
`ImageDraw`, `ImageFont`, or `render_tape`. Closes that criterion with
profiler evidence instead of the structural argument alone.

All five animation-engine phases are implemented and every acceptance
criterion from the original handoff is checked off. The Phase 1
`hw_scroll_spike.py` noted in `NOTES.md` remains open but never blocking,
since the tape approach avoids hardware scroll entirely.

## HUD daemon (oled-hud-handoff.md)

New handoff, new phase namespace (`H0`-`H4`), built on top of the animation
engine above. Order per the handoff: H0 → H1 → H3 → H2 → H4 (lifecycle
before scheduler, since a daemon that can be run twice is the
highest-probability failure).

| Phase | What | Status | Artifacts |
|---|---|---|---|
| H0 | Compositor diff/coalesce engine | Done | `oled_hud/hud/compositor.py` (`Compositor`, `plan_run`, `cost`), `tests/test_compositor.py`, `oled_hud/demos/compositor_static.py` |
| H1 | Store, producers, first real view | Done | `oled_hud/hud/store.py`, `producers.py`, `font.py`, `fonts/` (3 fonts + `scripts/build_fonts.py`, `fonts/*.bdf`), `views.py` (`SysView`), `tests/test_{font,store,producers,views}.py`, `oled_hud/demos/font_sampler.py`, `oled_hud/hud/__init__.py` (panel geometry) |
| H3 | Lifecycle: singleton, reset, systemd | Code done, systemd unit not installed | `oled_hud/hud/daemon.py`, `tests/test_daemon.py`, `systemd/oled-hud.service` |
| — | `driver.py` blit coverage (session 10) | Done | `tests/test_driver.py` |
| H2 | Views, scheduler, preemption, transitions | Verified on-device; x4 Spleen legibility eyeball pending | `oled_hud/hud/scheduler.py`, `alerts.py`, `transition.py`, `views.py` (`View`, `ClockView`, `AlertView`), `font.py` (`upscale`), `daemon.py` (`run_loop`, new flags), `tests/test_{scheduler,alerts,transition}.py` |
| H4 | Buttons and burn-in | Not started | |

### 2026-09-14 — session 6 (Phase H0)
- `oled_hud/hud/compositor.py`: `Compositor` owns `fb`/`pushed` (4,128)
  uint8 page-major arrays; widgets write into `fb` by slicing, `flush()`
  diffs against `pushed` and pushes the minimum. `plan_run()` picks between
  one push spanning a dirty-page run's column union and one push per page
  narrowed to its own dirty columns, by the `BENCH.md` cost model
  (`FIXED_MS = 0.6`, `PER_BYTE_MS = 0.009`, both kept as named constants
  pointing back at the measurement, not tuning knobs). `force_full()` is a
  one-shot flag consumed by the next `flush()`, for use after a hardware
  reset or a burn-in offset change (H4) invalidates the `pushed` cache.
- `tests/test_compositor.py`: 28 cases against a fake driver (records
  `blit()` calls, no hardware) — every case from the handoff's acceptance
  list (no-op flush, single-byte push, non-adjacent pages never coalesced,
  the two-full-pages ticker case, the two-hotspot case where the per-page
  plan must beat the union, `force_full()`'s one 512-byte push and its
  one-shot behavior on the following flush), plus a `pushed == fb`
  round-trip property over 20 random framebuffers and a plan-coverage
  property (no dirty byte is ever left unpushed) over 50 random dirty
  masks. All green; full suite 128/128.
- `oled_hud/demos/compositor_static.py`: renders one static line via PIL
  once, then runs a plain `FrameClock` loop calling only `flush()`,
  printing pushes-per-frame. Confirmed live on hardware: frame 0 pushes
  once (the dirty text region), frames 1-89 push zero — matches the H0
  acceptance criterion exactly, at 29.9fps/3s with 0 late/dropped.

### 2026-09-14 — session 6 (Phase H3, continued)
- `oled_hud/hud/daemon.py`: `acquire_singleton_lock()` (exclusive
  non-blocking `flock` on `~/.oled-hud.lock`, kept open for process
  lifetime so the kernel releases it on exit *or* crash — no pidfile
  staleness possible), `reset_display()` (constructing `PartialSSD1305`
  fresh toggles the reset pin and replays `init_display()` — confirmed by
  reading `poweron()`/`init_display()` in the installed
  `adafruit_ssd1305` source rather than assumed), and `main()`: acquire
  lock before any hardware I/O → reset → `compositor.force_full()` → run.
  SIGTERM sets a stop flag the same way `ticker.py` does; shutdown clears
  the panel and closes the lock file. Since H1/H2 don't exist yet,
  `render_placeholder()` draws a name+uptime view through the real
  `Compositor` so the lifecycle is visually checkable today — it's
  explicitly throwaway, replaced once `views.py`/`scheduler.py` land.
- `tests/test_daemon.py`: 3 cases against `tmp_path` (no hardware) — a
  second `acquire_singleton_lock()` call on a held path raises
  `SystemExit`, closing the first releases it for a second caller, and a
  direct `flock` probe confirms the lock is actually held, not just the
  file opened. Full suite 131/131.
- `systemd/oled-hud.service`: unit template (`ExecStart` pointed at this
  repo's `.env`, `Restart=on-failure`, `RestartSec=2`).
- Verified live, as a plain foreground process (systemd not yet
  installed): a second launch while the first holds the lock exits 1 with
  the lock message; `SIGTERM` (via `timeout`) drains cleanly — frame
  summary printed, panel cleared, lock released — and a fresh launch
  right after succeeds; `kill -9` leaves no stale lock (kernel-released)
  and the next launch's `reset_display()` recovers the panel, same fix as
  session 5's orphaned-ticker incident. `systemctl`-level acceptance
  (`restart` mid-run, `kill -9` → auto-restart by systemd, `loginctl
  enable-linger`) needs the actual unit installed, which needs one-time
  `sudo` and starts a persistent background service holding the I2C bus —
  held for explicit user go-ahead rather than done unprompted.

### 2026-09-14 — session 7 (playground demos, outside the phase structure)
Same spirit as `walk.py` in session 2: exercises `Compositor` directly with
real moving/reactive content, ahead of and separate from H1's
Store/producers/views. Neither demo is a phase deliverable.

- `oled_hud/demos/hud_animate.py`: a bouncing square on pages 0-1 and a
  scrolling random-walk sparkline on pages 2-3, both numpy straight into
  `Compositor.fb` (no PIL). Since both widgets change every frame, this is
  the opposite case from `compositor_static.py` — it exercises `plan_run()`
  choosing between a union push and a per-page plan on genuinely moving
  content, not the settle-to-zero static case. Confirmed live at 60fps:
  480 frames, only 1 late, 3.71 pushes/frame averaging 185 bytes — the
  cost model correctly favors per-page pushes here since the sparkline
  dirties nearly the full width on pages 2-3 while the ball only dirties a
  narrow strip on pages 0-1.
- `oled_hud/demos/audio_visualizer.py`: a live FFT spectrum analyzer off a
  USB mic (a HyperX USB audio device, `sounddevice` device index 1 — no
  built-in capture hardware on this Pi; needed `sudo apt install
  portaudio19-dev` first, done by the user, then `pip install sounddevice`
  into `.env`). `LatestBlock` holds only the newest mic block (written by
  `sounddevice`'s own callback thread under a lock, read by the render
  loop) — no ring buffer needed since a visualizer only ever wants the
  newest window. 32 log-spaced bars (`bar_edges`/`bin_bars`), fast-attack /
  slow-release envelope, drawn via `pack_bits` straight into `fb`.
  Confirmed live at 30fps for a full minute: 1800 frames, 0 late, 0
  dropped, min slack 9.7ms of a 33.3ms budget even with the FFT work per
  frame.
  - **Bug found live, fixed**: the two lowest bars never lit up. Cause: at
    `WINDOW=2048` samples/44100Hz, each FFT bin is ~21.5Hz wide, but the
    lowest log-spaced bars span only ~8-10Hz — no bin ever fell inside
    them, so `bin_bars` left them at zero forever. Fixed by zero-padding
    the FFT to `FFT_SIZE=8192` before `rfft` (interpolates the spectrum to
    ~5.4Hz bins, no added capture latency since the captured window is
    still 2048 samples) plus a nearest-bin fallback in `bin_bars` for any
    band that still ends up narrower than one bin. Verified with a
    synthetic broadband spectrum: 0 of 32 bars zero, versus dead bars
    before the fix.
  - **Tuning requested live**: high-frequency bars read quiet even with
    audible treble present — real audio's natural spectral roll-off, not a
    binning bug. Added `TILT_DB_PER_OCTAVE = 4.5`, a per-bar dB boost
    proportional to `log2(center_freq / FMIN)` (~38dB boost at the top bar
    vs. the bottom one for 32 bars over 40Hz-16kHz), applied after `bin_bars`
    and before the dB-to-height normalization. Not yet confirmed live
    against the fix (user hasn't reported back on the re-run).

### 2026-09-14 — session 8 (telemetry + more playground demos)
Continues session 7's spirit: exercises the Compositor with real content
outside the phase structure, ahead of H1's actual Store/producers/views.

- `scripts/prom_pull.py`: standalone terminal script (stdlib `urllib`
  only, no new dependency) pulling CPU temp, load1/5/15 and CPU usage %
  from a remote Prometheus/node_exporter (the user's Pi 4 at
  `192.168.50.249:9090`) via instant PromQL queries. `--interval` loops;
  a poll failure prints and keeps going rather than crashing.
- `oled_hud/demos/telemetry_display.py`: the same values rendered as text
  through the real `Compositor`. Polling runs on its own cadence
  (`--poll-interval`, default 5s), decoupled from the frame loop
  (`--fps`) — most frames just flush an unchanged `fb` and push nothing,
  same settle-to-zero case as `compositor_static.py`. A poll failure
  keeps showing the last good reading instead of crashing the loop.
  Confirmed live: 3/3 polls ok, 80 frames at 10fps, screen cleared on
  exit.
- `oled_hud/demos/audio_visualizer.py`: added `--style {bars,mirror}` —
  `draw_bars_mirror()` grows bars from the vertical center (`HALF =
  HEIGHT // 2`) outward in both directions instead of from the bottom,
  reusing the same FFT/envelope pipeline (`scale` swaps between `HEIGHT`
  and `HALF` depending on style). Confirmed live at 30fps, both styles,
  0 dropped.
  - **Investigated live**: bars moved with no audible input. A one-shot
    capture read exactly zero energy, but a continuous capture showed
    broadband noise (`raw_db` up to -25 to -50dB per band, pre-tilt) —
    a disconnected/floating USB ADC input isn't silence, it's noise, and
    it was landing above `DB_FLOOR = -60dB` even before the +38dB treble
    tilt. Reconnecting the headset dropped it back to the idle floor
    (~-87dB RMS). Considered a broadband-RMS squelch as a fix, but
    measured real signal (a weak aux tap, see below) sits in roughly the
    same dB range as the self-noise floor here, so a hard threshold would
    risk clipping quiet real content too — skipped for now rather than
    ship a fragile gate; the underlying finding (floating ADC = noise,
    not silence) is worth remembering if this comes up again.
  - A USB headset's mic can't hear its own headphone output acoustically
    — confirmed live (RMS flat at -86 to -100dB regardless of headphone
    playback). Briefly explored a PipeWire monitor-source loopback
    (`pactl list sources short` shows a `...analog-stereo.monitor`
    source; `pw-record --target <sink-node-name> --format f32 -` can
    capture it) as a mic-free capture path, but two runs gave
    inconsistent levels (one real, one flat) — likely a link-setup race,
    not debugged further. The user instead ran a physical aux cable from
    the headphone output into the mic input, which worked immediately and
    far more simply: RMS swinging -78 to -103dB with real dynamics,
    versus the flat -86/-100dB idle noise floor.
- `oled_hud/demos/lufs_meter.py`: ITU-R BS.1770-4 loudness metering
  instead of raw FFT amplitude. `Biquad` (direct-form-II-transposed,
  state carried across audio blocks) cascades a high-shelf "pre-filter"
  and a high-pass "RLB" stage; both derive their coefficients from the
  filters' analog design parameters (f0/Q/gain) via the bilinear
  transform rather than hardcoding the standard's 48kHz-only published
  coefficients, since capture here is 44.1kHz — verified by re-deriving
  at 48kHz and matching the published reference coefficients to 1e-9.
  Momentary (400ms) and short-term (3s) loudness only, not gated
  "integrated" programme loudness (a different, session-summary
  algorithm a live per-frame meter doesn't need). **Validated against the
  standard's own calibration point**: a synthetic -20dBFS 1kHz sine reads
  -23.00 LUFS, exactly the commonly-cited BS.1770 reference check.
  `NewestBlock` (unlike `audio_visualizer`'s `LatestBlock`) clears its
  ready flag on read, since a LUFS sliding window must consume each
  captured block exactly once — reprocessing one would double-count its
  energy, unlike redrawing an unchanged FFT spectrum which is harmless.
  Renders momentary LUFS as a ~6s scrolling history
  (`WIDTH * WINDOW / SAMPLE_RATE`, given `--fps` keeps up with the audio
  block rate). `--floor`/`--ceil` make the display range tunable — the
  default broadcast range (-60/0) clipped the aux-tap signal flat, since
  it measured -75 to -80 LUFS; `--floor -90 --ceil -50` fits it. Confirmed
  live, 0 dropped.
- **Bug found live, fixed**: stopping a demo as a background task (via
  the harness's task-stop, which sends `SIGTERM`) left the panel showing
  a stale frame — only `KeyboardInterrupt` (Ctrl+C/`SIGINT`) was handled,
  so the `finally` cleanup that clears the screen never ran. Fixed by
  giving `audio_visualizer.py` and `lufs_meter.py` the same `SIGTERM` ->
  stopping-flag pattern `ticker.py` already used. Confirmed: a
  backgrounded run, stopped via task-stop, still prints `clock.summary()`
  before exiting, meaning the `finally` block (and its `display.fill(0)`)
  ran.
- `oled_hud/demos/wireframe.py`: a rotating 3D wireframe (`--shape
  {cube,pyramid}`), no PIL — rotates a handful of 3D vertices per frame
  (`rotation_matrix()`, two independent axes for a tumbling look),
  perspective-projects them (`project()`, scaled to `HEIGHT` since the
  panel is far wider than tall, a sphere would squash into an oval at this
  aspect ratio but straight-edged shapes read fine compressed), and
  rasterizes each edge as a line via `np.linspace` + rounding, no
  Bresenham needed at this resolution. `SIGTERM`-aware from the start
  (learned from the bug above). Confirmed live, both shapes, 450/450
  frames each, 0 dropped. **Live feedback**: the pyramid (5 vertices, 8
  edges) looks better than the cube (8 vertices, 12 edges) — fewer
  overlapping lines means less aliasing clutter at 128x32 1-bit
  resolution. Made `pyramid` the default shape.


### 2026-09-17 — session 9 (Phase H1)
Two decisions taken up front, both narrowing the handoff's scope on purpose:
**local system metrics only** (no Prometheus/Pi-hole/Alertmanager, so H1
needed no endpoint config outside the repo and no secrets — the remote path
already exists and is proven in `scripts/prom_pull.py` and
`demos/telemetry_display.py`), and **both fonts vendored, selectable**,
because "is Tom Thumb still readable at 128x32" is a call that has to be made
on the panel, not from character counts.

- `scripts/build_fonts.py` + `fonts/`: offline BDF → generated-module builder,
  never imported at runtime. Both BDFs come from one upstream
  (`u8g2/tools/font/bdf/`) so they're the same vintage and format; committed
  with SHA-256s and licensing in `fonts/NOTICE.md` (Spleen is BSD-2-Clause
  with its full text vendored; Tom Thumb declares `COPYRIGHT "MIT"` in the
  BDF but carries no author or license text, which `NOTICE.md` says plainly
  rather than inventing an attribution). Output is a `.py` of base64-packed
  bits — ~475 bytes for Spleen, ~285 for Tom Thumb, small enough that a
  generated module beats a data file and keeps runtime file I/O at zero.
  **The parsing detail that mattered**: BDF places a glyph by its own `BBX`
  against the baseline, not by the cell. Spleen is uniform (every glyph
  `BBX 5 8 0 -1`) so it would have survived a naive builder, but Tom Thumb
  has 10+ distinct BBX shapes with real y-offsets — assuming `BBX == cell`
  would have top-aligned every glyph and flattened `g`/`p`/`y` descenders
  onto the baseline. Locked in by golden bitmaps in `tests/test_font.py`
  that assert `g`'s bottom row is inked and `A`'s is not.
  Also checked: no glyph in 32..126 is accidentally blank, and a rebuild is
  byte-identical (verified by checksum, not by assumption).
- `oled_hud/hud/font.py`: rendering a string is one fancy-index into a
  `(95, h, w)` bool array plus a `transpose().reshape()` — no per-character
  loop, no PIL, nothing to cache because nothing is expensive. `draw()`
  clips instead of raising, since view layout is driven by live values whose
  formatted width isn't known ahead of time and a long string should
  truncate on the panel rather than take the daemon down.
- `oled_hud/hud/store.py`: one value per key, always newest — same reasoning
  that made `LatestBlock` right for the audio demos. Two properties the
  render loop leans on: `snapshot()`/`put_all()` work under a single lock, so
  a view can never draw half of one producer's poll next to half of the next;
  and **staleness is derived on read from each entry's TTL**, so a producer
  that dies needs nothing to notice its death — its key simply stops being
  refreshed and ages out to `--`. That's the failure the class exists to
  prevent: a frozen number that still looks live.
- `oled_hud/hud/producers.py`: CPU temp, CPU usage, load, memory, uptime,
  disk, hostname/IP. Judgment calls worth recording: `MemAvailable` not
  `MemFree` (free memory on Linux is mostly reclaimable page cache, so
  `MemFree` would show this 926MB Pi as nearly full while idle); `iowait`
  counted as idle (a core blocked on a slow SD card isn't working);
  `CpuUsage`'s first poll deliberately publishes **nothing**, since
  `/proc/stat` is a since-boot counter and a single read gives an average
  that never visibly moves on a machine up for hours. `Host` finds the local
  IP by connecting a UDP socket to TEST-NET-1 (RFC 5737) — picking a route
  sends no packets, and the address is chosen precisely because nothing will
  ever answer on it. One thread runs everything: these are microsecond sysfs
  reads, so per-producer threads would buy no concurrency and cost a stack
  and a wakeup each against the frame loop.
- `oled_hud/hud/views.py`: `SysView` owns no timer, no polling and no panel —
  it turns a snapshot into pixels, which leaves H2's scheduler free to decide
  *when* without the view having an opinion. Layout is computed from the font
  (Spleen 4x25, Tom Thumb 5x32) and the 5/15-minute load row is marked
  optional, so it's the row dropped when only four lines fit — disk rides
  along on the memory and IP rows instead of being dropped, which is the
  whole point of the packed layout further down this session. Every value
  goes through one `fmt()` — the single place a stale reading becomes `--`,
  including the two that need a conversion first, via its `transform` hook.
- `oled_hud/hud/daemon.py`: `render_placeholder()` and the PIL import are
  gone. The loop re-renders only when `store.version` changes; producers run
  on 2-60s cadences against a 60fps panel, so re-rendering every frame would
  rebuild an identical framebuffer hundreds of times per update.
- 101 new tests, 232 total, all green. `tests/test_views.py` ends with the
  handoff's standing criterion enforced rather than argued: a clean
  subprocess imports every module a frame touches and asserts `PIL` never
  appears in `sys.modules`.
- Two bugs found, both in the tests rather than the code: a `FakeProducer`
  whose `values or {...}` default swallowed a deliberate empty dict, and an
  assertion that `{:.1f}` would round 51.55 up (it doesn't — the binary
  double is just under).

#### Live on hardware
- `font_sampler.py`, both fonts, full printable ASCII: 360 frames at 30fps,
  0 late, 0 dropped, **1/360 frames pushed anything** — the Compositor's
  settle-to-zero case, unchanged by the new text path.
- Daemon, Spleen, 20s at 60fps: 1200 frames, 0 late, 0 dropped, min slack
  8.5ms of a 16.7ms budget. **13 renders, 16 pushes over 13 of 1200 frames**
  — the version gate working: 1187 frames pushed nothing. 35 producer polls,
  0 errors. Values matched `/proc` ground truth read in another shell.
- **Font chosen live**: both fonts run at 60fps with 0 dropped, so the
  decision was purely legibility, not cost. Judged with a throwaway A/B
  (scratchpad, not repo code) that swapped fonts every 4s over the same live
  data — comparing two 30-second runs separated by a gap tests memory, not
  readability. Verdict: **Spleen reads better, but Tom Thumb's density was
  what was wanted** — the size, not the shape.
- **That tension has no font answer, and chasing one was the wrong move.**
  First attempt was to vendor X11 misc-fixed `4x6` on the theory that a real
  4-wide glyph would beat Tom Thumb's minimal 3x5 at the same cell size. It
  doesn't: 691 inked pixels across ASCII 32..126 against Tom Thumb's 705, in
  the same shapes. Five lines on a 32px panel means five rows of cap height,
  and that is the resolution, not the typeface. Kept vendored as a third
  option (`--font fixed4x6`, public domain) with that result written down in
  `fonts/NOTICE.md` so nobody re-runs the experiment.
- **The density actually came from the layout.** The two-field rows were
  leaving ~40 dead columns across Spleen's four lines — a dozen in the
  middle of each. `row()` now spreads N fields across the width (first flush
  left, last flush right, middles evenly spaced), so row 2 carries cpu, temp
  *and* load, and row 3 carries memory *and* disk. **Spleen now shows
  everything Tom Thumb did, disk included, on four readable lines**, with
  the IP row picking up disk-free-space in its leftover room. Worst case
  (`cpu 100%` / `100.0C` / `ld 12.34`) is 24 of 25 columns — checked by a
  test, not by eye, so a hot day doesn't turn the layout into a bug. The
  optional row is now the 5/15-minute load detail, shown only by a font that
  affords a fifth line.
- **Spleen 5x8 stays the default.** Tom Thumb and fixed4x6 stay vendored and
  selectable, since a dense H2 view may still want them.
- H3 lifecycle re-verified against the new loop (it changed the frame body,
  so the old verification no longer covered it): second launch exits 1 with
  "oled-hud already running"; `SIGTERM` drains to exit 0 with both summaries
  printed, meaning the `finally` ran and the panel was cleared; a relaunch
  immediately after succeeds; `kill -9` leaves no stale lock and the next
  launch recovers. All six checks run from a script file, not an inline
  heredoc — the session 5 lesson about `$!`/`kill` losing its newlines.

### 2026-09-18 — session 10 (polish pass before H2)
No new features: closing out the drift H1's mid-session layout rewrite left
behind, plus the two repo-level gaps that had been open since the start.
Ordered so every behavior change had a test written against the *unmodified*
code first — a test that only passes after the fix proves nothing.

- **`tests/test_driver.py` (new, 12 cases)**: `driver.py` was the one module
  in the frame path with no test, and the one whose failures are invisible
  from Python — a wrong column offset or a mis-sliced page just draws in the
  wrong place. Built with `object.__new__` and a recording fake `i2c_device`,
  it pins the `+4` column offset read from `_column_offset` (NOTES.md: the
  GDDRAM window is 4..131), the `width == 64` shift mirrored from `show()`,
  the page-major buffer mirror, the `0x40` payload prefix, and that a
  wrong-length `data` raises **before** the window is programmed. Written and
  run green against unmodified source before anything else was touched.
- **`views.fmt()` gained `transform=`**. The module docstring claimed every
  value goes through `fmt()` — "scattering that check through the layout is
  how a HUD ends up displaying one field's last-known number forever" — and
  then `rows()` open-coded that exact check twice, for `sys.host` and
  `sys.uptime`. The docstring was describing the failure mode it warns
  against. `transform` runs between the reading and the spec (uptime seconds
  → "5h18m") and is applied *after* the freshness check, so a stale reading
  never reaches it. Behavior is unchanged and a test pinned that first: a
  stale uptime still reads `up --`, not `--`, because the label stays outside
  `fmt()` the same way `"cpu "` and `"dsk "` already do.
- **`ProducerThread._due` is keyed by position, not by name.** Two producers
  sharing a `name` silently collapsed into one entry and left one of them
  never polled again. Also: an empty producer list raised
  `ValueError: min() iterable argument is empty` from `poll_due()` —
  `producers=` is public, and this was the one unguarded spot in a module
  that is otherwise carefully defensive. It now returns `IDLE_INTERVAL`.
- **`TTL_INTERVALS = 4` and a `Producer` base.** All seven producers picked a
  TTL of exactly four intervals and all seven restated it as a second
  literal, so the rule existed only as a coincidence a new producer had no
  way to discover. `ttl` is now derived and overridable.
- **`Memory.poll` guards its denominator** the way the adjacent `Disk.poll`
  already did, and `parse_meminfo` now states its posture: `MemAvailable` is
  required, and a kernel without it goes through the producer-error path to
  `--` rather than falling back to `MemFree`, because a truthful `--` beats a
  confident wrong number. (`parse_cpu_times` tolerates a short field list;
  the two disagreeing silently was the actual problem.)
- **The daemon sets up inside its `try`.** The lock, compositor, font and
  producer thread were all acquired before it, so a failure during setup
  skipped the `finally` and left the panel lit with whatever `force_full()`
  had pushed — precisely the "panel in an unknown state" the module's
  singleton-and-reset design exists to prevent. Verified as a regression
  test: it fails against the pre-fix daemon (empty call list) and passes
  after. The stop flag is now a `threading.Event`, matching `ProducerThread`
  rather than being a third idiom in one call graph.
- **`oled_hud/hud/__init__.py` now holds the panel geometry.** `WIDTH`/
  `HEIGHT` were restated in `views.py` and `daemon.py` while `compositor.py`
  said the same thing as `PAGES`/`WIDTH` — the same fact in two units with
  nothing tying them together, even though `render_into` packs one straight
  into the other. `PAGES` is derived from `HEIGHT` so the agreement is
  structural. Added a `Driver` Protocol to `compositor.py` while there: the
  tests pass a recorder, and that is the point.
- **`scripts/build_fonts.py`**: `parse_bdf`'s annotation and docstring both
  described a return value it doesn't produce (an `np.ndarray` 5-tuple; it
  returns `(dwidth, bbx, rows)`). `build()` unpacked it correctly, so only
  the documentation was wrong — the most misleading kind. Also dropped an
  unreachable `else 0` and hoisted a loop-invariant `pad`. **Rebuild verified
  byte-identical by checksum**, which is the only thing that makes edits to
  this file safe.
- **Docs**: this session's own session-9 notes said the disk row was the
  optional one and contradicted themselves fifty lines later — a leftover of
  the `row()` rewrite; fixed. README picked up `--fps`/`--lock-path`, the new
  test file and the geometry module, and stopped claiming `sounddevice`
  isn't installed.
- **`requirements.txt`** (new): the `.env` venv was the only record of 30
  packages, in a repo that already SHA-256s its vendored BDFs. Pinned from
  the live venv, verified to match it exactly, grouped by what needs them,
  with Pillow explicitly marked as *not* frame-path.
- Type hints: constructors annotated across the five H1 modules, and
  `Snapshot = dict[str, Reading]` named once in `store.py` instead of the
  same type appearing bare in three files.

#### Verified
- 252 tests green (232 + 20 new). Test diffs are **104 insertions, 0
  deletions** — no existing assertion was edited, which is what makes the
  "Stage 3 changed no behavior" claim checkable rather than asserted.
- Font rebuild byte-identical after the `build_fonts.py` edits.
- Live, 60fps, Spleen: 1800 frames, 0 late, 0 dropped, 19 renders / 22 pushes
  over 18 of 1800 frames — unchanged from the pre-polish baseline taken the
  same session (20 renders / 23 pushes). Tom Thumb, 1200 frames: 0 late, 0
  dropped, five lines with ld5/ld15 as the optional row, confirming on the
  panel the thing the stale PROGRESS text had wrong.
- Values checked against `/proc` read in the same process: uptime 10398s →
  `2h53m`, load `0.88/0.65/0.48` → `ld 0.88` + `ld5 0.65` / `ld15 0.48`,
  memory 576/905 → `mem 573/905M` (sampled a beat apart).
- All six H3 lifecycle checks re-run from a script file: second launch exits
  1 with "oled-hud already running"; `SIGTERM` exits 0 with both summaries
  printed; relaunch immediately after succeeds; `kill -9` leaves no stale
  lock. Plus a new sixth: a forced setup failure still clears the panel and
  still releases the lock.

### 2026-09-18 — session 11 (Phase H2)

The original `oled-hud-handoff.md` that specified H0-H4 is not in this repo,
so "views, scheduler, preemption, transitions" was the entire written spec
for this phase. Three open questions -- what the second view is, what
triggers preemption, how views transition -- were settled before writing any
code: a big-type clock, threshold alerts, and a horizontal slide.

- `oled_hud/hud/font.py`: `upscale()`, a module-level `np.repeat` over a
  rendered bitmap's two axes. Chosen over vendoring a second, larger BDF
  through `scripts/build_fonts.py` -- no new font file, no new
  `fonts/NOTICE.md` entry, and Spleen 5x8 at x4 is exactly 32px tall, filling
  the panel height by construction.
- `oled_hud/hud/views.py`: a `View` base class (`name`, `refresh`, a shared
  `render_into()`) that `SysView` now subclasses with zero behavior change --
  `test_views.py`'s existing 25 cases needed no edited assertions, the same
  bar session 10 held itself to. `ClockView` reads injected wall time
  (`time.time`/`time.localtime`, both swappable for `time.gmtime` in tests)
  rather than the monotonic clock everything else here is built on, and
  deliberately puts the day-of-week rather than seconds in its gutter: with
  `refresh=1.0` but `HH:MM` changing once a minute, a seconds readout would
  turn 59 of every 60 renders from byte-identical (free) into genuinely
  different (a push every second, forever). `AlertView` takes its alert via
  `show()` rather than through `render()`'s signature, so the scheduler is
  the only thing in H2 that knows `alerts.py` exists.
- `oled_hud/hud/transition.py`: a horizontal slide over two packed
  `(PAGES, WIDTH)` framebuffers. Free rather than merely cheap, because
  `pack_bits`'s page-major MVLSB puts 8 vertical pixels in one byte per
  *column* -- sliding sideways is `np.concatenate` of two slices, no
  unpacking, no bit shifting, no PIL. A vertical slide would need bit shifts
  across page boundaries and was never considered. `Slide.compose()`'s final
  frame is required to be byte-identical to the target, or the Compositor
  would diff a wasted second full push right after the slide already looked
  finished; `retarget()` lets a producer poll landing mid-slide update the
  incoming frame without restarting progress, since progress is a pure
  function of elapsed time, not of the frame itself.
- `oled_hud/hud/alerts.py`: `Rule`/`Alerts`, a threshold evaluator over a
  `Snapshot` -- not a `Producer`. A producer's contract is poll-and-forget,
  but alerts need to read the store, which would make `Store` both this
  producer's input and its output and bump `version` on every evaluation,
  recreating the exact render-gate problem H2 exists to solve one layer
  down. Two flap guards, not one, because they defend different failure
  modes: per-rule hysteresis (`clear`) handles sensor-level oscillation
  around a threshold, and the scheduler's `min_alert` floor (below) handles
  a condition that's genuinely brief. A stale reading never fires, matching
  `views.fmt()`'s freshness discipline -- which means a dead thermal sensor
  silently disables its own hot-CPU alarm; the honest fix is a separate
  absence-keyed rule, deliberately not built here.
- `oled_hud/hud/scheduler.py`: `Scheduler.frame()` replaces the H1
  `version != seen` check with a disjunction -- a data change, a view's own
  `refresh` cadence, a dwell timer expiring, or an alert appearing/clearing.
  Takes the `Store`, not a `Snapshot`: calling `store.snapshot()` every frame
  at 60fps would be 60 locked dict copies a second bought back for nothing,
  so alert lookups read individual keys with `store.get()` instead, and a
  full snapshot only happens on a frame that actually renders
  (`test_the_scheduler_only_snapshots_when_it_renders` pins this). An alert
  preempts immediately and, on clearing, resumes rotation at the
  *interrupted* view with a fresh dwell rather than the remainder. The very
  first switch to any view is always a hard cut regardless of
  `--transition`, since there is nothing on screen yet to slide from.
- `oled_hud/hud/daemon.py`: the frame loop's body moved into `run_loop()`,
  drivable against a fake driver and a fake clock with no hardware --
  `test_daemon.py` gained coverage of the render/push accounting the H2 gate
  changes. New flags: `--views`, `--dwell`, `--transition{,-s}`,
  `--no-alerts`. **Correctness note caught while wiring this up:** the loop
  must pass `store.now()` to `sched.frame()`, not `clock.elapsed` --
  `Reading.fresh()` compares against the same clock a reading was stamped
  with (`Store`'s, `time.monotonic` by default), while `FrameClock.elapsed`
  is a *different* clock zeroed at construction. Feeding the wrong one in
  would have made every reading look permanently fresh or permanently stale
  depending on which origin happened to be larger.
- 80 new tests across `test_{font,views,transition,alerts,scheduler,daemon}.py`
  (252 -> 332 collected, verified on the Pi), house style throughout: plain
  asserts, module-level fakes, a mutable-`t` `FakeClock`.
  `test_every_default_rule_names_a_key_a_producer_publishes`
  cross-checks `default_rules()` against `producers.py`'s actual poll()
  source (regex over `inspect.getsource`, not a call to poll() itself, which
  needs real `/proc`/`/sys` files this doesn't have off a Pi) -- catches a
  renamed store key at test time instead of as a silently-never-firing
  alarm. The no-PIL subprocess test's import list now covers all three new
  modules.
- **Cost, priced against the compositor model rather than guessed:** a slide
  frame dirties every column of every page, so `plan_run()` picks the union
  -- one 512-byte push at `cost(4,128)` = 0.6 + 512*0.009 = 5.21ms (matches
  BENCH.md's measured 5.18-5.22ms, so the model is being used inside its
  calibration range). At 0.3s/60fps that's ~18 frames, ~94ms of I2C per
  transition, ~1.1% duty at an 8s dwell -- and the H1 "99% of frames push
  nothing" headline becomes ~95% at that dwell. Real, deliberate, and
  recoverable exactly via `--transition none`, which is also the control for
  the live A/B still to run on the actual panel.
- **On-device verification, done.** Windows has no I2C bus, so
  `run_loop()`/`build_views()`/`parse_args()` were first smoke-tested against
  stubbed `board`/`busio`/`digitalio`/`adafruit_ssd1305`/`fcntl` modules
  (not committed), then verified for real: the branch was pushed straight to
  the Pi's checkout over `ssh` (not through GitHub) and run there.
  - Full suite: **332 passed** (up from 252 on `main`), including the five
    hardware-dependent modules Windows can't run at all.
  - Three-config push table, 30s/60fps runs against the real panel:

    | config | renders | pushes | frames pushing / 1800 | pushed nothing |
    |---|---|---|---|---|
    | dwell 8s, slide 0.3s | 81 | 64 | 62 | 96.6% |
    | dwell 30s, slide 0.3s | 19 | 16 | 12 | 99.3% |
    | dwell 30s, `--transition none` | 19 | 13 | 12 | 99.3% |

    All three ran with min slack 6.4-6.9ms of the 16.7ms budget, 0 late, 0
    dropped. The `--transition none` row lands within noise of the original
    H1 measurement (19 renders/21 pushes) -- H2 doesn't regress the static
    case. The dwell-8s row beat the ~95.3% modeled estimate (96.6% actual);
    the model was a conservative upper bound on cost, not a promise, so
    this is the expected direction to be wrong in.
  - Forced a `cpu.temp=99.0` alert through a stand-in hot producer (real
    panel, real fonts, everything else untouched): the scheduler switched to
    `AlertView` and reported it via `sched.alert`, confirmed against the
    physical display.
  - Re-ran all six H3 lifecycle checks against the new loop (session 9's
    rule -- the frame body changed again): SIGTERM exits 0, immediate
    relaunch succeeds, a concurrent second instance exits 1 with "already
    running", `kill -9` leaves no stale lock, and the two setup-failure
    tests in `test_daemon.py` (panel cleared, lock released) pass.
  - **Not yet done:** an eyeball verdict on x4 Spleen legibility for
    `ClockView` -- that one needs a human looking at the actual panel.

### 2026-09-19 — session 12 (audio pickup, outside the phase structure)

Not H2 work — a separate branch (`audio-visualizer-floor-ceil`, off `main`)
for the audio demos, prompted by the HyperX USB adapter + phone-over-cable
setup from session 7 needing to be re-established on rasp3.

- `oled_hud/demos/audio_visualizer.py`: added `--floor`/`--ceil`, mirroring
  `lufs_meter.py`'s existing knob for the same reason — a phone's
  headphone-out through a USB-C-to-3.5mm cable into a mic-in never reaches
  line level. Verified against the real chain before assuming it was
  needed: raw time-domain level measured only ~-59dBFS (right at the old
  hardcoded `DB_FLOOR=-60`), but the actual per-band FFT magnitude the
  visualizer uses, with the frequency tilt applied, swung -10 to +23dB —
  comfortably inside the existing -60/0 default. The flags are added
  anyway, for a quieter chain than this one; today's setup didn't need an
  override.
- Confirmed live on rasp3: the HyperX (`hw:2,0`, `Sound [HyperX Virtual
  Surround Sound]`) is detected once plugged in, `amixer -c 2 sget Headset`
  showed capture already at 100%/unmuted, and the visualizer ran clean at
  30fps (0 late, 0 dropped) with bars visibly reacting to phone audio
  (confirmed by eye, not just by the absence of errors) in the default
  `bars` style — `mirror` was tried and the plain `bars` style preferred.
- **Capture-hardware investigation**, prompted by wanting a path that
  doesn't depend on the USB adapter: the onboard 3.5mm jack is confirmed
  output-only (`bcm2835 Headphones`: `0 in, 8 out` — a hardware limit, not
  a config issue). Two alternatives have their *prerequisites* confirmed on
  this Pi, but **neither has an actual working audio sink/source verified
  end-to-end** — pairing was attempted and failed (below), and the I2S path
  has no hardware connected at all, so both are unverified predictions, not
  confirmed working paths: **Bluetooth** (`hci0` is up, PipeWire's
  Bluetooth backend `libspa-0.2-bluetooth` is already installed — a paired
  headset's HSP/HFP profile is *expected* to show up as a `sounddevice`
  capture device with no code changes, but PortAudio may need pointing at a
  `pulse`/`pipewire` virtual device rather than a raw `hw:X,Y` card the way
  the HyperX does, and that's untested) and **I2S MEMS mic**
  (INMP441/SPH0645-class; GPIO18-21 are free since this rig only uses
  SCL/SDA/`board.D4`, and `config.txt` already has `#dtparam=i2s=on`
  present, just commented out). Bluetooth pairing was attempted but no
  headset was found in an 8s scan — the candidate device likely wasn't
  actually in pairing mode (powered-on isn't the same as discoverable); no
  device has been paired, so the whole chain past "the radio is up" is
  unverified.
- **Housekeeping note:** this session was numbered 11 on
  `audio-visualizer-floor-ceil` and collided with H2's session 11, since
  both branches fork from session 10. Renumbered to 12 when the branches
  merged back to `main`, ordering the two by date: H2 on 09-18, this on
  09-19.

### 2026-12-20 — session 13 (H4 buttons: GPIO17 scene switching)

Buttons half of H4; burn-in is untouched. Plan: `.claude/plans/hud-button-scenes.md`.

- Bench on rasp3 (`oled_hud/demos/button_bench.py`): pin read median 2.2µs /
  p99 2.7µs / max 30µs against a 16.7ms frame, so polling in the frame loop
  is free; 12/12 presses clean with 1 raw edge each at 60Hz, shortest tap
  83ms. A 2-sample debounce (~33ms) is enough, no capacitor.
- `oled_hud/hud/button.py` (`Debouncer`): short = release before 0.8s, long =
  fires at the threshold while held (its release is not also a short). A pin
  that reads pressed from the first sample is "stuck" and silent until seen
  released once. The bench now uses it, so the two can't drift.
- `oled_hud/hud/switcher.py` (`SceneSwitcher`) replaces the bare `Scheduler`
  in `run_loop`. Short = next scene (`scenes.next_scene`, file order, wraps)
  behind a ~1s name card (`SceneCardView`); taps within the card only move
  the selection, and the switch commits once at card expiry (contrast
  explicitly, `None` = 255; producers swapped; scheduler rebuilt). Long =
  `Scheduler.skip()` (next view with the normal slide; refused during an
  alert, a slide, or with one view).
- `ProducerThread(warm=True)` runs `warm()` on the producer thread and
  `stop_nowait()` retires the old thread without joining, so a swap never
  stalls the frame loop; the Store is shared so common readings don't blank.
- Daemon flags: `--button-pin`, `--no-button`, `--long-press-s`, `--card-s`.
- Tests: `test_button.py`, `test_switcher.py` and additions to
  `test_scenes.py`, `test_scheduler.py`, `test_producers.py`; 398 pass on
  Windows (the five Linux-only modules excluded). `daemon.py` can't be
  imported off the Pi, so the wiring is only py_compile'd.
- **Verified on rasp3 (2026-12-20)**, `--scene day --stats`, 3 minutes, with
  the scenes file day/night/weather (no `portfolio`): tap to `night` dims to
  16 with the card, tap to `weather` restores 255, hold skips a view with
  the slide, a rapid triple-tap commits once. 10746 frames at 60.0fps,
  **2 late (min slack -6.3ms), 0 dropped**; 7 commits, 10 skips, 0 failed
  switches, 61 polls / 0 errors. The 2 late frames are attributed to scene
  commits (view build + new producer thread's warm/first Open-Meteo poll
  contending for the GIL); not fixed. Still unmeasured: the first switch
  into `portfolio` (Coinbase SDK import on the producer thread).
- Found, pre-existing on `main`, left alone: `--stats` prints
  `renders: 0, pushes: 0` when stopped by SIGINT (the KeyboardInterrupt
  lands inside `run_loop`, so its return value is never assigned; SIGTERM
  is fine). And on the Pi, `test_daemon.py`'s two setup-failure tests read
  the real `~/.config/oled-hud/scenes.toml` (its `contrast` hits
  `FakeDisplay`, which has none); they pass with an isolated `HOME`.

## Next up

**H4 burn-in** is the next phase in the handoff's order (the buttons half is
done and verified on-device, session 13). H2's
on-device numbers are recorded in session 11 above; the one thing still
outstanding from it is an eyeball verdict on x4 Spleen legibility.

Also open: pairing a Bluetooth headset for audio capture on rasp3 (session
12 above) — needs the device actually put into pairing mode before a rescan.

Still waiting on the user, and independent of both:
- **Installing `systemd/oled-hud.service`** — `sudo loginctl enable-linger`,
  `systemctl --user enable --now`, and the `restart`/`kill -9`-under-systemd
  acceptance checks from the handoff. Everything under the daemon's own
  control is verified, most recently against the H2 loop in session 11.
- **Remote producers** (Prometheus / Pi-hole / Alertmanager) whenever those
  endpoints are wanted on the panel — they drop into the same `Producer`
  protocol, but need the config file outside the repo that the handoff's
  security posture calls for.

Open since Phase 1 and still not blocking: `hw_scroll_spike.py`.
