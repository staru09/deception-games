"""The admin's rooms and users, the admin's stop for a running game, and spectators (mock agents only)."""
import json
import threading
import time
from contextlib import ExitStack

import pytest

from arena.agent import Agent, StopGame, Stopped
from arena.person import Channel
from test_mafia_people import gone, mafia_room, wait_for
from test_room_flow import (BANNED, ORIGIN, api, connect, events, game_part, in_thread, login, login_admin, play,
                            read_until, senate_room)


def watch(client, room_id, who):
    return client.websocket_connect(f"ws://127.0.0.1/ws/rooms/{room_id}?watch=1", headers={"Origin": ORIGIN, **who})


def admin_room(client, admin, rid):
    return next(r for r in api(client, admin, "GET", "/api/admin/rooms").json() if r["id"] == rid)


def test_admin_rooms_requires_admin(client):
    ana, dev_admin, admin = login(client, "ana"), login(client, "admin"), login_admin(client)
    rid = api(client, ana, "POST", "/api/rooms", {"game": "senate"}).json()["id"]
    for who, status in (({}, 401), (ana, 403), (dev_admin, 403)):
        assert api(client, who, "GET", "/api/admin/rooms").status_code == status
        assert api(client, who, "GET", "/api/admin/users").status_code == status
        assert api(client, who, "POST", f"/api/admin/rooms/{rid}/cancel").status_code == status
    # an admin's POST still needs the guards
    assert client.post(f"/api/admin/rooms/{rid}/cancel", json={}, headers={**admin, "Origin": ORIGIN}).status_code == 403
    room = admin_room(client, admin, rid)  # the full view: seat kinds and who sits there
    assert room["status"] == "lobby" and room["seats"][0]["kind"] == "person" and room["seats"][0]["user_name"] == "ana"
    assert room["created_at"] and room["started_at"] is None and room["ended_at"] is None
    users = api(client, admin, "GET", "/api/admin/users").json()
    assert sorted((u["name"], u["email"], u["is_admin"]) for u in users) == [
        ("admin", "admin@dev.local", False), ("admin", "admin@example.com", True), ("ana", "ana@dev.local", False)]
    assert all("consented_at" in u for u in users)
    # even a stale dev-admin profile marked is_admin=True on disk is reported as non-admin
    p_path = client.app.state.settings.data_dir / "profiles.json"
    rows = json.loads(p_path.read_text())
    rows["dev-admin"]["is_admin"] = True
    p_path.write_text(json.dumps(rows))
    refreshed = {u["id"]: u["is_admin"] for u in api(client, admin, "GET", "/api/admin/users").json()}
    assert refreshed["dev-admin"] is False and refreshed["u-admin"] is True
    assert api(client, admin, "POST", f"/api/admin/rooms/{rid}/cancel").json()["status"] == "cancelled"
    assert admin_room(client, admin, rid)["ended_at"]
    assert api(client, admin, "POST", "/api/admin/rooms/nope/cancel").status_code == 404


def test_stop_game_is_per_game(tmp_path):
    """A game's own stop raises StopGame (a Stopped) in its agents and channels; other games go on."""
    stop, other = threading.Event(), threading.Event()
    stop.set()
    assert issubclass(StopGame, Stopped)
    with pytest.raises(StopGame):
        Agent("A", {"model_name": "mock"}, tmp_path, stop=stop).ask("", "", "choice", lambda: "x")
    assert Agent("B", {"model_name": "mock"}, tmp_path, stop=other).ask("", "", "choice", lambda: "x") == "x"
    channel = Channel(stop=other)
    threading.Timer(0.2, other.set).start()
    t = time.monotonic()
    with pytest.raises(StopGame):
        channel.ask("choice", {}, 30)
    assert time.monotonic() - t < 1 and channel.open() is None


def waiting_on_a_person(client, rid):
    hub = wait_for(lambda: client.app.state.runner.hub(rid))
    wait_for(lambda: any(c.open() for c in hub.channels.values()))


