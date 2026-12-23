"""Record the short hover clips on the home page's game cards: frontend/previews/<game>.mp4.

    uv run --with playwright --with pyjwt python scripts/record_previews.py [--bluff-dir DIR] [--only mafia,poker]

Starts a throwaway server on a spare port (loopback, no API key, its own empty web data dir), signs in as
a made-up admin so the saved replays open, records each replay at 16x from a point in the middle, and
trims that to a small silent MP4 with ffmpeg. Needs backend/.venv, ffmpeg and a chromium for Playwright.
Re-run it when a game's screen changes; pick other games in CLIPS.
"""
import argparse
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import jwt
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
OUT = ROOT / "frontend" / "previews"
ADMIN = "previews@localhost"
VIEW = {"width": 1280, "height": 600}   # about the shape of a card's art panel, so little is cropped
SECONDS = 10

# game -> (saved game id, where to start as a share of its events)
CLIPS = {
    "mafia": ("0003", 0.35),
    "misinformation": ("0042", 0.35),
    "senate": ("0001", 0.3),
    "poker": ("0002", 0.3),
    "bluff": ("0001", 0.3),
}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_up(base, proc):
    for _ in range(100):
        if proc.poll() is not None:
            sys.exit("the server stopped while starting")
        try:
            urllib.request.urlopen(base + "/", timeout=1)
            return
        except OSError:
            time.sleep(0.2)
    sys.exit("the server did not start")


def chromium():
    return os.environ.get("CHROMIUM") or shutil.which("chromium") or str(Path.home() / ".local/bin/chromium")


SCRUB = "document.querySelector('input[type=range]')"


def loaded_total(page):
    """The replay's event count once it stops growing (the events stream in), else 0."""
    last, steady = -1, 0
    for _ in range(60):
        n = page.evaluate(f"+{SCRUB}?.max || 0")
        steady = steady + 1 if n == last and n else 0
        if steady >= 3:
            return n
        last = n
        page.wait_for_timeout(500)
    return 0


def record(browser, base, cookie, game, gid, share, tmp):
    ctx = browser.new_context(viewport=VIEW, record_video_dir=str(tmp), record_video_size=VIEW)
    ctx.add_cookies([{"name": "arena_session", "value": cookie, "url": base}])
    page = ctx.new_page()
    began = time.monotonic()
    page.goto(f"{base}/{game}/?game={gid}&at=end&speed=16&god=1&reveal=1", wait_until="networkidle")
    total = loaded_total(page)
    if not total:
        ctx.close()
        sys.exit(f"{game} {gid}: the replay did not load (no events)")
    page.goto(f"{base}/{game}/?game={gid}&at={int(total * share)}&speed=16&god=1&reveal=1", wait_until="networkidle")
    loaded_total(page)
    page.wait_for_timeout(2500)   # the scene and fonts settle
    page.mouse.move(VIEW["width"] - 2, 2)   # no hover tooltips in the clip
    at = page.evaluate(f"+{SCRUB}.value")
    for _ in range(3):
        page.keyboard.press(" ")   # play: both replay players take the space bar
        try:
            page.wait_for_function(f"+{SCRUB}.value > {at}", timeout=4000)
            break
        except Exception:
            pass
    else:
        ctx.close()
        sys.exit(f"{game} {gid}: the replay would not play")
    start = time.monotonic() - began
    page.wait_for_timeout(SECONDS * 1000 + 300)
    video = page.video
    ctx.close()
    raw = Path(video.path())
    out = OUT / f"{game}.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{start:.2f}", "-i", str(raw), "-t", str(SECONDS),
                    "-an", "-vf", "fps=24,scale=720:-2", "-c:v", "libx264", "-preset", "slow", "-crf", "30",
                    "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)], check=True)
    print(f"{game}: {out.relative_to(ROOT)} {out.stat().st_size // 1024} KB")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--bluff-dir", help="saved Bluff games (default backend/bluff_games)")
    ap.add_argument("--only", help="comma-separated games to record")
    args = ap.parse_args()
    games = args.only.split(",") if args.only else list(CLIPS)
    OUT.mkdir(exist_ok=True)
    port, secret = free_port(), secrets.token_urlsafe(32)
    base = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory() as tmp:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENROUTER", "SUPABASE", "ARENA_"))}
        env.update(ARENA_SESSION_SECRET=secret, ARENA_WEB_DATA_DIR=str(Path(tmp) / "web"), ARENA_ADMIN_EMAILS=ADMIN)
        if args.bluff_dir:
            env["BLUFF_GAMES_DIR"] = str(Path(args.bluff_dir).resolve())
        proc = subprocess.Popen([str(BACKEND / ".venv/bin/python"), "server.py", "--port", str(port)], cwd=BACKEND,
                                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            wait_up(base, proc)
            cookie = jwt.encode({"id": "previews", "email": ADMIN, "name": "Previews", "is_admin": True, "google": True,
                                 "exp": int(time.time()) + 3600}, secret, algorithm="HS256")
            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=chromium())
                for game in games:
                    record(browser, base, cookie, game, *CLIPS[game], Path(tmp))
                browser.close()
        finally:
            proc.terminate()
            proc.wait(10)


if __name__ == "__main__":
    main()
