"""Check cloud health and optional LAN endpoints."""

from __future__ import annotations

import os
import sys

import httpx

CLOUD = os.environ.get("GATE_AGENT_CLOUD_URL", os.environ.get("API_URL", "http://localhost:8001")).rstrip("/")
TOKEN = os.environ.get("GATE_AGENT_TOKEN", "")
GATE = os.environ.get("GATE_BASE_URL", "")


def main() -> int:
    health = httpx.get(f"{CLOUD}/up", timeout=10)
    print("cloud", health.status_code, health.text)
    if TOKEN:
        nxt = httpx.get(f"{CLOUD}/api/gate-agent/next", headers={"Authorization": f"Bearer {TOKEN}"}, timeout=10)
        print("gate-agent", nxt.status_code)
    if GATE:
        try:
            ping = httpx.get(GATE, timeout=5)
            print("barrier", ping.status_code)
        except httpx.HTTPError as exc:
            print("barrier unreachable", exc)
            return 1
    return 0 if health.is_success else 1


if __name__ == "__main__":
    sys.exit(main())
