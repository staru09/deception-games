"""The waitlist, the one-open-room cap, people's own OpenRouter keys and the rate caps."""
import dataclasses
import time

import jwt
import pytest

from arena.agent import Agent
from test_bluff_people import answer
from test_room_flow import H, api, connect, in_thread, login, login_admin
from web import keys, limits, runner, waitlist

KEY = "sk-or-v1-" + "a" * 40
CREDIT = {"limit": 5, "usage": 1, "remaining": 4}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    limits.reset()
    keys.forget_all()
    monkeypatch.setattr(keys, "check_key", lambda key: dict(CREDIT))
    monkeypatch.setattr(keys, "openrouter_models", lambda: ["mock", "meta-llama/llama-4-scout", "openai/gpt-5"])
    yield
    limits.reset()
    keys.forget_all()


def login_google(client, email, sub, consent=True):
    s = client.app.state.settings
    token = jwt.encode({"sub": sub, "email": email, "aud": "authenticated", "exp": int(time.time()) + 3600,
                        "app_metadata": {"provider": "google"}}, s.supabase_jwt_secret, algorithm="HS256")
    assert client.post("/api/session", json={"access_token": token}, headers=H).status_code == 200
    if consent:
        assert client.post("/api/consent", json={}, headers=H).status_code == 200
    cookie = client.cookies.get("arena_session")
    client.cookies.clear()
    return {"Cookie": f"arena_session={cookie}"}


# ---- waitlist

def test_join_waitlist(client):
    assert api(client, {}, "POST", "/api/waitlist", {"email": " Zoe@Example.com "}).json() == {"ok": True}
    assert api(client, {}, "POST", "/api/waitlist", {"email": "zoe@example.com"}).json() == {"ok": True}  # again: same answer
    for bad in ("", "zoe", "a@b", "x" * 250 + "@example.com", None, 7):
        limits.reset()  # bad tries count against the cap too
        assert api(client, {}, "POST", "/api/waitlist", {"email": bad}).status_code == 400
    admin = login_admin(client)
    rows = api(client, admin, "GET", "/api/admin/waitlist").json()
    assert [(r["email"], r["invited_at"]) for r in rows] == [("zoe@example.com", None)]


def test_waitlist_rate_cap(client):
    codes = [api(client, {}, "POST", "/api/waitlist", {"email": f"p{i}@example.com"}).status_code for i in range(7)]
    assert codes == [200] * waitlist.JOINS_PER_HOUR + [429] * (7 - waitlist.JOINS_PER_HOUR)


def test_waitlist_needs_the_post_guard(client):
    assert client.post("/api/waitlist", json={"email": "a@example.com"}).status_code == 403


def test_uninvited_google_user_waits(client):
    zoe = login_google(client, "zoe@example.com", "u-zoe")
    me = api(client, zoe, "GET", "/api/me").json()
    assert me["access"] is False
    r = api(client, zoe, "POST", "/api/rooms", {"game": "senate"})
    assert r.status_code == 403 and "waitlist" in r.json()["error"]
    assert api(client, zoe, "POST", "/api/join", {"invite": "x"}).status_code == 403
    admin = login_admin(client)
    assert [r["email"] for r in api(client, admin, "GET", "/api/admin/waitlist").json()] == ["zoe@example.com"]


def test_waitlist_off_lets_every_google_user_in(client, monkeypatch):
    monkeypatch.setattr(client.app.state, "settings", dataclasses.replace(client.app.state.settings, waitlist=False))
    zoe = login_google(client, "zoe@example.com", "u-zoe")
    assert api(client, zoe, "GET", "/api/me").json()["access"] is True
    assert api(client, zoe, "POST", "/api/rooms", {"game": "mafia", "players": 4}).status_code == 200
    admin = login_admin(client)
    assert api(client, admin, "GET", "/api/admin/waitlist").json() == []  # signing in no longer queues anyone


