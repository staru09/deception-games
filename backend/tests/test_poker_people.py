import json

import pytest

from arena.agent import Agent
from arena.events import EventLog
from arena.person import PersonSeat
from llm_players.logger import Logger
from poker import game
from test_room_flow import (BANNED, api, connect, events, game_part, in_thread, login, read_until)

MOCK = {"model_name": "mock"}


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setenv("ARENA_AGENT_PACE", "0")


def play(tmp_path, ask_person, hands=5):
    table = {"players": [{"model": "mock"}, {"model": "mock"}], "hands": hands, "duplicate": False}
    config = game.make_configs(table, 1)[0]
    name = config["players"][0]["name"]
    made = []

    def takeover():
        made.append(1)
        return Agent(name, MOCK, tmp_path)

    seat = PersonSeat(name, ask_person, {"action": 1}, takeover, Logger(name, tmp_path))
    log = EventLog(tmp_path / "events.jsonl")
    game.play(config, tmp_path, log, seats={name: seat})
    evs = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    return name, seat, made, evs


def calls(kind, payload, timeout):
    return {"action": "call" if payload["legal"]["to_call"] else "check", "say": "hi"}


def test_poker_person_vs_mock(tmp_path):
    name, seat, made, evs = play(tmp_path, calls)
    ends = [e for e in evs if e["type"] == "hand_end"]
    assert len(ends) == 5 and all(sum(e["deltas"].values()) == 0 for e in ends)
    assert evs[-1]["type"] == "game_over" and not made
    assert any(e["type"] == "action" and e["player"] == name and e.get("say") == "hi" for e in evs)


def test_timeout_checks_or_folds(tmp_path):
    asked = []
    # many hands: the deal is random, and some hands end before the person is asked
    name, seat, made, evs = play(tmp_path, lambda k, p, t: asked.append(p), hands=30)
    assert evs[-1]["type"] == "game_over"
    assert made == [1] and len(asked) == 3 and not seat.is_person
    mine = [e["action"] for e in evs if e["type"] == "action" and e["player"] == name and e["action"] != "blind"]
    # the first two timeouts check (nothing owed) or fold; the third hands the seat to an agent that acts that turn
    for action, payload in zip(mine[:2], asked[:2]):
        assert action == ("fold" if payload["legal"]["to_call"] else "check")
    assert len(mine) > 2


def test_bad_amount_clamped(tmp_path):
    def ask(kind, payload, timeout):
        return {"action": "raise", "to": 10_000}
    name, seat, made, evs = play(tmp_path, ask, hands=1)
    first = next(e for e in evs if e["type"] == "action" and e["player"] == name and e["action"] != "blind")
    assert first["all_in"] and first["stack"] == 0


@pytest.mark.parametrize("junk", [{"a": 1}, ["x"], 7, "raise", {"action": 5, "to": "x", "say": 3},
                                  {"action": "raise", "to": 10 ** 400}, {"action": "raise", "to": float("inf")}])
def test_junk_answers_never_crash(tmp_path, junk):
    name, seat, made, evs = play(tmp_path, lambda k, p, t: junk, hands=2)
    assert evs[-1]["type"] == "game_over"


def test_say_is_cleaned(tmp_path):
    typed = "<b>hey</b> " + "y" * 1000
    name, seat, made, evs = play(tmp_path, lambda k, p, t: {"action": "call" if p["legal"]["to_call"] else "check", "say": typed}, hands=1)
    said = [e["say"] for e in evs if e["type"] == "action" and e["player"] == name and e.get("say")]
    assert said and all(s.startswith("hey yyy") and len(s) == game.SAY_LIMIT for s in said)


def test_two_people_room(client):
    ana, ben = login(client, "ana"), login(client, "ben")
    room = api(client, ana, "POST", "/api/rooms", {"game": "poker"}).json()
    rid = room["id"]
    assert api(client, ana, "PUT", f"/api/rooms/{rid}/settings", {"hands": 3}).status_code == 200
    assert api(client, ana, "PUT", f"/api/rooms/{rid}/seats", {"seats": [{"kind": "person"}, {"kind": "person"}]}).status_code == 200
    assert api(client, ben, "POST", "/api/join", {"invite": room["invite"]}).status_code == 200
    for who in (ana, ben):
        assert api(client, who, "POST", f"/api/rooms/{rid}/ready", {"ready": True}).status_code == 200
    out = {"ana": [], "ben": []}

    def run(ws, messages):
        while True:
            m = ws.receive_json()
            messages.append(m)
            if m["type"] == "request":
                legal = m["payload"]["legal"]
                ws.send_json({"type": "answer", "id": m["id"],
                              "answer": {"action": "call" if legal["to_call"] else "check"}})
            if m["type"] == "over":
                return
    with connect(client, rid, ana) as wa, connect(client, rid, ben) as wb:
        threads = [in_thread(run, wa, out["ana"]), in_thread(run, wb, out["ben"])]
        assert api(client, ana, "POST", f"/api/rooms/{rid}/start").status_code == 200
        for t in threads:
            t.join(60)
            assert not t.is_alive()
    for name, who in (("ana", out["ana"]), ("ben", out["ben"])):
        me = game_part(who)[0]["you"]
        deals = [e for e in events(who) if e["type"] == "deal"]
        assert deals and all(e["player"] == me for e in deals)
        assert who[-1]["type"] == "over"
    assert sum(e["type"] == "hand_end" for e in out["ana"][-1]["events"]) == 3
