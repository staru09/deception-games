import random
import threading
import time

import pytest

from arena.agent import STOP, Agent, Stopped
from arena.person import Channel, PersonSeat

MOCK = {"model_name": "mock"}


def asking(ch, kind="choice", timeout=2.0):
    out = []
    t = threading.Thread(target=lambda: out.append(ch.ask(kind, {"x": 1}, timeout)))
    t.start()
    return t, out


def wait_open(ch):
    for _ in range(200):
        if ch.open():
            return ch.open()
        time.sleep(0.01)
    raise AssertionError("no request opened")


def test_answer_in_time():
    ch = Channel()
    t, out = asking(ch)
    r = wait_open(ch)
    assert r["kind"] == "choice" and r["payload"] == {"x": 1} and r["deadline"] > time.time()
    assert ch.answer(r["id"], "yes") is True
    assert ch.answer(r["id"], "again") is False  # only once
    t.join()
    assert out == ["yes"] and ch.open() is None


def test_timeout_returns_none():
    assert Channel().ask("choice", {}, 0.1) is None


def test_wrong_id_refused():
    ch = Channel()
    t, out = asking(ch, timeout=0.3)
    wait_open(ch)
    assert ch.answer("nope", "yes") is False
    t.join()
    assert out == [None]


def test_late_answer_is_ignored():
    ch = Channel()
    t, out = asking(ch, timeout=0.2)
    r = wait_open(ch)
    t.join()
    assert ch.answer(r["id"], "late") is False
    t2, out2 = asking(ch, timeout=2)
    r2 = wait_open(ch)
    assert r2["id"] != r["id"]
    assert ch.answer(r2["id"], "on time") is True
    t2.join()
    assert out == [None] and out2 == ["on time"]


def test_stop_wakes_blocked_request_without_takeover(tmp_path):
    s, made, _ = seat(tmp_path, [])
    ch = Channel()
    s.ask_person = ch.ask
    s.timeouts = {"choice": 30}
    threading.Timer(0.2, STOP.set).start()
    t = time.monotonic()
    try:
        with pytest.raises(Stopped):
            s.request("choice", {})
    finally:
        STOP.clear()
    assert time.monotonic() - t < 1 and not made and s.missed == 0 and ch.open() is None


class Log:
    def __init__(self):
        self.calls = []

    def log_call(self, *a):
        self.calls.append(a)


def seat(tmp_path, answers):
    made, log = [], Log()
    answers = iter(answers)

    def takeover():
        made.append(1)
        return Agent("P", MOCK, tmp_path)

    return PersonSeat("P", lambda k, p, t: next(answers), {"choice": 1}, takeover, log), made, log


def test_takeover_after_three_timeouts(tmp_path):
    s, made, log = seat(tmp_path, [None] * 3)
    assert s.is_person
    assert [s.request("choice", {}) for _ in range(3)] == [None] * 3
    assert made == [1] and not s.is_person and log.calls[0][0] == "takeover"
    assert s.ask("sys", "p", "choice", lambda: "mocked") == "mocked"


def test_answer_resets_timeout_count(tmp_path):
    s, made, _ = seat(tmp_path, [None, None, "a", None, None])
    for _ in range(5):
        s.request("choice", {})
    assert not made and s.is_person


def test_agent_pace(tmp_path, monkeypatch):
    monkeypatch.delenv("ARENA_AGENT_PACE", raising=False)
    monkeypatch.setattr(random, "uniform", lambda a, b: 3)
    agent = Agent("A", MOCK, tmp_path, pace=True)
    t = time.monotonic()
    agent.ask("s", "p", "choice", lambda: "x")
    assert 3 <= time.monotonic() - t < 3.5
    t = time.monotonic()
    agent.ask("s", "p", "say", lambda: "x" * 16)
    assert 5 <= time.monotonic() - t < 5.5
    assert Agent("A", MOCK, tmp_path).pace is False
