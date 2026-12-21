"""Consent and the post-game survey (docs/ARENA_CONTRACT.md §9). The survey is the Mafia study's
"which players were AI?" question: it lists in-game names only, never seat types."""
import json
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request

import server
from records import records

from .auth import User, current_user, post_guard
from .profiles import Profiles, has_access
from .rooms import RoomError

router = APIRouter()
MAX_TEXT = 2000
_LOCK = threading.Lock()  # one answer per user per room: the check and the append are one step


def consented(request: Request, user: User = Depends(current_user)) -> User:
    """The gate of the routes that create, join or ready a room: let in from the waitlist, and consented."""
    if not has_access(user, request.app.state.settings):
        raise HTTPException(403, "you're on the waitlist: we'll email you when it's your turn")
    row = Profiles(request.app.state.settings).get(user.id) or {}
    if not row.get("consented_at"):
        raise HTTPException(403, "consent required")
    return user


def questions() -> list[dict]:
    return server.read_json(server.CONFIG_DIR / "survey.json", [])


@router.get("/api/consent")
def consent_text():
    path = server.CONFIG_DIR / "consent.md"
    return {"text": path.read_text() if path.exists() else ""}


@router.post("/api/consent", dependencies=[Depends(post_guard)])
def consent(request: Request, user: User = Depends(current_user)):
    Profiles(request.app.state.settings).set_consent(user)
    return {"consented": True}


def _eligible(request: Request, room_id: str, user: User) -> tuple[str, list[str]]:
    """The user's in-game name and the other names, for a seated person of a finished game."""
    room = request.app.state.rooms.get(room_id)
    if not any(s.user_id == user.id for s in room.seats):
        raise RoomError(403, "you were not at this table")
    runner = request.app.state.runner
    hub, me = runner.hub(room_id), runner.viewer(room_id, user)
    if room.status != "finished" or not hub or not me:  # a cancelled game gets no survey
        raise RoomError(409, "the survey opens when the game is over")
    return me, [p["name"] for p in hub.config["players"] if p["name"] != me]


@router.get("/api/rooms/{room_id}/survey")
def survey(room_id: str, request: Request, user: User = Depends(current_user)):
    return {"questions": questions(), "players": _eligible(request, room_id, user)[1]}


def _check(answers, players: list[str]) -> dict:
    asked = {q["id"]: q for q in questions()}
    if not isinstance(answers, dict) or not set(answers) <= set(asked):
        raise RoomError(400, "answers must be an object of the survey's questions")
    for key, value in answers.items():
        if asked[key]["type"] == "players":
            ok = (isinstance(value, list) and len(set(map(str, value))) == len(value)
                  and all(isinstance(v, str) and v in players for v in value))
        else:
            ok = isinstance(value, str) and len(value) <= MAX_TEXT
        if not ok:
            raise RoomError(400, f"bad answer to {key!r}")
    return answers


@router.post("/api/rooms/{room_id}/survey", dependencies=[Depends(post_guard)])
async def answer(room_id: str, request: Request, user: User = Depends(current_user)):
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(400, "the body must be a JSON object")
    _, players = _eligible(request, room_id, user)
    answers = _check(body.get("answers"), players)
    row = {"room_id": room_id, "user_id": user.id, "answers": answers, "created_at": time.time()}
    path = request.app.state.settings.data_dir / "surveys" / f"{room_id}.jsonl"
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and any(json.loads(line)["user_id"] == user.id for line in path.read_text().splitlines()):
            raise RoomError(409, "you already answered")
        with path.open("a") as f:
            f.write(json.dumps(row) + "\n")
    records().insert("survey_answers", {k: row[k] for k in ("room_id", "user_id", "answers")})
    return {"ok": True}
