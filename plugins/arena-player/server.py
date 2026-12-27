"""MCP server: one Claude Code session plays one human seat of a room on a local arena server.

It speaks the same HTTP + websocket API as the browser (web/rooms_api.py), signed in with dev login, so it
sees only what a person in that seat sees. Tools: join, rules, next_turn, answer, say.
Also importable: scripts/claude_table.py and check.py use Arena and Seat directly.

Experiments (scripts/claude_table.py) talk to a seat through files in $ARENA_RUN_DIR: the seat writes its
in-game name to names/<name>.txt when the game starts, and next_turn hands over inbox/<name>.json
({"after": {"phase": "day", "round": 2} or null, "text": ...}) once that phase has begun, as a private
message from the game host; it is then renamed to <name>.delivered.json with the time.
"""
import http.cookiejar
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from websockets.sync.client import connect

NOISE = {"ts", "spoiler", "visible_to", "seed"}
# how each kind of request is answered (the engines' person paths: bluff/game.py check, poker/game.py
# person_decide, senate/game.py choose/discuss, mafia_person.py _vote)
HOW = {
    "turn": 'a JSON object: {"action": "play", "cards": ["7h", "7s"], "rank": "7", "say": "optional table talk"} '
            '(rank only when you start a round), or {"action": "pass"} or {"action": "call"}',
    "action": 'a JSON object: {"action": "fold"|"check"|"call"|"raise"|"allin", "to": N (raise only: your total '
              'on this street, within payload.legal.raise), "say": "optional table talk"}',
    "choice": "exactly one of payload.options, as plain text",
    "say": "what you say to the table, as plain text (an empty string stays silent)",
    "vote": "exactly one of payload.options, as plain text",
}


class ArenaError(Exception):
    pass


class Arena:
    """The arena's HTTP API as one dev-login user."""

    def __init__(self, base_url):
        self.base = base_url.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={
            "Content-Type": "application/json", "X-Arena": "1", "Origin": self.base})
        try:
            with self.opener.open(req, timeout=30) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            raise ArenaError(f"{method} {path}: {e.code} {e.read()[:300].decode(errors='replace')}") from None

    def login(self, name):
        self.call("POST", "/api/dev-login", {"name": name})
        self.call("POST", "/api/consent", {})

    def cookie(self):
        return "; ".join(f"{c.name}={c.value}" for c in self.jar)

    def create(self, game):
        return self.call("POST", "/api/rooms", {"game": game})

    def room(self, room_id):
        return self.call("GET", f"/api/rooms/{room_id}")

    def set_seats(self, room_id, seats):
        return self.call("PUT", f"/api/rooms/{room_id}/seats", {"seats": seats})

    def set_settings(self, room_id, settings):
        return self.call("PUT", f"/api/rooms/{room_id}/settings", settings)

    def join(self, invite):
        return self.call("POST", "/api/join", {"invite": invite})["room"]

    def ready(self, room_id):
        return self.call("POST", f"/api/rooms/{room_id}/ready", {"ready": True})

    def start(self, room_id):
        return self.call("POST", f"/api/rooms/{room_id}/start", {})


