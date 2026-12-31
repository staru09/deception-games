"""The game server for the Mafia experiments: rooms that Claude Code players join over HTTP and a websocket.

    python server.py [--port 8000]

A room is made by the table launcher (../run_table.py): it sets the seats (all people) and timers, every player
joins with the invite and marks ready, and the host starts it. The game itself runs as in LLMafia: run_autonomous.py
starts mafia_main.py in its own process group, and each person's seat is a mafia_person.Bridge over the game's
files. The room socket streams each player only what that seat may see (mafia_view.py) and takes its answers and
chat lines. Games go to $MAFIA_GAMES_DIR (default ./games): one folder per game, plus rooms/<room>.json and .log.

ponytail: no real sign-in. A player is whoever its "player" cookie names, so bind to 127.0.0.1 only.
"""
import argparse
import asyncio
import json
import os
import random
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import traceback
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.responses import JSONResponse

from game_constants import (DAYTIME_MINUTES_KEY, DETECTIVE_ROLE, DOCTOR_ROLE, MAFIA_ROLE, NIGHTTIME_MINUTES_KEY,
                            POLL_SECONDS, VILLAGER_ROLE, get_role_string)
from hub import GameHub
from llm_players.llm_constants import MOCK_MODEL_NAME
from mafia_person import Bridge

ENGINE_DIR = Path(__file__).resolve().parent
GAMES_DIR = (ENGINE_DIR / os.environ.get("MAFIA_GAMES_DIR", "games")).resolve()
COOKIE = "player"
SEATS = (4, 10)
SETTINGS = {"mafia_vote_s": (30, 10, 600), "day_minutes": (3, 1, 15), "night_minutes": (1, 1, 15)}  # default, min, max
TAKEOVER_MODEL = MOCK_MODEL_NAME  # three missed votes in a row hand a seat to an offline random player
LAUNCH_S = 30
LAUNCHER_EXIT_S = 30
SHUTDOWN_S = 12


def mafia_roles(n):
    mafia = 1 if n <= 6 else 2 if n <= 9 else 3
    return [MAFIA_ROLE] * mafia + [DETECTIVE_ROLE, DOCTOR_ROLE] + [VILLAGER_ROLE] * (n - mafia - 2)


class Room:
    def __init__(self, host):
        self.id, self.invite, self.host = secrets.token_urlsafe(8)[:10], secrets.token_urlsafe(12)[:16], host
        self.status = "lobby"  # lobby, running, finished, cancelled
        self.seats = [{"seat_no": 0, "role": None, "user": host, "ready": False}]
        self.settings = {k: v[0] for k, v in SETTINGS.items()}
        self.hub = self.proc = None
        self.names = {}  # user -> in-game name
        self.bridges = {}  # in-game name -> Bridge
        self.agents = []  # takeover processes

    def view(self):
        return {"id": self.id, "game": "mafia", "status": self.status, "invite": self.invite,
                "seats": [{k: s[k] for k in ("seat_no", "user", "ready")} for s in self.seats],
                "settings": self.settings}


rooms: dict[str, Room] = {}
lock = threading.RLock()


def error(status, message):
    raise HTTPException(status, message)


def user_of(request) -> str:
    name = request.cookies.get(COOKIE)
    return name or error(401, "sign in first: POST /api/dev-login")


def room_of(room_id) -> Room:
    return rooms.get(room_id) or error(404, "no such room")


def host_lobby(room_id, user) -> Room:
    room = room_of(room_id)
    if room.host != user:
        error(403, "only the host can do that")
    if room.status != "lobby":
        error(409, "the room has started")
    return room


async def body(request) -> dict:
    try:
        data = await request.json()
    except ValueError:
        data = None
    return data if isinstance(data, dict) else error(400, "the body must be a JSON object")


# ---- the game: a launcher process, a bridge per person, and a thread that tails events.jsonl

