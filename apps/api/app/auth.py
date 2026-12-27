"""Password hashing and opaque bearer tokens.

Tokens are random, shown once, and stored only as a SHA-256 hash, so a database leak does not leak
usable credentials. The same resolver serves REST (deps.py) and the MCP server (Day 2).
"""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .errors import DomainError
from .models import ApiToken, User, utcnow

_ph = PasswordHasher()


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    if not password_hash:
        return False
    try:
        return _ph.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _aware(dt: datetime) -> datetime:
    # SQLite returns naive datetimes; treat them as UTC.
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def issue_token(db: Session, user: User, kind: str) -> str:
    settings = get_settings()
    hours = settings.eval_token_ttl_hours if kind == "eval" else settings.login_token_ttl_hours
    raw = "twg_" + secrets.token_urlsafe(32)
    db.add(
        ApiToken(
            user_id=user.id,
            token_hash=hash_token(raw),
            kind=kind,
            expires_at=utcnow() + timedelta(hours=hours),
        )
    )
    db.commit()
    return raw


def resolve_user_from_token(db: Session, raw: str) -> User:
    """Return the user for a raw bearer token or raise UNAUTHENTICATED."""
    tok = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(raw)))
    if tok is None or tok.revoked_at is not None:
        raise DomainError("UNAUTHENTICATED", "Invalid or revoked token.", status=401)
    if tok.expires_at is not None and _aware(tok.expires_at) < utcnow():
        raise DomainError("UNAUTHENTICATED", "Token expired.", status=401)
    user = db.get(User, tok.user_id)
    if user is None:
        raise DomainError("UNAUTHENTICATED", "Token user no longer exists.", status=401)
    return user


def extract_bearer(header_value: str | None) -> str:
    if not header_value:
        raise DomainError("UNAUTHENTICATED", "Missing Authorization header.", status=401)
    parts = header_value.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise DomainError("UNAUTHENTICATED", "Authorization must be 'Bearer <token>'.", status=401)
    return parts[1].strip()
