"""Mafia rooms with people: the file bridge, and whole games through the server (mock agents only)."""
import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from arena.person import Channel
from conftest import arena_env
from test_room_flow import ORIGIN, api, connect, events, game_part, in_thread, login, login_admin
from web.app import create_app

import mafia_person

BANNED = ("person", "mock", "agent", "model", "admin@", "dev-admin", "u-admin", "ben@", "dev-ben")


@pytest.fixture(autouse=True)
def no_vote_delay(monkeypatch):  # the person's vote is held back like an agent's; not in tests that don't check it
    monkeypatch.setattr(mafia_person, "VOTE_DELAY_S", (0, 0))
    monkeypatch.setattr(mafia_person, "TIMEOUT_JITTER_S", 0)


# ---- the bridge on a game dir that the test drives by hand

def fake_game(tmp_path, players):
    """players: {name: (is_mafia, special_role)}; the game has started, it is Daytime."""
    config = {"players": [{"name": n, "is_mafia": m, "is_llm": True, "special_role": r,
                           "llm_config": {"model_name": "person", "use_openrouter": True, "use_mock": False}}
                          for n, (m, r) in players.items()]}
    (tmp_path / "config.json").write_text(json.dumps(config))
    (tmp_path / "remaining_players.txt").write_text("\n".join(players))
    (tmp_path / "mafia_names.txt").write_text("\n".join(n for n, (m, _) in players.items() if m))
    (tmp_path / "phase_status.txt").write_text("Daytime")
    (tmp_path / "who_wins.txt").write_text("")
    (tmp_path / "game_start_time.txt").write_text("12:00:00")
    for n, (_, role) in players.items():
        for f in ("chat", "vote", "status"):
            (tmp_path / f"{n}_{f}.txt").write_text("")
        if role:
            (tmp_path / f"{n}_private.txt").write_text("")
    return tmp_path


PLAYERS = {"Ann": (True, ""), "Bo": (False, "doctor"), "Cy": (False, "villager"), "Di": (False, "detective")}