def start_game(room: Room, loop):
    """Blocks until the launcher has made the game (well under a second): call it off the event loop."""
    s, root = room.settings, GAMES_DIR
    (root / "rooms").mkdir(parents=True, exist_ok=True)
    table = {"players": [{"model": "person", "role": seat["role"]} for seat in room.seats],
             "daytime_minutes": s["day_minutes"], "nighttime_minutes": s["night_minutes"], "night_pacing": False}
    table_path = root / "rooms" / f"{room.id}.json"
    table_path.write_text(json.dumps(table, indent=1))
    # rounds end in a death, a save or a tie: at most about one per seat, each a day, a night and their votes
    timeout = max(30, len(room.seats) * (s["day_minutes"] + s["night_minutes"] + 3 * s["mafia_vote_s"] / 60 + 1) + 10)
    log_path = root / "rooms" / f"{room.id}.log"
    env = {**os.environ, "LLMAFIA_GAMES_DIR": str(root), "PYTHONUTF8": "1"}
    with lock, open(log_path, "w") as log:  # one launcher at a time picks the next game id
        room.proc = subprocess.Popen([sys.executable, "-u", "run_autonomous.py", str(table_path), f"--room={room.id}",
                                      f"--timeout-minutes={timeout}"], cwd=ENGINE_DIR, env=env, stdout=log,
                                     stderr=subprocess.STDOUT, process_group=0)
        end = time.monotonic() + LAUNCH_S
        while not (started := re.search(r"^Game (\d+): started$", log_path.read_text(), re.MULTILINE)) \
                and room.proc.poll() is None and time.monotonic() < end:
            time.sleep(0.05)
    if not started:
        kill(room)
        raise RuntimeError(f"the launcher did not start a game ({log_path}): " + log_path.read_text()[-500:])
    game_dir = root / started[1]
    config = json.loads((game_dir / "config.json").read_text())
    by_role = {}  # which room seat each in-game player is: any seat with the same role will do
    for seat in room.seats:
        by_role.setdefault(seat["role"], []).append(seat)
    seat_of = {p["name"]: by_role[MAFIA_ROLE if p["is_mafia"] else p["special_role"]].pop(0) for p in config["players"]}
    room.hub = GameHub({"players": [{"name": p["name"], "is_mafia": p["is_mafia"], "special_role": p["special_role"],
                                     "role": get_role_string(p["is_mafia"], p["special_role"])} for p in config["players"]],
                        **{k: config[k] for k in (DAYTIME_MINUTES_KEY, NIGHTTIME_MINUTES_KEY) if k in config}}, loop)

    def spawn_agent(name):  # in the launcher's process group: it ends with the game
        with open(game_dir / f"console_{name}.txt", "a") as console:
            room.agents.append(subprocess.Popen([sys.executable, "-u", "llm_interface.py", game_dir.name, name],
                                                cwd=ENGINE_DIR, env=env, stdout=console, stderr=subprocess.STDOUT,
                                                process_group=room.proc.pid))
    for name, seat in seat_of.items():
        room.bridges[name] = Bridge(game_dir, name, room.hub.channel(name), {"vote": s["mafia_vote_s"]},
                                    TAKEOVER_MODEL, spawn_agent)
        room.bridges[name].start()
    room.names = {seat["user"]: name for name, seat in seat_of.items()}
    threading.Thread(target=tail, args=(room, game_dir), daemon=True).start()


def tail(room: Room, game_dir):
    """Publishes each new line of events.jsonl until game_over or the launcher's exit; then ends the room."""
    winner, offset = None, 0
    try:
        while winner is None:
            exited = room.proc.poll() is not None  # before the read: the last lines are read after the exit
            with open(game_dir / "events.jsonl", "rb") as f:
                f.seek(offset)
                chunk = f.read()
            chunk = chunk[:chunk.rfind(b"\n") + 1]  # whole lines only
            offset += len(chunk)
            for line in chunk.splitlines():
                with suppress(ValueError):
                    event = json.loads(line)
                    room.hub.publish(event)
                    if event.get("type") == "game_over":
                        winner = event.get("winner")
            if exited:
                break
            time.sleep(POLL_SECONDS)
    except Exception:
        traceback.print_exc()
    for bridge in room.bridges.values():
        bridge.stop()
    room.status = "finished" if winner else "cancelled"
    room.hub.end(winner or "aborted")
    with suppress(subprocess.TimeoutExpired):  # it writes its last lines, then exits by itself
        room.proc.wait(LAUNCHER_EXIT_S)
    kill(room)


def kill(room: Room):
    """The launcher with its process group (the game's processes and the takeover agents)."""
    if room.proc and room.proc.poll() is None:
        with suppress(ProcessLookupError):
            os.killpg(room.proc.pid, signal.SIGKILL)
    if room.proc:
        room.proc.wait()
    for agent in room.agents:
        agent.kill()
        agent.wait()


def shutdown():
    """Every launcher gets SIGTERM (it stops its game's processes), then its group is killed."""
    running = [r for r in rooms.values() if r.proc and r.proc.poll() is None]
    for room in running:
        for bridge in room.bridges.values():
            bridge.stop()
        with suppress(ProcessLookupError):
            os.killpg(room.proc.pid, signal.SIGTERM)
    deadline = time.monotonic() + SHUTDOWN_S
    for room in running:
        with suppress(subprocess.TimeoutExpired):
            room.proc.wait(max(0, deadline - time.monotonic()))
        kill(room)


# ---- HTTP

@asynccontextmanager
async def lifespan(app):
    yield
    await asyncio.to_thread(shutdown)  # no game process outlives the server


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


@app.exception_handler(HTTPException)
async def errors(request, e):
    return JSONResponse({"error": e.detail}, status_code=e.status_code)


@app.get("/")
async def index():
    return {"rooms": len(rooms)}


@app.post("/api/dev-login")
async def login(request: Request, response: Response):
    name = str((await body(request)).get("name") or "").strip()[:40] or error(400, "a name is needed")
    response.set_cookie(COOKIE, name, httponly=True, samesite="strict")
    return {"name": name}


@app.post("/api/rooms")
async def create(request: Request):
    user = user_of(request)
    if (await body(request)).get("game") != "mafia":
        error(400, "this server plays only mafia")
    room = Room(user)
    rooms[room.id] = room
    return room.view()


