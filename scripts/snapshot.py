"""Record a running `groundwork demo` for the static web demo.

    groundwork demo            # in one terminal
    python scripts/snapshot.py
"""

import json
import sys
from pathlib import Path

import httpx

url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
out = {}
for path in ("me", "overview", "enquiries", "approvals", "failures", "checks", "reports"):
    r = httpx.get(f"{url}/api/{path}", headers={"Authorization": "Bearer demo-admin"})
    r.raise_for_status()
    out[path] = r.json()
target = Path(__file__).parents[1] / "web" / "src" / "snapshot.json"
target.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
print("saved", target)
