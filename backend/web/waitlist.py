"""The waitlist: anyone may ask to play; an admin lets people in, and each invite is an email."""
import re
import smtplib
import ssl
from email.message import EmailMessage

from fastapi import APIRouter, Depends, HTTPException, Request

from . import limits
from .auth import User, own_origin, post_guard, require_admin
from .profiles import Waitlist

router = APIRouter()
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
MAX_EMAIL = 254
JOINS_PER_HOUR = 5  # per visitor address
ALL_JOINS_PER_HOUR = 300  # everyone together: a bot with many addresses can't flood the list
MAX_INVITES = 50  # per request


def clean_email(value) -> str:
    if not isinstance(value, str) or len(value.strip()) > MAX_EMAIL or not EMAIL.fullmatch(value.strip()):
        raise HTTPException(400, "that doesn't look like an email address")
    return value.strip().lower()


@router.post("/api/waitlist", dependencies=[Depends(post_guard)])
def join(body: dict, request: Request):
    limits.check("waitlist", limits.client_ip(request), JOINS_PER_HOUR, 3600)
    limits.check("waitlist-all", "", ALL_JOINS_PER_HOUR, 3600)
    Waitlist(request.app.state.settings).join(clean_email(body.get("email")))
    return {"ok": True}  # the same answer for a new, waiting or invited email: the list stays private


@router.get("/api/admin/waitlist", dependencies=[Depends(require_admin)])
def waitlist(request: Request):
    return sorted(Waitlist(request.app.state.settings).all(), key=lambda r: r["joined_at"])


@router.post("/api/admin/waitlist/invite", dependencies=[Depends(post_guard)])
def invite(body: dict, request: Request, admin: User = Depends(require_admin)):
    """Lets each email in (also one not on the list) and mails it; a second invite mails it again."""
    emails = body.get("emails")
    if not isinstance(emails, list) or not 0 < len(emails) <= MAX_INVITES:
        raise HTTPException(400, f"emails must be a list of 1 to {MAX_INVITES} addresses")
    emails = list(dict.fromkeys(clean_email(e) for e in emails))
    s = request.app.state.settings
    link = (s.public_origin or own_origin(request)).rstrip("/") + "/play/"
    for email in emails:  # let in first: the invite stands even if no email goes (the admin can send the link)
        Waitlist(s).invite(email)
    errors = send_invites(s, emails, link)
    return [{"email": e, "sent": True} if errors.get(e) is None else {"email": e, "sent": False, "error": errors[e]}
            for e in emails]


def _why(e: Exception) -> str:
    return str(e) or type(e).__name__


def send_invites(settings, emails: list[str], link: str) -> dict[str, str | None]:
    """One SMTP connection for the batch: each email's error, or None when it went."""
    if not (settings.smtp_host and settings.mail_from):
        return dict.fromkeys(emails, "email is not set up on the server (ARENA_SMTP_HOST, ARENA_MAIL_FROM)")
    try:
        server = _connect(settings)
    except Exception as e:  # unreachable or refused: no point trying each address
        return dict.fromkeys(emails, _why(e))
    errors = {}
    with server:
        for to in emails:
            msg = EmailMessage()
            msg["Subject"] = "You're in: come play Deception Arena"
            msg["From"], msg["To"] = settings.mail_from, to
            msg.set_content(f"Your spot on the Deception Arena waitlist came up.\n\n"
                            f"Sign in with Google as {to} and start playing:\n{link}\n\n"
                            f"Trust no one. Outbluff everyone.\n")
            try:
                server.send_message(msg)
                errors[to] = None
            except smtplib.SMTPRecipientsRefused as e:  # this address only
                errors[to] = _why(e)
            except Exception as e:  # the connection is gone: the rest can't go either
                for rest in emails[emails.index(to):]:
                    errors.setdefault(rest, _why(e))
                break
    return errors


def _connect(settings):
    context = ssl.create_default_context()
    ssl_now = settings.smtp_port == 465
    server = (smtplib.SMTP_SSL(settings.smtp_host, 465, timeout=15, context=context) if ssl_now
              else smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15))
    try:
        if not ssl_now:
            server.starttls(context=context)
        if settings.smtp_user:
            server.login(settings.smtp_user, settings.smtp_password or "")
    except Exception:
        server.close()
        raise
    return server
