"""Poll the cloud API and open the LAN barrier."""

from __future__ import annotations

import os
import time

import httpx

CLOUD = os.environ.get("GATE_AGENT_CLOUD_URL", "http://localhost:8001").rstrip("/")
TOKEN = os.environ.get("GATE_AGENT_TOKEN", "")
GATE = os.environ.get("GATE_BASE_URL", "http://192.168.18.60").rstrip("/")
POLL = float(os.environ.get("GATE_AGENT_POLL_SECONDS", "2"))
OPERATOR = os.environ.get("GATE_OPERATOR", "nu")
CTRL = os.environ.get("GATE_CTRL", "1")


def main() -> None:
    headers = {"Authorization": f"Bearer {TOKEN}"}
    while True:
        next_response = httpx.get(f"{CLOUD}/api/gate-agent/next", headers=headers, timeout=10)
        next_response.raise_for_status()
        command = next_response.json().get("command")
        if command:
            live = httpx.post(
                f"{GATE}/client/gateControl",
                data={
                    "ctrl": CTRL,
                    "passageId": command["passage_id"],
                    "operator": OPERATOR,
                    "remarks": command.get("remarks") or "",
                },
                timeout=5,
            )
            httpx.post(
                f"{CLOUD}/api/gate-agent/commands/{command['id']}/ack",
                headers=headers,
                json={"ok": live.is_success, "response": live.text},
                timeout=10,
            )
        time.sleep(POLL)


if __name__ == "__main__":
    main()
