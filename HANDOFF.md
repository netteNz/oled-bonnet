# HANDOFF

Orientation document for anyone (human or agent) picking this repo up cold.
It states what the project is, why it is built the way it is, what exists
right now, what is *not* where you would expect it to be, and what to do
next.

Companion documents, in the order you should reach for them:

| File | What it holds |
|---|---|
| `README.md` | Layout, setup, and the run command for every script. |
| `PROGRESS.md` | Phase/session tracker — the *why* behind every decision, chronologically. |
| `BENCH.md` | Recorded I2C timing numbers. The compositor's cost model is fitted to these. |
| `NOTES.md` | Phase 1 driver findings extracted from the Adafruit library source. |
| `FEATURES.md` | Every runnable thing + its exact command. |

---

## 1. Purpose

Drive a **128x32 SSD1305 OLED bonnet on a Raspberry Pi 3 B+** well enough
that a permanently-on system-monitor HUD is cheap to run and never tears,
stalls, or burns in.

"Well enough" is the whole project. The naive path — Pillow renders a frame,
`display.show()` pushes all 512 bytes — costs **52ms per frame at the Pi's
default 100kHz I2C** (`BENCH.md`), which caps you under 20fps before any
drawing work, and drags PIL's rasterizer into the frame path where it
allocates on every frame. Everything here exists to avoid that:

1. **Push less.** A partial-blit driver writes only a page/column rectangle.
2. **Push only what changed.** A diffing compositor computes the minimum
   rectangle set per frame and skips entirely when nothing moved.
3. **Never rasterize in the loop.** Text comes from vendored bitmap fonts as
   numpy fancy-indexing; images are packed once at construction.

The measured payoff: the HUD daemon at 60fps **pushed nothing at all on over
99% of frames** (1800 frames, 19 renders, 21 pushes, 0 late, 0 dropped).

### Non-goals

- Not a library. Nothing is installed as a package; there is no
  `pyproject.toml` and no `setup.py`. The repo is **run in place** from its
  root via `.env/bin/python3 -m oled_hud.<module>`.
- Not portable beyond this panel. `oled_hud/hud/__init__.py` hardcodes
  128x32 deliberately, in one place.
- Not PIL-free everywhere — only in the **frame path**. PIL is fine in
  `bench.py`, `walk.py`, `test.py`, the tape/ticker demos, and
  `tests/reference.py`. `tests/test_views.py` enforces the boundary by
  asserting in a clean subprocess that importing the render path never
  pulls PIL in.

---

## 2. Hardware and environment

| | |
|---|---|
| Panel | SSD1305, 128x32, 2.23-inch OLED bonnet |
| Host | Raspberry Pi 3 B+ (aarch64), hostname **`rasp3`** |
| Bus | I2C on SCL/SDA; reset on `board.D4` |
| I2C clock | **1MHz** — set via `dtparam=i2c_arm_baudrate=1000000` in `/boot/firmware/config.txt`, then reboot. The Pi default is 100kHz and is 10x slower; every recorded benchmark assumes 1MHz. |
| Free GPIO | 18-21 (only SCL/SDA/D4 are used) — relevant to the I2S mic idea below |
| Python | 3.13, in a venv at `.env/` **in the repo root** |

**The venv is named `.env`, not `.venv`.** This matters twice: it is not
`python-dotenv`, and the Coinbase credentials file is therefore called
`.env.secrets` (gitignored, `chmod 600`) because `.env` is already taken by
the venv directory.

```
python3 -m venv .env && .env/bin/pip install -r requirements.txt
```

`requirements.txt` is fully pinned — including transitive deps — to the exact
versions `BENCH.md` and the 30-minute soak were measured against. Changing a
pin invalidates those numbers; rerun `bench.py` rather than assuming they
carry over.

### Dev machine vs. target

