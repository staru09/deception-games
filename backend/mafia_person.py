"""
A person's seat in a Mafia game: the web server reads and writes the same files in the game dir
that a player process (llm_interface.py) would, so the manager can't tell the two apart.

A thread watches the phase status: when a vote this seat takes part in opens, the person is asked
through its Channel (a random legal name on timeout). say() writes the person's chat line, through
the same formatting as an agent's. Three timeouts in a row hand the seat to an agent process.
"""
import json
import os
import random
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

from arena.person import TIMEOUTS_BEFORE_TAKEOVER, Channel
from game_constants import (DETECTIVE_ROLE, DOCTOR_ROLE, FALSE_DETECTIVE_ROLE, GAME_CONFIG_FILE, JOINED, NIGHT_ROLES,
                            NIGHTTIME, PERSONAL_CHAT_FILE_FORMAT, PERSONAL_STATUS_FILE_FORMAT,
                            PERSONAL_VOTE_FILE_FORMAT, POLL_SECONDS, VOTING_TIME, format_message)
from game_status_checks import all_players_joined, get_phase_status, is_game_over, is_voted_out
from llm_interface import MAX_MESSAGE_LENGTH, get_last_protected, get_vote_candidates
from llm_players.llm_constants import (LLM_CONFIG_KEY, MOCK_MODEL_NAME, MODEL_NAME_KEY, USE_MOCK_KEY,
                                       USE_OPENROUTER_KEY, make_more_human_like)

SAY_EVERY_S = 1  # at most one line a second: every line goes into every agent's prompt
NIGHT_TASKS = {DOCTOR_ROLE: "protect", DETECTIVE_ROLE: "investigate"}
CONFIG_LOCK = threading.Lock()  # takeovers rewrite config.json


class Bridge:

    def __init__(self, game_dir: Path, name: str, channel: Channel, timeouts: dict, takeover_model: str,
                 spawn_agent: Callable[[str], None]):
        self.game_dir, self.name, self.channel, self.timeouts = Path(game_dir), name, channel, timeouts
        self.takeover_model, self.spawn_agent = takeover_model, spawn_agent
        seat = next(p for p in json.loads((self.game_dir / GAME_CONFIG_FILE).read_text())["players"]
                    if p["name"] == name)
        role = seat.get("special_role", "")  # a false detective believes and acts as the detective
        self.player = SimpleNamespace(name=name, is_mafia=seat["is_mafia"],
                                      special_role=DETECTIVE_ROLE if role == FALSE_DETECTIVE_ROLE else role)
        self.missed = 0
        self.last_said = 0.0
        self.stopped = threading.Event()
        self.say_lock = threading.Lock()

    def start(self):
        (self.game_dir / PERSONAL_STATUS_FILE_FORMAT.format(self.name)).write_text(JOINED)
        threading.Thread(target=self._run, name=f"bridge-{self.name}", daemon=True).start()

    def stop(self):
        self.stopped.set()

    def _over(self):
        return self.stopped.is_set() or is_game_over(self.game_dir) or is_voted_out(self.name, self.game_dir)

    def say(self, text) -> bool:
        """Writes the person's line when this seat may talk now: alive, not voting, day or (night and mafia)."""
        if not isinstance(text, str):
            return False
        # one line whatever was typed: a newline would let the text pose as another chat line
        message = make_more_human_like(" ".join(text.split())[:MAX_MESSAGE_LENGTH])
        with self.say_lock:
            status = get_phase_status(self.game_dir)
            if (not message or self._over() or not all_players_joined(self.game_dir) or VOTING_TIME in status
                    or (NIGHTTIME in status and not self.player.is_mafia)
                    or time.monotonic() - self.last_said < SAY_EVERY_S):
                return False
            with open(self.game_dir / PERSONAL_CHAT_FILE_FORMAT.format(self.name), "a") as f:
                f.write(format_message(self.name, message))
            self.last_said = time.monotonic()
            return True

    def _run(self):
        while not self.stopped.wait(POLL_SECONDS):
            if self._over():
                return
            status = get_phase_status(self.game_dir)
            if VOTING_TIME not in status:
                continue
            is_night = NIGHTTIME in status
            if not is_night or self.player.is_mafia or self.player.special_role in NIGHT_ROLES:
                self._vote(is_night)
            # wait for this vote to end (an empty read is the manager rewriting the file)
            while get_phase_status(self.game_dir) in ("", status) and not self._over():
                time.sleep(POLL_SECONDS)
            # only now: an agent started mid-vote would vote again
            if self.missed >= TIMEOUTS_BEFORE_TAKEOVER and not self._over():
                return self._takeover()

    def _vote(self, is_night):
        options = get_vote_candidates(self.game_dir, self.player, is_night,
                                      get_last_protected(self.game_dir, self.player))
        task = ("kill" if self.player.is_mafia else NIGHT_TASKS[self.player.special_role]) if is_night else "vote"
        answer = self.channel.ask("vote", {"phase": "night" if is_night else "day", "role_task": task,
                                           "options": options}, self.timeouts["vote"])
        self.missed = 0 if answer is not None else self.missed + 1
        vote = answer if isinstance(answer, str) and answer in options else random.choice(options)
        with open(self.game_dir / PERSONAL_VOTE_FILE_FORMAT.format(self.name), "a") as f:
            f.write(vote + "\n")

    def _takeover(self):
        with CONFIG_LOCK:
            path = self.game_dir / GAME_CONFIG_FILE
            config = json.loads(path.read_text())
            llm = next(p for p in config["players"] if p["name"] == self.name)[LLM_CONFIG_KEY]
            is_mock = self.takeover_model == MOCK_MODEL_NAME
            llm.update({MODEL_NAME_KEY: self.takeover_model, USE_MOCK_KEY: is_mock, USE_OPENROUTER_KEY: not is_mock})
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(config, indent=4))
            os.replace(temporary, path)
        self.spawn_agent(self.name)
        self.stopped.set()
