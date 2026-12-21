"""People's own OpenRouter keys. Held in this process's memory only: never written to disk, Supabase, a
game's files or a log. A server restart forgets them, and each person pastes theirs again."""
import re
import threading
import time

import requests
from fastapi import APIRouter, Depends, HTTPException, Request

from llm_players.llm_constants import MOCK_MODEL_NAME
from llm_players.openrouter_llm import BASE_URL

from . import limits
from .auth import User, current_user, post_guard

router = APIRouter()
KEY = re.compile(r"[A-Za-z0-9_\-]{20,200}")
MODEL = re.compile(r"[a-z0-9][\w.\-]*/[\w.:\-]+")
CHECKS_PER_HOUR = 10
MODELS_TTL_S = 3600

_keys: dict[str, str] = {}  # user id -> key
_lock = threading.Lock()
_models = {"ids": None, "at": -1e9}


def get(user_id: str) -> str | None:
    with _lock:
        return _keys.get(user_id)


def _hint(key: str) -> str:
    return "…" + key[-4:]


def check_key(key: str) -> dict:
    """OpenRouter's view of the key: its credit. ValueError when OpenRouter refuses it."""
    try:
        r = requests.get(f"{BASE_URL}/key", headers={"Authorization": f"Bearer {key}"}, timeout=10)
    except requests.RequestException:
        raise HTTPException(502, "OpenRouter did not answer, try again")
    if r.status_code in (401, 403):
        raise ValueError("OpenRouter does not accept this key")
    try:
        r.raise_for_status()
        data = r.json()["data"]
        if not isinstance(data, dict):
            raise TypeError
    except (requests.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(502, "OpenRouter did not answer, try again")
    return {"limit": data.get("limit"), "usage": data.get("usage"), "remaining": data.get("limit_remaining")}


def openrouter_models() -> list[str] | None:
    """Every model id OpenRouter lists (public, cached an hour); None when it can't be read."""
    if time.monotonic() - _models["at"] > (MODELS_TTL_S if _models["ids"] else 60):  # a failed read: retry in a minute
        _models["at"] = time.monotonic()
        try:
            r = requests.get(f"{BASE_URL}/models", timeout=10)
            r.raise_for_status()
            _models["ids"] = sorted(m["id"] for m in r.json()["data"])
        except (requests.RequestException, ValueError, KeyError, TypeError):
            pass  # keep the last list read, if any
    return _models["ids"]


def any_model(listed: list[str] | None):
    """The check for a host with their own key: any OpenRouter model, or mock. `listed` is
    openrouter_models(), read beforehand: the check runs under the rooms lock, so it makes no call."""
    listed = set(listed) if listed is not None else None

    def ok(model) -> bool:
        if model == MOCK_MODEL_NAME:
            return True
        if not isinstance(model, str) or not MODEL.fullmatch(model):
            return False
        return listed is None or model in listed  # OpenRouter unreachable: the game itself will say if it's wrong
    return ok


@router.get("/api/key")
def mine(user: User = Depends(current_user)):
    key = get(user.id)
    return {"set": bool(key), "hint": _hint(key) if key else None}


@router.post("/api/key", dependencies=[Depends(post_guard)])
def save(body: dict, request: Request, user: User = Depends(current_user)):
    """{"key": "..."} checks the key with OpenRouter and keeps it; {"key": ""} forgets it."""
    key = body.get("key")
    if key in ("", None):
        with _lock:
            _keys.pop(user.id, None)
        return {"set": False, "hint": None}
    key = key.strip() if isinstance(key, str) else ""
    if not KEY.fullmatch(key):
        raise HTTPException(400, "that doesn't look like an OpenRouter key")
    limits.check("key", user.id, CHECKS_PER_HOUR, 3600)
    try:
        credit = check_key(key)
    except ValueError as e:
        raise HTTPException(400, str(e))
    with _lock:
        _keys[user.id] = key
    return {"set": True, "hint": _hint(key), **credit}


@router.get("/api/key/models", dependencies=[Depends(current_user)])
def models():
    return openrouter_models() or []


def forget_all() -> None:  # tests
    with _lock:
        _keys.clear()
    _models.update(ids=None, at=-1e9)
