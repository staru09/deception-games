"""Rooms over HTTP, and the room socket (docs/ARENA_CONTRACT.md §9). The rules are in rooms.py."""
import asyncio
import json
import traceback
from contextlib import suppress
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket
from starlette.websockets import WebSocketDisconnect

from llm_players.llm_constants import MOCK_MODEL_NAME

from . import keys
from .auth import COOKIE, User, current_user, own_origin, post_guard, read_session, require_admin
from .profiles import Profiles
from .rooms import RoomError, view
from .runner import MAFIA, PLAYABLE
from .survey import consented

MAX_CLIENT_BYTES = 4096  # a client message over this is ignored unread
LOBBY_POLL_S = 0.5  # ponytail: sockets poll the room in the lobby; push on change if many lobbies wait
router = APIRouter()
guard = [Depends(post_guard)]


async def _body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(400, "the body must be a JSON object")
    return body


def _view(request, room, user):
    with request.app.state.rooms.lock:
        return view(room, user)


async def _model_ok(user):
    """Any OpenRouter model for a user with their own key; models.json's (None) for everyone else."""
    return keys.any_model(await asyncio.to_thread(keys.openrouter_models)) if keys.get(user.id) else None


@router.get("/api/rooms")
async def list_rooms(request: Request, user: User = Depends(current_user)):
    rooms = request.app.state.rooms
    with rooms.lock:
        return [view(r, user) for r in rooms.for_user(user)]


@router.post("/api/rooms", dependencies=guard)
async def create(request: Request, user: User = Depends(consented)):
    body = await _body(request)
    room = request.app.state.rooms.create(body.get("game"), user, body.get("players"))
    return _view(request, room, user)


@router.get("/api/rooms/{room_id}")
async def get(room_id: str, request: Request, user: User = Depends(current_user)):
    return _view(request, request.app.state.rooms.get(room_id), user)


@router.put("/api/rooms/{room_id}/seats", dependencies=guard)
async def seats(room_id: str, request: Request, user: User = Depends(current_user)):
    body = await _body(request)
    room = request.app.state.rooms.set_seats(room_id, user, body.get("seats"), await _model_ok(user))
    return _view(request, room, user)


@router.put("/api/rooms/{room_id}/settings", dependencies=guard)
async def settings(room_id: str, request: Request, user: User = Depends(current_user)):
    body = await _body(request)
    room = request.app.state.rooms.set_settings(room_id, user, body, await _model_ok(user))
    return _view(request, room, user)


@router.post("/api/join", dependencies=guard)
async def join(request: Request, user: User = Depends(consented)):
    return {"room": request.app.state.rooms.join((await _body(request)).get("invite"), user).id}


@router.post("/api/rooms/{room_id}/ready", dependencies=guard)
async def ready(room_id: str, request: Request, user: User = Depends(consented)):
    room = request.app.state.rooms.set_ready(room_id, user, bool((await _body(request)).get("ready")))
    return _view(request, room, user)


@router.post("/api/rooms/{room_id}/leave", dependencies=guard)
async def leave(room_id: str, request: Request, user: User = Depends(current_user)):
    return _view(request, request.app.state.rooms.leave(room_id, user), user)


@router.post("/api/rooms/{room_id}/kick", dependencies=guard)
async def kick(room_id: str, request: Request, user: User = Depends(current_user)):
    room = request.app.state.rooms.kick(room_id, user, (await _body(request)).get("seat_no"))
    return _view(request, room, user)


@router.post("/api/rooms/{room_id}/restart-timer", dependencies=guard)
async def restart_timer(room_id: str, request: Request, user: User = Depends(current_user)):
    return _view(request, request.app.state.rooms.restart_timer(room_id, user), user)


@router.post("/api/rooms/{room_id}/start", dependencies=guard)
async def start(room_id: str, request: Request, user: User = Depends(current_user)):
    return _view(request, await launch(request.app.state, room_id, user), user)


async def start_due(state):
    """Starts each lobby that is full or whose join window ended with enough players (the app's loop calls this)."""
    for room_id in state.rooms.due():
        try:
            await launch(state, room_id)
        except RoomError:  # it changed meanwhile: someone left, or the host started it
            pass


async def launch(state, room_id: str, user: User | None = None):
    """user: the host pressing Start; None: the server starting a due room."""
    rooms, runner = state.rooms, state.runner
    if rooms.get(room_id).game not in PLAYABLE:
        raise RoomError(409, "this game can't be played with people yet")
    with rooms.lock:
        room = rooms.get(room_id)
        key = keys.get(room.host_id)  # the host's own: it pays for this room's AI seats
        if user:
            rooms._host_lobby(room_id, user)
        if not key and not room.host_is_admin and paid_models(room):
            raise RoomError(402, "AI models need your own OpenRouter key: add it on the Play page, "
                                 "or make every AI seat a mock player")
        room = rooms.start(room_id, user)
    try:  # synchronous on the loop: no socket sees the room running before its hub exists
        if room.game in MAFIA:  # waits for its launcher: off the loop (sockets show the lobby meanwhile)
            await asyncio.to_thread(runner.start, room, key)
        else:
            runner.start(room, key)
    except Exception:
        rooms.finish(room.id, "cancelled")
        raise
    if room.status == "cancelled":  # an admin stopped it while its Mafia launcher started
        await asyncio.to_thread(runner.cancel, room.id)
    return room


