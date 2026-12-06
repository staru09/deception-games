"""A seat held by a person: timed requests, and an agent that takes over after repeated silence."""
import threading
import time
import uuid

from arena.agent import STOP, StopGame, Stopped

TIMEOUTS_BEFORE_TAKEOVER = 3


class Channel:
    """The in-process side of `ask_person`: the game thread blocks in ask(), the hub reads open()
    and calls answer()."""

    def __init__(self, on_change=None, stop=None):
        self._cond = threading.Condition()
        self._open = None  # {"id", "kind", "payload", "deadline"} while a request waits
        self._answer = None
        self._on_change = on_change or (lambda: None)  # called (lock held, must not block) when a request opens or closes
        self._stop = stop or threading.Event()  # this game's own stop (a room's): ask() raises StopGame

    def ask(self, kind, payload, timeout_s):
        deadline = time.time() + timeout_s
        end = time.monotonic() + timeout_s
        with self._cond:
            self._open = {"id": uuid.uuid4().hex, "kind": kind, "payload": payload, "deadline": deadline}
            self._answer = None
            self._cond.notify_all()
            self._on_change()
            try:
                while self._answer is None and (left := end - time.monotonic()) > 0:
                    if STOP.is_set():
                        raise Stopped("the launcher was stopped")
                    if self._stop.is_set():
                        raise StopGame("this game was stopped")
                    self._cond.wait(min(left, 0.1))  # short slices: a stop must not wait out the timeout
                answer = self._answer
            finally:
                self._open = None
                self._on_change()
            return answer[0] if answer else None

    def open(self):
        with self._cond:
            return dict(self._open) if self._open else None

    def answer(self, request_id, answer):
        with self._cond:
            r = self._open
            if not r or r["id"] != request_id or self._answer is not None or time.time() >= r["deadline"]:
                return False
            self._answer = (answer,)  # a tuple, so a None answer still counts as given
            self._cond.notify_all()
            return True


class PersonSeat:

    def __init__(self, name, ask_person, timeouts, takeover, logger):
        self.name, self.ask_person, self.timeouts = name, ask_person, timeouts
        self.takeover, self.logger = takeover, logger
        self.agent = None
        self.missed = 0

    @property
    def is_person(self):
        return self.agent is None

    def request(self, kind, payload):
        """The person's answer, or None on timeout. Three timeouts in a row hand the seat to an agent."""
        answer = self.ask_person(kind, payload, self.timeouts[kind])
        if answer is not None:
            self.missed = 0
            return answer
        self.missed += 1
        if self.missed >= TIMEOUTS_BEFORE_TAKEOVER and self.agent is None:
            self.agent = self.takeover()
            self.logger.log_call("takeover", "", f"{self.missed} timeouts in a row: an agent took the seat")
        return None

    def ask(self, system, prompt, kind, mock):
        return self.agent.ask(system, prompt, kind, mock)