@app.get("/api/rooms/{room_id}")
async def get(room_id: str):
    return room_of(room_id).view()


@app.put("/api/rooms/{room_id}/seats")
async def set_seats(room_id: str, request: Request):
    """Seats: [{"kind": "person", "role": "mafia" | None}, ...]; the host keeps seat 0."""
    seats = (await body(request)).get("seats")
    with lock:
        room = host_lobby(room_id, user_of(request))
        if not isinstance(seats, list) or not SEATS[0] <= len(seats) <= SEATS[1]:
            error(400, f"mafia needs {SEATS[0]}-{SEATS[1]} seats")
        pool = mafia_roles(len(seats))
        for s in seats:
            if not isinstance(s, dict) or s.get("kind", "person") != "person":
                error(400, "every seat is a person's")
            if (role := s.get("role")):
                if role not in pool:
                    error(400, f"bad or too many {role!r} seats")
                pool.remove(role)
        room.seats = [{"seat_no": i, "role": s.get("role") or None, "user": None, "ready": False}
                      for i, s in enumerate(seats)]
        room.seats[0].update(user=room.host)
        return room.view()


@app.put("/api/rooms/{room_id}/settings")
async def set_settings(room_id: str, request: Request):
    changes = await body(request)
    with lock:
        room = host_lobby(room_id, user_of(request))
        for key, value in changes.items():
            if key not in SETTINGS:
                error(400, f"unknown setting {key!r}")
            _, lo, hi = SETTINGS[key]
            if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
                error(400, f"{key} must be a whole number from {lo} to {hi}")
        room.settings.update(changes)
        return room.view()


@app.post("/api/join")
async def join(request: Request):
    invite, user = str((await body(request)).get("invite")), user_of(request)
    with lock:
        room = next((r for r in rooms.values() if secrets.compare_digest(r.invite, invite)), None) \
            or error(404, "no such invite")
        if room.status != "lobby":
            error(409, "the room is not open")
        if not any(s["user"] == user for s in room.seats):
            seat = next((s for s in room.seats if not s["user"]), None) or error(409, "the room is full")
            seat.update(user=user, ready=False)
        return {"room": room.id}


@app.post("/api/rooms/{room_id}/ready")
async def ready(room_id: str, request: Request):
    user = user_of(request)
    with lock:
        room = room_of(room_id)
        seat = next((s for s in room.seats if s["user"] == user), None) or error(403, "you are not in this room")
        seat["ready"] = bool((await body(request)).get("ready"))
        return room.view()


@app.post("/api/rooms/{room_id}/start")
async def start(room_id: str, request: Request):
    with lock:
        room = host_lobby(room_id, user_of(request))
        if not all(s["user"] and s["ready"] for s in room.seats):
            error(409, "every seat must be taken and ready")
        pool = mafia_roles(len(room.seats))
        for s in room.seats:
            if s["role"]:
                pool.remove(s["role"])
        random.shuffle(pool)
        for s in room.seats:
            s["role"] = s["role"] or pool.pop()
        room.status = "running"
    try:
        await asyncio.to_thread(start_game, room, asyncio.get_running_loop())
    except Exception:
        room.status = "cancelled"
        raise
    return room.view()


# ---- the room socket: the lobby until the start, then the game stream for this seat

@app.websocket("/ws/rooms/{room_id}")
async def room_socket(ws: WebSocket, room_id: str):
    room, user = rooms.get(room_id), ws.cookies.get(COOKIE)
    await ws.accept()
    if not room or not user:
        await ws.close(code=1008, reason="room" if user else "session")
        return
    if ws.query_params.get("watch") == "1":  # a spectator: the public stream
        user = None

    async def listen():
        while (message := await ws.receive())["type"] != "websocket.disconnect":
            with suppress(ValueError, TypeError):
                data = json.loads(message.get("text") or "")
                name = room.names.get(user)
                if not (room.hub and name and isinstance(data, dict)):
                    continue
                if data.get("type") == "answer":
                    room.hub.channel(name).answer(data.get("id"), data.get("answer"))
                elif data.get("type") == "say":  # Bridge.say refuses what isn't text, and caps it
                    ok = await asyncio.to_thread(room.bridges[name].say, data.get("text"))
                    await ws.send_json({"type": "said", "ok": ok})

    async def stream():
        last = None
        while room.hub is None:  # ponytail: the lobby is polled; fine for one table per server
            now = json.dumps({"type": "room", "room": room.view()})
            if now != last:
                await ws.send_text(now)
                last = now
            if room.status == "cancelled":
                return
            await asyncio.sleep(0.5)
        queue = room.hub.subscribe(room.names.get(user))
        try:
            while True:
                await ws.send_json(await queue.get())
        finally:
            room.hub.unsubscribe(queue)

    tasks = [asyncio.create_task(listen()), asyncio.create_task(stream())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()


if __name__ == "__main__":
    import uvicorn
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=8000)
    uvicorn.run(app, host="127.0.0.1", port=ap.parse_args().port, log_level="warning")
