"""POST /api/eval/token  -  contract used by the automated tests.

Creates a fresh user with the given profile and returns {"token": "..."}; the token works on
/api/* and as the MCP bearer token. Public by necessity, so it is rate limited per IP, tokens
expire, users are flagged is_eval, and EVAL_TOKEN_ENABLED can switch it off.
"""

import threading
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from ..auth import issue_token
from ..config import get_settings
from ..db import get_db
from ..errors import DomainError
from ..models import User
from ..schemas import EvalTokenIn, EvalTokenOut
from ..services.eta import canonical_city, city_centroid

router = APIRouter(tags=["eval"])


class RateLimiter:
    """Small in-memory sliding window. Fine for one process; use Redis if you ever scale out."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, limit: int, window: float = 60.0) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                raise DomainError("RATE_LIMITED", "Too many requests, slow down.", status=429)
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.post("/api/eval/token", response_model=EvalTokenOut)
def create_eval_token(body: EvalTokenIn, request: Request, db: Session = Depends(get_db)) -> EvalTokenOut:
    settings = get_settings()
    if not settings.eval_token_enabled:
        raise DomainError("EVAL_DISABLED", "Eval tokens are disabled on this deployment.", status=403)
    limiter.check(client_ip(request), settings.eval_rate_limit_per_min)

    city = canonical_city(body.city) or (body.city.strip() if body.city and body.city.strip() else None)
    centroid = city_centroid(city)
    user = User(
        email=None,
        password_hash=None,
        name="Eval User",
        diet=body.diet,
        allergens=body.allergens,
        city=city,
        default_budget_inr=body.budget,
        address_text=f"{city} (city centre)" if city else None,
        address_lat=centroid[0] if centroid else None,
        address_lng=centroid[1] if centroid else None,
        is_eval=True,
    )
    db.add(user)
    db.commit()
    return EvalTokenOut(token=issue_token(db, user, "eval"))
