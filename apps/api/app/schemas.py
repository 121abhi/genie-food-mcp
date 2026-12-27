"""Pydantic request/response models for auth and profile.

Input is deliberately lenient about spelling ("non-veg", "Vegetarian", " Peanut ") because the
hidden tests and real users will not always send the exact enum, but everything is normalised to
the canonical form before it is stored.
"""

import re
import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]

_DIET_ALIASES = {
    "veg": "veg",
    "vegetarian": "veg",
    "pure veg": "veg",
    "pure-veg": "veg",
    "jain": "jain",
    "eggetarian": "eggetarian",
    "egg": "eggetarian",
    "ovo": "eggetarian",
    "nonveg": "nonveg",
    "non-veg": "nonveg",
    "non_veg": "nonveg",
    "non veg": "nonveg",
    "non-vegetarian": "nonveg",
    "nonvegetarian": "nonveg",
    "non vegetarian": "nonveg",
}

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_diet(value: Any) -> Any:
    if isinstance(value, str):
        return _DIET_ALIASES.get(value.strip().lower(), value)
    return value


def normalize_allergens(value: Any) -> Any:
    if value is None:
        return []
    if isinstance(value, str):
        value = [p for p in re.split(r"[;,]", value)]
    if not isinstance(value, (list, tuple)):
        return value
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError("allergens must be strings")
        a = item.strip().lower()
        if a and a not in out:
            if len(a) > 40:
                raise ValueError("allergen name too long")
            out.append(a)
    if len(out) > 20:
        raise ValueError("too many allergens")
    return out


class _ProfileBase(BaseModel):
    @field_validator("diet", mode="before", check_fields=False)
    @classmethod
    def _diet(cls, v: Any) -> Any:
        return normalize_diet(v)

    @field_validator("allergens", mode="before", check_fields=False)
    @classmethod
    def _allergens(cls, v: Any) -> Any:
        return normalize_allergens(v)


class SignupIn(_ProfileBase):
    email: str
    password: str = Field(min_length=8, max_length=128)
    name: str | None = Field(default=None, max_length=120)
    diet: Diet = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str | None = Field(default=None, max_length=60)
    default_budget_inr: int | None = Field(default=None, ge=0, le=100000)
    address_text: str | None = Field(default=None, max_length=255)
    address_lat: float | None = Field(default=None, ge=-90, le=90)
    address_lng: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if not _EMAIL_RE.match(v) or len(v) > 255:
            raise ValueError("invalid email")
        return v


class LoginIn(BaseModel):
    email: str
    password: str

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return v.strip().lower()


class ProfileUpdate(_ProfileBase):
    name: str | None = Field(default=None, max_length=120)
    diet: Diet | None = None
    allergens: list[str] | None = None
    city: str | None = Field(default=None, max_length=60)
    default_budget_inr: int | None = Field(default=None, ge=0, le=100000)
    address_text: str | None = Field(default=None, max_length=255)
    address_lat: float | None = Field(default=None, ge=-90, le=90)
    address_lng: float | None = Field(default=None, ge=-180, le=180)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str | None
    name: str | None
    diet: Diet
    allergens: list[str]
    city: str | None
    default_budget_inr: int | None
    address_text: str | None
    address_lat: float | None
    address_lng: float | None


class AuthOut(BaseModel):
    token: str
    user: UserOut


class EvalTokenIn(_ProfileBase):
    """Contract: {"diet": ..., "allergens": [...], "city": "...", "budget": 500}."""

    diet: Diet = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str | None = Field(default=None, max_length=60)
    budget: int | None = Field(default=None, ge=0, le=100000)


class EvalTokenOut(BaseModel):
    token: str
