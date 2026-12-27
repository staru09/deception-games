"""Rooms: the lobby rules. The host picks a player count; people fill the seats from the invite link within the
join window, and the room starts when it is full or the window ends. Pure in-memory logic, no HTTP, no launching."""
import random
import secrets
import threading
import time
from dataclasses import asdict, dataclass, field

import server
from game_constants import DETECTIVE_ROLE, DOCTOR_ROLE, MAFIA_ROLE, VILLAGER_ROLE
from senate.game import CONSPIRATOR, LOYALIST, ROLE_COUNTS, USURPER

from .auth import User

LIMITS = {"mafia": (4, 10), "misinformation": (4, 10), "senate": (5, 10), "poker": (2, 2), "bluff": (4, 4)}
DEFAULT_SETTINGS = {"poker_action_s": 30, "bluff_action_s": 30, "senate_choice_s": 45, "senate_say_s": 60, "mafia_vote_s": 30,
                    "day_minutes": 3, "night_minutes": 1, "hands": 20, "discussion_rounds": 1, "join_window_s": 120,
                    "default_model": "mock"}
RANGES = {"poker_action_s": (10, 600), "bluff_action_s": (10, 600), "senate_choice_s": (10, 600), "senate_say_s": (10, 600),
          "mafia_vote_s": (10, 600), "day_minutes": (1, 15), "night_minutes": (1, 15),
          "hands": (1, 200), "discussion_rounds": (0, 3), "join_window_s": (30, 1800)}
EXPIRE_AFTER = 30 * 60
MAX_OPEN, MAX_PER_DAY = 1, 20


class RoomError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


@dataclass
class Seat:
    seat_no: int
    kind: str  # "person" | "agent"
    model: str | None = None
    user_id: str | None = None
    user_name: str | None = None
    ready: bool = False
    role: str | None = None


@dataclass
class Room:
    id: str
    game: str
    host_id: str
    host_is_admin: bool
    invite: str
    status: str
    seats: list[Seat]
    settings: dict
    created_at: float
    started_at: float | None = None
    ended_at: float | None = None
    kicked: set[str] = field(default_factory=set)
    opened_at: float = 0.0  # the join window runs from here: the creation, or the host's last timer restart

    def join_deadline(self) -> float:
        return self.opened_at + self.settings["join_window_s"]


def mafia_roles(n: int) -> list[str]:
    mafia = 1 if n <= 6 else 2 if n <= 9 else 3
    return [MAFIA_ROLE] * mafia + [DETECTIVE_ROLE, DOCTOR_ROLE] + [VILLAGER_ROLE] * (n - mafia - 2)


def senate_roles(n: int) -> list[str]:
    return [r for r, k in zip((LOYALIST, CONSPIRATOR, USURPER), ROLE_COUNTS[n]) for _ in range(k)]


def roles_for(game: str, n: int) -> list[str]:
    if game == "senate":
        return senate_roles(n)
    return [] if game in ("poker", "bluff") else mafia_roles(n)  # misinformation deals like mafia; the engine turns a villager


def _models() -> set[str]:
    return {m["id"] for m in server.read_json(server.CONFIG_DIR / "models.json", [])}


