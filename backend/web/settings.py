"""Server settings, read once from the environment."""
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    supabase_url: str | None
    supabase_anon_key: str | None
    supabase_service_key: str | None
    supabase_jwt_secret: str | None
    session_secret: str
    admin_emails: frozenset[str]
    dev_auth: bool
    public_origin: str | None
    agent_pace: bool
    data_dir: Path
    smtp_host: str | None = None  # invite emails; unset: invites are recorded but not sent
    smtp_port: int = 587  # 465: SSL from the start, anything else: STARTTLS
    smtp_user: str | None = None
    smtp_password: str | None = None
    mail_from: str | None = None
    waitlist: bool = True  # ARENA_WAITLIST=off: every Google sign-in may play, no invite needed

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ.get
        data_dir = (BACKEND_DIR / env("ARENA_WEB_DATA_DIR", "web_data")).resolve()
        public_origin = env("ARENA_PUBLIC_ORIGIN") or None
        secret = env("ARENA_SESSION_SECRET")
        if not secret:  # generated once, then kept so sessions survive a restart
            file = data_dir / "session_secret"
            if not file.exists():
                data_dir.mkdir(parents=True, exist_ok=True)
                fd = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w") as f:
                    f.write(secrets.token_urlsafe(32))
            secret = file.read_text().strip()
        return cls(
            supabase_url=env("SUPABASE_URL") or None,
            supabase_anon_key=env("SUPABASE_ANON_KEY") or None,
            supabase_service_key=env("SUPABASE_SERVICE_KEY") or None,
            supabase_jwt_secret=env("SUPABASE_JWT_SECRET") or None,
            session_secret=secret,
            admin_emails=frozenset(e.strip().lower() for e in env("ARENA_ADMIN_EMAILS", "").split(",") if e.strip()),
            dev_auth=env("ARENA_DEV_AUTH") == "1" and public_origin is None,  # never on a public server
            public_origin=public_origin,
            agent_pace=env("ARENA_AGENT_PACE", "1") != "0",
            data_dir=data_dir,
            smtp_host=env("ARENA_SMTP_HOST") or None,
            smtp_port=int(env("ARENA_SMTP_PORT") or 587),
            smtp_user=env("ARENA_SMTP_USER") or None,
            smtp_password=env("ARENA_SMTP_PASSWORD") or None,
            mail_from=env("ARENA_MAIL_FROM") or env("ARENA_SMTP_USER") or None,
            waitlist=env("ARENA_WAITLIST", "on").lower() != "off",
        )
