import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

SECRET = "s3cret-" + "x" * 32
H = {"X-Arena": "1", "Origin": "http://127.0.0.1", "Content-Type": "application/json"}


def dev_login(client, name):
    return client.post("/api/dev-login", json={"name": name}, headers=H)


def supabase_token(secret, exp=3600, **extra):
    claims = {"sub": "u-1", "email": "Sam@Example.com", "aud": "authenticated",
              "exp": int(time.time()) + exp, "user_metadata": {"full_name": "Sam Q"}, **extra}
    return jwt.encode(claims, secret, algorithm="HS256")


def admin_login(client, email=None, name="admin", sub="u-admin"):
    """Sign in via /api/session with a Google-provider Supabase JWT for the configured admin email."""
    s = client.app.state.settings
    token = supabase_token(
        s.supabase_jwt_secret,
        sub=sub,
        email=email or next(iter(s.admin_emails)),
        user_metadata={"full_name": name},
        app_metadata={"provider": "google"},
    )
    return client.post("/api/session", json={"access_token": token}, headers=H)


def test_dev_login_sets_session(client):
    assert dev_login(client, "ana").status_code == 200
    me = client.get("/api/me").json()
    assert me["name"] == "ana" and me["is_admin"] is False and me["consented"] is False
    assert client.get("/api/config").json() == {"supabase_url": None, "supabase_anon_key": None, "dev_auth": True}


def test_admin_by_email(client):
    assert admin_login(client).status_code == 200
    assert client.get("/api/me").json()["is_admin"] is True
    # A Google account whose email is not in ARENA_ADMIN_EMAILS is not an admin.
    client.cookies.clear()
    assert admin_login(client, email="other@example.com", name="other", sub="u-other").status_code == 200
    assert client.get("/api/me").json()["is_admin"] is False


def test_dev_login_cannot_become_admin(client, monkeypatch):
    """Typing 'admin' in dev-login never grants admin control, even if admin@dev.local is in ARENA_ADMIN_EMAILS."""
    from web.app import create_app
    assert dev_login(client, "admin").json()["is_admin"] is False
    assert client.get("/api/me").json()["is_admin"] is False
    assert client.get("/api/admin/rooms").status_code == 403
    assert client.get("/api/games").status_code == 403
    client.cookies.clear()
    monkeypatch.setenv("ARENA_ADMIN_EMAILS", "admin@dev.local,admin@example.com")
    client.app.state.settings = create_app().state.settings
    assert dev_login(client, "admin").json()["is_admin"] is False
    assert client.get("/api/me").json()["is_admin"] is False
    assert client.get("/api/admin/rooms").status_code == 403
    assert client.get("/api/games").status_code == 403


def test_logout_and_anonymous(client):
    assert client.get("/api/me").status_code == 401
    dev_login(client, "ana")
    assert client.post("/api/logout", headers=H).status_code == 200
    assert client.get("/api/me").status_code == 401


def test_dev_login_refused_when_public(client, monkeypatch):
    from fastapi.testclient import TestClient
    from web.app import create_app
    monkeypatch.setenv("ARENA_PUBLIC_ORIGIN", "https://x.example")
    with TestClient(create_app(), base_url="https://x.example") as c:
        r = c.post("/api/dev-login", json={"name": "ana"},
                   headers={**H, "Origin": "https://x.example"})
        assert r.status_code == 404


