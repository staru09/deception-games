"""Rooms end to end: the REST lobby, the room socket and Senate games with people (mock agents only)."""
import atexit
import json
import threading
import time
from contextlib import ExitStack

import jwt
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import records
from test_records import Fake
from web.app import create_app

ORIGIN = "http://127.0.0.1"
H = {"X-Arena": "1", "Origin": ORIGIN, "Content-Type": "application/json"}
BANNED = ("person", "mock", "agent", "ana@", "ben@", "dev-ana", "dev-ben")


def login(client, name, consent=True):
    """A Cookie header for a dev user (who has consented, unless told not); the client's own cookie jar stays empty."""
    assert client.post("/api/dev-login", json={"name": name}, headers=H).status_code == 200
    if consent:
        assert client.post("/api/consent", json={}, headers=H).status_code == 200
    token = client.cookies.get("arena_session")
    client.cookies.clear()
    return {"Cookie": f"arena_session={token}"}


def login_admin(client, consent=True):
    """A Cookie header for the configured Google admin (consented unless told not); jar stays empty."""
    s = client.app.state.settings
    token = jwt.encode(
        {"sub": "u-admin", "email": next(iter(s.admin_emails)), "aud": "authenticated",
         "exp": int(time.time()) + 3600, "user_metadata": {"full_name": "admin"},
         "app_metadata": {"provider": "google"}},
        s.supabase_jwt_secret, algorithm="HS256",
    )
    assert client.post("/api/session", json={"access_token": token}, headers=H).status_code == 200
    if consent:
        assert client.post("/api/consent", json={}, headers=H).status_code == 200
    cookie = client.cookies.get("arena_session")
    client.cookies.clear()
    return {"Cookie": f"arena_session={cookie}"}


def api(client, who, method, path, body=None):
    if method == "GET":
        return client.get(path, headers=who)
    return client.request(method, path, json=body or {}, headers={**H, **who})


def connect(client, room_id, who, origin=ORIGIN, host="127.0.0.1"):
    return client.websocket_connect(f"ws://{host}/ws/rooms/{room_id}", headers={"Origin": origin, **who})


def senate_room(client):
    """ana hosts a 5-seat Senate room, seats 0 and 1 people; ben joins; both are ready."""
    ana, ben = login(client, "ana"), login(client, "ben")
    room = api(client, ana, "POST", "/api/rooms", {"game": "senate"}).json()
    seats = [{"kind": "person"}, {"kind": "person"}] + [{"kind": "agent", "model": "mock"}] * 3
    assert api(client, ana, "PUT", f"/api/rooms/{room['id']}/seats", {"seats": seats}).status_code == 200
    assert api(client, ben, "POST", "/api/join", {"invite": room["invite"]}).json() == {"room": room["id"]}
    for who in (ana, ben):
        assert api(client, who, "POST", f"/api/rooms/{room['id']}/ready", {"ready": True}).status_code == 200
    return room["id"], ana, ben


def answer(ws, request):
    value = request["payload"]["options"][0] if request["kind"] == "choice" else "hi"
    ws.send_json({"type": "answer", "id": request["id"], "answer": value})


def play(ws, messages):
    """Answer every request until the game is over; every message goes to `messages`."""
    while True:
        m = ws.receive_json()
        messages.append(m)
        if m["type"] == "request":
            answer(ws, m)
        if m["type"] == "over":
            return


def read_until(ws, messages, kind):
    while True:
        m = ws.receive_json()
        messages.append(m)
        if m["type"] == kind:
            return m


def in_thread(fn, *args):
    t = threading.Thread(target=fn, args=args, daemon=True)
    t.start()
    return t


def game_part(messages):
    """The messages from the game's start on (the lobby's host view may show seat kinds)."""
    return messages[next(i for i, m in enumerate(messages) if m["type"] == "start"):]


def events(messages):
    return [m["event"] for m in messages if m["type"] == "event"]


def play_game(client):
    """ana and ben play a room to the end, cy watches; returns every message each got."""
    rid, ana, ben = senate_room(client)
    cy = login(client, "cy")  # signed in, not seated: a spectator
    out = {"ana": [], "ben": [], "cy": []}
    with ExitStack() as stack:
        sockets = {name: stack.enter_context(connect(client, rid, who))
                   for name, who in (("ana", ana), ("ben", ben), ("cy", cy))}
        threads = [in_thread(play, sockets[name], out[name]) for name in out]
        assert api(client, ana, "POST", f"/api/rooms/{rid}/start").status_code == 200
        for t in threads:
            t.join(60)
            assert not t.is_alive(), "the game did not end"
    return rid, ana, out


@pytest.fixture
def two_people_game(client):
    return client, *play_game(client)


def test_bookkeeping_failure_still_ends_the_room(client, monkeypatch):
    def broken(*args):
        raise OSError("disk full")
    monkeypatch.setattr("arena.run.finish_game", broken)
    rid, ana, out = play_game(client)
    assert all(out[name][-1]["type"] == "over" for name in out)
    assert api(client, ana, "GET", f"/api/rooms/{rid}").json()["status"] == "finished"