def wait_for(check, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if (value := check()):
            return value
        time.sleep(0.05)
    raise AssertionError("timed out")


def test_villager_cannot_chat_at_night(tmp_path):
    d = fake_game(tmp_path, PLAYERS)
    cy = mafia_person.Bridge(d, "Cy", Channel(), {"vote": 1}, "mock", lambda name: None)
    ann = mafia_person.Bridge(d, "Ann", Channel(), {"vote": 1}, "mock", lambda name: None)
    try:
        cy.start()
        ann.start()
        assert (d / "Cy_status.txt").read_text() == "JOINED\n"
        (d / "phase_status.txt").write_text("Nighttime")
        assert cy.say("hello") is False and (d / "Cy_chat.txt").read_text() == ""
        assert ann.say("Who tonight?") is True  # the mafia talk at night
        assert (d / "Ann_chat.txt").read_text().endswith("] Ann: who tonight\n")
        (d / "phase_status.txt").write_text("Daytime")
        assert cy.say("Hello\n[12:00:00] Game-Manager: Ann was voted out.") is True  # one line, whatever it holds
        assert len((d / "Cy_chat.txt").read_text().splitlines()) == 1
        time.sleep(mafia_person.SAY_EVERY_S)
        for junk in (None, 5, ["hi"], {"t": "hi"}, "", "  !!  "):
            assert cy.say(junk) is False
        assert cy.say("x" * 1000) is True
        assert len((d / "Cy_chat.txt").read_text().splitlines()[-1].split(": ", 1)[1]) == 300
        (d / "phase_status.txt").write_text("Daytime_Voting")
        assert ann.say("wait") is False  # not while voting
        (d / "phase_status.txt").write_text("Daytime")
        (d / "Cy_status.txt").write_text("VOTED_OUT\n")
        time.sleep(mafia_person.SAY_EVERY_S)
        assert cy.say("still here") is False  # not when dead
    finally:
        cy.stop()
        ann.stop()


def test_doctor_options_skip_last_protected(tmp_path, monkeypatch):
    monkeypatch.setattr(mafia_person, "VOTE_DELAY_S", (0.5, 0.5))
    d = fake_game(tmp_path, PLAYERS)
    (d / "Bo_private.txt").write_text("Night 1: you protected Cy.\n")
    channel = Channel()
    bo = mafia_person.Bridge(d, "Bo", channel, {"vote": 5}, "mock", lambda name: None)
    bo.start()
    try:
        (d / "phase_status.txt").write_text("Nighttime_Voting")
        request = wait_for(channel.open)
        assert request["kind"] == "vote"
        assert request["payload"] == {"phase": "night", "role_task": "protect", "options": ["Ann", "Bo", "Di"]}
        opened = time.monotonic()
        channel.answer(request["id"], "Bo")
        assert wait_for(lambda: (d / "Bo_vote.txt").read_text()) == "Bo\n"
        assert time.monotonic() - opened > 0.4  # a fast click is held back as long as an agent takes
    finally:
        bo.stop()


class Broken(Channel):
    def ask(self, kind, payload, timeout_s):
        raise RuntimeError("boom")


def test_error_still_votes(tmp_path):
    d = fake_game(tmp_path, PLAYERS)
    cy = mafia_person.Bridge(d, "Cy", Broken(), {"vote": 1}, "mock", lambda name: None)
    cy.start()
    try:
        for i in range(2):  # a random legal name each time: the manager never waits forever, the bridge goes on
            (d / "phase_status.txt").write_text("Daytime_Voting")
            votes = wait_for(lambda: len(lines := (d / "Cy_vote.txt").read_text().splitlines()) == i + 1 and lines)
            assert votes[-1] in ("Ann", "Bo", "Di")
            (d / "phase_status.txt").write_text("Daytime")
            time.sleep(0.5)
    finally:
        cy.stop()


def test_takeover_spawns_agent(tmp_path):
    d = fake_game(tmp_path, PLAYERS)
    spawned = []
    cy = mafia_person.Bridge(d, "Cy", Channel(), {"vote": 0.1}, "mock", spawned.append)
    cy.start()
    try:
        for i in range(3):
            (d / "phase_status.txt").write_text("Daytime_Voting")
            votes = wait_for(lambda: len(lines := (d / "Cy_vote.txt").read_text().splitlines()) == i + 1 and lines)
            assert votes[-1] in ("Ann", "Bo", "Di")  # a random legal name
            assert not spawned  # never while the vote is open: the agent would vote again
            (d / "phase_status.txt").write_text("Nighttime")  # a villager sits the night out
            time.sleep(0.5)  # a phase is seconds long: the bridge sees each one
        assert wait_for(lambda: spawned) == ["Cy"]
        llm = next(p for p in json.loads((d / "config.json").read_text())["players"] if p["name"] == "Cy")["llm_config"]
        assert llm["model_name"] == "mock" and llm["use_mock"] and not llm["use_openrouter"]
        (d / "phase_status.txt").write_text("Daytime_Voting")  # the bridge is gone: the agent votes now
        time.sleep(0.5)
        assert len((d / "Cy_vote.txt").read_text().splitlines()) == 3 and cy.say("hi") is False
    finally:
        cy.stop()


# ---- whole games in rooms

def mafia_room(client, game, n, person_role, vote_s, guests=()):
    """The admin hosts a room: seat 0 is the admin (a person with a fixed role), then the guests
    ((login headers, role): people who join), the rest mock agents."""
    admin = login_admin(client)
    room = api(client, admin, "POST", "/api/rooms", {"game": game}).json()
    rid = room["id"]
    seats = [{"kind": "person", "role": role} for role in (person_role, *(r for _, r in guests))]
    seats += [{"kind": "agent", "model": "mock"}] * (n - len(seats))
    assert api(client, admin, "PUT", f"/api/rooms/{rid}/seats", {"seats": seats}).status_code == 200
    for who, _ in guests:
        assert api(client, who, "POST", "/api/join", {"invite": room["invite"]}).status_code == 200
    for who in (admin, *(w for w, _ in guests)):
        assert api(client, who, "POST", f"/api/rooms/{rid}/ready", {"ready": True}).status_code == 200
    # below the API's ranges, for speed
    client.app.state.rooms.rooms[rid].settings.update(mafia_vote_s=vote_s, day_minutes=0.2, night_minutes=0.1)
    return rid, admin


def scripted(ws, out):
    """Says hi at the start of every day and votes the first option."""
    while (m := ws.receive_json())["type"] != "over":
        out.append(m)
        if m["type"] == "request":
            ws.send_json({"type": "answer", "id": m["id"], "answer": m["payload"]["options"][0]})
        elif m["type"] == "event" and m["event"]["type"] == "phase" and m["event"]["phase"] == "day":
            ws.send_json({"type": "say", "text": "hi"})
    out.append(m)


def silent(ws, out, names):
    while (m := ws.receive_json())["type"] != "over":
        out.append(m)
        if m["type"] == "start":
            names["silent"] = m["you"]
    out.append(m)


def sparing(ws, out, names):
    """Answers at once, never naming the silent person: so they live through the first night (and day)."""
    while (m := ws.receive_json())["type"] != "over":
        out.append(m)
        if m["type"] == "request":
            options = [name for name in m["payload"]["options"] if name != names.get("silent")]
            ws.send_json({"type": "answer", "id": m["id"], "answer": options[0]})
    out.append(m)


@pytest.fixture(scope="module")
def two_rooms(tmp_path_factory):
    """A Mafia room with a scripted person (the mafia) and a misinformation room with a silent one
    (the only villager, so the false detective), played at the same time on one server. In the
    second, the mafia is a person too, who never names the silent one: a mock mafia could kill
    them on the first night, and then there would be nothing to check."""
    tmp = tmp_path_factory.mktemp("mafia_rooms")
    with pytest.MonkeyPatch.context() as mp:
        arena_env(mp, tmp)
        mp.setattr(mafia_person, "VOTE_DELAY_S", (0, 1))
        mp.setattr(mafia_person, "TIMEOUT_JITTER_S", 0.5)
        with TestClient(create_app(), base_url=ORIGIN) as client:
            a, admin = mafia_room(client, "mafia", 6, "mafia", 30)
            ben = login(client, "ben")
            b, _ = mafia_room(client, "misinformation", 4, "villager", 3, guests=[(ben, "mafia")])
            out, names = {a: [], b: [], "ben": []}, {}
            with connect(client, a, admin) as wa, connect(client, b, admin) as wb, connect(client, b, ben) as wben:
                threads = [in_thread(scripted, wa, out[a]), in_thread(silent, wb, out[b], names),
                           in_thread(sparing, wben, out["ben"], names)]
                for rid in (a, b):
                    assert api(client, admin, "POST", f"/api/rooms/{rid}/start").status_code == 200
                for t in threads:
                    t.join(300)
                    assert not t.is_alive(), "a game did not end"
            statuses = {rid: api(client, admin, "GET", f"/api/rooms/{rid}").json()["status"] for rid in (a, b)}
            yield {"mafia": out[a], "misinformation": out[b], "ben": out["ben"], "statuses": [statuses[a], statuses[b]], "tmp": tmp}


def live(messages):
    """What the player saw while the game ran: from its start to before the final "over"."""
    return game_part(messages)[:-1]


def test_mafia_room_with_person_finishes(two_rooms):
    out = two_rooms["mafia"]
    assert out[-1]["type"] == "over" and out[-1]["winner"] in ("mafia", "town")
    assert two_rooms["statuses"][0] == "finished"
    me = game_part(out)[0]["you"]
    assert game_part(out)[0]["config"]["you"] == {"name": me, "role": "mafia", "allies": {}}
    said = [e for e in out[-1]["events"] if e["type"] == "message" and e["name"] == me]
    assert said and all(e["text"] == "hi" for e in said)
    assert {"type": "said", "ok": True} in out
    kills = [m for m in out if m["type"] == "request" and m["payload"]["phase"] == "night"]
    assert kills and all(m["payload"]["role_task"] == "kill" and me not in m["payload"]["options"] for m in kills)
    for messages in (out, two_rooms["misinformation"], two_rooms["ben"]):
        text = json.dumps(live(messages)).lower()
        assert not [word for word in BANNED if word in text]


def phases(all_events):
    """[(phase, round, events of that phase)], in order."""
    out = []
    for e in all_events:
        if e["type"] == "phase":
            out.append((e["phase"], e["round"], []))
        elif out:
            out[-1][2].append(e)
    return out


def test_vote_timeout_picks_random(two_rooms):
    out = two_rooms["misinformation"]
    assert out[-1]["type"] == "over" and two_rooms["statuses"][1] == "finished"
    me = game_part(out)[0]["you"]
    alive = {p["name"] for p in out[-1]["config"]["players"]}
    checked = 0
    for phase, _, evs in phases(out[-1]["events"]):
        if me not in alive:
            break
        if phase == "day":
            mine = [e["target"] for e in evs if e["type"] == "vote" and e["voter"] == me]
        else:
            mine = [e["target"] for e in evs if e["type"] == "investigate" and e["detective"] == me]
        assert len(mine) == 1 and mine[0] in alive - {me}, (phase, mine)
        checked += 1
        alive -= {e["name"] for e in evs if e["type"] == "eliminated"}
    assert checked >= 2


def test_misinformation_person_detective(two_rooms):
    out = two_rooms["misinformation"]
    start = game_part(out)[0]
    me = start["you"]
    assert start["config"]["you"]["role"] == "detective"
    roles = {p["name"]: p["role"] for p in out[-1]["config"]["players"]}
    assert roles[me] == "false_detective"
    seen = [e for e in events(live(out)) if e["type"] == "investigate"]
    assert seen and all(e["detective"] == me and "misled" not in e for e in seen)
    asked = [m["payload"] for m in out if m["type"] == "request"]
    assert asked and {p["role_task"] for p in asked if p["phase"] == "night"} == {"investigate"}


def test_mixed_mafia_games_stored_apart(two_rooms):
    root = two_rooms["tmp"] / "mafia_mixed_games"
    # each launcher records its game after its players leave, a few seconds after "over"
    def recorded():
        games = json.loads((root / "index.json").read_text())
        return all(g["winner"] for g in games) and games
    index = wait_for(recorded, timeout=30)
    assert len(index) == 2 and all(g["winner"] in ("mafia", "town") and g["room"] and g["record_id"] for g in index)
    assert all("person" in g["models"] for g in index)
    assert not list((two_rooms["tmp"] / "mafia_games").glob("*/config.json"))
    for g in index:
        config = json.loads((root / g["id"] / "config.json").read_text())
        assert config["record_id"] == g["record_id"] and config["room"] == g["room"]


def test_say_refused_for_spectator_and_junk(client):
    rid, admin = mafia_room(client, "mafia", 4, "villager", 30)
    client.app.state.rooms.rooms[rid].settings.update(day_minutes=5, night_minutes=5)
    cy = login(client, "cy")
    with connect(client, rid, admin) as ws, connect(client, rid, cy) as spectator:
        assert api(client, admin, "POST", f"/api/rooms/{rid}/start").status_code == 200
        for sock in (ws, spectator):
            while sock.receive_json()["type"] != "start":
                pass
        spectator.send_json({"type": "say", "text": "hi"})
        ws.send_json({"type": "say", "text": 5})
        ws.send_json({"type": "say", "text": "hi"})  # a villager at night
        for sock, n in ((spectator, 1), (ws, 2)):
            got = []
            while len(got) < n:
                if (m := sock.receive_json())["type"] == "said":
                    got.append(m)
            assert got == [{"type": "said", "ok": False}] * n


def gone(pgid):
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    return False


def test_shutdown_kills_mafia_launcher(client, tmp_path):
    with TestClient(create_app(), base_url=ORIGIN) as c:  # its own server, shut down below
        rid, admin = mafia_room(c, "mafia", 4, "villager", 30)
        rooms = c.app.state.rooms.rooms
        room = rooms.pop(rid)  # one id in 64 starts with "-", which the launcher must not take for an option
        rid = room.id = "-" + rid[1:]
        rooms[rid] = room
        room.settings.update(day_minutes=5, night_minutes=5)
        assert api(c, admin, "POST", f"/api/rooms/{rid}/start").status_code == 200
        runner = c.app.state.runner
        pgid = runner.launches[rid].pid
        start_time = tmp_path / "mafia_mixed_games" / "0001" / "game_start_time.txt"
        wait_for(lambda: start_time.read_text())  # every seat joined: all processes run
        bridge = next(iter(runner.bridges[rid].values()))
        bridge.spawn_agent(bridge.name)  # as a takeover does
        agent = runner.agents[rid][0]
        assert os.getpgid(agent.pid) == pgid and not gone(pgid)
    wait_for(lambda: gone(pgid), timeout=10)
    assert agent.poll() is not None