def test_supabase_hs256_token(client, monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    from web.app import create_app
    client.app.state.settings = create_app().state.settings  # picks up the secret
    ok = client.post("/api/session", json={"access_token": supabase_token(SECRET)}, headers=H)
    assert ok.status_code == 200 and ok.json()["name"] == "Sam Q" and ok.json()["id"] == "u-1"
    client.cookies.clear()
    for bad in (supabase_token("wrong-"+"x"*32), supabase_token(SECRET, exp=-10)):
        assert client.post("/api/session", json={"access_token": bad}, headers=H).status_code == 401
    assert client.get("/api/me").status_code == 401


def test_admin_needs_google(client, monkeypatch):
    """An admin email signed in through any provider but Google (Email with confirmation off) is no admin."""
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    monkeypatch.setenv("ARENA_ADMIN_EMAILS", "sam@example.com")
    from web.app import create_app
    client.app.state.settings = create_app().state.settings
    for provider, admin in (("email", False), (None, False), ("google", True)):
        token = supabase_token(SECRET, app_metadata={"provider": provider} if provider else {})
        assert client.post("/api/session", json={"access_token": token}, headers=H).json()["is_admin"] is admin
        assert client.get("/api/me").json()["is_admin"] is admin  # and so does the session read back
        assert client.get("/api/admin/rooms").status_code == (200 if admin else 403)
        client.cookies.clear()


def test_supabase_rs256_via_jwks(client, monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://proj.supabase.example")
    from web.app import create_app
    client.app.state.settings = create_app().state.settings
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="k1", alg="RS256", use="sig")
    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", lambda self: {"keys": [jwk]})
    token = jwt.encode({"sub": "u-2", "email": "r@example.com", "aud": "authenticated",
                        "exp": int(time.time()) + 600}, key, algorithm="RS256", headers={"kid": "k1"})
    r = client.post("/api/session", json={"access_token": token}, headers=H)
    assert r.status_code == 200 and r.json()["name"] == "r"


def test_session_tamper(client):
    dev_login(client, "ana")
    cookie = client.cookies["arena_session"]
    client.cookies.clear()
    client.cookies.set("arena_session", cookie[:-1] + ("A" if cookie[-1] != "A" else "B"))
    assert client.get("/api/me").status_code == 401


def test_post_guards(client):
    body = {"name": "ana"}
    assert client.post("/api/logout", headers={**H, "X-Arena": ""}).status_code == 403
    assert client.post("/api/logout", headers={**H, "Origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/logout", headers={k: v for k, v in H.items() if k != "Origin"}).status_code == 403
    assert client.post("/api/dev-login", content="name=ana",
                       headers={**H, "Content-Type": "text/plain"}).status_code == 403
    assert client.post("/api/dev-login", json=body, headers=H).status_code == 200


def test_profiles(client):
    dev_login(client, "ana")
    from web.auth import User
    from web.profiles import Profiles
    p = Profiles(client.app.state.settings)
    assert p.get("dev-ana")["email"] == "ana@dev.local" and p.get("dev-ana")["consented_at"] is None
    p.set_consent(User("dev-ana", "ana@dev.local", "ana", False))
    assert p.get("dev-ana")["consented_at"] and len(p.all()) == 1
    assert client.get("/api/me").json()["consented"] is True


def test_admin_is_read_live(client, monkeypatch):
    from web.app import create_app
    assert admin_login(client).json()["is_admin"] is True
    monkeypatch.setenv("ARENA_ADMIN_EMAILS", "")
    client.app.state.settings = create_app().state.settings
    assert client.get("/api/me").json()["is_admin"] is False


def test_dev_session_dies_with_dev_mode(client, monkeypatch):
    from web.app import create_app
    dev_login(client, "ana")
    monkeypatch.setenv("ARENA_DEV_AUTH", "0")
    client.app.state.settings = create_app().state.settings
    assert client.get("/api/me").status_code == 401


def test_profiles_concurrent_upserts(client):
    from concurrent.futures import ThreadPoolExecutor
    from web.auth import User
    from web.profiles import Profiles
    s = client.app.state.settings
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda i: Profiles(s).upsert(User(f"u{i}", f"u{i}@x", f"u{i}", False)), range(40)))
    assert len(Profiles(s).all()) == 40


def test_dev_admin_only_with_flag(client, monkeypatch):
    dev_login(client, "ana")
    assert client.get("/api/me").json()["is_admin"] is False
    monkeypatch.setenv("ARENA_DEV_ADMIN", "1")
    assert client.get("/api/me").json()["is_admin"] is True
