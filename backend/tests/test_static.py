def test_home_page(client):
    r = client.get("/")
    assert r.status_code == 200 and "Deception Games!" in r.text


def test_viewer_pages(client):
    for page in ("/senate/", "/poker/", "/mafia/", "/misinformation/"):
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
