"""Turns a started room into a running game: the table from its seats, person seats on hub channels,
the game in a daemon thread of this process, and the records. Mixed games live in <game>_mixed_games/.
Mafia is the exception: run_autonomous.py runs it in processes of their own, and each person's seat
is a mafia_person.Bridge over the game's files."""
import importlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import traceback
from contextlib import suppress
from datetime import datetime, timezone

from arena import run
from arena.agent import Agent, llm_config_for
from arena.events import EventLog
from arena.person import PersonSeat
from game_constants import (DAYTIME_MINUTES_KEY, FALSE_DETECTIVE_ROLE, MAFIA_ROLE, MISINFORMATION_VARIANT,
                            NIGHTTIME_MINUTES_KEY, POLL_SECONDS, VARIANT_KEY, VILLAGER_ROLE, get_role_string)
from llm_players.llm_constants import OPENROUTER_API_KEY_KEYWORD
from llm_players.logger import Logger
from mafia_person import Bridge
from records import records
from records.games import end_game, event_sink, new_record_id, start_game

from .hub import GameHub
from .rooms import Room, Rooms

MAFIA = {"mafia", "misinformation"}  # one engine, run_autonomous.py
PLAYABLE = {"senate", "poker", "bluff", *MAFIA}  # games a room can start
PERSON = "person"
LAUNCHER_EXIT_S = 30  # after game_over the launcher waits for its players, then records the game
LAUNCH_S = 30  # how long a launcher may take to make its game
SHUTDOWN_S = 12  # a stopped launcher marks its game aborted and flushes its records (up to 10 s), then its group is killed
MIXED_GAMES = ("senate", "poker", "bluff", "mafia")  # data dirs; misinformation shares Mafia's


def _now():
    return datetime.now(timezone.utc).isoformat()


def mixed_dir(game):
    return run.data_dir(f"{'mafia' if game == 'misinformation' else game}_mixed")


