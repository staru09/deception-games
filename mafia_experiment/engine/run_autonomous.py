"""Plays one Mafia game for a room of the web server (server.py): every seat is "person" (a Claude Code
player, through mafia_person.Bridge) or "mock" (offline random moves).

    python run_autonomous.py <table.json> --room <room id> --timeout-minutes 60

The table: {"daytime_minutes": 3, "nighttime_minutes": 1, "players": [{"role": "mafia", "model": "person"}, ...]}.
Seats are shuffled and get random code names. The game is written to $LLMAFIA_GAMES_DIR/<id>/ (events.jsonl,
the chats, config.json); mafia_main.py runs it and llm_interface.py runs any seat that is not a person's
(a mock, or an agent that took over a person's seat after three missed votes).
"""
import os
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent
# has to be set before game_constants is imported, here and in the processes of the game
os.environ.setdefault("LLMAFIA_GAMES_DIR", "./autonomous_games")

import argparse
import atexit
import json
import random
import signal
import subprocess
import sys
import time

from game_constants import DIRS_PREFIX, WHO_WINS_FILE, MAFIA_WINS_MESSAGE, GAME_CONFIG_FILE, \
    PLAYERS_KEY_IN_CONFIG, DAYTIME_MINUTES_KEY, NIGHTTIME_MINUTES_KEY, DEFAULT_DAYTIME_MINUTES, \
    DEFAULT_NIGHTTIME_MINUTES, OPTIONAL_CODE_NAMES, MAFIA_ROLE, MODERATOR_MODEL_KEY, NIGHT_FIRST_KEY, \
    NIGHT_PACING_KEY, VARIANT_KEY, MISINFORMATION_VARIANT, FALSE_DETECTIVE_ROLE, VILLAGER_ROLE
from llm_players.llm_constants import LLM_CONFIG_KEY, MODEL_NAME_KEY, USE_OPENROUTER_KEY, \
    USE_MOCK_KEY, MOCK_MODEL_NAME, PASS_TURN_TOKEN_KEY, USE_TURN_TOKEN_KEY, \
    DEFAULT_PASS_TURN_TOKEN, DEFAULT_USE_TURN_TOKEN, ASYNC_TYPE_KEY, SCHEDULE_THEN_GENERATE_TYPE, \
    WORDS_PER_SECOND_WAITING_KEY, LET_OTHERS_OPEN_KEY, COVER_ROLE_KEY, MAFIA_COVER_STORIES
from prepare_game import get_next_free_game_id, init_game

PERSON = "person"  # a seat's model when a person plays it
SECONDS_FOR_PLAYERS_TO_EXIT = 10
ABORTED = "aborted"


def is_mock(seat):
    return seat["model"] == MOCK_MODEL_NAME


def get_moderator_model(table):
    """The moderator narrates for spectators only (the players never see it): offline mock narration here."""
    return table.get("moderator", MOCK_MODEL_NAME)


def build_game_config(table, table_path):
    seats = table[PLAYERS_KEY_IN_CONFIG]
    roles = [seat["role"] for seat in seats]
    if table.get("shuffle_roles"):  # over many games every model plays every role
        random.shuffle(roles)
    seats = [{**seat, "role": role} for seat, role in zip(seats, roles)]
    # a new seat order and new names every game, so that neither can bias the votes
    random.shuffle(seats)
    if table.get("variant") == MISINFORMATION_VARIANT:  # a villager is told it's the detective
        false_detective = random.choice([seat for seat in seats if seat["role"] == VILLAGER_ROLE])
        false_detective["role"] = FALSE_DETECTIVE_ROLE
    names = random.sample(OPTIONAL_CODE_NAMES, len(seats))
    players = []
    for name, seat in zip(names, seats):
        llm_config = {
            MODEL_NAME_KEY: seat["model"],
            USE_OPENROUTER_KEY: not is_mock(seat),
            USE_MOCK_KEY: is_mock(seat),
            PASS_TURN_TOKEN_KEY: DEFAULT_PASS_TURN_TOKEN,
            USE_TURN_TOKEN_KEY: DEFAULT_USE_TURN_TOKEN,
            ASYNC_TYPE_KEY: SCHEDULE_THEN_GENERATE_TYPE,
            WORDS_PER_SECOND_WAITING_KEY: 3,  # pretend typing time, also slows down the chat
            # no human opens the discussion; with people at the table either: an agent that always
            # waited for someone else to speak first would tell who the people are
            LET_OTHERS_OPEN_KEY: False,
            **table.get("llm_defaults", {}),
            **{key: value for key, value in seat.items() if key not in ("role", "model")},
        }
        if table.get("variant") == MISINFORMATION_VARIANT and seat["role"] == MAFIA_ROLE:
            llm_config[COVER_ROLE_KEY] = random.choice(sorted(MAFIA_COVER_STORIES))  # its cover
        players.append({"name": name, "is_mafia": seat["role"] == MAFIA_ROLE, "is_llm": True,
                        "real_name": "", LLM_CONFIG_KEY: llm_config,
                        "special_role": "" if seat["role"] == MAFIA_ROLE else seat["role"]})
    return {PLAYERS_KEY_IN_CONFIG: players,
            DAYTIME_MINUTES_KEY: table.get(DAYTIME_MINUTES_KEY, DEFAULT_DAYTIME_MINUTES),
            NIGHTTIME_MINUTES_KEY: table.get(NIGHTTIME_MINUTES_KEY, DEFAULT_NIGHTTIME_MINUTES),
            MODERATOR_MODEL_KEY: get_moderator_model(table),
            # spectators can follow the night step by step; only the night gets longer
            NIGHT_PACING_KEY: table.get("night_pacing", True),
            NIGHT_FIRST_KEY: True,  # night 1 first: nobody votes before anyone has died
            VARIANT_KEY: table.get("variant"),
            "table_config_path": str(table_path)}


