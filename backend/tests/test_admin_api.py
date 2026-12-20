import os
import time
from pathlib import Path

import pytest

from test_auth import H, admin_login, dev_login

ROUTES = [("GET", "/api/games"), ("GET", "/api/tables?game=senate"), ("GET", "/api/budget"),
          ("GET", "/api/launches"), ("POST", "/api/launch"), ("POST", "/api/stop"),
          ("GET", "/senate/games/index.json"), ("GET", "/mafia/games/index.json")]


def send(client, method, path):
    return client.request(method, path, headers=H, json={} if method == "POST" else None)


def test_admin_routes_need_admin(client):
    for method, path in ROUTES + [("GET", "/api/models")]:
        assert send(client, method, path).status_code == 401, path
    for name in ("ana", "admin"):
        dev_login(client, name)
        for method, path in ROUTES:
            assert send(client, method, path).status_code == 403, (name, path)
    assert client.get("/api/models").status_code == 200  # lobbies need it


def test_games_summary_for_admin(client):
    admin_login(client)
    assert list(client.get("/api/games").json()) == ["mafia", "misinformation", "senate", "poker", "bluff"]
    assert any(m["id"] == "mock" for m in client.get("/api/models").json())
    assert client.get("/api/tables?game=nope").status_code == 400


def test_data_route_admin_only(client):
    root = Path(os.environ["SENATE_GAMES_DIR"])
    root.mkdir(parents=True)
    (root / "index.json").write_text('[{"id": "0001"}]')
    (root.parent / "planted.txt").write_text("outside")
    dev_login(client, "ana")
    assert client.get("/senate/games/index.json").status_code == 403
    admin_login(client)
    assert client.get("/senate/games/index.json").json() == [{"id": "0001"}]
    assert client.get("/senate/games/../planted.txt").status_code == 404
    assert client.get("/senate/games/..%2fplanted.txt").status_code == 404


def test_launch_mock_senate(client):
    import server
    admin_login(client)
    table = server.read_json(server.CONFIG_DIR / "senate" / "mock_5p.json")
    r = client.post("/api/launch", headers=H, json={"game": "senate", "table": table, "games": 1, "parallel": 1})
    assert r.status_code == 200, r.text
    saved = server.BACKEND_DIR / r.json()["table"]
    try:
        pid = r.json()["pid"]
        assert any(l["pid"] == pid for l in client.get("/api/launches").json())
        deadline = time.time() + 60
        while time.time() < deadline:
            entry = next(l for l in client.get("/api/launches").json() if l["pid"] == pid)
            if not entry["running"]:
                break
            time.sleep(0.5)
        assert entry["running"] is False and entry["exit_code"] == 0, entry["log"]
    finally:
        saved.unlink(missing_ok=True)
        for d in (saved.parent, saved.parent.parent):
            if d.name != "configurations" and d.is_dir() and not any(d.iterdir()):
                d.rmdir()
