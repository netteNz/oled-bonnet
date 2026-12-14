"""Embed the bench inventory CSV into "Bench Parts Inventory.html".

    python docs/embed_inventory.py [csv] [html]

Defaults to the newest docs/bench-inventory-*.csv and docs/Bench Parts Inventory.html.
The page already has an offline mode: when `window.__SNAPSHOT__` is defined it
renders those rows and never touches a live database (the same format its own
"Export HTML" button writes). This script writes that block just before the
page's `<script id="app">`, replacing any previous one, so it is safe to rerun
after editing the CSV. Stdlib only.
"""

import csv
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

DOCS = Path(__file__).resolve().parent
ANCHOR = '<script id="app">'
# Matches a block this script wrote earlier (one line, ends before the anchor).
OLD_SNAPSHOT = re.compile(r"<script>window\.__SNAPSHOT__=\{.*?\}</script>\n(?=" + re.escape(ANCHOR) + ")", re.S)


def main() -> int:
    csv_path = Path(sys.argv[1]) if len(sys.argv) > 1 else max(DOCS.glob("bench-inventory-*.csv"))
    html_path = Path(sys.argv[2]) if len(sys.argv) > 2 else DOCS / "Bench Parts Inventory.html"

    with csv_path.open(encoding="utf-8-sig", newline="") as f:  # -sig: the page's CSV export starts with a BOM
        parts = list(csv.DictReader(f))

    snap = json.dumps(
        {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "parts": parts},
        ensure_ascii=False,
    ).replace("<", "\\u003c")  # a literal "</script>" in a note would end the block early

    html = html_path.read_text(encoding="utf-8")
    if html.count(ANCHOR) != 1:
        sys.exit(f"expected exactly one {ANCHOR!r} in {html_path}")
    html = OLD_SNAPSHOT.sub("", html)
    html = html.replace(ANCHOR, f"<script>window.__SNAPSHOT__={snap}</script>\n{ANCHOR}")
    html_path.write_text(html, encoding="utf-8", newline="")
    print(f"embedded {len(parts)} parts from {csv_path.name} into {html_path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