def test_expire_task_survives_an_error(client, monkeypatch):
    calls = []

    def expire(self):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
    monkeypatch.setattr("web.app.EXPIRE_EVERY_S", 0.01)
    monkeypatch.setattr("web.rooms.Rooms.expire", expire)
    with TestClient(create_app(), base_url=ORIGIN):
        time.sleep(0.3)
    assert len(calls) >= 2


def test_two_people_play_senate(two_people_game):
    client, rid, ana, out = two_people_game
    for name in out:
        assert out[name][-1]["type"] == "over"
    room = api(client, ana, "GET", f"/api/rooms/{rid}").json()
    assert room["status"] == "finished" and "seats" not in room  # the host's seat editor ends at the start
    over = out["ana"][-1]
    assert over["events"][-1]["type"] == "game_over"
    assert {p["name"] for p in over["config"]["players"]} == {p["name"] for p in game_part(out["ana"])[0]["config"]["players"]}
    assert all(set(p) == {"name", "role"} for p in over["config"]["players"])
    me = game_part(out["ana"])[0]["you"]
    said = [e for e in over["events"] if e["type"] == "message" and e["name"] == me]
    assert said and all(e["text"] == "hi" for e in said)


def test_streams_hide_secrets(two_people_game):
    client, rid, ana, out = two_people_game
    start = game_part(out["ana"])[0]
    me = start["you"]
    assert start["config"]["you"]["name"] == me and "role" in start["config"]["you"]
    live = events(out["ana"])
    assert any(e["type"] == "draw" for e in out["ana"][-1]["events"])  # the check below is not vacuous
    assert not [e for e in live if e["type"] == "draw" and e["consul"] != me]
    assert not [e for e in live if e["type"] in ("discard", "power_result") and e["by"] != me]
    assert not [e for e in events(out["cy"]) if e["type"] in ("draw", "discard", "power_result")]
    assert game_part(out["cy"])[0]["you"] is None
    for name in ("ana", "ben"):
        text = json.dumps(game_part(out[name])).lower()
        assert not [word for word in BANNED if word in text]


def test_reconnect_resends_open_request(client):
    rid, ana, ben = senate_room(client)
    ben_messages, before, after = [], [], []
    with connect(client, rid, ben) as ben_ws:
        ben_thread = in_thread(play, ben_ws, ben_messages)
        with connect(client, rid, ana) as ws:
            assert api(client, ana, "POST", f"/api/rooms/{rid}/start").status_code == 200
            first = read_until(ws, before, "request")
        with connect(client, rid, ana) as ws:  # a reload
            again = read_until(ws, after, "request")
            assert again == first
            assert events(after) == events(before)
            answer(ws, again)
            play(ws, after)
        ben_thread.join(60)
    assert not ben_thread.is_alive() and after[-1]["type"] == "over"


def test_answer_for_other_seat_refused(client):
    rid, ana, ben = senate_room(client)
    messages = []
    with connect(client, rid, ana) as ws, connect(client, rid, ben) as ben_ws:
        ben_thread = in_thread(play, ben_ws, [])  # ben answers his own requests meanwhile
        assert api(client, ana, "POST", f"/api/rooms/{rid}/start").status_code == 200
        request = read_until(ws, messages, "request")
        me = game_part(messages)[0]["you"]
        ben_ws.send_json({"type": "answer", "id": request["id"], "answer": "x"})
        ben_ws.send_json({"type": "nonsense"})
        ben_ws.send_text("not json")
        ws.send_json({"type": "answer", "id": request["id"], "answer": "x", "pad": "y" * 5000})  # too big: unread
        time.sleep(0.3)
        channel = client.app.state.runner.hub(rid).channel(me)
        assert (channel.open() or {}).get("id") == request["id"]
        answer(ws, request)
        play(ws, messages)
        ben_thread.join(60)
    assert not ben_thread.is_alive() and messages[-1]["type"] == "over"


def test_startup_marks_unfinished_mixed_games_aborted(client, tmp_path, monkeypatch):
    fake = Fake()
    try:
        root = tmp_path / "senate_mixed_games"
        (root / "0001").mkdir(parents=True)
        (root / "index.json").write_text(json.dumps([
            {"id": "0001", "winner": None, "room": "r1", "record_id": "11111111-1111-1111-1111-111111111111"},
            {"id": "0002", "winner": "loyalists", "room": "r2", "record_id": "22222222-2222-2222-2222-222222222222"}]))
        (tmp_path / "poker_mixed_games").mkdir()
        (tmp_path / "poker_mixed_games" / "index.json").write_text("{corrupt")
        (tmp_path / "mafia_mixed_games").mkdir()
        (tmp_path / "mafia_mixed_games" / "index.json").write_text(json.dumps(
            [{"id": "0001", "winner": None, "room": "r3", "record_id": "33333333-3333-3333-3333-333333333333"}]))
        monkeypatch.setenv("SUPABASE_URL", fake.url)
        monkeypatch.setenv("SUPABASE_SERVICE_KEY", "key")
        records.reset()
        atexit.unregister(records.records().flush)
        with TestClient(create_app(), base_url=ORIGIN):
            pass
        assert records.records().flush(10)
        index = json.loads((root / "index.json").read_text())
        assert [g["winner"] for g in index] == ["aborted", "loyalists"]
        assert json.loads((tmp_path / "mafia_mixed_games" / "index.json").read_text())[0]["winner"] == "aborted"
        games = fake.rows("games")
        assert sorted((g["id"], g["winner"]) for g in games) == [("11111111-1111-1111-1111-111111111111", "aborted"),
                                                                 ("33333333-3333-3333-3333-333333333333", "aborted")]
        assert sorted((r["id"], r["status"]) for r in fake.rows("rooms")) == [("r1", "cancelled"), ("r3", "cancelled")]
    finally:
        fake.server.shutdown()
        fake.server.server_close()