The checkout you are likely reading this on is a **Windows box with no
`.env/` venv**. Nothing involving `board`, `busio`, `digitalio`, or the panel
can run there — not even the import. The tests are hardware-free by design
and should run anywhere numpy is available, but the working, verified
environment is the Pi. Assume any claim about runtime behavior in
`PROGRESS.md` was measured on `rasp3`.

### Optional extras

- **Audio demos** (`audio_visualizer.py`, `lufs_meter.py`) need
  `sudo apt install -y portaudio19-dev` then `sounddevice`. Run with
  `--list` first to pick a `--device`.
- **Telemetry demos** need a reachable Prometheus/node_exporter (`--url`,
  defaulting to the user's Pi 4 at `http://192.168.50.249:9090`). Stdlib
  `urllib` only, no extra dependency.
- **Market-data demos** need a Coinbase CDP API key in `.env.secrets`; copy
  `.env.secrets.example`. Auth goes through the official
  `coinbase-advanced-py` `RESTClient`, which signs the per-request JWT
  itself.

---

## 3. Architecture

Three layers, each built on the one below, each independently testable.

```
  demos/                     HUD daemon            tests/
  ticker, wireframe,     +- daemon.py ------+   hardware-free
  audio_visualizer,      |  scheduler  (H2) |   pytest suite
  idle_clock, btc_...    |  views - font    |
        |                |  store - producers|
        |                +--------+----------+
        |                         |
        +--------> Compositor <---+        diff + coalesce, cost-modeled
                        |
                  PartialSSD1305            blit(col, ncols, page0, page1)
                        |
                  adafruit_ssd1305 / I2C
```

### Layer 1 — driver and animation engine (`oled_hud/*.py`)

| Module | Role |
|---|---|
| `driver.py` | `PartialSSD1305(SSD1305_I2C)` adds `blit(data, *, col, ncols, page0, page1)` — pushes one page/column rectangle instead of a full frame. |
| `pack.py` | `pack_bits()` / `pack_image()` — MVLSB packing (numpy `packbits`, `bitorder="little"`). |
| `tape.py` | `Tape` — rasterizes a PIL image once, then serves 128px-wide packed frames via `frame(x)` with zero PIL in the hot path. |
| `clock.py` | `FrameClock` — fixed-timestep pacer. Deadlines derive from a fixed origin, so a slow frame doesn't shift later ones; a bad overrun *skips* missed frames rather than bursting. Reports per-frame slack and a `summary()`. |
| `effects.py` | Command-register effects: `contrast`/`invert`/`all_on`, plus non-blocking `Fade`/`Blink`/`Flash` and an `EffectQueue`. Driven by elapsed *time*, not frame count, so they hold wall-clock speed regardless of fps or drops. |
| `soak.py` | `SoakRecorder` (per-minute JSONL buckets: blit percentiles, slack, late/dropped, RSS, errors by type) and `BlitTimer` (raises only on an error *streak*, so a transient I2C blip isn't fatal but a wedged bus is). |

**Driver invariants you must not break** (derived in `NOTES.md` from the
Adafruit source, v1.4.6):

- The controller is in **horizontal addressing mode** (`SET_MEM_ADDR` 0x00).
  Writes after `SET_COL_ADDR`/`SET_PAGE_ADDR` auto-increment across columns,
  then wrap to the next page. This is the *only* reason a sub-rectangle write
  lands correctly.
- The real GDDRAM column window is **4..131, not 0..127** — `_column_offset`
  defaults to 4. This is an SSD1305 quirk; the SSD1306's offset is 0.
  `blit()` reads `self._column_offset` off the instance rather than
  hardcoding it.
- **GDDRAM cannot be read back over I2C**, so a blit is only ever safe across
  *whole pages*. There is no partial-row read-modify-write.
- The I2C payload is prefixed with `0x40` (Co=0, D/C=1), matching the
  library's own `buffer[0]`.

### Layer 2 — the compositor (`oled_hud/hud/compositor.py`)

The piece everything above it sits on. Widgets write pixels into
`Compositor.fb` by slicing — a `(PAGES, WIDTH)` uint8 page-major array.
`flush()` diffs `fb` against `pushed` (what is known to be on the panel) and
pushes the minimum.

`plan_run()` decides, per contiguous dirty-page run, between **one wide
push** spanning the column union and **one narrow push per page**, by the
cost model:

```
cost(npages, ncols) = FIXED_MS + npages * ncols * PER_BYTE_MS   # 0.6, 0.009
```

`FIXED_MS`/`PER_BYTE_MS` are **fitted to `BENCH.md`, not tuning knobs.**
Don't change them without rerunning `bench.py`.

`force_full()` invalidates the cache so the next flush pushes all 512 bytes.
Required after a hardware reset (GDDRAM state unknown — a prior process may
have died mid-blit) and after any burn-in offset change.

`Driver` is a `Protocol`, deliberately: the tests pass a recorder, and
nothing in the compositor should be able to grow a dependency on real
hardware.

### Layer 3 — the HUD daemon (`oled_hud/hud/`)

| Module | Role |
|---|---|
| `__init__.py` | `WIDTH=128`, `HEIGHT=32`, `PAGES=HEIGHT//8`. One panel, one place. `views.py` thinks in pixels, `compositor.py` in pages; deriving `PAGES` from `HEIGHT` makes their agreement structural. |
| `store.py` | `Store` — thread-safe latest-value store. One value per key, no history. `snapshot()` copies everything under one lock so a view never draws half of one update beside half of the next. **Staleness is derived on read from each entry's TTL**, so a dead producer's value ages out to `--` on its own instead of freezing as a number that still looks live. `version` is the counter the render gate watches. |
| `producers.py` | Local-system producers (CPU temp/usage, load, memory, uptime, disk, hostname/IP) and the single thread running them on their own cadences. Parsers are **plain functions taking text**, so they test against captured `/proc` fixtures. A producer that raises is counted and rescheduled, never fatal. |
| `font.py` + `fonts/` | Bitmap text with numpy only, no PIL. `fonts/*.py` are generated base64-packed glyph data; rendering a string is one fancy-index plus a reshape. `load("spleen")` (5x8, 25x4), `load("tomthumb")` / `load("fixed4x6")` (4x6, 32x5). **Spleen is the default** — see `PROGRESS.md` session 9 for why the 4x6 faces lost. `upscale()` (H2) integer-repeats a rendered bitmap for large type rather than vendoring a second, bigger font. |
| `views.py` | A `View` base (H2: `name`, `refresh`, shared `render_into()`), with `SysView`, `ClockView` (big type via `font.upscale()`, reading injected wall time, 12-hour with AM/PM), `PortfolioView`, `SkyView` and `AlertView`. A view turns a `Store` snapshot into pixels **and nothing else** — no timer, no polling, no panel — precisely so a scheduler can own the "when" without the view having an opinion. `row()` packs several fields per line (first flush left, last flush right, middles evenly spaced), which is what lets the readable 4-line font carry the same content as a 5-line one. |
| `portfolio.py` | Coinbase portfolio producer for `PortfolioView`: one `get_portfolio_breakdown()` call returns every spot holding already priced in USD, so nothing is hand-listed. Polled, not streamed. Credentials from `.env.secrets`. |
| `sky.py` | Sunrise/sunset (NOAA equation) and moon phase (Meeus) computed locally from the date and `SKY_LAT`/`SKY_LON` in `.env.secrets` (kept out of git); outdoor temperature from Open-Meteo (no key) via an ordinary `Producer`, so a failed poll ages out to `--`. Feeds `SkyView`. `weather.py` now owns the Open-Meteo producer (re-exported here): one request carries current, 12h hourly and 3-day daily data for `SkyView`, `WeatherNowView`, `HourlyView` and `ForecastView`, which share one deduped producer. |
| `scheduler.py` | Phase H2. `Scheduler.frame()` decides every frame whether a redraw is owed — a `store.version` change (the H1 case), a view's own `refresh` cadence, a dwell timer expiring (rotation), or an alert appearing/clearing (preemption). Alert lookups use `store.get()` on individual keys; a full `snapshot()` happens only on a frame that actually renders. |
| `alerts.py` | Phase H2. `Rule`/`Alerts` evaluate threshold conditions (hysteresis + a `for_s` hold timer) against a snapshot **on the render thread** — deliberately not a `Producer`, since poll-and-forget has nowhere to keep that state. A stale reading never fires. |
| `transition.py` | Phase H2. Horizontal slide between two packed framebuffers — pure column indexing (page-major MVLSB slides sideways without unpacking), no PIL, time-driven like `effects.Effect`. `retarget()` swaps the incoming frame mid-slide without restarting progress. |
| `daemon.py` | Entrypoint. Singleton `flock`, hardware reset + `force_full()` on startup, clean `SIGTERM`/`SIGINT` shutdown. `run_loop()` is pulled out of `main()` so it is drivable against a fake driver with no hardware. Flags: `--views`, `--dwell`, `--transition{,-s}`, `--no-alerts`, plus the H1 set. |

**Why the lifecycle code is the shape it is:** in `PROGRESS.md` session 5, an
orphaned `ticker.py` left two processes on the I2C bus and silently corrupted
the panel — and only a *hardware reset*, not `fill(0)`, cleared it. Hence:
non-blocking `flock` acquired **before any hardware I/O** (the kernel
releases it on crash, which a pidfile does not), and a fresh
`PartialSSD1305` construction to replay `poweron()`/`init_display()`. All
setup lives *inside* the `try` so a failure mid-construction still reaches
the `finally` that clears the panel.

### Demos (`oled_hud/demos/`)

Playground work, mostly outside the phase structure. Two recurring patterns
worth copying:

- **Poll/frame-loop split** — polling runs on its own cadence
  (`--poll-interval`), decoupled from the frame loop (`--fps`); a failed poll
  keeps showing the last good reading instead of crashing.
  (`telemetry_display.py`, `coinbase_ticker.py`, `btc_sparkline.py`)
- **Change-gated redraw** — skip the canvas rebuild when nothing affecting it
  has changed. (`idle_clock.py`, and the daemon's `version` gate)

| Demo | What |
|---|---|
| `tape_scroll.py` | Scrolling ticker via `Tape.frame()` into `blit()`, paced by `sleep()`. |
| `ticker.py` | Same ticker on `FrameClock` + effect queue. `--soak-log` records JSONL buckets; `SIGTERM` takes the same clean-exit path as Ctrl+C so a `kill`/timeout doesn't lose the last bucket. |
| `compositor_static.py` | Static view through the Compositor; prints pushes-per-frame settling to zero. |
| `hud_animate.py` | Bouncing square + scrolling sparkline straight through the Compositor — exercises `plan_run()` against real motion, not the static case. |
| `wireframe.py` | Rotating 3D cube or pyramid, no PIL. `pyramid` is default: fewer edges alias less at 128x32. |
| `font_sampler.py` | Any vendored font's printable ASCII on the panel — "25 readable columns or 32 cramped ones" judged by eye. |
| `audio_visualizer.py` | Live FFT spectrum off a USB mic: 32 log-spaced bars, zero-padded FFT, per-bar dB tilt, fast-attack/slow-release smoothing. `--style {bars,mirror}`, `--floor`/`--ceil`. |
| `lufs_meter.py` | ITU-R BS.1770-4 loudness meter. K-weighting via `Biquad` with coefficients derived per sample rate through the bilinear transform (not hardcoded for 48kHz); momentary (400ms) + short-term (3s), scrolling history. Validated against BS.1770's own calibration point. |
| `telemetry_display.py` | Remote Prometheus telemetry through the real Compositor. |
| `coinbase_ticker.py` | Live price + holding value per asset in `HOLDINGS` (BTC, SOL), one row each. |
| `btc_sparkline.py` | BTC-USD sparkline (left 78px) + span/price/change readout (right 48px). `--window 24h/1h/30m` are refetched candle windows; `live` is a sliding window seeded from candles then carried by WS ticks placed by timestamp. Auto-scales to the window's min/max, floored at `MIN_RANGE_FRACTION` so a quiet stretch isn't amplified into a fake crash. |
| `idle_clock.py` | Seven-segment digits + blinking colon + date line + small analog face, drifting on a ~37-minute circular path as a burn-in stopgap ahead of H4. |

### Supporting scripts

- `scripts/build_fonts.py` — offline BDF-to-module builder. Run by hand,
  **never imported at runtime**; deterministic, so a rebuild leaves the
  generated modules byte-identical. Sources and licensing in
  `fonts/NOTICE.md`.
- `scripts/analyze_soak.py` — reads a soak JSONL log and prints a pass/fail
  verdict: RSS slope overall **and tail-only** (to distinguish a real leak
  from a converged warm-up staircase), blit p95 drift first-third vs.
  last-third, error counts, worst-case slack floor.
- `scripts/prom_pull.py` — terminal-only Prometheus pull, no OLED — for
  checking a telemetry source before wiring it into anything.
- `bench.py` — I2C timing harness; merges results into `BENCH.md` keyed by
  clock speed and case, adding a numbered run rather than duplicating a
  section.

---

## 4. Design rules

Break these and the project stops being the thing it is.

1. **No PIL, no font rasterization, no disk, no network in the frame path.**
   Enforced by `tests/test_views.py` (subprocess import check) and verified
   once with `py-spy record` over a live run: 41 on-CPU samples, 100% in
   `blit()`/`effects.update()`/`clock.tick()` or their I2C callees, 0 in PIL.
2. **Push the minimum.** New drawing goes through `Compositor.fb`, never
   straight to `display.show()`.
3. **Panel geometry lives in `oled_hud/hud/__init__.py`.** Never restate 128,
   32 or 4 anywhere else.
4. **Parsers are pure functions over text.** That is what makes producers
   testable against `/proc` fixtures instead of needing a Pi.
5. **Views have no opinion about time.** No timers, no polling, no panel
   handle — so the scheduler can own scheduling.
6. **Staleness is derived, never written.** A dead producer must age out on
   its own.
7. **Never assume panel state.** Reset the hardware and `force_full()`; a
   prior process may have died mid-blit.
8. **The benchmark constants are measurements.** `FIXED_MS`/`PER_BYTE_MS`
   come from `BENCH.md`; rerun `bench.py` before touching them.
9. **Secrets stay in `.env.secrets`** (gitignored, `chmod 600`). Never commit
   a real key; `.env.secrets.example` documents the shape.

---

## 5. Current state

### Animation engine — all phases done

| Phase | What | Status |
|---|---|---|
| 0 | Benchmark first | Done — `BENCH.md` |
| 1 | Driver probe | **Partial** — `NOTES.md` done; `hw_scroll_spike.py` never written |
| 2 | Packed-tape core | Done |
| 3 | Partial-window blitter | Done |
| 4 | Effects & scheduling | Done |

Every acceptance criterion from the original handoff is checked off. The
headline result: a **30-minute production-config soak (60fps, 1px step) ran
108,000 frames with 0 late, 0 dropped, 0 errors**; RSS a converged warm-up
staircase (35604 to 35644 KB, tail slope 40 KB/h against a 1 MB/h limit);
blit p95 flat start-to-end (4.93 to 4.93ms). `analyze_soak.py` verdict:
**PASS**.

### HUD daemon

| Phase | What | Status on `main` |
|---|---|---|
| H0 | Compositor diff/coalesce | Done |
| H1 | Store, producers, fonts, first view | Done |
| H3 | Lifecycle: singleton, reset, systemd | Code done; **unit not installed** |
| H2 | Views, scheduler, preemption, transitions | Done (merged 2026-09-20); one open item — an eyeball verdict on x4 Spleen legibility for `ClockView` |
| H4 | Buttons and burn-in | Buttons done (GPIO17: short = next scene, long = next view); burn-in not started |

The H1 baseline measured 19 renders and 21 pushes over 1800 frames at 60fps
(over 99% of frames pushed nothing). H2's rotation spends some of that
deliberately — at an 8s dwell with a 0.3s slide, 81 renders and 64 pushes
over 1800 frames (96.6% pushed nothing); `--transition none` lands within
noise of the H1 number. All configs ran 0 late, 0 dropped, with 6.4-6.9ms of
the 16.7ms budget to spare. Full table in `PROGRESS.md` session 11.

### Tests

Fast, hardware-free `pytest` suite, 16 files. Notable coverage:

- `test_pack.py` — packer checked **byte-for-byte** against
  `tests/reference.py`, the hardware-validated packer extracted from
  `walk.py`.
- `test_driver.py` — builds a `PartialSSD1305` with no I2C behind it and
  asserts the GDDRAM window math (the `+4` offset, the 64-wide shift, the
  page-major buffer mirror) — because every way that can be wrong is
  invisible from Python.
- `test_font.py` — generated glyphs against golden bitmaps transcribed from
  the BDFs. This is the check that catches a builder ignoring BBX offsets and
  flattening every descender onto the baseline.
- `test_store.py` — TTL staleness on an injected clock; hammered from 8
  threads.
- `test_soak.py` — the no-I/O-in-the-frame-path constraint, plus **both**
  leak shapes the analyzer has to tell apart.
- `test_views.py` — clean-subprocess assertion that the render path never
  imports PIL.

Run: `.env/bin/python3 -m pytest tests/`

**On Windows, five modules do not collect** — `test_daemon`, `test_driver`,
`test_effects`, `test_pack`, `test_soak` — because they reach `board` or
`os.sysconf`, both Linux-only. That is expected, not breakage. The remaining
suite is 276 tests (as of 2026-12-13, after the sky view); the rest only
collect on the Pi.

---

## 6. Branch topology

```
main  <- every feature branch merged; pushed to origin/main (2026-12-13)
```

Work happens on a short-lived branch (`feature|fix|chore/<desc>`) cut from
`main` and merged back with `git merge --no-ff` and a `Merge <branch>: <what>`
message, then `main` is pushed. Merged local branch refs are deleted after
the merge; a few old remote branches (`origin/audio-visualizer-floor-ceil`,
`origin/chore/bench-docs-wiring`) are merged but still exist on GitHub.

Merged on 2026-12-13, in order: `hud-sky-view` (moon/sun/temperature view),
`chore/bench-docs-wiring` (`docs/`: wiring diagrams, parts inventory),
`chore/track-idle-clock` (`idle_clock.py` finally tracked; it had been
documented in `README.md` since `8707d78` with no history anywhere),
`fix/coinbase-balance-poll-thread` (balance polling off the frame loop),
and `chore/repo-hygiene` (this file, `CONTEXT_MAP.md`, stackdump ignored).

The H2 merge (2026-09-20) is `7982035`; its two conflicts were both
documentation (the duplicate session-11 numbering, resolved by date order,
and `README.md`'s Open Items).

### The Pi's checkout

`~/Scripts/oled` on the Pi is now a clean clone at `77b9340`; the old
hand-copied sky-view files are gone, so `git pull` works as normal.

---

## 7. Known documentation drift

None open. The last item (the README's `idle_clock.py` entry omitting the
analog face) was fixed in the commit that tracked the file.

---

## 8. What to do next

Roughly in priority order.

### Bench bring-up (2026-12-13, pending)

New hardware: a GeeekPi 40-pin 1-to-2 splitter (bonnet on Output A, Output B
free) and an Adafruit PCA9548 mux on the bonnet's STEMMA QT port. Wiring and
test layout are in `docs/wiring/` (`pinout.svg`, `breadboard.svg`).

- [ ] **GPIO loopback through the splitter**: female-female jumpers on Output
      B; pull-follow test (inputs only, never driven). Negative control
      already ran and failed as it should.
- [ ] **Mux**: stop the HUD first, then scan for 0x70, write/readback the
      channel register, 10k-cycle stress. **The bus runs at 1 MHz and the
      PCA9548A is rated 400 kHz**, so the stress run decides whether it can
      share the bus with the OLED.
- [ ] The HUD daemon exits on the **first** I2C `OSError` (`run_loop` has
      no retry; `BlitTimer`'s streak tolerance is only used by the ticker
      demo). Worth hardening before anything else shares the bus.
- [ ] `adafruit_tca9548a` is installed in the Pi venv but not pinned in
      `requirements.txt`.
- [ ] Downstream mux channels need a device to test. The Elegoo 0.96" OLEDs
      default to 0x3C, the same as the bonnet: move one to 0x3D first.

### The phase plan

- [ ] **H2 follow-up** — the phase is merged and verified on-device; the one
      thing outstanding is an eyeball verdict on x4 Spleen legibility for
      `ClockView`, which needs a human looking at the actual panel.
- [ ] **H4 burn-in** — not started; the buttons half is done (GPIO17, polled
      once per frame, 2-sample debounce, long press 0.8s; see
      `oled_hud/hud/button.py`/`switcher.py`). Bench on rasp3, 2026-12-20: pin
      read median 2.2µs / p99 2.7µs / max 30µs against a 16.7ms frame; 12/12
      presses clean at 60Hz, shortest tap 83ms. `idle_clock.py`'s drifting
      composition is the stopgap standing in for its burn-in half; H4 should
      generalize that (column/start-line offset + `force_full()`) rather than
      reinvent it.

### Waiting on a human with `sudo` on the Pi

- [ ] **Install `systemd/oled-hud.service`**: `sudo loginctl enable-linger`,
      `systemctl --user enable --now`, then the `restart` and `kill -9`
      acceptance checks. Everything under the daemon's own control is already
      verified; this is the last unverified slice of H3.

### Open, non-blocking

- [ ] **Remote producers** (Prometheus / Pi-hole / Alertmanager) — they drop
      into the same `Producer` protocol, but the original handoff's security
      posture calls for a config file **outside** the repo. That location now
      exists for scenes (`~/.config/oled-hud/scenes.toml`, see
      `oled_hud/hud/scenes.py`); remote-producer settings can live beside it.
      Not yet verified on rasp3: `--scene night` (dim contrast, only its
      views' producers start) and a bad config exiting before the reset.
- [ ] **Bluetooth audio capture on rasp3** — `hci0` is up and PipeWire's
      `libspa-0.2-bluetooth` is installed, but **nothing has been paired**: an
      8s scan found no headset (the candidate device probably wasn't actually
      discoverable). PortAudio may additionally need pointing at a
      `pulse`/`pipewire` virtual device rather than a raw `hw:X,Y`. Treat as
      an unverified prediction.
- [ ] **I2S MEMS mic** (INMP441/SPH0645-class) — GPIO18-21 are free and
      `config.txt` already has `#dtparam=i2s=on` commented out. No hardware
      connected; even less verified than Bluetooth.
- [ ] **`hw_scroll_spike.py`** — open since Phase 1, never blocked anything.
      The tape approach avoids hardware scroll entirely. If attempted: the
      Adafruit library has **no** scroll support (0x26/0x27/0x2F appear
      nowhere), so drive them through `write_cmd` directly — and note that
      `init_display()` already emits a bare `0x2E` **by accident**, because a
      line written as `SET_DISP_START_LINE | 0x00` followed by `0x2E` lands
      as two commands (0x40 encodes its start line in the command byte and
      takes no argument).

The onboard 3.5mm jack is **confirmed output-only** (`bcm2835 Headphones`:
`0 in, 8 out`) — a hardware limit, not a config problem. Don't
re-investigate it.
