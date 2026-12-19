def test_home_page(client):
    r = client.get("/")
    assert r.status_code == 200 and "Deception Games!" in r.text


def test_viewer_pages(client):
    for page in ("/senate/", "/poker/", "/bluff/", "/mafia/", "/misinformation/"):
        assert client.get(page).status_code == 200, page
    assert client.get("/misinformation/").content == client.get("/mafia/").content
    r = client.get("/misinformation", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/misinformation/"


def test_cache_headers(client):
    r = client.get("/mafia/assets/characters/Knight.glb")
    assert r.status_code == 200 and r.headers["cache-control"] == "max-age=86400"
    assert client.get("/mafia/main.js").headers["cache-control"] == "no-store"
    missing = client.get("/mafia/assets/nope.glb")
    assert missing.status_code == 404 and missing.headers["cache-control"] == "no-store"
    for r in (client.get("/"), r, missing):
        assert r.headers["x-content-type-options"] == "nosniff"


def test_traversal_refused(client):
    for path in ("/../backend/server.py", "/mafia/..%2f..%2fbackend/server.py",
                 "/%2e%2e/backend/server.py"):
        assert client.get(path).status_code == 404, path


def test_unknown_host_refused(client):
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 403


def test_missing_or_bad_host_refused(client, monkeypatch):
    from fastapi.testclient import TestClient
    from web.app import create_app
    monkeypatch.setenv("ARENA_PUBLIC_ORIGIN", "https://")  # no hostname: must not allow a missing host
    with TestClient(create_app(), base_url="http://127.0.0.1") as c:
        assert c.get("/", headers={"host": ""}).status_code == 403
        assert c.get("/", headers={"host": "[bad"}).status_code == 403


def test_unresolvable_path_is_404(client):
    assert client.get("/a%00b").status_code == 404


SECRET = "s3cret-" + "x" * 32


def _public_login(monkeypatch, origin, peer, headers=None):
    import time

    import jwt
    from fastapi.testclient import TestClient
    from web.app import create_app
    monkeypatch.setenv("ARENA_PUBLIC_ORIGIN", origin)
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    token = jwt.encode({"sub": "u-1", "email": "s@example.com", "aud": "authenticated",
                        "exp": int(time.time()) + 3600}, SECRET, algorithm="HS256")
    host = origin.split("//")[1]
    with TestClient(create_app(), base_url=origin, client=peer) as c:
        assert c.post("/api/dev-login", json={"name": "a"}, headers={
            "X-Arena": "1", "Origin": origin}).status_code == 404
        return c.post("/api/session", json={"access_token": token},
                      headers={"X-Arena": "1", "Origin": origin, **(headers or {})}), host


def test_public_origin_host_allowed(monkeypatch):
    from fastapi.testclient import TestClient
    from web.app import create_app
    monkeypatch.setenv("ARENA_PUBLIC_ORIGIN", "https://arena.example.org")
    with TestClient(create_app(), base_url="https://arena.example.org") as c:
        assert c.get("/").status_code == 200
        assert c.post("/api/dev-login", json={"name": "a"}, headers={
            "X-Arena": "1", "Origin": "https://arena.example.org"}).status_code == 404
        assert c.get("/", headers={"Host": "evil.example"}).status_code == 403


def test_secure_cookie_when_https(monkeypatch):
    r, _ = _public_login(monkeypatch, "https://arena.example.org", ("testclient", 5))
    assert r.status_code == 200 and "secure" in r.headers["set-cookie"].lower()


def test_forwarded_proto_trusted_only_from_loopback(monkeypatch):
    http = "http://arena.example.org"
    fwd = {"X-Forwarded-Proto": "https"}
    r, _ = _public_login(monkeypatch, http, ("127.0.0.1", 5), fwd)
    assert "secure" in r.headers["set-cookie"].lower()
    r, _ = _public_login(monkeypatch, http, ("203.0.113.9", 5), fwd)
    assert r.status_code == 200 and "secure" not in r.headers["set-cookie"].lower()
