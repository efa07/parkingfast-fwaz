"""Listen to Dahua ANPR event streams and ingest plates locally or forward them."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from base64 import b64encode
from multiprocessing import Process
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def load_env() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.lstrip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"'))


def env_flag(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def cameras_from_db() -> list[dict[str, Any]]:
    from app.db import SessionLocal
    from app.models import AnprCamera

    db = SessionLocal()
    try:
        return [{"id": camera.id, "host": camera.host, "passage_id": camera.passage_id} for camera in db.query(AnprCamera).all()]
    finally:
        db.close()


def event_url(host: str) -> str:
    return f"http://{host}/cgi-bin/eventManager.cgi?action=attach&codes=[All]"


def snapshot_url(host: str) -> str:
    return f"http://{host}/cgi-bin/snapshot.cgi"


def lane_stamp(camera: dict[str, Any] | None) -> str | None:
    if camera is None:
        return None
    if camera.get("passage_id"):
        return str(camera["passage_id"])
    return f"cam-{camera['id']}"


def find_string(data: Any, key: str) -> str | None:
    if isinstance(data, dict):
        value = data.get(key)
        if isinstance(value, str) and value:
            return value
        for nested in data.values():
            found = find_string(nested, key)
            if found:
                return found
    elif isinstance(data, list):
        for nested in data:
            found = find_string(nested, key)
            if found:
                return found
    return None


def parse_dahua_event(event: dict[str, Any]) -> dict[str, Any]:
    traffic = event.get("TrafficCar") if isinstance(event.get("TrafficCar"), dict) else {}
    obj = event.get("Object") if isinstance(event.get("Object"), dict) else {}
    plate_node = event.get("Plate") if isinstance(event.get("Plate"), dict) else {}
    plate = None
    for candidate in (
        traffic.get("PlateNumber"),
        plate_node.get("PlateNumber"),
        obj.get("Text"),
        event.get("PlateNumber"),
        find_string(event, "PlateNumber"),
        find_string(event, "Text"),
    ):
        if isinstance(candidate, str) and candidate.strip() and candidate.strip().upper() != "UNKNOWN":
            plate = candidate
            break
    lane = None
    for key in ("Lane", "lane", "Channel", "RoadwayNo"):
        if event.get(key) not in (None, ""):
            lane = str(event[key])
            break
    return {"plate_number": plate, "lane": lane, "payload": event}


def extract_events(body: str, content_type: str) -> list[dict[str, Any]]:
    text = body.strip()
    if not text:
        return []
    if "json" in content_type or text.startswith("{") or text.startswith("["):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, list):
            return [item for item in parsed if isinstance(item, dict)]
        if isinstance(parsed, dict):
            events = parsed.get("Events")
            if isinstance(events, list):
                return [item for item in events if isinstance(item, dict)]
            return [parsed]
    match = re.search(r"data=(\{.*\})\s*$", text, re.S)
    if match:
        try:
            data = json.loads(match.group(1))
        except json.JSONDecodeError:
            return []
        if isinstance(data, dict):
            events = data.get("Events")
            if isinstance(events, list):
                return [item for item in events if isinstance(item, dict)]
            code = re.search(r"Code=([^;]+)", text)
            if code:
                data = {"Code": code.group(1), **data}
            return [data]
    return []


def extract_jpeg(binary: bytes) -> bytes | None:
    start = binary.find(b"\xff\xd8")
    end = binary.rfind(b"\xff\xd9")
    if start == -1 or end == -1 or end <= start:
        return None
    return binary[start : end + 2]


class Listener:
    def __init__(self, camera: dict[str, Any] | None, url: str, forward: str | None) -> None:
        self.camera = camera
        self.url = url
        self.forward = forward.rstrip("/") if forward else None
        self.user = os.environ.get("ANPR_CAMERA_USER", "admin")
        self.password = os.environ.get("ANPR_CAMERA_PASSWORD", "")
        self.token = os.environ.get("ANPR_INGEST_TOKEN") or os.environ.get("GATE_AGENT_TOKEN", "")
        self.pending_snapshot: bytes | None = None
        self.last_event_id: int | None = None

    def run(self) -> None:
        print(f"Listening for ANPR events at {self.url}")
        while True:
            try:
                self.listen_once()
            except Exception as exc:  # noqa: BLE001
                print(f"Camera stream error: {exc}")
            time.sleep(2)

    def listen_once(self) -> None:
        timeout = httpx.Timeout(None, connect=15)
        with httpx.Client(auth=httpx.DigestAuth(self.user, self.password), timeout=timeout) as client:
            with client.stream("GET", self.url, headers={"Accept": "multipart/x-mixed-replace"}) as response:
                if response.status_code >= 300:
                    raise RuntimeError(f"Camera returned HTTP {response.status_code}")
                content_type = response.headers.get("content-type", "")
                match = re.search(r'boundary="?([^";\s]+)"?', content_type, re.I)
                if not match:
                    raise RuntimeError(f"Missing multipart boundary in Content-Type: {content_type}")
                boundary = match.group(1).encode("ascii")
                delimiter = b"--" + boundary
                print(f"Connected (boundary={match.group(1)}).")
                buffer = b""
                last_heartbeat = time.time()
                for chunk in response.iter_bytes(8192):
                    buffer += chunk
                    while True:
                        pos = buffer.find(delimiter)
                        if pos == -1:
                            break
                        part = buffer[:pos]
                        buffer = buffer[pos + len(delimiter) :]
                        if buffer.startswith(b"--"):
                            print("Stream ended by camera.")
                            return
                        if buffer.startswith(b"\r\n"):
                            buffer = buffer[2:]
                        elif buffer.startswith(b"\n"):
                            buffer = buffer[1:]
                        self.handle_part(part)
                    if time.time() - last_heartbeat >= 30:
                        print("still listening")
                        last_heartbeat = time.time()

    def handle_part(self, part: bytes) -> None:
        part = part.lstrip(b"\r\n")
        if not part or part == b"--":
            return
        split = part.split(b"\r\n\r\n", 1)
        if len(split) < 2:
            return
        raw_headers, body = split
        headers = {}
        for line in raw_headers.decode("latin1", errors="ignore").split("\r\n"):
            if ":" not in line:
                continue
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()
        content_type = headers.get("content-type", "text/plain").lower()
        if "image/jpeg" in content_type or "image/jpg" in content_type:
            length = int(headers.get("content-length") or len(body))
            self.attach_snapshot(body[:length])
            return
        events = extract_events(body.decode("utf-8", errors="ignore"), content_type)
        for event in events:
            self.handle_plate(event)

    def download_snapshot(self) -> bytes | None:
        host = self.camera["host"] if self.camera else None
        if not host:
            return None
        try:
            response = httpx.get(
                snapshot_url(host),
                auth=httpx.DigestAuth(self.user, self.password),
                timeout=8,
            )
        except httpx.HTTPError:
            return None
        if response.status_code >= 300:
            return None
        return extract_jpeg(response.content)

    def handle_plate(self, event: dict[str, Any]) -> None:
        parsed = parse_dahua_event(event)
        stamped = lane_stamp(self.camera) or parsed["lane"]
        plate = parsed["plate_number"]
        snapshot = self.pending_snapshot
        self.pending_snapshot = None
        if snapshot is None and plate:
            snapshot = self.download_snapshot()
        payload = {
            "plate_number": plate,
            "lane": stamped,
            "payload": event,
            "event": event,
        }
        result = self.post_event(payload)
        event_id = None
        if isinstance(result, dict):
            event_id = result.get("event_id") or (result.get("event") or {}).get("id")
            if result.get("stored"):
                print(f"LIVE {plate} lane={stamped} id={event_id}")
            elif result.get("duplicate"):
                print(f"duplicate {plate}")
        if event_id and snapshot:
            self.post_snapshot(int(event_id), snapshot)
            self.last_event_id = None
        elif event_id:
            self.last_event_id = int(event_id)

    def attach_snapshot(self, binary: bytes) -> None:
        jpeg = extract_jpeg(binary) or binary
        if self.last_event_id is not None:
            self.post_snapshot(self.last_event_id, jpeg)
            self.last_event_id = None
            return
        self.pending_snapshot = jpeg

    def post_event(self, payload: dict[str, Any]) -> dict[str, Any]:
        target = self.forward or os.environ.get("API_URL", "http://localhost:8001")
        response = httpx.post(
            f"{target.rstrip('/')}/api/anpr/events",
            json=payload,
            headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json"},
            timeout=20,
        )
        if response.status_code >= 400:
            print(f"ingest HTTP {response.status_code} {response.text}")
            return {}
        data = response.json()
        return data if isinstance(data, dict) else {}

    def post_snapshot(self, event_id: int, binary: bytes) -> None:
        target = self.forward or os.environ.get("API_URL", "http://localhost:8001")
        httpx.post(
            f"{target.rstrip('/')}/api/anpr/events/{event_id}/snapshot",
            json={"snapshot_base64": b64encode(binary).decode("ascii")},
            headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json"},
            timeout=20,
        )


def listen_camera(camera: dict[str, Any] | None, url: str, forward: str | None) -> None:
    load_env()
    Listener(camera, url, forward).run()


def supervise(forward: str | None) -> None:
    print("Supervising saved ANPR cameras.")
    processes: dict[int, Process] = {}
    fingerprint = None
    while True:
        cameras = cameras_from_db()
        current = tuple((camera["id"], camera["host"], camera["passage_id"]) for camera in cameras)
        if current != fingerprint:
            for process in processes.values():
                process.terminate()
            processes = {}
            for camera in cameras:
                process = Process(target=listen_camera, args=(camera, event_url(camera["host"]), forward), daemon=True)
                process.start()
                processes[camera["id"]] = process
                print(f"Started listener for {camera['host']} (camera {camera['id']}).")
            fingerprint = current
        for camera_id, process in list(processes.items()):
            if not process.is_alive():
                camera = next((item for item in cameras if item["id"] == camera_id), None)
                if camera:
                    restarted = Process(target=listen_camera, args=(camera, event_url(camera["host"]), forward), daemon=True)
                    restarted.start()
                    processes[camera_id] = restarted
                    print(f"Restarted listener for camera {camera_id}.")
        time.sleep(2)


def main() -> int:
    load_env()
    parser = argparse.ArgumentParser()
    parser.add_argument("--forward", default=os.environ.get("ANPR_FORWARD_URL", ""))
    parser.add_argument("--camera", default="")
    args = parser.parse_args()
    if not env_flag("ANPR_ENABLED"):
        print("ANPR is disabled. Set ANPR_ENABLED=true in .env")
        return 1
    if not os.environ.get("ANPR_CAMERA_USER"):
        print("ANPR_CAMERA_USER is required.")
        return 1
    forward = args.forward.strip() or None
    if forward and not (os.environ.get("ANPR_INGEST_TOKEN") or os.environ.get("GATE_AGENT_TOKEN")):
        print("ANPR_INGEST_TOKEN (or GATE_AGENT_TOKEN) is required when forwarding.")
        return 1
    cameras = cameras_from_db()
    if args.camera:
        camera = next((item for item in cameras if str(item["id"]) == str(args.camera)), None)
        if camera is None:
            print(f"ANPR camera {args.camera} was not found.")
            return 1
        listen_camera(camera, event_url(camera["host"]), forward)
        return 0
    if cameras:
        supervise(forward)
        return 0
    url = os.environ.get("ANPR_CAMERA_URL", "")
    if not url:
        print("ANPR_CAMERA_URL is required when no cameras are saved.")
        return 1
    listen_camera(None, url, forward)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