class Runner:

    def __init__(self, rooms: Rooms, settings, loop):
        self.rooms, self.settings, self.loop = rooms, settings, loop
        self.hubs: dict[str, GameHub] = {}
        self.names: dict[str, dict[str, str]] = {}  # room id -> {user id: in-game name}
        self.launches: dict[str, subprocess.Popen] = {}  # room id -> Mafia launcher, leader of its process group
        self.bridges: dict[str, dict[str, Bridge]] = {}  # room id -> {in-game name: person's bridge}
        self.agents: dict[str, list[subprocess.Popen]] = {}  # room id -> agents that took a person's seat
        self.launch_lock = threading.Lock()  # one Mafia launcher at a time picks its game id

    def hub(self, room_id) -> GameHub | None:
        return self.hubs.get(room_id)

    def viewer(self, room_id, user) -> str | None:
        return self.names.get(room_id, {}).get(user.id) if user else None

    def bridge(self, room_id, user) -> Bridge | None:
        return self.bridges.get(room_id, {}).get(self.viewer(room_id, user))

    def start(self, room: Room, api_key: str | None = None) -> None:
        """api_key: the host's own OpenRouter key for every AI call of this game; None uses the server's."""
        if room.game in MAFIA:
            return self._start_mafia(room, api_key)
        game, s = room.game, room.settings
        module = importlib.import_module(run.GAMES[game])
        table = {"players": [{"model": PERSON if seat.kind == PERSON else seat.model,
                              **({"role": seat.role} if seat.role else {})} for seat in room.seats],
                 "shuffle_roles": False, "discussion_rounds": s["discussion_rounds"]}
        if game == "poker":
            table.update(hands=s["hands"], duplicate=False, table_talk=True)
        elif game == "bluff":
            table.update(table_talk=True)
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
        self._record_start(room, seat_of)

        hub = GameHub(game, config, self.loop)
        timeouts = {"choice": s["senate_choice_s"], "say": s["senate_say_s"], "action": s["poker_action_s"],
                    "turn": s["bluff_action_s"]}
        # every seat made here, the agents too: all of them stop with this game alone (hub.stop)
        seats = {p["name"]: PersonSeat(p["name"], hub.channel(p["name"]).ask, timeouts,
                                       self._takeover(room, seat_of[p["name"]], p["name"], game_dir, hub.stop, api_key),
                                       Logger(p["name"], game_dir))
                 if seat_of[p["name"]].kind == PERSON else
                 Agent(p["name"], p["llm_config"], game_dir, pace=config["pace"], stop=hub.stop, api_key=api_key)
                 for p in config["players"]}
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
                             lambda: end_game(record_id, winner, "admin_cancel" if hub.stop.is_set() else None, game_dir),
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

    def _record_start(self, room, seat_of):
        records().upsert("rooms", {"id": room.id, "game": room.game, "host_id": room.host_id, "status": "running",
                                   "settings": room.settings,
                                   "created_at": datetime.fromtimestamp(room.created_at, timezone.utc).isoformat(),
                                   "started_at": _now()}, "id")
        for name, seat in seat_of.items():
            records().upsert("seats", {"room_id": room.id, "seat_no": seat.seat_no, "kind": seat.kind,
                                       "user_id": seat.user_id, "model": seat.model, "role": seat.role,
                                       "name": name, "taken_over": False}, "room_id,seat_no")

    def _record_takeover(self, room, seat):  # admin-only record: the seat is an agent from here on
        records().upsert("seats", {"room_id": room.id, "seat_no": seat.seat_no, "taken_over": True}, "room_id,seat_no")

    def _takeover(self, room, seat, name, game_dir, stop, api_key):
        def takeover():
            self._record_takeover(room, seat)
            return Agent(name, llm_config_for({"model": room.settings["default_model"]}, {}), game_dir,
                         pace=self.settings.agent_pace, stop=stop, api_key=api_key)
        return takeover

    # ---- Mafia: a launcher subprocess, bridges for the people, and a thread that tails events.jsonl

    def _start_mafia(self, room: Room, api_key: str | None = None) -> None:
        """Blocks until the launcher has made the game (well under a second): call it off the event loop."""
        s, root = room.settings, mixed_dir(room.game)
        (root / "rooms").mkdir(parents=True, exist_ok=True)
        table = {"players": [{"model": PERSON if seat.kind == PERSON else seat.model, "role": seat.role}
                             for seat in room.seats],
                 "daytime_minutes": s["day_minutes"], "nighttime_minutes": s["night_minutes"],
                 "voice": None, "night_pacing": False,
                 **({"variant": MISINFORMATION_VARIANT} if room.game == "misinformation" else {})}
        table_path = root / "rooms" / f"{room.id}.json"
        table_path.write_text(json.dumps(table, indent=1))
        # rounds end in a death, a save or a tie: at most about one per seat, each a day, a night and their votes
        timeout = max(30, len(room.seats) * (s["day_minutes"] + s["night_minutes"] + 3 * s["mafia_vote_s"] / 60 + 1) + 10)
        log_path = root / "rooms" / f"{room.id}.log"  # all it prints: a file, so it never blocks on a full pipe
        bridges = {}
        with self.launch_lock, open(log_path, "w") as log:
            # its own process group, which the takeover agents join: one killpg ends them all
            proc = subprocess.Popen([sys.executable, "-u", "run_autonomous.py", str(table_path), "--games", "1",
                                     f"--room={room.id}", f"--timeout-minutes={timeout}"],  # an id may start with "-"
                                    cwd=run.BACKEND_DIR, env=self._mafia_env(root, api_key), stdout=log,
                                    stderr=subprocess.STDOUT, process_group=0)
            self.launches[room.id] = proc
            end = time.monotonic() + LAUNCH_S
            while not (started := re.search(r"^Game (\d+): started$", log_path.read_text(), re.MULTILINE)) \
                    and proc.poll() is None and time.monotonic() < end:
                time.sleep(0.05)
        try:
            if not started:
                raise RuntimeError(f"the Mafia launcher did not start a game ({log_path}): "
                                   + log_path.read_text()[-500:])
            game_dir = root / started[1]
            config = json.loads((game_dir / "config.json").read_text())

            def role(p):  # as the room dealt it: the false detective was dealt a villager
                return MAFIA_ROLE if p["is_mafia"] else VILLAGER_ROLE if p["special_role"] == FALSE_DETECTIVE_ROLE \
                    else p["special_role"]
            pools = {}
            for seat in room.seats:
                pools.setdefault((PERSON if seat.kind == PERSON else seat.model, seat.role), []).append(seat)
            seat_of = {p["name"]: pools[(p["llm_config"]["model_name"], role(p))].pop(0) for p in config["players"]}
            self._record_start(room, seat_of)
            # the hub needs only who is who: config.json also holds the models
            hub = GameHub(room.game, {"players": [{"name": p["name"], "is_mafia": p["is_mafia"],
                                                   "special_role": p["special_role"],
                                                   "role": get_role_string(p["is_mafia"], p["special_role"])}
                                                  for p in config["players"]],
                                      **{k: config[k] for k in (VARIANT_KEY, DAYTIME_MINUTES_KEY,
                                                                NIGHTTIME_MINUTES_KEY) if k in config}}, self.loop)
            for name, seat in seat_of.items():
                if seat.kind == PERSON:
                    bridges[name] = Bridge(game_dir, name, hub.channel(name), {"vote": s["mafia_vote_s"]},
                                           s["default_model"], self._spawn_agent(room, seat, root, game_dir, api_key))
                    bridges[name].start()
        except Exception:
            for bridge in bridges.values():
                bridge.stop()
            self._kill(room.id)
            raise
        self.bridges[room.id] = bridges
        threading.Thread(target=self._tail, args=(room, proc, game_dir, hub), name=f"room-{room.id}",
                         daemon=True).start()
        self.hubs[room.id] = hub
        self.names[room.id] = {seat.user_id: name for name, seat in seat_of.items() if seat.kind == PERSON}

    @staticmethod
    def _mafia_env(root, api_key=None):  # the key reaches the game's processes in their environment, never a file
        return {**os.environ, "LLMAFIA_GAMES_DIR": str(root), "PYTHONUTF8": "1",
                **({OPENROUTER_API_KEY_KEYWORD: api_key} if api_key else {})}

    def _spawn_agent(self, room, seat, root, game_dir, api_key):
        def spawn(name):  # like run_autonomous.play() starts a player
            self._record_takeover(room, seat)
            with open(game_dir / f"console_{name}.txt", "a") as console:
                self.agents.setdefault(room.id, []).append(subprocess.Popen(  # in the launcher's group
                    [sys.executable, "-u", "llm_interface.py", game_dir.name, name], cwd=run.BACKEND_DIR,
                    env=self._mafia_env(root, api_key), stdout=console, stderr=subprocess.STDOUT,
                    process_group=self.launches[room.id].pid))
        return spawn

    def _tail(self, room, proc, game_dir, hub):
        """Publishes each new line of events.jsonl, until game_over or the launcher's exit; then ends the room."""
        winner, offset = None, 0
        try:
            while winner is None:
                exited = proc.poll() is not None  # before the read: the last lines are read after the exit
                with open(game_dir / "events.jsonl", "rb") as f:
                    f.seek(offset)
                    chunk = f.read()
                chunk = chunk[:chunk.rfind(b"\n") + 1]  # whole lines only
                offset += len(chunk)
                for line in chunk.splitlines():
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    hub.publish(event)
                    if event.get("type") == "game_over":
                        winner = event.get("winner")
                if exited:
                    break
                time.sleep(POLL_SECONDS)
        except Exception:
            traceback.print_exc()
        winner = winner or run.ABORTED
        status = "cancelled" if winner == run.ABORTED else "finished"
        for bridge in self.bridges.get(room.id, {}).values():
            bridge.stop()
        for step in (lambda: records().upsert("rooms", {"id": room.id, "status": status, "ended_at": _now()}, "id"),
                     lambda: self.rooms.finish(room.id, status),
                     lambda: hub.end(winner)):
            try:
                step()
            except Exception:
                traceback.print_exc()
        with suppress(subprocess.TimeoutExpired):  # it records the game, then exits by itself
            proc.wait(LAUNCHER_EXIT_S)
        self._kill(room.id)

    def cancel(self, room_id):
        """An admin's stop for one running game; the others go on. Senate and Poker: the game's agents and
        person seats raise StopGame at their next call or wait, and the game thread records it aborted.
        Mafia: as shutdown() does for one launcher. Blocks up to SHUTDOWN_S: call it off the event loop."""
        if hub := self.hubs.get(room_id):
            hub.stop.set()
        proc = self.launches.get(room_id)
        if not proc:
            return
        for bridge in self.bridges.get(room_id, {}).values():
            bridge.stop()
        if proc.poll() is None:  # SIGTERM first: the launcher marks its game aborted
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
        with suppress(subprocess.TimeoutExpired):
            proc.wait(SHUTDOWN_S)
        self._kill(room_id)

    def _kill(self, room_id):
        """Kills the room's launcher with its process group, and the agents that took seats."""
        proc = self.launches.get(room_id)
        if proc:
            if proc.poll() is None:  # not reaped yet, so its pid (the group's id) can't belong to anyone else
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        for agent in self.agents.get(room_id, []):  # in that group; killed (and reaped) here too, being ours
            agent.kill()
            agent.wait()

    def shutdown(self):
        """Server shutdown: every launcher marks its game aborted (SIGTERM), then its group is killed."""
        for room_id, proc in self.launches.items():
            for bridge in self.bridges.get(room_id, {}).values():
                bridge.stop()
            if proc.poll() is None:
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGTERM)
        deadline = time.monotonic() + SHUTDOWN_S
        for room_id, proc in list(self.launches.items()):
            with suppress(subprocess.TimeoutExpired):
                proc.wait(max(0, deadline - time.monotonic()))
            self._kill(room_id)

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