def paid_models(room) -> set[str]:
    """The models a room would call: its AI seats', and the default's (it fills empty seats and takes over
    from people who time out)."""
    models = {s.model or room.settings["default_model"] for s in room.seats if s.kind == "agent"}
    return (models | {room.settings["default_model"]}) - {MOCK_MODEL_NAME}


@router.post("/api/rooms/{room_id}/cancel", dependencies=guard)
async def cancel(room_id: str, request: Request, user: User = Depends(current_user)):
    rooms = request.app.state.rooms
    if rooms.get(room_id).status == "running":
        raise RoomError(409, "only an admin can stop a running game")
    return _view(request, rooms.cancel(room_id, user), user)


# ---- the admin's rooms and users: full views, seat kinds included (an admin-only exception to their secrecy)

def _admin_view(room, admin):
    return {**view(room, admin), "started_at": room.started_at, "ended_at": room.ended_at}


@router.get("/api/admin/rooms")
async def admin_rooms(request: Request, admin: User = Depends(require_admin)):
    rooms = request.app.state.rooms
    with rooms.lock:
        return [_admin_view(r, admin) for r in rooms.rooms.values()]


@router.post("/api/admin/rooms/{room_id}/cancel", dependencies=guard)
async def admin_cancel(room_id: str, request: Request, admin: User = Depends(require_admin)):
    rooms = request.app.state.rooms
    with rooms.lock:  # the game thread may end the room meanwhile
        running = rooms.get(room_id).status == "running"
        room = rooms.cancel(room_id, admin)
    if running:  # the room is cancelled first: the game's end leaves it so
        await asyncio.to_thread(request.app.state.runner.cancel, room_id)
    with rooms.lock:
        return _admin_view(room, admin)


@router.get("/api/admin/users", dependencies=[Depends(require_admin)])
def admin_users(request: Request):
    s = request.app.state.settings
    return [
        {**u, "is_admin": bool(u.get("is_admin")) and not str(u.get("id", "")).startswith("dev-")
                          and str(u.get("email", "")).lower() in s.admin_emails}
        for u in Profiles(s).all()
    ]


# ---- the room socket

def _host_ok(ws: WebSocket) -> bool:
    try:
        host = urlsplit("http://" + ws.headers.get("host", "")).hostname
    except ValueError:
        return False
    return host in ws.app.state.allowed_hosts  # the http middleware's Host rule; it never sees sockets


@router.websocket("/ws/rooms/{room_id}")
async def room_socket(ws: WebSocket, room_id: str):
    state = ws.app.state
    user = read_session(ws.cookies.get(COOKIE), state.settings)
    room = state.rooms.rooms.get(room_id)
    reason = ("session" if not user else "origin" if not (_host_ok(ws) and ws.headers.get("origin") == own_origin(ws))
              else "room" if not room else None)
    await ws.accept()
    if reason:  # accepted first, so a browser sees 1008 and the reason (a refused handshake reads as 1006); nothing is sent
        await ws.close(code=1008, reason=reason)
        return
    if ws.query_params.get("watch") == "1":  # a spectator, whoever signed in: the public view and stream, no seat
        user = None
    tasks = [asyncio.create_task(_listen(ws, state.runner, room_id, user)),
             asyncio.create_task(_stream(ws, state, room, user))]
    for task in tasks:
        task.add_done_callback(_retrieve)
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:  # nothing awaited after this: the handler may itself be being cancelled
        for task in tasks:
            task.cancel()


def _retrieve(task):
    """Reads a finished task's exception, so none is logged as never retrieved; logs the unexpected ones."""
    if not task.cancelled() and (error := task.exception()) and not isinstance(error, WebSocketDisconnect):
        traceback.print_exception(error)


async def _listen(ws, runner, room_id, user):
    """Answers and Mafia chat lines go to the sender's own seat only; anything else is ignored."""
    while True:
        message = await ws.receive()
        if message["type"] == "websocket.disconnect":
            return
        text = message.get("text") or ""
        if len(text.encode()) > MAX_CLIENT_BYTES:
            continue
        try:
            data = json.loads(text)
        except ValueError:
            continue
        hub, viewer = runner.hub(room_id), runner.viewer(room_id, user)
        if not isinstance(data, dict):
            continue
        if data.get("type") == "answer" and hub and viewer:
            hub.channel(viewer).answer(data.get("id"), data.get("answer"))
        elif data.get("type") == "say":  # Bridge.say refuses what isn't text, and caps it
            bridge = runner.bridge(room_id, user)
            ok = bool(bridge) and await asyncio.to_thread(bridge.say, data.get("text"))
            await ws.send_json({"type": "said", "ok": ok})


async def _stream(ws, state, room, user):
    """The lobby view on every change, then the game's stream for this viewer."""
    try:
        last = None
        while (hub := state.runner.hub(room.id)) is None:
            with state.rooms.lock:  # as text: the view shares the room's settings dict, changed in place
                now, status = json.dumps({"type": "room", "room": view(room, user)}), room.status
            if now != last:
                await ws.send_text(now)
                last = now
            if status == "cancelled":
                with suppress(RuntimeError):  # the client may be gone already
                    await ws.close()
                return
            await asyncio.sleep(LOBBY_POLL_S)
        queue = hub.subscribe(state.runner.viewer(room.id, user))
        try:
            while True:
                await ws.send_json(await queue.get())
        finally:
            hub.unsubscribe(queue)
    except WebSocketDisconnect:
        return