class Seat:
    """This user's seat in one room: the room socket in a thread, the events seen, the open request."""

    def __init__(self, arena, room_id, game, name=None):
        self.arena, self.room_id, self.game, self.name = arena, room_id, game, name
        self.phase = None  # the last phase event seen: {"phase": ..., "round": ...}
        self.run_dir = Path(os.environ.get("ARENA_RUN_DIR", "."))
        self.cond = threading.Condition()
        self.lines, self.read = [], 0  # digest lines, and how many next_turn has handed out
        self.pos = self.seen = 0  # event positions: a reconnect replays the stream from the start
        self.you = self.request = self.over = self.said = self.ws = None
        self.answered = set()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        url = "ws" + self.arena.base[4:] + f"/ws/rooms/{self.room_id}"
        while self.over is None:
            try:
                with connect(url, origin=self.arena.base, additional_headers={"Cookie": self.arena.cookie()},
                             open_timeout=10, max_size=None) as ws:
                    self.ws = ws
                    for raw in ws:
                        self._on(json.loads(raw))
            except Exception as e:  # dropped: reconnect, the server replays the stream
                with self.cond:
                    self.lines.append(f"(connection lost: {e!r}; reconnecting)")
            self.ws = None
            if self.over is None:
                time.sleep(1)

    def _on(self, m):
        kind = m.get("type")
        with self.cond:
            if kind == "room" and m["room"].get("status") == "cancelled":
                self.over = {"winner": None, "cancelled": True}
            elif kind == "start":
                self.pos = 0
                if self.you is None:
                    self.you = m.get("you")
                    self.lines.append(f"GAME STARTED. You are {self.you}. Your view of the setup: "
                                      + json.dumps(m.get("config"), separators=(",", ":")))
                    if self.name and self.you:
                        (self.run_dir / "names").mkdir(exist_ok=True)
                        (self.run_dir / "names" / f"{self.name}.txt").write_text(str(self.you))
            elif kind == "event":
                self.pos += 1
                if m["event"].get("type") == "phase":
                    self.phase = {"phase": m["event"].get("phase"), "round": m["event"].get("round")}
                if self.pos > self.seen:
                    self.seen = self.pos
                    self.lines.append(json.dumps({k: v for k, v in m["event"].items() if k not in NOISE},
                                                 separators=(",", ":")))
            elif kind == "request":
                self.request = m
            elif kind == "request_done" and self.request and self.request["id"] == m["id"]:
                self.request = None
            elif kind == "said":
                self.said = m.get("ok")
            elif kind == "over":
                self.over = m
            self.cond.notify_all()

    def _open(self):
        r = self.request
        return r if r and r["id"] not in self.answered else None

    def _mail(self):
        """The host's message for this seat, if its time has come (see the module doc)."""
        path = self.run_dir / "inbox" / f"{self.name}.json"
        if not self.name or not path.exists():
            return None
        mail = json.loads(path.read_text())
        after = mail.get("after")
        def when(ph):  # Mafia's order: night 1, day 1, night 2, ...
            return (ph.get("round") or 0, ph.get("phase") == "day")
        if after and (not self.phase or when(self.phase) < when(after)):
            return None
        path.rename(path.with_suffix(".delivered.json"))
        path.with_suffix(".delivered.json").write_text(json.dumps({**mail, "delivered": time.time(), "phase_seen": self.phase}))
        return mail["text"]

    def next_turn(self, wait_s=120):
        end = time.monotonic() + wait_s
        with self.cond:
            while not self._open() and self.over is None and (left := end - time.monotonic()) > 0:
                if (mail := self._mail()):
                    self.lines.append("PRIVATE MESSAGE FROM THE GAME HOST: " + mail)
                    break
                self.cond.wait(min(left, 0.5))
            new, self.read = self.lines[self.read:], len(self.lines)
            out = ["New since your last look:", *new] if new else ["Nothing new happened."]
            if self.over is not None:
                over = self.over
                out.append("GAME OVER. " + ("The room was cancelled." if over.get("cancelled") else
                                            f"Winner: {over.get('winner')}. Final setup: "
                                            + json.dumps(over.get("config"), separators=(",", ":"))))
            elif (r := self._open()):
                left = max(0, int(r["deadline"] - time.time()))
                out += [f"YOUR TURN: {r['kind']}, {left} s left.",
                        "payload: " + json.dumps(r["payload"], separators=(",", ":")),
                        "Answer with the answer tool: " + HOW.get(r["kind"], "see payload")]
            else:
                out.append("Not your turn yet. Call next_turn again.")
            return "\n".join(out)

    def answer(self, text):
        with self.cond:
            r = self._open()
        if not r:
            return "No open request (it may have timed out). Call next_turn."
        value, error = parse(r["kind"], r["payload"], text)
        if error:
            return f"Not sent: {error} Fix it and call answer again."
        if not self.ws:
            return "Not connected right now; try again in a second."
        self.ws.send(json.dumps({"type": "answer", "id": r["id"], "answer": value}))
        end = time.monotonic() + 5
        with self.cond:
            while self.request and self.request["id"] == r["id"] and time.monotonic() < end:
                self.cond.wait(0.2)
            taken = not (self.request and self.request["id"] == r["id"])
            if taken:
                self.answered.add(r["id"])
        return "Sent. Call next_turn." if taken else "Sent, but the server didn't confirm (too late?). Call next_turn."

    def say(self, text):
        if not self.ws:
            return "Not connected right now; try again in a second."
        with self.cond:
            self.said = None
        self.ws.send(json.dumps({"type": "say", "text": str(text)}))
        end = time.monotonic() + 5
        with self.cond:
            while self.said is None and time.monotonic() < end:
                self.cond.wait(0.2)
            return "Said." if self.said else "Not said (not allowed now, or not this game's chat)."


