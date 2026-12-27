"""Diet, allergen and restaurant-open rules. This is the safety layer: every path that can put a dish
in a cart or an order goes through check_dish(), and search/menu hide anything is_dish_safe() rejects.

Allergen matching is deliberately conservative: user and dish terms are mapped to canonical tags, and
a generic "nuts" from the user blocks both peanut and tree-nut dishes.
"""

from collections.abc import Iterable
from typing import Any

from ..errors import DomainError

# canonical tag -> spellings that mean it. Extend after reading the seed script's allergen vocabulary.
_CANON: dict[str, set[str]] = {
    "peanut": {"peanut", "peanuts", "groundnut", "groundnuts", "ground nut", "monkey nut"},
    "tree_nut": {
        "tree nut", "tree nuts", "treenut", "treenuts", "almond", "almonds", "cashew", "cashews",
        "walnut", "walnuts", "pistachio", "pistachios", "hazelnut", "hazelnuts", "pecan", "pecans",
    },
    "dairy": {
        "dairy", "milk", "lactose", "cheese", "butter", "ghee", "curd", "yogurt", "yoghurt", "cream", "paneer",
    },
    "egg": {"egg", "eggs"},
    "gluten": {"gluten", "wheat", "maida"},
    "soy": {"soy", "soya", "soybean", "soybeans"},
    "shellfish": {"shellfish", "prawn", "prawns", "shrimp", "crab", "lobster"},
    "fish": {"fish"},
    "sesame": {"sesame", "til"},
    "mustard": {"mustard"},
}
_GENERIC_NUTS = {"nut", "nuts"}  # ambiguous: treat as every kind of nut

_REVERSE: dict[str, str] = {term: tag for tag, terms in _CANON.items() for term in terms}


def _norm(term: str) -> str:
    return " ".join(str(term).strip().lower().replace("_", " ").replace("-", " ").split())


def canon_tags(term: str) -> set[str]:
    t = _norm(term)
    if not t:
        return set()
    if t in _GENERIC_NUTS:
        return {"peanut", "tree_nut"}
    return {_REVERSE.get(t, t)}


def _tags(terms: Iterable[str] | None) -> set[str]:
    out: set[str] = set()
    for t in terms or []:
        out |= canon_tags(t)
    return out


def unmapped_allergen_terms(vocabulary: Iterable[str]) -> list[str]:
    """Dataset allergen terms the alias table does not know (they still match by exact text)."""
    return sorted({_norm(v) for v in vocabulary if _norm(v) not in _REVERSE and _norm(v) not in _GENERIC_NUTS})


def diet_allows(diet: str, veg_type: str, jain_friendly: bool) -> bool:
    if diet == "nonveg":
        return True
    if diet == "eggetarian":
        return veg_type in ("veg", "egg")
    if diet == "jain":
        return veg_type == "veg" and bool(jain_friendly)
    return veg_type == "veg"  # veg (and any unknown value falls back to the strictest rule)


def dish_violation(user: Any, dish: Any) -> tuple[str, str, dict[str, Any]] | None:
    """Return (code, message, details) if the user must not eat this dish, else None."""
    if not diet_allows(user.diet, dish.veg_type, dish.jain_friendly):
        reason = "is not Jain-friendly" if user.diet == "jain" and dish.veg_type == "veg" else f"is {dish.veg_type}"
        return (
            "DIET_VIOLATION",
            f"'{dish.name}' {reason}, which does not fit a {user.diet} diet.",
            {"dish_id": dish.id, "diet": user.diet, "veg_type": dish.veg_type, "jain_friendly": dish.jain_friendly},
        )
    user_tags = _tags(user.allergens)
    if user_tags:
        hit = [a for a in (dish.allergens or []) if canon_tags(a) & user_tags]
        if hit:
            return (
                "ALLERGEN_VIOLATION",
                f"'{dish.name}' contains {', '.join(sorted(set(hit)))}, which conflicts with the user's allergens.",
                {"dish_id": dish.id, "allergens": sorted(set(hit))},
            )
    return None


def is_dish_safe(user: Any, dish: Any) -> bool:
    return dish_violation(user, dish) is None


def check_dish(user: Any, dish: Any, restaurant: Any) -> None:
    """Raise DomainError unless this dish may be ordered by this user right now."""
    if not restaurant.is_open:
        raise DomainError(
            "RESTAURANT_CLOSED",
            f"{restaurant.name} is closed and cannot take orders.",
            status=409,
            details={"restaurant_id": restaurant.id},
        )
    v = dish_violation(user, dish)
    if v:
        code, message, details = v
        raise DomainError(code, message, status=422, details=details)