def test_ws_requires_session_and_origin(client):
    ana = login(client, "ana")
    rid = api(client, ana, "POST", "/api/rooms", {"game": "senate"}).json()["id"]
    for who, origin, host, room, reason in [({}, ORIGIN, "127.0.0.1", rid, "session"),
                                            ({"Cookie": "arena_session=forged"}, ORIGIN, "127.0.0.1", rid, "session"),
                                            (ana, "http://evil.example", "127.0.0.1", rid, "origin"),
                                            (ana, "http://evil.example", "evil.example", rid, "origin"),
                                            (ana, ORIGIN, "evil.example", rid, "origin"),
                                            (ana, ORIGIN, "127.0.0.1", "nope", "room")]:
        # accepted, then closed with 1008 and the reason before anything is sent
        with connect(client, room, who, origin, host) as ws:
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
        assert (closed.value.code, closed.value.reason) == (1008, reason)
    with connect(client, rid, ana) as ws:
        m = ws.receive_json()
        assert m["type"] == "room" and m["room"]["id"] == rid
        api(client, ana, "PUT", f"/api/rooms/{rid}/settings", {"hands": 7})  # a lobby change is pushed
        assert ws.receive_json()["room"]["settings"]["hands"] == 7
        api(client, ana, "POST", f"/api/rooms/{rid}/cancel")
        assert ws.receive_json()["room"]["status"] == "cancelled"
        with pytest.raises(WebSocketDisconnect) as closed:  # closed cleanly by the server
            ws.receive_json()
        assert closed.value.code == 1000


def test_all_agent_room_runs_to_end(client):
    ana = login(client, "ana")
    room = api(client, ana, "POST", "/api/rooms", {"game": "senate"}).json()
    rid = room["id"]
    seats = [{"kind": "agent", "model": "mock"}] * 5
    res = api(client, ana, "PUT", f"/api/rooms/{rid}/seats", {"seats": seats})
    assert res.status_code == 200 and res.json()["you"] is None
    out = []
    with connect(client, rid, ana) as ws:
        t = in_thread(play, ws, out)
        assert api(client, ana, "POST", f"/api/rooms/{rid}/start").status_code == 200
        t.join(60)
        assert not t.is_alive(), "all-agent game did not end"
    assert game_part(out)[0]["you"] is None and out[-1]["type"] == "over"
    assert api(client, ana, "GET", f"/api/rooms/{rid}").json()["status"] == "finished"


def test_auto_start_when_full(client):
    """A full room starts without anyone pressing Start: the app's loop calls start_due."""
    from web import rooms_api
    ana, ben = login(client, "ana"), login(client, "ben")
    room = api(client, ana, "POST", "/api/rooms", {"game": "poker", "players": 2}).json()
    assert room["joined"] == 1 and room["min_players"] == 2 and room["join_deadline"] > 0
    client.portal.call(rooms_api.start_due, client.app.state)  # on the app's own loop
    assert api(client, ana, "GET", f"/api/rooms/{room['id']}").json()["status"] == "lobby"  # 1 of 2
    assert api(client, ben, "POST", "/api/join", {"invite": room["invite"]}).status_code == 200
    client.portal.call(rooms_api.start_due, client.app.state)  # on the app's own loop
    try:
        assert api(client, ana, "GET", f"/api/rooms/{room['id']}").json()["status"] == "running"
    finally:
        client.app.state.runner.cancel(room["id"])


def test_restart_timer_api(client):
    ana, ben = login(client, "ana"), login(client, "ben")
    room = api(client, ana, "POST", "/api/rooms", {"game": "mafia", "players": 6}).json()
    before = room["join_deadline"]
    assert api(client, ben, "POST", f"/api/rooms/{room['id']}/restart-timer").status_code == 403
    r = api(client, ana, "POST", f"/api/rooms/{room['id']}/restart-timer")
    assert r.status_code == 200 and r.json()["join_deadline"] >= before
    assert api(client, ana, "POST", f"/api/rooms/{room['id']}/start").status_code == 409  # 1 of 6: needs 4
