"""Export a self-contained, scripted maintenance assistant for static hosting."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path

from .core import MaintenanceStore
from .documents import SEED_DOCUMENTS


def build() -> str:
    store = MaintenanceStore()
    try:
        store.seed()
        sensors = [dict(r) for r in store.db.execute("SELECT * FROM sensors ORDER BY sensor_id")]
        records = [dict(r) for r in store.db.execute("SELECT * FROM records ORDER BY record_id")]
    finally:
        store.close()
    # An additional browser-only fixture demonstrates an unavailable reading.
    sensors.append({"sensor_id": "S-202", "machine_id": "M-20", "temperature_c": None})
    data = json.dumps(
        {"sensors": sensors, "records": records, "documents": SEED_DOCUMENTS},
        ensure_ascii=True,
    ).replace("<", "\\u003c")
    static = Path(__file__).parent / "static"
    css = (static / "browser.css").read_text(encoding="utf-8")
    js = (static / "browser.js").read_text(encoding="utf-8").replace("__STATIC_DATA__", data)

    def digest(text: str) -> str:
        return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()

    csp = (
        f"default-src 'none'; script-src 'sha256-{digest(js)}'; "
        f"style-src 'sha256-{digest(css)}'; base-uri 'none'; form-action 'none'"
    )
    html = (static / "browser.html").read_text(encoding="utf-8")
    html = html.replace(
        "__STYLES__",
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">\n<style>{css}</style>',
    )
    return html.replace("</body>", f"<script>{js}</script></body>")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(build(), encoding="utf-8")
    print(args.out)


if __name__ == "__main__":
    main()
