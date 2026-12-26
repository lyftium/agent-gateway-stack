import base64
import hashlib
import re
from pathlib import Path

from agent_stack.maintenance.export import build


def test_static_maintenance_demo_is_self_contained():
    html = build()
    committed = Path(__file__).parents[1] / "demos" / "maintenance-assistant" / "index.html"
    assert committed.read_text(encoding="utf-8") == html
    assert "scripted assistant, not an LLM" in html
    assert "__STATIC_DATA__" not in html
    assert "__STYLES__" not in html
    assert "default-src 'none'" in html
    for tag in ("script", "style"):
        blocks = re.findall(rf"<{tag}>(.*?)</{tag}>", html, flags=re.S)
        assert len(blocks) == 1
        digest = base64.b64encode(hashlib.sha256(blocks[0].encode()).digest()).decode()
        assert f"{tag}-src 'sha256-{digest}'" in html
    assert not re.search(r"<(?:script|link|img)\b[^>]*(?:src|href)=", html)
    assert '"sensor_id": "S-202", "machine_id": "M-20", "temperature_c": null' in html
