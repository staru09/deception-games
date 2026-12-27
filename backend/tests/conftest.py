import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # backend/, for `import web`

import records  # noqa: E402
from web.app import create_app  # noqa: E402


@pytest.fixture(autouse=True)
def no_real_supabase(monkeypatch):
    # a developer's exported keys must never reach a test; tests that need a fake set their own
    for var in ("SUPABASE_URL", "SUPABASE_SERVICE_KEY", "SUPABASE_ANON_KEY", "SUPABASE_JWT_SECRET"):
        monkeypatch.delenv(var, raising=False)
    records.reset()
    yield
    records.reset()


TEST_JWT_SECRET = "test-supabase-jwt-secret-0123456789"
TEST_ADMIN_EMAIL = "admin@example.com"


def arena_env(monkeypatch, tmp_path):
    """The test server's environment: data dirs under tmp_path, dev login, no pacing, no network."""
    for var in ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_KEY", "SUPABASE_JWT_SECRET",
                "ARENA_PUBLIC_ORIGIN"):
        monkeypatch.delenv(var, raising=False)
    for var, name in {"ARENA_WEB_DATA_DIR": "web_data", "ARENA_LAUNCHES_DIR": "launches",
                      "LLMAFIA_GAMES_DIR": "mafia_games", "SENATE_GAMES_DIR": "senate_games",
                      "POKER_GAMES_DIR": "poker_games", "SENATE_MIXED_GAMES_DIR": "senate_mixed_games",
                      "POKER_MIXED_GAMES_DIR": "poker_mixed_games",
                      "BLUFF_GAMES_DIR": "bluff_games", "BLUFF_MIXED_GAMES_DIR": "bluff_mixed_games",
                      "MAFIA_MIXED_GAMES_DIR": "mafia_mixed_games"}.items():
        monkeypatch.setenv(var, str(tmp_path / name))
    for var, value in {"ARENA_DEV_AUTH": "1", "ARENA_AGENT_PACE": "0",
                       "OPENROUTER_BASE_URL": "http://127.0.0.1:9",
                       "ARENA_SESSION_SECRET": "test-session-secret-0123456789abcdef",
                       "SUPABASE_JWT_SECRET": TEST_JWT_SECRET,
                       "ARENA_ADMIN_EMAILS": TEST_ADMIN_EMAIL}.items():
        monkeypatch.setenv(var, value)


@pytest.fixture
def client(tmp_path, monkeypatch):
    arena_env(monkeypatch, tmp_path)
    monkeypatch.setattr("web.app.START_EVERY_S", 3600)  # tests start rooms themselves; test_auto_start calls start_due
    # base_url keeps the Host allowlist real; requests that need it send Origin: http://127.0.0.1
    with TestClient(create_app(), base_url="http://127.0.0.1") as c:
        yield c
