# Context Map

File tree with descriptions for the `oled-bonnet` repo: a no-PIL animation engine and system-monitor HUD for a 128x32 SSD1305 OLED bonnet on a Raspberry Pi.

```
oled-bonnet/
├── README.md                        Repo purpose, layout, setup instructions
├── BENCH.md                         I2C/OLED timing benchmark results (auto-appended by bench.py)
├── FEATURES.md                      One-line index of every runnable demo + exact run command
├── NOTES.md                         Driver notes extracted from installed adafruit_ssd1305 source
├── PROGRESS.md                      Phase & session tracker against the original animation-engine handoff
├── HANDOFF.md                       Orientation doc for a human/agent picking the repo up cold
├── CONTEXT_MAP.md                   This file: annotated file tree
├── requirements.txt                 Pinned deps from the working .env venv (Pi 3 B+, Python 3.13)
├── bench.py                         Phase 0 benchmark harness: full-frame/partial-blit timing → BENCH.md
├── test.py                          Ad-hoc/manual hardware smoke test (adafruit_ssd1305 + PIL)
├── walk.py                          Stick-figure walk demo using PartialSSD1305.blit()
│
├── oled_hud/                        Main package
│   ├── __init__.py                  (empty) package marker
│   ├── driver.py                    PartialSSD1305: partial-blit driver extending Adafruit's SSD1305_I2C
│   ├── clock.py                     FrameClock: fixed-timestep frame pacer with no cumulative drift
│   ├── effects.py                   Display effects (contrast/inverse/all-on) via SSD1305 command registers
│   ├── pack.py                      pack_bits(): boolean pixel array → page-major MVLSB byte layout
│   ├── tape.py                      Tape: rasterizes text once, hands out pre-packed MVLSB frames for scrolling
│   ├── soak.py                      SoakRecorder: per-minute bucketed soak-run instrumentation (RSS/latency)
│   │
│   ├── hud/                         HUD daemon subpackage (system-monitor overlay)
│   │   ├── __init__.py              Shared panel geometry constants (WIDTH, HEIGHT, PAGES)
│   │   ├── compositor.py            Compositor: diff/coalesce framebuffer, flush() pushes only dirty regions
│   │   ├── store.py                 Store: latest-value store shared between producer threads and render loop
│   │   ├── producers.py             Local-system producers (sysfs/proc readers) + the thread that runs them
│   │   ├── portfolio.py             Coinbase portfolio producer (one priced breakdown call) for PortfolioView
│   │   ├── sky.py                   Local sunrise/sunset + moon phase; Open-Meteo temperature producer (SkyView)
│   │   ├── font.py                  Bitmap text rendering from vendored packed glyph data, numpy-only
│   │   ├── views.py                 Views: turn a Store snapshot into pixels (no timer/polling/panel ownership)
│   │   ├── scheduler.py             Scheduler: rotates views, preempts for alerts, drives transitions (Phase H2)
│   │   ├── alerts.py                Threshold alert rule evaluator over a Store snapshot (Phase H2)
│   │   ├── transition.py            Slide: horizontal slide transition between two views (Phase H2)
│   │   ├── daemon.py                HUD daemon entrypoint: process lifecycle + frame loop wiring everything together
│   │   └── fonts/                   Generated glyph-data modules (do not hand-edit; see scripts/build_fonts.py)
│   │       ├── __init__.py          Module docstring pointing to the generator script
│   │       ├── fixed4x6.py          Packed "fixed4x6" glyph data (from fonts/4x6.bdf)
│   │       ├── spleen.py            Packed "spleen" glyph data (from fonts/spleen-5x8.bdf)
│   │       └── tomthumb.py          Packed "tomthumb" glyph data (from fonts/tom-thumb.bdf)
│   │
│   └── demos/                       Standalone runnable demos/playgrounds (see FEATURES.md for run commands)
│       ├── __init__.py              Package marker
│       ├── compositor_static.py     Phase H0 demo: one static line of text through the Compositor
│       ├── hud_animate.py           Phase H0 demo: bouncing square + scrolling sparkline via Compositor
│       ├── wireframe.py             Rotating 3D wireframe (cube/pyramid) via Compositor, no PIL
│       ├── audio_visualizer.py      Live audio spectrum (FFT) visualizer via sounddevice + Compositor
│       ├── lufs_meter.py            Live LUFS loudness meter (ITU-R BS.1770-4) via Compositor
│       ├── coinbase_ticker.py       Live price/holdings ticker via Coinbase WebSocket + REST, via Compositor
│       ├── btc_sparkline.py         Live BTC-USD price with trend sparkline over selectable window
│       ├── telemetry_display.py     Remote Prometheus/node_exporter telemetry (CPU temp/load/usage) display
│       ├── idle_clock.py            Idle-screen clock: big digits, blinking colon, date, analog face, pixel-drift
│       ├── font_sampler.py          Renders a vendored bitmap font's printable ASCII range for visual judging
│       ├── tape_scroll.py           Phase 2 demo: scrolling text ticker via Tape.frame() -> blit()
│       └── ticker.py                Phase 4 demo: packed tape ticker paced by FrameClock with effects
│
├── scripts/                         One-off/offline utility scripts
│   ├── build_fonts.py               Offline BDF -> packed-glyph-module font builder (feeds oled_hud/hud/fonts/)
│   ├── analyze_soak.py              Reads a soak JSONL log, prints pass/fail verdict (RSS slope, latency tail)
│   └── prom_pull.py                 Standalone script pulling live Prometheus telemetry (CPU temp/load/usage)
│
├── docs/                            Bench documentation
│   ├── Bench Parts Inventory.html   Self-contained parts inventory (data embedded from the CSV)
│   ├── bench-inventory-2026-12-14.csv  Inventory source data
│   ├── embed_inventory.py           Re-embeds the CSV into the inventory HTML
│   └── wiring/
│       ├── pinout.svg               Pin-level map of the Pi / splitter / bonnet / mux rig
│       ├── breadboard.svg           Fritzing-style breadboard view of the same rig
│       └── breadboard.py            Generator for breadboard.svg (stdlib, deterministic)
│
├── systemd/
│   └── oled-hud.service             User unit for the HUD daemon (run in place from ~/Scripts/oled)
│
├── fonts/                           Vendored BDF font sources + licenses
│   ├── 4x6.bdf                      Source BDF for the fixed4x6 vendored font
│   ├── spleen-5x8.bdf               Source BDF for the spleen vendored font
│   ├── tom-thumb.bdf                Source BDF for the tomthumb vendored font
│   ├── LICENSE.spleen                Spleen font license
│   └── NOTICE.md                    Font attribution/licensing notes
│
└── tests/                           Test suite (pytest)
    ├── __init__.py                  Package marker
    ├── reference.py                 Shared test fixtures/reference data
    ├── test_alerts.py               Tests for oled_hud/hud/alerts.py
    ├── test_clock.py                Tests for oled_hud/clock.py
    ├── test_compositor.py           Tests for oled_hud/hud/compositor.py
    ├── test_daemon.py               Tests for oled_hud/hud/daemon.py
    ├── test_driver.py               Tests for oled_hud/driver.py
    ├── test_effects.py              Tests for oled_hud/effects.py
    ├── test_font.py                 Tests for oled_hud/hud/font.py
    ├── test_pack.py                 Tests for oled_hud/pack.py
    ├── test_portfolio.py            Tests for oled_hud/hud/portfolio.py
    ├── test_producers.py            Tests for oled_hud/hud/producers.py
    ├── test_scheduler.py            Tests for oled_hud/hud/scheduler.py
    ├── test_sky.py                  Tests for oled_hud/hud/sky.py
    ├── test_soak.py                 Tests for oled_hud/soak.py
    ├── test_store.py                Tests for oled_hud/hud/store.py
    ├── test_transition.py           Tests for oled_hud/hud/transition.py
    └── test_views.py                Tests for oled_hud/hud/views.py
```

## Notes

- Core data-flow spine: `pack.py` (bit packing) → `driver.py` (partial blit to hardware) → `clock.py` (frame pacing) → `hud/compositor.py` (diff/coalesce framebuffer) → `hud/store.py` + `hud/producers.py` (data) → `hud/views.py` (render) → `hud/scheduler.py` (rotation/alerts/transitions) → `hud/daemon.py` (process lifecycle, ties it all together).
- `oled_hud/demos/*` are standalone playgrounds that bypass the Store/producers/scheduler scaffolding and talk to the Compositor directly.
