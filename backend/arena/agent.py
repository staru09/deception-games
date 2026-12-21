"""One seat of a turn-based arena game: a model behind OpenRouter, or an offline mock."""
import os
import random
import re
import threading
import time

from llm_players.llm_constants import MODEL_NAME_KEY, MOCK_MODEL_NAME
from llm_players.mock_llm import MOCK_LATENCY_KEY
from llm_players.logger import Logger
from llm_players.openrouter_llm import OpenRouterLLM

STOP = threading.Event()  # set by the launcher on Ctrl-C/SIGTERM: every game ends at its next call

MESSAGE_KINDS = ("debate", "report", "say")


class Stopped(Exception):
    pass


class StopGame(Stopped):
    """One game was stopped (an admin cancelled its room): a Stopped, so every `except Stopped` ends that game alike."""


class Agent:

    is_person = False

    def __init__(self, name, llm_config, game_dir, pace=False, stop=None, api_key=None):
        self.name = name
        self.stop = stop or threading.Event()  # this game's own stop (a room's); never set when not given
        self.pace = pace and os.environ.get("ARENA_AGENT_PACE") != "0"
        self.model = llm_config[MODEL_NAME_KEY]
        # 0 by default so selfchecks run instantly; a table can slow mocks down to watch them live
        self.mock_latency = llm_config.get(MOCK_LATENCY_KEY, 0)
        self.logger = Logger(name, game_dir)  # <Name>_log.txt and <Name>_reasoning.jsonl, as in Mafia
        self.llm = None if self.is_mock else OpenRouterLLM(self.logger, self._is_stopped, api_key, **llm_config)

    @property
    def is_mock(self):
        return self.model == MOCK_MODEL_NAME

    def ask(self, system, prompt, kind, mock):
        """The model's answer. `mock` is a no-argument function giving what a mock seat answers
        (the game knows its legal moves); it is never called for a real model."""
        self._check()
        started = time.monotonic()
        output = self._answer(system, prompt, kind, mock)
        if self.pace:
            self._wait_like_a_person(kind, output, time.monotonic() - started)
        return output

    def _wait_like_a_person(self, kind, output, took):
        """Human pace, minus the model's own latency: a spoken message takes 1 s per 3 characters, at most
        45 s; a decision 3-20 s, plus its Poker <say> at that typing speed."""
        said = re.search(r"<say>(.*?)</say>", output, re.S)
        text = said[1] if said else output if kind in MESSAGE_KINDS else ""
        typing = min(45, len(text.strip()) / 3)
        self._wait(max(0.0, (typing if kind in MESSAGE_KINDS else random.uniform(3, 20) + typing) - took))

    def _is_stopped(self):
        return STOP.is_set() or self.stop.is_set()

    def _check(self):
        if STOP.is_set():
            raise Stopped("the launcher was stopped")
        if self.stop.is_set():
            raise StopGame("this game was stopped")

    def _wait(self, seconds):
        """Sleeps, raising Stopped or StopGame as soon as either stop is set."""
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            self._check()
            self.stop.wait(min(left, 0.1))  # short slices: two events can't be waited on at once
        self._check()

    def _answer(self, system, prompt, kind, mock):
        if self.llm is None:
            self._wait(self.mock_latency)
            output = mock()
            self.logger.log_call(kind, output, f"[mock] no model was called for this {kind}")
            return output
        return self.llm.generate(prompt, system, kind=kind)


def llm_config_for(seat, table):
    """A seat's llm_config: the table's "llm_defaults", then the seat's other keys (temperature,
    max_tokens, reasoning, provider, ...), as in Mafia's run_autonomous.py, then its model. The
    model goes last: a stray "model_name" must never turn a mock seat into a paid one."""
    extra = {key: value for key, value in seat.items() if key not in ("role", "model")}
    return {**table.get("llm_defaults", {}), **extra, MODEL_NAME_KEY: seat["model"]}


def model_problem(seat, i):
    """None, or why seat i (0-based) has no usable model."""
    model = seat.get("model") if isinstance(seat, dict) else None
    if not isinstance(model, str) or not model or "<" in model:
        return f"player {i + 1} has no model (got {model!r}): set an OpenRouter model id, or \"{MOCK_MODEL_NAME}\""
    return None
