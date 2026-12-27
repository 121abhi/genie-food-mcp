from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import hash_password, issue_token, verify_password
from ..db import get_db
from ..deps import get_current_user
from ..errors import DomainError
from ..models import User
from ..schemas import AuthOut, LoginIn, ProfileUpdate, SignupIn, UserOut
from ..services.eta import canonical_city, city_centroid

router = APIRouter(tags=["auth"])


def _clean_city(city: str | None) -> str | None:
    if city is None:
        return None
    return canonical_city(city) or city.strip() or None


@router.post("/api/auth/signup", response_model=AuthOut, status_code=201)
def signup(body: SignupIn, db: Session = Depends(get_db)) -> AuthOut:
    if db.scalar(select(User.id).where(User.email == body.email)):
        raise DomainError("EMAIL_TAKEN", "An account with this email already exists.", status=409)
    lat, lng = body.address_lat, body.address_lng
    if lat is None or lng is None:
        centroid = city_centroid(body.city)
        if centroid:
            lat, lng = centroid
    user = User(
        email=body.email,
        password_hash=hash_password(body.password),
        name=body.name,
        diet=body.diet,
        allergens=body.allergens,
        city=_clean_city(body.city),
        default_budget_inr=body.default_budget_inr,
        address_text=body.address_text,
        address_lat=lat,
        address_lng=lng,
    )
    db.add(user)
    db.commit()
    token = issue_token(db, user, "login")
    return AuthOut(token=token, user=UserOut.model_validate(user))


@router.post("/api/auth/login", response_model=AuthOut)
def login(body: LoginIn, db: Session = Depends(get_db)) -> AuthOut:
    user = db.scalar(select(User).where(User.email == body.email))
    if user is None or not verify_password(user.password_hash, body.password):
        raise DomainError("INVALID_CREDENTIALS", "Wrong email or password.", status=401)
    token = issue_token(db, user, "login")
    return AuthOut(token=token, user=UserOut.model_validate(user))


@router.get("/api/me", response_model=UserOut)
def get_me(user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(user)


@router.put("/api/me", response_model=UserOut)
def update_me(
    body: ProfileUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserOut:
    data = body.model_dump(exclude_unset=True)
    if "city" in data:
        data["city"] = _clean_city(data["city"])
        if "address_lat" not in data and "address_lng" not in data:
            centroid = city_centroid(data["city"])
            if centroid:
                data["address_lat"], data["address_lng"] = centroid
    for key, value in data.items():
        if key == "diet" and value is None:
            continue
        setattr(user, key, value)
    db.commit()
    return UserOut.model_validate(user)
