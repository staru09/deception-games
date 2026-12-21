import json

import pytest

from arena.agent import Agent
from arena.events import EventLog
from arena.person import PersonSeat
from bluff import game
from llm_players.logger import Logger
from test_room_flow import api, connect, events, game_part, in_thread, login

MOCK = {"model_name": "mock"}
SECRET = {"deal", "play_cards", "pickup"}


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setenv("ARENA_AGENT_PACE", "0")


def play(tmp_path, ask_person):
    config = game.make_configs({"players": [{"model": "mock"}] * 4}, 1)[0]
    name = config["players"][0]["name"]
    made = []

    def takeover():
        made.append(1)
        return Agent(name, MOCK, tmp_path)

    seat = PersonSeat(name, ask_person, {"turn": 1}, takeover, Logger(name, tmp_path))
    game.play(config, tmp_path, EventLog(tmp_path / "events.jsonl"), seats={name: seat})
    evs = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    return name, seat, made, evs


def answer(kind, payload, timeout):
    """Calls every other time it may, else plays one card (so the person always gets to play)."""
    o = payload
    answer.turns = getattr(answer, "turns", 0) + 1
    if o["can_call"] and answer.turns % 2:
        return {"action": "call"}
    if o["can_play"]:
        return {"action": "play", "cards": [o["hand"][0]], "rank": o["rank"] or o["hand"][0][0], "say": "hi"}
    return {"action": "call"} if o["can_call"] else {"action": "pass"}


def test_person_vs_mock(tmp_path):
    name, seat, made, evs = play(tmp_path, answer)
    assert evs[-1]["type"] == "game_over" and not made
    log = tmp_path / f"{name}_reasoning.jsonl"
    assert any(e["type"] == "play_cards" and e["player"] == name for e in evs)
    assert "invalid:action" not in (log.read_text() if log.exists() else "")


def test_silent_person_taken_over_after_three_timeouts(tmp_path):
    asked = []
    name, seat, made, evs = play(tmp_path, lambda k, p, t: asked.append(p))
    assert evs[-1]["type"] == "game_over"
    assert made == [1] and len(asked) == 3 and not seat.is_person


@pytest.mark.parametrize("junk", [{"a": 1}, ["x"], 7, "play", {"action": "play Zz Zz", "rank": "K"},
                                  {"action": "play " + " ".join(["As"] * 5), "rank": "A"}])
def test_junk_answers_never_crash(tmp_path, junk):
    name, seat, made, evs = play(tmp_path, lambda k, p, t: junk)
    assert evs[-1]["type"] == "game_over"


def test_four_seat_room(client):
    ana = login(client, "ana")
    room = api(client, ana, "POST", "/api/rooms", {"game": "bluff"}).json()
    rid = room["id"]
    seats = [{"kind": "person"}] + [{"kind": "agent", "model": "mock"}] * 3
    assert api(client, ana, "PUT", f"/api/rooms/{rid}/seats", {"seats": seats}).status_code == 200
    assert api(client, ana, "POST", f"/api/rooms/{rid}/ready", {"ready": True}).status_code == 200
    got = []

    def run(ws):
        while True:
            m = ws.receive_json()
            got.append(m)
            if m["type"] == "request":
                assert m["kind"] == "turn"
                ws.send_json({"type": "answer", "id": m["id"], "answer": answer(m["kind"], m["payload"], 1)})
            if m["type"] == "over":
                return
    with connect(client, rid, ana) as ws:
        t = in_thread(run, ws)
        assert api(client, ana, "POST", f"/api/rooms/{rid}/start").status_code == 200
        t.join(60)
        assert not t.is_alive()
    me = game_part(got)[0]["you"]
    evs = events(got)
    assert any(e["type"] == "deal" for e in evs)
    assert not [e for e in evs if e["type"] in SECRET and e["visible_to"] != [me]]
    assert evs[-1]["type"] == "game_over"
