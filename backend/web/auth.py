"""Sign-in: Supabase (Google) access tokens, dev login, and the arena's own session cookie."""
import os
import time
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from .profiles import Profiles, Waitlist, has_access
from .settings import Settings

COOKIE = "arena_session"
SESSION_SECONDS = 7 * 24 * 3600
router = APIRouter()


@dataclass
class User:
    id: str
    email: str
    name: str
    is_admin: bool
    google: bool = False  # signed in with Google: only a Google account in ARENA_ADMIN_EMAILS may be an admin


def dev_admin(settings: Settings) -> bool:
    """Dev logins are admins only on a dev server started with ARENA_DEV_ADMIN=1 (scripts/claude_table.py: fixed roles)."""
    return settings.dev_auth and os.environ.get("ARENA_DEV_ADMIN") == "1"


def may_be_admin(email: str, google: bool, settings: Settings) -> bool:
    """An admin email counts only behind Google sign-in: never via dev login or Supabase's Email provider."""
    return google is True and email.lower() in settings.admin_emails


@lru_cache(maxsize=4)
def _jwks(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, cache_keys=True, timeout=5)


def verify_supabase_token(token: str, settings: Settings) -> dict:
    try:
        alg = jwt.get_unverified_header(token).get("alg")
        if alg == "HS256" and settings.supabase_jwt_secret:
            key, algs = settings.supabase_jwt_secret, ["HS256"]
        elif alg != "HS256" and settings.supabase_url:
            key = _jwks(settings.supabase_url.rstrip("/") + "/auth/v1/.well-known/jwks.json").get_signing_key_from_jwt(token).key
            algs = ["RS256", "ES256"]
        else:
            raise PermissionError("no way to check this token")
        return jwt.decode(token, key, algorithms=algs, audience="authenticated")
    except (jwt.PyJWTError, KeyError) as e:
        raise PermissionError(str(e)) from e


def make_session(user: User, settings: Settings) -> str:
    claims = {**vars(user), "exp": int(time.time()) + SESSION_SECONDS}
    return jwt.encode(claims, settings.session_secret, algorithm="HS256")


def read_session(token: str | None, settings: Settings) -> User | None:
    if not token:
        return None
    try:
        c = jwt.decode(token, settings.session_secret, algorithms=["HS256"])
        if c["id"].startswith("dev-") and not settings.dev_auth:  # dev sessions die with dev mode
            return None
        google = c.get("google") is True
        admin = dev_admin(settings) if c["id"].startswith("dev-") else may_be_admin(c["email"], google, settings)
        return User(c["id"], c["email"], c["name"], admin, google)  # admin is read live
    except (jwt.PyJWTError, KeyError):
        return None


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def optional_user(request: Request) -> User | None:
    return read_session(request.cookies.get(COOKIE), _settings(request))


def current_user(user: User | None = Depends(optional_user)) -> User:
    if user is None:
        raise HTTPException(401, "sign in first")
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(403, "admins only")
    return user


LOOPBACK_PEERS = {"127.0.0.1", "::1"}


def own_origin(conn) -> str:
    """The Origin our own pages send (conn: a Request or a WebSocket)."""
    return (conn.app.state.settings.public_origin or "http://" + conn.headers.get("host", "")).rstrip("/")


def post_guard(request: Request) -> None:
    """The guard for every state-changing route: JSON, X-Arena: 1, and our own Origin."""
    if (request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json"
            or request.headers.get("x-arena") != "1"
            or request.headers.get("origin") != own_origin(request)):
        raise HTTPException(403, "refused")


def _me(user: User, settings: Settings) -> dict:
    row = Profiles(settings).get(user.id) or {}
    return {"id": user.id, "name": user.name, "is_admin": user.is_admin, "consented": bool(row.get("consented_at")),
            "access": has_access(user, settings)}  # false: on the waitlist, may watch but not play


def _https(request: Request, settings: Settings) -> bool:
    """HTTPS in front: the public origin says so, or our own reverse proxy (loopback only) does."""
    return ((settings.public_origin or "").startswith("https://")
            or (request.client is not None and request.client.host in LOOPBACK_PEERS
                and request.headers.get("x-forwarded-proto") == "https"))


def _sign_in(user: User, settings: Settings, request: Request, response: Response) -> dict:
    Profiles(settings).upsert(user)
    response.set_cookie(COOKIE, make_session(user, settings), max_age=SESSION_SECONDS, httponly=True,
                        samesite="lax", secure=_https(request, settings))
    return _me(user, settings)


@router.get("/api/config")
def config(request: Request):
    s = _settings(request)
    return {"supabase_url": s.supabase_url, "supabase_anon_key": s.supabase_anon_key, "dev_auth": s.dev_auth}


@router.post("/api/session", dependencies=[Depends(post_guard)])
def session(body: dict, request: Request, response: Response):  # plain def: the JWKS fetch blocks, so it runs in the threadpool
    s = _settings(request)
    try:
        token = body["access_token"]
        claims = verify_supabase_token(token, s)
        email = claims["email"].lower()
        name = (claims.get("user_metadata") or {}).get("full_name") or email.split("@")[0]
        google = (claims.get("app_metadata") or {}).get("provider") == "google"
        user = User(claims["sub"], email, name, may_be_admin(email, google, s), google)
    except (PermissionError, KeyError, TypeError, ValueError, AttributeError):
        raise HTTPException(401, "bad token")
    if not has_access(user, s):  # signing in is asking to play: onto the waitlist
        Waitlist(s).join(email)
    return _sign_in(user, s, request, response)


@router.post("/api/dev-login", dependencies=[Depends(post_guard)])
async def dev_login(request: Request, response: Response):
    s = _settings(request)
    if not s.dev_auth:
        raise HTTPException(404)
    try:
        name = str((await request.json())["name"]).strip()[:40]
    except (KeyError, TypeError, ValueError):
        name = ""
    if not name:
        raise HTTPException(400, "name needed")
    email = name.lower() + "@dev.local"
    return _sign_in(User("dev-" + name, email, name, dev_admin(s)), s, request, response)


@router.post("/api/logout", dependencies=[Depends(post_guard)])
def logout(response: Response):
    response.delete_cookie(COOKIE)
    return {"ok": True}


@router.get("/api/me")
def me(request: Request, user: User = Depends(current_user)):
    return _me(user, _settings(request))