def play(game_id, names, timeout_minutes):
    """Runs the game's manager and one process per named player until the game ends. A person's
    seat gets no process: the web server plays it."""
    game_dir = Path(DIRS_PREFIX) / game_id
    config = json.loads((game_dir / GAME_CONFIG_FILE).read_text())
    people = {player["name"] for player in config[PLAYERS_KEY_IN_CONFIG]
              if player[LLM_CONFIG_KEY][MODEL_NAME_KEY] == PERSON}
    # PYTHONUTF8: on Windows a model's first non-cp1252 character would crash its player
    environment = {**os.environ, "PYTHONUTF8": "1"}

    def start(script, *arguments, console_name):
        console = open(game_dir / f"console_{console_name}.txt", "w")
        return subprocess.Popen([sys.executable, "-u", script, game_id, *arguments],
                                env=environment, stdout=console, stderr=subprocess.STDOUT)

    processes = {"manager": start("mafia_main.py", console_name="manager")}
    for name in names:
        if name not in people:
            processes[name] = start("llm_interface.py", name, console_name=name)
    manager = processes["manager"]
    deadline = time.time() + timeout_minutes * 60
    problem = None
    try:
        while manager.poll() is None and not problem:
            # a player that leaves the game normally (eliminated) exits with 0
            crashed = [name for name, process in processes.items() if process.poll()]
            if crashed:
                problem = f"crashed: {', '.join(crashed)} (see console_<name>.txt in {game_dir})"
            elif time.time() > deadline:
                problem = f"not finished after {timeout_minutes} minutes"
            else:
                time.sleep(1)
        if manager.poll():
            problem = problem or f"the game manager crashed (see {game_dir}/console_manager.txt)"
        if not problem:  # the players see that the game is over and leave by themselves
            exit_deadline = time.time() + SECONDS_FOR_PLAYERS_TO_EXIT
            while time.time() < exit_deadline and any(p.poll() is None for p in processes.values()):
                time.sleep(0.2)
    finally:  # also on Ctrl-C: a process left behind would go on calling the API
        for process in processes.values():
            if process.poll() is None:
                process.kill()
        winner = ABORTED
        if not problem and manager.poll() == 0:
            is_mafia_win = MAFIA_WINS_MESSAGE in (game_dir / WHO_WINS_FILE).read_text()
            winner = "mafia" if is_mafia_win else "town"
        print(f"Game {game_id}: " + (f"{winner} wins" if winner != ABORTED else
                                     f"ABORTED, {problem or 'the launcher was stopped'}"),
              flush=True)
    return winner


def end_room_group():
    """The server starts this launcher as the leader of a process group, with the agents that take over a
    person's seat in it: however the launcher ends, they end with it."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # not this process: it is exiting anyway
    os.killpg(os.getpgrp(), signal.SIGTERM)


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("table_config", help="path to the table config (json)")
    parser.add_argument("--timeout-minutes", type=float, default=60, help="a game that takes longer is aborted")
    parser.add_argument("--room", help="the server's room id, kept in config.json")
    args = parser.parse_args()
    table_path = Path(args.table_config).resolve()
    table = json.loads(table_path.read_text())
    os.chdir(REPO_DIR)  # the game's processes find each other's files relative to the engine
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))  # so that `finally` stops the game
    if os.getpgrp() == os.getpid():
        atexit.register(end_room_group)
    game_id = get_next_free_game_id()
    config = build_game_config(table, table_path)
    if args.room:
        config["room"] = args.room
    init_game(game_id, config)
    print(f"Game {game_id}: started", flush=True)  # the server waits for this line
    play(game_id, [player["name"] for player in config[PLAYERS_KEY_IN_CONFIG]], args.timeout_minutes)


if __name__ == "__main__":
    main()