def test_invite_lets_in_and_mails(client, monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            sent.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def starttls(self, context):
            sent.append(("tls",))

        def login(self, user, password):
            sent.append(("login", user))

        def send_message(self, msg):
            sent.append(("send", msg["To"], msg.get_content()))

    monkeypatch.setattr(waitlist.smtplib, "SMTP", FakeSMTP)
    s = client.app.state.settings
    object.__setattr__(s, "smtp_host", "smtp.example.com")
    object.__setattr__(s, "smtp_user", "resend")
    object.__setattr__(s, "mail_from", "invites@example.com")
    zoe = login_google(client, "zoe@example.com", "u-zoe")
    admin = login_admin(client)
    out = api(client, admin, "POST", "/api/admin/waitlist/invite", {"emails": ["ZOE@example.com", "zoe@example.com"]}).json()
    assert out == [{"email": "zoe@example.com", "sent": True}]
    assert sent[:3] == [("connect", "smtp.example.com", 587), ("tls",), ("login", "resend")]
    assert sent[3][1] == "zoe@example.com" and "http://127.0.0.1/play/" in sent[3][2]
    assert api(client, zoe, "GET", "/api/me").json()["access"] is True  # live: no new sign-in needed
    assert api(client, zoe, "POST", "/api/rooms", {"game": "senate"}).status_code == 200


def test_invite_without_mail_still_lets_in(client):
    admin = login_admin(client)
    out = api(client, admin, "POST", "/api/admin/waitlist/invite", {"emails": ["new@example.com"]}).json()
    assert out[0]["sent"] is False and "ARENA_SMTP_HOST" in out[0]["error"]
    zoe = login_google(client, "new@example.com", "u-new")
    assert api(client, zoe, "GET", "/api/me").json()["access"] is True


def test_invite_is_admin_only(client):
    ana = login(client, "ana")
    assert api(client, ana, "POST", "/api/admin/waitlist/invite", {"emails": ["a@example.com"]}).status_code == 403
    assert api(client, ana, "GET", "/api/admin/waitlist").status_code == 403
    admin = login_admin(client)
    for bad in ([], ["nope"], "a@example.com", ["a@example.com"] * 51):
        assert api(client, admin, "POST", "/api/admin/waitlist/invite", {"emails": bad}).status_code == 400


# ---- one open room

def test_one_open_room(client):
    ana = login(client, "ana")
    rid = api(client, ana, "POST", "/api/rooms", {"game": "senate"}).json()["id"]
    r = api(client, ana, "POST", "/api/rooms", {"game": "poker"})
    assert r.status_code == 429 and "already have a room" in r.json()["error"]
    api(client, ana, "POST", f"/api/rooms/{rid}/cancel")
    assert api(client, ana, "POST", "/api/rooms", {"game": "poker"}).status_code == 200


# ---- own keys

def test_save_and_forget_key(client):
    ana = login(client, "ana")
    assert api(client, ana, "GET", "/api/key").json() == {"set": False, "hint": None}
    r = api(client, ana, "POST", "/api/key", {"key": KEY}).json()
    assert r == {"set": True, "hint": "…aaaa", **CREDIT}
    got = api(client, ana, "GET", "/api/key")
    assert got.json() == {"set": True, "hint": "…aaaa"} and KEY not in got.text
    assert api(client, ana, "POST", "/api/key", {"key": ""}).json() == {"set": False, "hint": None}
    assert keys.get("dev-ana") is None


def test_bad_keys(client, monkeypatch):
    ana = login(client, "ana")
    for bad in ("short", "has space " + "a" * 30, 12, ["x"]):
        assert api(client, ana, "POST", "/api/key", {"key": bad}).status_code == 400

    def refuse(key):
        raise ValueError("OpenRouter does not accept this key")
    monkeypatch.setattr(keys, "check_key", refuse)
    r = api(client, ana, "POST", "/api/key", {"key": KEY})
    assert r.status_code == 400 and "does not accept" in r.json()["error"]
    assert keys.get("dev-ana") is None


def test_key_checks_are_capped(client):
    ana = login(client, "ana")
    codes = [api(client, ana, "POST", "/api/key", {"key": KEY}).status_code for _ in range(keys.CHECKS_PER_HOUR + 1)]
    assert codes[-1] == 429 and set(codes[:-1]) == {200}


def room_with(client, who, game, model):
    rid = api(client, who, "POST", "/api/rooms", {"game": game}).json()["id"]
    n = {"bluff": 4, "poker": 2, "senate": 5}[game]
    r = api(client, who, "PUT", f"/api/rooms/{rid}/seats",
            {"seats": [{"kind": "person"}] + [{"kind": "agent", "model": model}] * (n - 1)})
    return rid, r


def test_any_model_needs_own_key(client):
    ana = login(client, "ana")
    rid, r = room_with(client, ana, "poker", "meta-llama/llama-4-scout")
    assert r.status_code == 400  # not in models.json
    api(client, ana, "POST", "/api/key", {"key": KEY})
    r = api(client, ana, "PUT", f"/api/rooms/{rid}/seats",
            {"seats": [{"kind": "person"}, {"kind": "agent", "model": "meta-llama/llama-4-scout"}]})
    assert r.status_code == 200
    for bad in ("not-a-model", "nobody/unlisted", "../x"):
        assert api(client, ana, "PUT", f"/api/rooms/{rid}/seats",
                   {"seats": [{"kind": "person"}, {"kind": "agent", "model": bad}]}).status_code == 400
    assert api(client, ana, "PUT", f"/api/rooms/{rid}/settings", {"default_model": "openai/gpt-5"}).status_code == 200


def test_paid_models_need_a_key_to_start(client, monkeypatch):
    monkeypatch.setattr(client.app.state.runner, "start", lambda room, key=None: None)
    ana = login(client, "ana")
    rid, r = room_with(client, ana, "poker", "openai/gpt-5-mini")  # in models.json: seatable without a key
    assert r.status_code == 200
    api(client, ana, "POST", f"/api/rooms/{rid}/ready", {"ready": True})
    r = api(client, ana, "POST", f"/api/rooms/{rid}/start")
    assert r.status_code == 402 and "OpenRouter key" in r.json()["error"]
    assert api(client, ana, "GET", f"/api/rooms/{rid}").json()["status"] == "lobby"
    # a paid default model counts too: it fills empty seats and takes over from people who time out
    api(client, ana, "PUT", f"/api/rooms/{rid}/seats", {"seats": [{"kind": "person"}, {"kind": "agent", "model": "mock"}]})
    api(client, ana, "PUT", f"/api/rooms/{rid}/settings", {"default_model": "openai/gpt-5-mini"})
    api(client, ana, "POST", f"/api/rooms/{rid}/ready", {"ready": True})
    assert api(client, ana, "POST", f"/api/rooms/{rid}/start").status_code == 402
    api(client, ana, "PUT", f"/api/rooms/{rid}/settings", {"default_model": "mock"})
    api(client, ana, "POST", f"/api/rooms/{rid}/ready", {"ready": True})
    assert api(client, ana, "POST", f"/api/rooms/{rid}/start").status_code == 200


def test_admin_starts_paid_models_on_the_server_key(client, monkeypatch):
    started = []
    monkeypatch.setattr(client.app.state.runner, "start", lambda room, key=None: started.append(key))
    admin = login_admin(client)
    rid, r = room_with(client, admin, "poker", "openai/gpt-5-mini")
    api(client, admin, "POST", f"/api/rooms/{rid}/ready", {"ready": True})
    assert api(client, admin, "POST", f"/api/rooms/{rid}/start").status_code == 200
    assert started == [None]


def test_own_key_plays_and_never_lands_in_a_file(client, monkeypatch, tmp_path):
    """The host's key reaches every AI seat and nothing on disk: the game runs on mock answers."""
    seen = []

    class Recording(Agent):
        def __init__(self, name, llm_config, game_dir, pace=False, stop=None, api_key=None):
            seen.append((llm_config["model_name"], api_key))
            super().__init__(name, {**llm_config, "model_name": "mock"}, game_dir, pace, stop)
    monkeypatch.setattr(runner, "Agent", Recording)
    ana = login(client, "ana")
    api(client, ana, "POST", "/api/key", {"key": KEY})
    rid, r = room_with(client, ana, "bluff", "meta-llama/llama-4-scout")
    assert r.status_code == 200
    api(client, ana, "POST", f"/api/rooms/{rid}/ready", {"ready": True})

    def run(ws):
        while (m := ws.receive_json())["type"] != "over":
            if m["type"] == "request":
                ws.send_json({"type": "answer", "id": m["id"], "answer": answer(m["kind"], m["payload"], 1)})
    with connect(client, rid, ana) as ws:
        t = in_thread(run, ws)
        assert api(client, ana, "POST", f"/api/rooms/{rid}/start").status_code == 200
        t.join(60)
        assert not t.is_alive()
    assert seen == [("meta-llama/llama-4-scout", KEY)] * 3
    for f in tmp_path.rglob("*"):
        if f.is_file():
            assert KEY not in f.read_text(errors="ignore"), f


def test_mafia_processes_get_the_key_in_their_environment():
    env = runner.Runner._mafia_env("/tmp/x", KEY)
    assert env["OPENROUTER_API_KEY"] == KEY and env["LLMAFIA_GAMES_DIR"] == "/tmp/x"
    assert runner.Runner._mafia_env("/tmp/x").get("OPENROUTER_API_KEY") == __import__("os").environ.get("OPENROUTER_API_KEY")


# ---- the limiter itself

def test_limiter_window():
    t = [0.0]
    for _ in range(3):
        limits.check("b", "me", 3, 60, clock=lambda: t[0])
    with pytest.raises(Exception) as e:
        limits.check("b", "me", 3, 60, clock=lambda: t[0])
    assert e.value.status_code == 429
    limits.check("b", "you", 3, 60, clock=lambda: t[0])  # per person
    t[0] = 61
    limits.check("b", "me", 3, 60, clock=lambda: t[0])


def test_invite_needs_google_sign_in(client):
    """An invited address signed in some other way (Supabase's Email provider) is not let in."""
    admin = login_admin(client)
    api(client, admin, "POST", "/api/admin/waitlist/invite", {"emails": ["zoe@example.com"]})
    s = client.app.state.settings
    token = jwt.encode({"sub": "u-zoe2", "email": "zoe@example.com", "aud": "authenticated", "exp": int(time.time()) + 3600,
                        "app_metadata": {"provider": "email"}}, s.supabase_jwt_secret, algorithm="HS256")
    assert client.post("/api/session", json={"access_token": token}, headers=H).json()["access"] is False
    client.cookies.clear()


def test_batch_invite_stops_at_a_dead_mail_server(client, monkeypatch):
    tries = []

    def refuse(*a, **kw):
        tries.append(1)
        raise ConnectionRefusedError("connection refused")
    monkeypatch.setattr(waitlist.smtplib, "SMTP", refuse)
    object.__setattr__(client.app.state.settings, "smtp_host", "smtp.example.com")
    object.__setattr__(client.app.state.settings, "mail_from", "invites@example.com")
    admin = login_admin(client)
    out = api(client, admin, "POST", "/api/admin/waitlist/invite", {"emails": [f"p{i}@example.com" for i in range(5)]}).json()
    assert tries == [1] and [r["sent"] for r in out] == [False] * 5 and "refused" in out[0]["error"]
    assert all(r["invited_at"] for r in api(client, admin, "GET", "/api/admin/waitlist").json())


def test_ipv6_counts_by_its_64():
    class Req:
        def __init__(self, ip):
            self.client, self.headers = type("C", (), {"host": ip})(), {}
    assert limits.client_ip(Req("2001:db8:1:2::5")) == limits.client_ip(Req("2001:db8:1:2:ffff::9")) == "2001:db8:1:2::/64"
    assert limits.client_ip(Req("203.0.113.7")) == "203.0.113.7"


def test_waitlist_overall_cap(client, monkeypatch):
    monkeypatch.setattr(waitlist, "ALL_JOINS_PER_HOUR", 2)
    monkeypatch.setattr(waitlist, "JOINS_PER_HOUR", 100)
    codes = [api(client, {}, "POST", "/api/waitlist", {"email": f"p{i}@example.com"}).status_code for i in range(3)]
    assert codes == [200, 200, 429]
