"""Rate caps for the routes that cost something: an email, an OpenRouter call, a row anyone may add."""
import ipaddress
import threading
import time
from collections import deque

from fastapi import HTTPException, Request

from .auth import LOOPBACK_PEERS

_hits: dict[tuple[str, str], deque] = {}  # ponytail: in memory, per process; a shared store if the server ever scales out
_lock = threading.Lock()


def client_ip(request: Request) -> str:
    """The visitor's address: our own reverse proxy's X-Forwarded-For when the peer is loopback. An IPv6
    address counts as its /64, which one machine usually owns whole."""
    peer = request.client.host if request.client else "?"
    forwarded = request.headers.get("x-forwarded-for")
    ip = forwarded.split(",")[-1].strip() if peer in LOOPBACK_PEERS and forwarded else peer
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    return str(ipaddress.ip_network(f"{addr}/64", strict=False)) if addr.version == 6 else ip


def check(bucket: str, who: str, most: int, per_s: float, clock=time.monotonic) -> None:
    """429 once `who` has hit `bucket` `most` times in the last `per_s` seconds."""
    now = clock()
    with _lock:
        if len(_hits) > 10_000:  # forget whoever has no recent hit
            for k in [k for k, v in _hits.items() if not v or v[-1] <= now - 24 * 3600]:
                del _hits[k]
        hits = _hits.setdefault((bucket, who), deque())
        while hits and hits[0] <= now - per_s:
            hits.popleft()
        if len(hits) >= most:
            raise HTTPException(429, "too many tries, please wait a little")
        hits.append(now)


def reset() -> None:  # tests
    with _lock:
        _hits.clear()