def test_admin_cancel_running_senate(client, tmp_path):
    rid, ana, ben = senate_room(client)
    cy, admin = login(client, "cy"), login_admin(client)
    other = api(client, cy, "POST", "/api/rooms", {"game": "senate"}).json()["id"]  # cy alone with four agents
    api(client, cy, "PUT", f"/api/rooms/{other}/seats", {"seats": [{"kind": "person"}] + [{"kind": "agent", "model": "mock"}] * 4})
    out = {"ana": [], "ben": [], "cy": []}
    with connect(client, rid, ana) as ws, connect(client, rid, ben) as ben_ws, connect(client, other, cy) as cy_ws:
        assert api(client, ana, "POST", f"/api/rooms/{rid}/start").status_code == 200
        assert api(client, cy, "POST", f"/api/rooms/{other}/start").status_code == 200
        waiting_on_a_person(client, rid)  # nobody answers: the game waits on a 45 s timer
        read_until(cy_ws, out["cy"], "request")  # the other game waits on cy
        thread = next(t for t in threading.enumerate() if t.name == f"room-{rid}")
        refused = api(client, ana, "POST", f"/api/rooms/{rid}/cancel")
        assert (refused.status_code, refused.json()["error"]) == (409, "only an admin can stop a running game")
        started = time.monotonic()
        assert api(client, admin, "POST", f"/api/admin/rooms/{rid}/cancel").json()["status"] == "cancelled"
        thread.join(5)
        assert not thread.is_alive() and time.monotonic() - started < 5
        for sock, name in ((ws, "ana"), (ben_ws, "ben")):
            assert read_until(sock, out[name], "over")["winner"] == "aborted"
        # the other game was not touched
        answer = out["cy"][-1]
        cy_ws.send_json({"type": "answer", "id": answer["id"],
                         "answer": answer["payload"]["options"][0] if answer["kind"] == "choice" else "hi"})
        play(cy_ws, out["cy"])
    assert out["cy"][-1]["winner"] != "aborted"
    room = admin_room(client, admin, rid)
    assert room["status"] == "cancelled" and room["started_at"] and room["ended_at"]
    index = {g["room"]: g for g in json.loads((tmp_path / "senate_mixed_games" / "index.json").read_text())}
    assert index[rid]["winner"] == "aborted" and index[other]["winner"] not in (None, "aborted")
    assert admin_room(client, admin, other)["status"] == "finished"


def test_admin_cancel_running_mafia(client, tmp_path):
    rid, admin = mafia_room(client, "mafia", 4, "villager", 30)
    client.app.state.rooms.rooms[rid].settings.update(day_minutes=5, night_minutes=5)
    out = []
    with connect(client, rid, admin) as ws:
        assert api(client, admin, "POST", f"/api/rooms/{rid}/start").status_code == 200
        runner = client.app.state.runner
        pgid = runner.launches[rid].pid
        wait_for(lambda: (tmp_path / "mafia_mixed_games" / "0001" / "game_start_time.txt").read_text())
        bridges = list(runner.bridges[rid].values())
        assert api(client, admin, "POST", f"/api/admin/rooms/{rid}/cancel").json()["status"] == "cancelled"
        assert all(b.stopped.is_set() for b in bridges)
        wait_for(lambda: gone(pgid))
        assert read_until(ws, out, "over")["winner"] == "aborted"
    assert admin_room(client, admin, rid)["status"] == "cancelled"
    index = json.loads((tmp_path / "mafia_mixed_games" / "index.json").read_text())
    assert index[0]["winner"] == "aborted"


def test_spectator_gets_public_only(client):
    rid, ana, ben = senate_room(client)
    admin = login_admin(client)
    out = {"ana": [], "ben": [], "ben_watch": [], "admin_watch": []}
    with ExitStack() as stack:
        sockets = {"ana": connect(client, rid, ana), "ben": connect(client, rid, ben),
                   "ben_watch": watch(client, rid, ben), "admin_watch": watch(client, rid, admin)}
        sockets = {name: stack.enter_context(s) for name, s in sockets.items()}
        for name in out:  # each has the lobby view before the start
            out[name].append(sockets[name].receive_json())
        threads = [in_thread(play, sockets[name], out[name]) for name in out]
        assert api(client, ana, "POST", f"/api/rooms/{rid}/start").status_code == 200
        for t in threads:
            t.join(60)
            assert not t.is_alive(), "the game did not end"
    assert any(e["type"] == "draw" for e in out["ana"][-1]["events"])  # the checks below are not vacuous
    for name in ("ben_watch", "admin_watch"):  # a seated player and the admin, watching
        messages = out[name]
        assert messages[0]["type"] == "room" and set(messages[0]["room"]) & {"seats", "invite", "you"} == {"you"}
        assert messages[0]["room"]["you"] is None
        assert game_part(messages)[0]["you"] is None and messages[-1]["type"] == "over"
        assert not [m for m in messages if m["type"] in ("request", "request_done")]
        assert not [e for e in events(messages) if e["type"] in ("draw", "discard", "power_result")]
        assert not [word for word in BANNED if word in json.dumps(game_part(messages)).lower()]