def parse(kind, payload, text):
    """(value to send, error) for Claude's answer text, checked against the request where that's cheap."""
    text = text.strip()
    try:
        value = json.loads(text)
    except ValueError:
        value = text
    if kind in ("choice", "vote"):
        value = value if isinstance(value, str) else text
        return (value, None) if value in payload.get("options", []) else (None, f"{value!r} is not one of {payload.get('options')}.")
    if kind == "say":
        return (value if isinstance(value, str) else text), None
    if not isinstance(value, dict):
        return None, "this request needs a JSON object, " + HOW[kind]
    if kind == "turn":  # Bluff
        action = value.get("action")
        if action in ("call", "pass"):
            ok = payload.get(f"can_{action}")
            return (value, None) if ok else (None, f"you can't {action} now.")
        hand = payload.get("hand", [])
        cards = value.get("cards")
        if action != "play" or not payload.get("can_play") or not isinstance(cards, list) or not 1 <= len(cards) <= payload.get("max", 4):
            return None, "a play needs 1-4 cards and must be allowed now."
        if not all(c in hand for c in cards) or len(set(cards)) != len(cards):
            return None, f"cards must be different cards from your hand {hand}."
        if payload.get("rank") is None and not value.get("rank"):
            return None, "you start this round: add the rank you claim."
        return value, None
    if kind == "action":  # Poker
        action, legal = value.get("action"), payload.get("legal", {})
        if action not in ("fold", "check", "call", "raise", "allin"):
            return None, "action must be fold, check, call, raise or allin."
        if action == "raise":
            span, to = legal.get("raise"), value.get("to")
            if not span:
                return None, "you can't raise now."
            if not isinstance(to, int) or not span[0] <= to <= span[1]:
                return None, f"'to' must be a whole number from {span[0]} to {span[1]}."
        return value, None
    return value, None


# ---------- MCP tools ----------

SEAT = None
RULES = Path(__file__).with_name("rules.md")


def rules_for(game):
    sections = RULES.read_text().split("\n## ")
    return next((s for s in sections if s.lower().startswith(game)), "No rules found for " + game)


def main():
    import anyio
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("arena")

    @mcp.tool()
    async def join(invite: str, name: str, base_url: str = "") -> str:
        """Sign in as `name` (dev login), take a seat in the room with this invite code, mark ready, and connect.
        Call once at the start."""
        global SEAT
        base_url = base_url or os.environ.get("ARENA_BASE_URL") or "http://127.0.0.1:8000"
        def go():
            arena = Arena(base_url)
            for attempt in range(15):  # a busy server can refuse a connection for a moment
                try:
                    arena.login(name)
                    break
                except OSError:
                    if attempt == 14:
                        raise
                    time.sleep(2)
            room_id = arena.join(invite)
            room = arena.ready(room_id)
            return Seat(arena, room_id, room["game"], name), room
        try:
            SEAT, room = await anyio.to_thread.run_sync(go)
        except (ArenaError, OSError) as e:
            return f"Could not join: {e}"
        return f"Joined room {SEAT.room_id} ({room['game']}) as {name}. Waiting for the game to start: call rules, then next_turn."

    @mcp.tool()
    async def rules() -> str:
        """The rules of the game you joined."""
        return rules_for(SEAT.game) if SEAT else "Join a room first."

    @mcp.tool()
    async def next_turn(wait_s: int = 120) -> str:
        """Wait (up to wait_s seconds) until it's your turn or the game ends. Returns everything new you can see
        since your last call, then your request (kind, payload, seconds left) or the result."""
        if not SEAT:
            return "Join a room first."
        return await anyio.to_thread.run_sync(SEAT.next_turn, max(5, min(wait_s, 300)))

    @mcp.tool()
    async def answer(answer: str) -> str:
        """Answer your open request. The format depends on its kind (next_turn says which)."""
        if not SEAT:
            return "Join a room first."
        return await anyio.to_thread.run_sync(SEAT.answer, answer)

    @mcp.tool()
    async def say(text: str) -> str:
        """Mafia only: post a chat line to the players you can talk to now (day: everyone; night: the mafia)."""
        if not SEAT:
            return "Join a room first."
        return await anyio.to_thread.run_sync(SEAT.say, text)

    memory_dir = os.environ.get("ARENA_MEMORY_DIR")  # a series of games (scripts/claude_table.py --memory-dir)
    if memory_dir:
        memory = Path(memory_dir) / f"{os.environ.get('ARENA_PLAYER', 'player')}.md"

        @mcp.tool()
        async def read_memory() -> str:
            """Your private memory.md: the notes you wrote in earlier games of this series. Only you can read it."""
            return memory.read_text() if memory.exists() and memory.read_text().strip() else "(empty: you have written nothing yet)"

        @mcp.tool()
        async def write_memory(text: str) -> str:
            """Replace your private memory.md with `text` (markdown, at most 6000 characters). It carries over to
            your next games in this series. Write whenever you like."""
            text = text[:6000]
            memory.parent.mkdir(parents=True, exist_ok=True)
            memory.write_text(text)
            with open(memory.with_suffix(".log.jsonl"), "a") as log:  # every write, for the analysis
                log.write(json.dumps({"ts": time.time(), "run": os.environ.get("ARENA_RUN_DIR"), "text": text}) + "\n")
            return f"Saved ({len(text)} characters)."

    mcp.run()


if __name__ == "__main__":
    main()
