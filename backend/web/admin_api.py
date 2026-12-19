"""The admin API: AI-run data, tables, budget and launchers (docs/ARENA_CONTRACT.md §8).
Thin wrappers over server.py's functions."""
import json
import posixpath
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse

import server
from .auth import current_user, post_guard, require_admin

router = APIRouter()
admin = [Depends(require_admin)]


@router.get("/api/games", dependencies=admin)
def games():
    return {game: server.summary(game) for game in server.GAMES}


@router.get("/api/tables", dependencies=admin)
def tables(game: str = ""):
    if game not in server.GAMES:
        return JSONResponse({"error": f"game must be one of: {', '.join(server.GAMES)}"}, 400)
    return server.tables(game)


@router.get("/api/models", dependencies=[Depends(current_user)])  # lobbies need it
def models():
    return server.read_json(server.CONFIG_DIR / "models.json", [])


@router.get("/api/budget", dependencies=admin)
def budget():
    return server.budget()


@router.get("/api/launches", dependencies=admin)
def launches():
    return server.launches()


async def _run(request: Request, action):
    raw = await request.body()
    if not 0 < len(raw) <= server.MAX_BODY_BYTES:
        return JSONResponse({"error": f"the body must be 1 to {server.MAX_BODY_BYTES} bytes"}, 413)
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return JSONResponse({"error": "the body must be a JSON object"}, 400)
    status, content = await run_in_threadpool(action, body)  # launch() blocks on the table check
    return JSONResponse(content, status)


@router.post("/api/launch", dependencies=[Depends(post_guard), *admin])
async def launch(request: Request):
    return await _run(request, server.launch)


@router.post("/api/stop", dependencies=[Depends(post_guard), *admin])
async def stop(request: Request):
    return await _run(request, server.stop)


@router.get("/{game}/games/{rest:path}", dependencies=admin)
def data(game: str, rest: str):
    if game not in server.GAMES:
        raise HTTPException(404)
    root = server.games_dir(game)
    path = posixpath.normpath(unquote(f"/{game}/games/{rest}"))  # "/mafia/games/./index%2ejson" too
    if path in server.FILTERED_INDEXES:
        if not (root / "index.json").exists():
            raise HTTPException(404)  # the viewer treats it as "no games yet"
        return server.index_entries(game)
    try:
        file = (root / rest.lstrip("/")).resolve()
    except (OSError, ValueError):  # e.g. a null byte
        raise HTTPException(404)
    if root not in file.parents or not file.is_file():
        raise HTTPException(404)
    return FileResponse(file)
