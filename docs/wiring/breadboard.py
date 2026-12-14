"""Generate breadboard.svg: a Fritzing-style "breadboard view" of the bench rig.

    python docs/wiring/breadboard.py

Stdlib only and deterministic, so rerunning leaves the SVG byte-identical.
Pin-level truth lives in pinout.svg; this file is about physical layout.

Geometry: the Pi 3 B+ outline, mounting holes, connectors and 40-pin header
position come from its mechanical drawing (header pin 1 at 8.37mm / 4.77mm from
the top-left corner). The GeeekPi splitter and PCA9548 breakout are stylized:
their header pitch is real, their board outlines and connector placement are
not to scale. The stack is drawn exploded (bottom -> top: Pi, splitter, bonnet)
with dashed alignment lines, since a true top-down view would hide the Pi.
"""

from pathlib import Path

S = 6.0              # px per mm
PITCH = 2.54 * S     # 2.54mm header pitch
OUT = Path(__file__).with_name("breadboard.svg")
W, H = 1800, 1100

# Output B loopback jumpers: (pin_a, pin_b, colour, dashed). Colours match pinout.svg.
PAIRS = [
    (8, 10, "#4e79a7", False),
    (11, 12, "#59a14f", False),
    (13, 15, "#b07aa1", False),
    (16, 18, "#9c9a1a", False),
    (19, 21, "#17becf", False),
    (22, 23, "#e377c2", False),
    (24, 26, "#1f3f99", False),
    (29, 31, "#8c5a3c", False),
    (32, 33, "#2a9d8f", False),
    (35, 36, "#c51b7d", False),
    (37, 38, "#1b7837", False),
    (37, 40, "#6a3d9a", True),   # pass 2: wire moved 38 -> 40
]
BCM = {3: 2, 5: 3, 7: 4, 8: 14, 10: 15, 11: 17, 12: 18, 13: 27, 15: 22, 16: 23,
       18: 24, 19: 10, 21: 9, 22: 25, 23: 11, 24: 8, 26: 7, 29: 5, 31: 6, 32: 12,
       33: 13, 35: 19, 36: 16, 37: 26, 38: 20, 40: 21}
RINGS = {  # warning rings drawn around Output B pins
    "#e53935": (2, 4),       # 5V: never jumper
    "#ffb300": (3, 5, 7),    # in use by the OLED (SDA, SCL, RESET)
    "#9e9e9e": (27, 28),     # ID EEPROM
}
NAMES = {1: "3V3", 2: "5V", 3: "SDA", 4: "5V", 5: "SCL", 6: "GND", 7: "GPIO4", 8: "GPIO14",
         9: "GND", 10: "GPIO15", 11: "GPIO17", 12: "GPIO18", 13: "GPIO27", 14: "GND",
         15: "GPIO22", 16: "GPIO23", 17: "3V3", 18: "GPIO24", 19: "GPIO10", 20: "GND",
         21: "GPIO9", 22: "GPIO25", 23: "GPIO11", 24: "GPIO8", 25: "GND", 26: "GPIO7",
         27: "ID_SD", 28: "ID_SC", 29: "GPIO5", 30: "GND", 31: "GPIO6", 32: "GPIO12",
         33: "GPIO13", 34: "GND", 35: "GPIO19", 36: "GPIO16", 37: "GPIO26", 38: "GPIO20",
         39: "GND", 40: "GPIO21"}
QT = [("#111111", "GND"), ("#e53935", "3V3"), ("#1e88e5", "SDA"), ("#fdd835", "SCL")]

el: list[str] = []


