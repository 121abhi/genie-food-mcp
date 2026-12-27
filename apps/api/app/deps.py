from fastapi import Depends, Header
from sqlalchemy.orm import Session

from .auth import extract_bearer, resolve_user_from_token
from .db import get_db
from .models import User


def get_current_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    return resolve_user_from_token(db, extract_bearer(authorization))
