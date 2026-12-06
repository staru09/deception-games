"""Turns a started room into a running game: the table from its seats, person seats on hub channels,
the game in a daemon thread of this process, and the records. Mixed games live in <game>_mixed_games/."""
import importlib
import json
import sys
import threading
import traceback
from datetime import datetime, timezone

from arena import run
from arena.agent import Agent, llm_config_for
from arena.events import EventLog
from arena.person import PersonSeat
from llm_players.logger import Logger
from records import records
from records.games import end_game, event_sink, new_record_id, start_game

from .hub import GameHub
from .rooms import Room, Rooms

PLAYABLE = {"senate", "poker"}  # games a room can start; Mafia (task 14) joins later
PERSON = "person"
MIXED_GAMES = ("senate", "poker", "mafia")  # data dirs; misinformation shares Mafia's


def _now():
    return datetime.now(timezone.utc).isoformat()


def mixed_dir(game):
    return run.data_dir(f"{'mafia' if game == 'misinformation' else game}_mixed")


class Runner:

    def __init__(self, rooms: Rooms, settings, loop):
        self.rooms, self.settings, self.loop = rooms, settings, loop
        self.hubs: dict[str, GameHub] = {}
        self.names: dict[str, dict[str, str]] = {}  # room id -> {user id: in-game name}

    def hub(self, room_id) -> GameHub | None:
        return self.hubs.get(room_id)

    def viewer(self, room_id, user) -> str | None:
        return self.names.get(room_id, {}).get(user.id) if user else None

    def start(self, room: Room) -> None:
        game, s = room.game, room.settings
        module = importlib.import_module(run.GAMES[game])
        table = {"players": [{"model": PERSON if seat.kind == PERSON else seat.model,
                              **({"role": seat.role} if seat.role else {})} for seat in room.seats],
                 "shuffle_roles": False, "discussion_rounds": s["discussion_rounds"]}
        if game == "poker":
            table.update(hands=s["hands"], duplicate=False, table_talk=True)
        config = module.make_configs(table, 1)[0]
        config["pace"] = self.settings.agent_pace
        # which room seat each in-game name is: any seat of the same kind, model and role will do
        pools = {}
        for seat in room.seats:
            pools.setdefault((PERSON if seat.kind == PERSON else seat.model, seat.role), []).append(seat)
        seat_of = {p["name"]: pools[(p["model"], p.get("role"))].pop(0) for p in config["players"]}

        root = mixed_dir(game)
        root.mkdir(parents=True, exist_ok=True)
        record_id = new_record_id()
        game_id, game_dir = run.create_game(game, root, config, None, {"room": room.id, "record_id": record_id})
        start_game(game, "mixed", game_dir, config, room_id=room.id, record_id=record_id)
        records().upsert("rooms", {"id": room.id, "game": game, "host_id": room.host_id, "status": "running",
                                   "settings": room.settings,
                                   "created_at": datetime.fromtimestamp(room.created_at, timezone.utc).isoformat(),
                                   "started_at": _now()}, "id")
        for name, seat in seat_of.items():
            records().upsert("seats", {"room_id": room.id, "seat_no": seat.seat_no, "kind": seat.kind,
                                       "user_id": seat.user_id, "model": seat.model, "role": seat.role,
                                       "name": name, "taken_over": False}, "room_id,seat_no")

        hub = GameHub(game, config, self.loop)
        timeouts = {"choice": s["senate_choice_s"], "say": s["senate_say_s"], "action": s["poker_action_s"]}
        seats = {name: PersonSeat(name, hub.channel(name).ask, timeouts, self._takeover(room, seat, name, game_dir),
                                  Logger(name, game_dir))
                 for name, seat in seat_of.items() if seat.kind == PERSON}
        record = event_sink(record_id)

        def sink(event):  # neither may block: the hub posts to the loop, records queue for a thread
            hub.publish(event)
            record(event)
        log = EventLog(game_dir / "events.jsonl", sink=sink)

        def play():
            winner = run.ABORTED
            try:
                winner = module.play(config, game_dir, log, seats=seats)
            except Exception:
                with open(game_dir / "console.txt", "a") as f:
                    f.write(traceback.format_exc())
            finally:  # each step runs even if one before it fails: players must always get "over"
                status = "cancelled" if winner == run.ABORTED else "finished"
                for step in (lambda: run.finish_game(root, game_id, winner),
                             lambda: end_game(record_id, winner, None, game_dir),
                             lambda: records().upsert("rooms", {"id": room.id, "status": status, "ended_at": _now()}, "id"),
                             lambda: self.rooms.finish(room.id, status),  # before "over": a player who reads it sees the room ended
                             lambda: hub.end(winner)):
                    try:
                        step()
                    except Exception:
                        traceback.print_exc()

        threading.Thread(target=play, name=f"room-{room.id}", daemon=True).start()
        # registered last, on the loop: a socket never finds a hub whose game did not start, and misses no event
        self.hubs[room.id] = hub
        self.names[room.id] = {seat.user_id: name for name, seat in seat_of.items() if seat.kind == PERSON}

    def _takeover(self, room, seat, name, game_dir):
        def takeover():  # admin-only record: the seat is an agent from here on
            records().upsert("seats", {"room_id": room.id, "seat_no": seat.seat_no, "taken_over": True},
                             "room_id,seat_no")
            return Agent(name, llm_config_for({"model": room.settings["default_model"]}, {}), game_dir,
                         pace=self.settings.agent_pace)
        return takeover

    def on_startup(self):
        """Games left running by a server that stopped can never end: mark them aborted, here and in Supabase."""
        for game in MIXED_GAMES:
            root = mixed_dir(game)
            index = root / "index.json"
            try:
                for entry in json.loads(index.read_text()) if index.exists() else []:
                    if entry.get("winner") is not None:
                        continue
                    run.finish_game(root, entry["id"], run.ABORTED)
                    if entry.get("record_id"):
                        end_game(entry["record_id"], run.ABORTED, "server_restart", root / entry["id"])
                    if entry.get("room"):
                        records().upsert("rooms", {"id": entry["room"], "status": "cancelled", "ended_at": _now()}, "id")
            except Exception:  # a broken index must not keep the server from starting
                print(f"runner: could not mark the unfinished games in {index} aborted", file=sys.stderr)
                traceback.print_exc()