def n(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


def rect(x, y, w, h, fill, stroke="none", sw=1.0, rx=0.0, extra=""):
    el.append(f'<rect x="{n(x)}" y="{n(y)}" width="{n(w)}" height="{n(h)}" rx="{n(rx)}" '
              f'fill="{fill}" stroke="{stroke}" stroke-width="{n(sw)}"{extra}/>')


def circle(cx, cy, r, fill, stroke="none", sw=1.0, extra=""):
    el.append(f'<circle cx="{n(cx)}" cy="{n(cy)}" r="{n(r)}" fill="{fill}" '
              f'stroke="{stroke}" stroke-width="{n(sw)}"{extra}/>')


def text(x, y, s, cls="t", anchor="start", extra=""):
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    el.append(f'<text x="{n(x)}" y="{n(y)}" class="{cls}" text-anchor="{anchor}"{extra}>{s}</text>')


def path(d, stroke, sw, fill="none", extra=""):
    el.append(f'<path d="{d}" stroke="{stroke}" stroke-width="{n(sw)}" fill="{fill}" '
              f'stroke-linecap="round" stroke-linejoin="round"{extra}/>')


def darker(hex_colour: str, k: float = 0.55) -> str:
    r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
    return "#{:02x}{:02x}{:02x}".format(int(r * k), int(g * k), int(b * k))


# ---------------------------------------------------------------- headers

def pins(x1: float, y_even: float) -> dict[int, tuple[float, float]]:
    """Pin centres for a 2x20 header. Odd pins = inner row (below), even = edge row (above)."""
    y_odd = y_even + PITCH
    return {p: (x1 + ((p - 1) // 2) * PITCH, y_odd if p % 2 else y_even) for p in range(1, 41)}


def header_box(x1, y_even):
    return x1 - PITCH / 2, y_even - PITCH / 2, 20 * PITCH, 2 * PITCH


def male_header(x1, y_even, label_colour="#ffffff"):
    x, y, w, h = header_box(x1, y_even)
    rect(x, y, w, h, "#1c1c1c", "#000", 1, 1.5)
    for p, (px, py) in pins(x1, y_even).items():
        rect(px - 2.6, py - 2.6, 5.2, 5.2, "#d9b64c", "#8a6d1e", 0.8)
    pin1 = pins(x1, y_even)[1]
    rect(pin1[0] - PITCH / 2 + 1, pin1[1] - PITCH / 2 + 1, PITCH - 2, PITCH - 2, "none", "#ffffff", 1.2)
    pin_numbers(x1, y_even, label_colour)


def pads(x1, y_even, outline=True):
    """Top view of a header soldered from the underside: through-hole pads only."""
    if outline:
        x, y, w, h = header_box(x1, y_even)
        rect(x - 1, y - 1, w + 2, h + 2, "none", "#ffffff", 1, 2, ' stroke-dasharray="4 3" opacity="0.6"')
    for p, (px, py) in pins(x1, y_even).items():
        circle(px, py, 4.6, "#d9b64c", "#8a6d1e", 0.8)
        circle(px, py, 2.0, "#262626")
    p1 = pins(x1, y_even)[1]
    rect(p1[0] - 5.2, p1[1] - 5.2, 10.4, 10.4, "none", "#ffffff", 1.2)


def pin_numbers(x1, y_even, colour):
    p = pins(x1, y_even)
    for k, dy in ((1, 15), (2, -9), (39, 15), (40, -9)):
        text(p[k][0], p[k][1] + dy, str(k), "s", "middle", f' style="fill:{colour}"')


def mounting_hole(cx, cy, pad_r=15):
    circle(cx, cy, pad_r, "#cfae5a", "#8a6d1e", 1)
    circle(cx, cy, 1.375 * S, "#ffffff", "#777", 1)


# ---------------------------------------------------------------- scene

el.append(f'<rect width="{W}" height="{H}" fill="#ffffff"/>')
text(40, 50, "Pi 3 B+ bench rig — breadboard view", "h1")
text(40, 78, "exploded stack, bottom → top · Pi 3 B+ to scale · splitter and mux boards stylized", "t gry")

# --- Raspberry Pi 3 B+ (85 x 56 mm)
PX, PY = 100.0, 700.0


def P(x_mm, y_mm):
    return PX + x_mm * S, PY + y_mm * S


rect(PX, PY, 85 * S, 56 * S, "#2e8b4a", "#1b5e2f", 2, 3 * S)
for hx, hy in ((3.5, 3.5), (61.5, 3.5), (3.5, 52.5), (61.5, 52.5)):
    mounting_hole(*P(hx, hy))


def comp(x_mm, y_mm, w_mm, h_mm, fill, stroke, label=None, label_below=False, rx=2):
    x, y = P(x_mm, y_mm)
    rect(x, y, w_mm * S, h_mm * S, fill, stroke, 1.5, rx)
    if label:
        if label_below:
            text(x + w_mm * S / 2, PY + 56 * S + 20, label, "t", "middle")
        else:
            text(x + w_mm * S / 2, y + h_mm * S / 2 + 5, label, "t dk", "middle")


comp(65.5, 2.5, 21.5, 16, "#cfd3d6", "#7d858b", "ETH")
comp(69.5, 22.5, 17.5, 13.5, "#cfd3d6", "#7d858b", "USB")
comp(69.5, 40.5, 17.5, 13.5, "#cfd3d6", "#7d858b", "USB")
comp(24.5, 45.5, 15, 11.5, "#cfd3d6", "#7d858b", "HDMI", label_below=True)
comp(6.6, 51.5, 8, 5.6, "#cfd3d6", "#7d858b", "PWR 5V", label_below=True)
comp(50, 46, 7, 11, "#2b2b2b", "#000", "AV", label_below=True)
circle(*P(53.5, 55), 2.2 * S, "#3a3a3a", "#000", 1)
comp(22, 25, 14, 14, "#b9bec3", "#7d848a", rx=3)
text(*P(29, 32.8), "SoC", "s dk", "middle")
comp(57, 24, 8, 8, "#1e1e1e", "#000", rx=1)
comp(6, 24, 13, 12, "#c3c7cb", "#80878d", rx=1)
comp(43.5, 32, 3.5, 21, "#e8dcc0", "#a08f66", rx=1)       # CSI camera
comp(2, 16, 3.5, 21, "#e8dcc0", "#a08f66", rx=1)          # DSI display
comp(1.2, 43, 1.6, 2.6, "#ff5252", "#b71c1c", rx=0.5)     # PWR LED
comp(1.2, 46.5, 1.6, 2.6, "#69f0ae", "#1b5e20", rx=0.5)   # ACT LED
text(*P(22, 16), "Raspberry Pi 3 Model B+", "silk")

PIN1_X = PX + 8.37 * S
PI_EVEN_Y = PY + 2.23 * S
male_header(PIN1_X, PI_EVEN_Y)

# --- GeeekPi 1-to-2 splitter (stylized)
SX, SY, SW, SH = 112.0, 390.0, 448.0, 240.0
rect(SX, SY, SW, SH, "#1f3d8f", "#0f2557", 2, 10)
for hx, hy in ((SX + 14, SY + 14), (SX + SW - 14, SY + 14), (SX + 14, SY + SH - 14), (SX + SW - 14, SY + SH - 14)):
    mounting_hole(hx, hy, 10)
A_EVEN_Y = SY + 4 * S
B_EVEN_Y = SY + 19 * S
IN_EVEN_Y = SY + 33 * S
male_header(PIN1_X, A_EVEN_Y)
male_header(PIN1_X, B_EVEN_Y)
pads(PIN1_X, IN_EVEN_Y)
text(462, A_EVEN_Y + 13, "OUT A", "silkb")
text(462, B_EVEN_Y + 13, "OUT B", "silkb")
text(462, IN_EVEN_Y + 6, "IN", "silkb")
text(462, IN_EVEN_Y + 22, "(underside)", "silk")
text(SX + SW - 12, (A_EVEN_Y + B_EVEN_Y) / 2 + 12, "GPIO 1→2", "silk", "end")

# --- Adafruit 2.23" OLED bonnet (65 x 30 mm, header on the underside)
BX, BY, BW, BH = PX, 140.0, 65 * S, 30 * S
rect(BX, BY, BW, BH, "#161616", "#000", 2, 2 * S)
mounting_hole(BX + 3.5 * S, BY + 3.5 * S, 11)
mounting_hole(BX + 61.5 * S, BY + 3.5 * S, 11)
BON_EVEN_Y = BY + 2.23 * S
pads(PIN1_X, BON_EVEN_Y)
GX, GY, GW, GH = 118.0, 184.0, 340.0, 104.0
rect(GX, GY, GW, GH, "#0b0b0d", "#3c3c44", 2, 3)
AX, AY, AW, AH = GX + (GW - 128 * 2.6) / 2, GY + (GH - 32 * 2.6) / 2, 128 * 2.6, 32 * 2.6
rect(AX, AY, AW, AH, "#05070a", "#1a1f26", 1)
text(AX + 12, AY + 62, "12:34", "oled", extra=' style="font-size:58px"')
text(AX + 200, AY + 34, "PM", "oled", extra=' style="font-size:22px"')
text(AX + 200, AY + 64, "SAT DEC 13", "oled", extra=' style="font-size:16px"')
text(BX + 18, BY + BH - 10, '2.23" OLED BONNET · SSD1305 · 0x3C', "silk")

# --- STEMMA QT: bonnet port -> cable -> mux upstream port
QT_Y0 = 220.0
rect(464, 212, 26, 36, "#efe6cf", "#a59670", 1, 2)          # bonnet JST-SH socket
rect(490, 214, 16, 32, "#1c1c1c", "#000", 1, 2)              # plug
MX, MY, MW, MH = 700.0, 128.0, 288.0, 216.0
for i, (c, _) in enumerate(QT):
    y = QT_Y0 + i * 7
    d = f"M506 {n(y)} C590 {n(y + 34)} 600 {n(y + 34)} 684 {n(y)}"
    path(d, darker(c, 0.5) if c != "#111111" else "#000", 6.5)
    path(d, c, 4.5)
text(595, 290, "STEMMA QT cable", "t", "middle")

# --- Adafruit PCA9548 8-ch STEMMA QT mux (stylized)
rect(MX, MY, MW, MH, "#161616", "#000", 2, 10)
for hx, hy in ((MX + 14, MY + 14), (MX + MW - 14, MY + 14), (MX + 14, MY + MH - 14), (MX + MW - 14, MY + MH - 14)):
    mounting_hole(hx, hy, 9)
rect(684, 214, 16, 32, "#1c1c1c", "#000", 1, 2)              # plug
rect(700, 212, 26, 36, "#efe6cf", "#a59670", 1, 2)           # upstream socket
text(713, 204, "IN", "silkb", "middle")
for i, x in enumerate((748, 806, 864, 922)):
    rect(x, MY, 40, 24, "#efe6cf", "#a59670", 1, 2)
    text(x + 20, MY + 42, f"CH{i}", "silk", "middle")
    rect(x, MY + MH - 24, 40, 24, "#efe6cf", "#a59670", 1, 2)
    text(x + 20, MY + MH - 32, f"CH{i + 4}", "silk", "middle")
rect(820, 216, 60, 40, "#1e1e1e", "#555", 1, 2)              # TSSOP-24
for k in range(12):
    x = 823 + k * 4.7
    rect(x, 211, 2, 5, "#a7a7a7")
    rect(x, 256, 2, 5, "#a7a7a7")
text(850, 240, "PCA9548", "s", "middle", ' style="fill:#bdbdbd"')
text(MX + MW / 2, 286, "8-CH I2C MUX · 0x70", "silkb", "middle")

# --- exploded-stack alignment guides
hx0, _, hw, _ = header_box(PIN1_X, PI_EVEN_Y)
guide = ' stroke-dasharray="6 5"'
for x in (hx0, hx0 + hw):
    path(f"M{n(x)} {n(BY + BH)} V{n(A_EVEN_Y - PITCH / 2)}", "#78909c", 1.6, extra=guide)
    path(f"M{n(x)} {n(IN_EVEN_Y + PITCH * 1.5)} V{n(PI_EVEN_Y - PITCH / 2)}", "#78909c", 1.6, extra=guide)
text(hx0 + hw / 2, (BY + BH + A_EVEN_Y) / 2 + 2, "▼ bonnet seats on Output A", "t gry", "middle")
text(hx0 + hw / 2, (IN_EVEN_Y + PI_EVEN_Y) / 2 + 10, "▲ input plugs onto Pi header", "t gry", "middle")

# --- Output B: warning rings, then jumper wires, then housings on top
PB = pins(PIN1_X, B_EVEN_Y)
for colour, ps in RINGS.items():
    for p in ps:
        circle(*PB[p], 7.4, "none", colour, 2.4)

LOOP = [34, 46, 40]
for i, (a, b, colour, dashed) in enumerate(PAIRS):
    (xa, ya), (xb, yb) = PB[a], PB[b]
    d_out = LOOP[i % 3] + (14 if dashed else 0)
    sign = 1 if xb >= xa else -1
    c1x, c2x = xa - sign * 10, xb + sign * 10       # spread so same-column pairs still form a loop
    if a % 2 and b % 2:          # both inner row: loop below the header
        cy1, cy2 = ya + d_out, yb + d_out
    else:                         # an edge-row pin involved: loop above the header
        top = min(ya, yb)
        cy1 = cy2 = top - d_out
    d = f"M{n(xa)} {n(ya)} C{n(c1x)} {n(cy1)} {n(c2x)} {n(cy2)} {n(xb)} {n(yb)}"
    dash = ' stroke-dasharray="9 6"' if dashed else ""
    path(d, darker(colour), 6.5, extra=dash)
    path(d, colour, 4.5, extra=dash)
    path(d, "#ffffff", 1.2, extra=dash + ' opacity="0.35"')
for p in sorted({p for a, b, _, _ in PAIRS for p in (a, b)}):
    x, y = PB[p]
    rect(x - 6, y - 6, 12, 12, "#262626", "#000", 1, 1.5)
    rect(x - 6, y - 6, 12, 3, "#454545")

# --- Output B detail inset: 2x, rotated to the usual vertical pinout (pin 1 top-left).
# The main view keeps true scale, where the jumpers are too small to read.
IX, IY, IW, IH = 640.0, 372.0, 384.0, 690.0   # starts right of the Pi's USB/ETH overhang (x=622)
LABEL_OFF = 70                                  # clears the outward wire bows
P2 = PITCH * 2
CL, CR, R0 = IX + IW / 2 - P2 / 2, IX + IW / 2 + P2 / 2, IY + 84
path(f"M{n(SX + SW)} {n(B_EVEN_Y + PITCH / 2)} H{n(IX)}", "#78909c", 1.6, extra=guide)
rect(IX, IY, IW, IH, "#ffffff", "#b0bec5", 1.5, 10)
text(IX + 16, IY + 28, "Output B detail · 2×", "h2")
text(IX + 16, IY + 50, "rotated to the usual pinout: pin 1 top-left", "t gry")


def ipin(p: int) -> tuple[float, float]:
    return (CL if p % 2 else CR), R0 + ((p - 1) // 2) * P2


def label_colour(name: str) -> str:
    if name == "5V":
        return "#c62828"
    if name == "3V3":
        return "#ef6c00"
    if name == "GND":
        return "#757575"
    if name in ("SDA", "SCL", "GPIO4"):
        return "#9a6300"
    if name.startswith("ID"):
        return "#9e9e9e"
    return "#212121"


rect(CL - P2 / 2, R0 - P2 / 2, 2 * P2, 20 * P2, "#1c1c1c", "#000", 1, 3)
for p in range(1, 41):
    x, y = ipin(p)
    rect(x - 4.5, y - 4.5, 9, 9, "#d9b64c", "#8a6d1e", 1)
    name = NAMES[p]
    style = f' style="fill:{label_colour(name)}"'
    if p % 2:
        text(CL - LABEL_OFF, y + 5, f"{name}  {p:>2}", "m", "end", style)
    else:
        text(CR + LABEL_OFF, y + 5, f"{p:<2}  {name}", "m", "start", style)
for colour, ps in RINGS.items():
    for p in ps:
        circle(*ipin(p), 12.5, "none", colour, 3)
# Housings first, wires on top: seen from above, a jumper leaves its housing and
# arcs over its neighbours, so drawing it under them would hide it.
for p in sorted({p for a, b, _, _ in PAIRS for p in (a, b)}):
    x, y = ipin(p)
    rect(x - 10, y - 10, 20, 20, "#262626", "#000", 1, 2)
    rect(x - 10, y - 10, 20, 5, "#454545")
for a, b, colour, dashed in PAIRS:
    (xa, ya), (xb, yb) = ipin(a), ipin(b)
    if xa == xb:                      # same column: bow outward, away from the other column
        dx = -48 if xa == CL else 48
        c1, c2 = (xa + dx, ya), (xb + dx, yb)
    elif ya == yb:                    # same row: arch upward between the two columns
        c1, c2 = (xa, ya - 34), (xb, yb - 34)
    else:                             # diagonal: gentle S
        c1, c2 = (xa + (xb - xa) * 0.25, ya + 10), (xb - (xb - xa) * 0.25, yb - 10)
    d = f"M{n(xa)} {n(ya)} C{n(c1[0])} {n(c1[1])} {n(c2[0])} {n(c2[1])} {n(xb)} {n(yb)}"
    dash = ' stroke-dasharray="12 7"' if dashed else ""
    path(d, darker(colour), 9.5, extra=dash)
    path(d, colour, 7, extra=dash)
    path(d, "#ffffff", 1.6, extra=dash + ' opacity="0.35"')
    for x, y in ((xa, ya), (xb, yb)):   # wire end entering the housing
        circle(x, y, 4, darker(colour))

# --- side panel
LX = 1040.0
rect(LX, 100, 730, 960, "#fafafa", "#b0bec5", 1.5, 10)
y = 132.0
text(LX + 20, y, "Assembly (exploded, bottom → top)", "h2")
for line in ("1  Raspberry Pi 3 B+",
             "2  GeeekPi 1→2 splitter — input on the Pi header",
             "3  OLED bonnet — seated on Output A",
             "4  PCA9548 mux — STEMMA QT cable from the bonnet",
             "5  female–female loopback jumpers — Output B"):
    y += 26
    text(LX + 20, y, line)

y += 44
text(LX + 20, y, "Output B jumpers (physical pins · BCM)", "h2")
for a, b, colour, dashed in PAIRS:
    y += 25
    dash = ' stroke-dasharray="8 5"' if dashed else ""
    path(f"M{n(LX + 20)} {n(y - 6)} H{n(LX + 62)}", colour, 5, extra=dash)
    note = "  pass 2" if dashed else ""
    text(LX + 74, y, f"{a:>2}–{b:<2}  GPIO{BCM[a]:<2} ↔ GPIO{BCM[b]}{note}", "m")

y += 44
text(LX + 20, y, "Rings on Output B", "h2")
for colour, label in (("#e53935", "5V (2, 4) — never jumper"),
                      ("#ffb300", "in use by the OLED (3 SDA, 5 SCL, 7 RESET)"),
                      ("#9e9e9e", "ID EEPROM (27, 28) — leave alone")):
    y += 26
    circle(LX + 32, y - 6, 7.4, "none", colour, 2.4)
    text(LX + 52, y, label)

y += 44
text(LX + 20, y, "STEMMA QT wires", "h2")
y += 26
x = LX + 20
for colour, label in QT:
    path(f"M{n(x)} {n(y - 6)} H{n(x + 34)}", colour, 5)
    text(x + 42, y, label)
    x += 150

y += 44
text(LX + 20, y, "I2C bus 1 · 1 MHz", "h2")
for line in ("0x3C  OLED (SSD1305)   ·   0x70  mux (A0–A2 open)",
             "PCA9548A is rated ≤400 kHz — 1 MHz stress test pending",
             "mux CH0–CH7 empty — downstream paths untested"):
    y += 26
    text(LX + 20, y, line)

y += 40
for line in ("Pi 3 B+ outline, holes, connectors and header position from its",
             "mechanical drawing. Splitter and mux outlines are stylized; header",
             "pitch is real. Pin-by-pin reference: pinout.svg."):
    text(LX + 20, y, line, "t gry")
    y += 22

STYLE = """<style>
 .t{font-family:system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;font-size:17px;fill:#212121}
 .h1{font-family:system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;font-size:26px;font-weight:700;fill:#212121}
 .h2{font-family:system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;font-size:19px;font-weight:700;fill:#212121}
 .m{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,"DejaVu Sans Mono",monospace;font-size:16px;fill:#212121;white-space:pre}
 .s{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:11px;fill:#ffffff}
 .silk{font-family:system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;font-size:12px;fill:#f5f5f5}
 .silkb{font-family:system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;font-size:13px;font-weight:700;fill:#ffffff}
 .oled{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-weight:700;fill:#dff4ff}
 .gry{fill:#607d8b}
 .dk{fill:#37474f;font-size:13px;font-weight:600}
</style>"""

svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" '
       'aria-label="Breadboard view: Raspberry Pi 3 B+, GeeekPi 1-to-2 GPIO splitter, OLED bonnet on output A, '
       'PCA9548 I2C mux on STEMMA QT, loopback jumpers on output B">\n'
       + STYLE + "\n" + "\n".join(el) + "\n</svg>\n")
OUT.write_text(svg, encoding="utf-8", newline="\n")
print(f"wrote {OUT} ({len(svg)} bytes)")