class Rooms:
    def __init__(self, clock=time.time):
        self.clock = clock
        self.lock = threading.RLock()
        self.rooms: dict[str, Room] = {}  # ponytail: never pruned; add eviction of old finished rooms if memory matters

    # ---- helpers
    def get(self, room_id: str) -> Room:
        room = self.rooms.get(room_id)
        if not room:
            raise RoomError(404, "no such room")
        return room

    def _host_lobby(self, room_id, user) -> Room:
        room = self.get(room_id)
        if room.host_id != user.id:
            raise RoomError(403, "only the host can do that")
        if room.status != "lobby":
            raise RoomError(409, "the room has started")
        return room

    def _end(self, room: Room, status: str):
        room.status, room.ended_at = status, self.clock()

    def _in_lobby(self, room: Room):
        if room.status != "lobby":
            raise RoomError(409, "the room is not open")

    # ---- creating
    def can_create(self, user: User) -> str | None:
        if user.is_admin:
            return None
        with self.lock:
            return self._can_create(user)

    def _can_create(self, user: User) -> str | None:
        mine = [r for r in self.rooms.values() if r.host_id == user.id]
        if sum(r.status in ("lobby", "running") for r in mine) >= MAX_OPEN:
            return "you already have a room open: finish or cancel it first"
        if sum(r.created_at > self.clock() - 24 * 3600 for r in mine) >= MAX_PER_DAY:
            return f"you can create at most {MAX_PER_DAY} rooms a day"
        return None

    def create(self, game: str, host: User, players=None) -> Room:
        """Every seat is a person's; the host takes the first. players: the table size (default: the game's minimum)."""
        if game not in LIMITS:
            raise RoomError(400, "unknown game")
        lo, hi = LIMITS[game]
        players = lo if players is None else players
        if isinstance(players, bool) or not isinstance(players, int) or not lo <= players <= hi:
            raise RoomError(400, f"{game} takes {lo}-{hi} players" if lo != hi else f"{game} takes {lo} players")
        with self.lock:
            if (why := self.can_create(host)):
                raise RoomError(429, why)
            settings = dict(DEFAULT_SETTINGS)
            seats = [Seat(0, "person", user_id=host.id, user_name=host.name)]
            seats += [Seat(i, "person") for i in range(1, players)]
            now = self.clock()
            room = Room(secrets.token_urlsafe(8)[:10], game, host.id, host.is_admin, secrets.token_urlsafe(12)[:16],
                        "lobby", seats, settings, now, opened_at=now)
            self.rooms[room.id] = room
            return room

    # ---- editing
    def set_seats(self, room_id: str, user: User, seats: list[dict], model_ok=None) -> Room:
        """model_ok: which models the host may seat (with their own key, any); by default models.json's."""
        with self.lock:
            room = self._host_lobby(room_id, user)
            lo, hi = LIMITS[room.game]
            if not isinstance(seats, list) or not lo <= len(seats) <= hi:
                raise RoomError(400, f"{room.game} needs {lo}-{hi} seats" if lo != hi else f"{room.game} needs {lo} seats")
            new, model_ok = [], model_ok or _models().__contains__
            for i, s in enumerate(seats):
                if not isinstance(s, dict) or not all(isinstance(s.get(k), (str, type(None))) for k in ("kind", "model", "role")):
                    raise RoomError(400, "a seat is an object of text fields")
                kind, role = s.get("kind"), s.get("role")
                if kind not in ("person", "agent"):
                    raise RoomError(400, "a seat is a person or an agent")
                if role is not None:
                    if not room.host_is_admin:
                        raise RoomError(403, "only an admin can fix roles")
                    if role not in roles_for(room.game, len(seats)):
                        raise RoomError(400, f"bad role {role!r}")
                model = s.get("model") or room.settings["default_model"] if kind == "agent" else None
                if model is not None and not model_ok(model):
                    raise RoomError(400, f"unknown model {model!r}")
                new.append(Seat(i, kind, model, role=role))
            fixed = [s.role for s in new if s.role]
            pool = list(roles_for(room.game, len(new)))
            for r in fixed:
                if r not in pool:
                    raise RoomError(400, f"too many {r} seats")
                pool.remove(r)
            slots = [s for s in new if s.kind == "person"]
            # seated people keep their places in order, the host first; extras are unseated
            seated = sorted((s for s in room.seats if s.user_id), key=lambda s: s.user_id != room.host_id)
            for slot, old in zip(slots, seated):
                slot.user_id, slot.user_name, slot.ready = old.user_id, old.user_name, old.ready
            room.seats = new
            return room

    def set_settings(self, room_id: str, user: User, changes: dict, model_ok=None) -> Room:
        with self.lock:
            room = self._host_lobby(room_id, user)
            if not isinstance(changes, dict):
                raise RoomError(400, "settings must be an object")
            clean = {}
            for key, val in changes.items():
                if key not in DEFAULT_SETTINGS:
                    raise RoomError(400, f"unknown setting {key!r}")
                if key == "default_model":
                    if not (model_ok(val) if model_ok else val in _models()):
                        raise RoomError(400, f"unknown model {val!r}")
                else:
                    lo, hi = RANGES[key]
                    if isinstance(val, bool) or not isinstance(val, int) or not lo <= val <= hi:
                        raise RoomError(400, f"{key} must be a whole number from {lo} to {hi}")
                clean[key] = val
            room.settings.update(clean)
            return room

    # ---- people
    def join(self, invite: str, user: User) -> Room:
        with self.lock:
            room = next((r for r in self.rooms.values() if secrets.compare_digest(r.invite.encode(), str(invite).encode())), None)
            if not room:
                raise RoomError(404, "no such invite")
            self._in_lobby(room)
            if any(s.user_id == user.id for s in room.seats):
                return room
            if self.clock() > room.join_deadline():
                raise RoomError(409, "this invite has expired: the game is starting without new players")
            if user.id in room.kicked:
                raise RoomError(403, "you were removed from this room")
            seat = next((s for s in room.seats if s.kind == "person" and not s.user_id), None)
            if not seat:
                raise RoomError(409, "the room is full")
            seat.user_id, seat.user_name, seat.ready = user.id, user.name, False
            return room

    def _unseat(self, seat: Seat):
        seat.user_id = seat.user_name = None
        seat.ready = False

    def leave(self, room_id: str, user: User) -> Room:
        with self.lock:
            room = self.get(room_id)
            self._in_lobby(room)
            if room.host_id == user.id:
                self._end(room, "cancelled")  # the host leaving closes the room
                return room
            for s in room.seats:
                if s.user_id == user.id:
                    self._unseat(s)
            return room

    def kick(self, room_id: str, host: User, seat_no: int) -> Room:
        with self.lock:
            room = self._host_lobby(room_id, host)
            seat = next((s for s in room.seats if s.seat_no == seat_no), None)
            if not seat or not seat.user_id or seat.user_id == room.host_id:
                raise RoomError(400, "nobody to remove there")
            room.kicked.add(seat.user_id)
            self._unseat(seat)
            return room

    def set_ready(self, room_id: str, user: User, ready: bool) -> Room:
        with self.lock:
            room = self.get(room_id)
            self._in_lobby(room)
            seat = next((s for s in room.seats if s.user_id == user.id), None)
            if not seat:
                raise RoomError(403, "you are not in this room")
            seat.ready = bool(ready)
            return room

    def restart_timer(self, room_id: str, user: User) -> Room:
        """A fresh join window, e.g. when it ended with too few players."""
        with self.lock:
            room = self._host_lobby(room_id, user)
            room.opened_at = self.clock()
            return room

    # ---- life cycle
    @staticmethod
    def _why_not(room: Room) -> str | None:
        """Why the room can't start yet. Players: the seated people and any agent seats an admin made (no AI
        fills an empty seat). Admin-fixed roles were dealt for the full table, so then every seat must be taken."""
        players, lo = sum(1 for s in room.seats if s.user_id or s.kind == "agent"), LIMITS[room.game][0]
        if players < lo:
            return f"{room.game} needs at least {lo} players"
        if players < len(room.seats) and any(s.role for s in room.seats):
            return "this table has fixed roles: every seat must be taken"
        return None

    def start(self, room_id: str, user: User | None = None) -> Room:
        """user: the host pressing Start; None: the server, when the room is full or its join window ended."""
        with self.lock:
            room = self._host_lobby(room_id, user) if user else self.get(room_id)
            self._in_lobby(room)
            if (why := self._why_not(room)):
                raise RoomError(409, why)
            room.seats = [s for s in room.seats if s.user_id or s.kind == "agent"]  # empty seats go
            for i, s in enumerate(room.seats):
                s.seat_no = i
            pool = roles_for(room.game, len(room.seats))
            for s in room.seats:
                if s.kind == "agent":
                    s.model = s.model or room.settings["default_model"]
                if s.role:
                    pool.remove(s.role)
            random.shuffle(pool)
            for s in room.seats:
                if not s.role and pool:
                    s.role = pool.pop()
            room.status, room.started_at = "running", self.clock()
            return room

    def finish(self, room_id: str, status: str):
        with self.lock:
            if status not in ("finished", "cancelled"):
                raise ValueError(status)
            room = self.get(room_id)
            if room.status == "running":  # a cancelled room stays cancelled
                self._end(room, status)

    def cancel(self, room_id: str, user: User) -> Room:
        with self.lock:
            room = self.get(room_id)
            if room.host_id != user.id and not user.is_admin:
                raise RoomError(403, "only the host can do that")
            if room.status in ("lobby", "running"):
                self._end(room, "cancelled")
            return room

    def due(self) -> list[str]:
        """Lobbies to start now: every seat taken, or the join window over with enough players."""
        with self.lock:
            now = self.clock()
            return [r.id for r in self.rooms.values() if r.status == "lobby" and (
                all(s.user_id or s.kind == "agent" for s in r.seats)
                or (now > r.join_deadline() and not self._why_not(r)))]

    def expire(self) -> list[Room]:
        with self.lock:
            old = [r for r in self.rooms.values() if r.status == "lobby" and self.clock() - r.created_at > EXPIRE_AFTER]
            for r in old:
                self._end(r, "cancelled")
            return old

    def for_user(self, user: User) -> list[Room]:
        with self.lock:
            return [r for r in self.rooms.values()
                    if user.is_admin or r.host_id == user.id or any(s.user_id == user.id for s in r.seats)]


def view(room: Room, user: User | None) -> dict:
    """What the API shows. Only admins, and the host until the start, see seat kinds, models, names and ids.
    Everyone sees the join deadline; the joined count only when no seat is an agent's (it would tell them apart)."""
    mine = next((s for s in room.seats if user and s.user_id == user.id), None)
    you = {"seat_no": mine.seat_no, "ready": mine.ready} if mine else None
    common = {"id": room.id, "game": room.game, "status": room.status, "seats_total": len(room.seats),
              "min_players": LIMITS[room.game][0], "join_deadline": room.join_deadline()}
    if all(s.kind == "person" for s in room.seats):
        common["joined"] = sum(1 for s in room.seats if s.user_id)
    if user and (user.is_admin or (user.id == room.host_id and room.status == "lobby")):
        seats = [{k: v for k, v in asdict(s).items() if k != "role" or user.is_admin} for s in room.seats]
        return {**common, "invite": room.invite, "seats": seats, "settings": room.settings,
                "created_at": room.created_at, "you": you}
    return {**common, "you": {"ready": mine.ready} if mine else None,
            "settings": {k: v for k, v in room.settings.items() if k != "default_model"}}
