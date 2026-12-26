"""Export a self-contained, scripted CAD repair demo for static hosting."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path

from .core import TARGET, scenarios


def build() -> str:
    static = Path(__file__).parent / "static"
    data = json.dumps({"scenarios": scenarios(), "specification": TARGET}).replace("<", "\\u003c")
    css = (static / "style.css").read_text()
    js = (static / "app.js").read_text().replace("__STATIC_DATA__", data)

    def digest(text: str) -> str:
        return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()

    csp = (
        f"default-src 'none'; script-src 'sha256-{digest(js)}'; "
        f"style-src 'sha256-{digest(css)}'; base-uri 'none'; form-action 'none'"
    )
    html = (static / "index.html").read_text()
    html = (
        html.replace("__MODE__", "static")
        .replace("__SESSION_TOKEN__", "")
        .replace(
            "__STYLES__",
            f'<meta http-equiv="Content-Security-Policy" content="{csp}">\n<style>{css}</style>',
        )
        .replace("__SCRIPTS__", "")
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
