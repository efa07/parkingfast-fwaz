from hmac import compare_digest

from fastapi import APIRouter, Depends, Header, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.errors import AppError, http_error
from app.models import AnprEvent, GateOpenCommand, ParkingSession, utcnow
from app.operations import MAX_SNAPSHOT_BASE64, anpr_event_payload, ingest_anpr, store_snapshot

router = APIRouter(prefix="/api", tags=["devices"])


def _bearer_ok(authorization: str | None, expected: str) -> None:
    scheme, _, token = (authorization or "").partition(" ")
    if not expected or scheme.lower() != "bearer" or not compare_digest(token.strip().encode(), expected.encode()):
        raise http_error("Unauthorized.", 401, headers={"WWW-Authenticate": "Bearer"})


class SnapshotIn(BaseModel):
    snapshot_base64: str = Field(max_length=MAX_SNAPSHOT_BASE64)


class AckIn(BaseModel):
    ok: bool = True
    response: str | None = None
    body: str | None = None
    error: str | None = None
    status: int | None = None


@router.post("/anpr/events")
def anpr_store(
    payload: dict,
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None),
) -> dict:
    _bearer_ok(authorization, get_settings().ingest_token)
    try:
        result = ingest_anpr(db, payload)
    except AppError as exc:
        raise http_error(exc.message, exc.status_code) from exc
    if result.get("duplicate"):
        return JSONResponse(
            status_code=200,
            content={"ok": True, "duplicate": True, "event": None, "stored": False, "event_id": result.get("event_id")},
        )
    return JSONResponse(status_code=201, content=result)


@router.post("/anpr/events/{event_id}/snapshot")
def anpr_snapshot(
    event_id: int,
    payload: SnapshotIn,
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None),
) -> dict:
    _bearer_ok(authorization, get_settings().ingest_token)
    event = db.get(AnprEvent, event_id)
    if event is None:
        raise http_error("Capture not found.", 404)
    try:
        stored = store_snapshot(db, event, payload.snapshot_base64)
    except AppError as exc:
        raise http_error(exc.message, exc.status_code) from exc
    return {"ok": True, "event": anpr_event_payload(stored)}


@router.get("/gate-agent/next")
def gate_next(
    response: Response,
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None),
) -> dict:
    _bearer_ok(authorization, get_settings().gate_agent_token)
    response.headers["Cache-Control"] = "no-store"
    command = (
        db.query(GateOpenCommand)
        .filter(GateOpenCommand.status == "pending")
        .order_by(GateOpenCommand.id)
        .first()
    )
    if command is None:
        return {"command": None}
    claimed = db.execute(
        update(GateOpenCommand)
        .where(GateOpenCommand.id == command.id, GateOpenCommand.status == "pending")
        .values(status="processing", claimed_at=utcnow(), attempts=GateOpenCommand.attempts + 1)
    )
    if claimed.rowcount != 1:
        db.rollback()
        return {"command": None}
    db.commit()
    return {
        "command": {
            "id": command.id,
            "passage_id": command.passage_id,
            "remarks": command.remarks,
            "lane": command.lane,
            "action": command.action,
            "parking_session_id": command.parking_session_id,
        }
    }


@router.post("/gate-agent/commands/{command_id}/ack")
def gate_ack(
    command_id: int,
    payload: AckIn,
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None),
) -> dict:
    _bearer_ok(authorization, get_settings().gate_agent_token)
    command = db.get(GateOpenCommand, command_id)
    if command is None:
        raise http_error("Command not found.", 404)
    if command.status in {"done", "failed"}:
        return {"ok": True}
    if command.status != "processing":
        raise http_error("The gate command has not been claimed.", 409)
    response_text = payload.response or payload.body
    now = utcnow()
    finished = db.execute(
        update(GateOpenCommand)
        .where(GateOpenCommand.id == command_id, GateOpenCommand.status == "processing")
        .values(status="done" if payload.ok else "failed", response=response_text, finished_at=now)
    )
    if finished.rowcount != 1:
        db.rollback()
        return {"ok": True}
    session = db.get(ParkingSession, command.parking_session_id) if command.parking_session_id else None
    if session:
        if command.lane == "exit":
            session.status = "gate_opened" if payload.ok else "gate_failed"
            session.gate_opened_at = now if payload.ok else None
            session.gate_response = response_text
        else:
            if payload.ok:
                session.entry_gate_opened_at = now
            session.entry_gate_response = response_text
    db.commit()
    return {"ok": True}
