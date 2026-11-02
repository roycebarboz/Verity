"""Verifies the identity assertion the Chat API signs for each message.

The assertion is a compact HS256 JWT naming the Customer (`sub`) and the Conversation (`cid`).
Every data Lambda uses only the Customer it names; a Customer ID written by a model is never
trusted.
"""

import base64
import hashlib
import hmac
import json
import time


class InvalidIdentity(Exception):
    pass


def _unb64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def claims_of(token: str | None, key: str, now: float | None = None) -> dict:
    """The claims of a trusted assertion; raises InvalidIdentity if it can't be trusted."""
    try:
        head, payload, sig = (token or "").split(".")
        header = json.loads(_unb64(head))
        claims = json.loads(_unb64(payload))
        given = _unb64(sig)
    except ValueError as e:
        raise InvalidIdentity("malformed identity assertion") from e
    if not isinstance(header, dict) or header.get("alg") != "HS256" or not isinstance(claims, dict):
        raise InvalidIdentity("malformed identity assertion")
    expected = hmac.new(key.encode(), f"{head}.{payload}".encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(expected, given):
        raise InvalidIdentity("invalid identity assertion")
    exp = claims.get("exp")
    if not isinstance(exp, int | float) or exp <= (time.time() if now is None else now):
        raise InvalidIdentity("identity assertion expired")
    customer = claims.get("sub")
    if not isinstance(customer, str) or not customer:
        raise InvalidIdentity("identity assertion names no Customer")
    return claims


def verify(token: str | None, key: str, now: float | None = None) -> str:
    """The Customer ID the assertion names; raises InvalidIdentity if it can't be trusted."""
    return claims_of(token, key, now)["sub"]
