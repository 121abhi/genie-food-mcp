from types import SimpleNamespace as NS

import pytest

from app.errors import DomainError
from app.services import guards


def user(diet="veg", allergens=()):
    return NS(diet=diet, allergens=list(allergens))


def dish(veg="veg", jain=False, allergens=(), name="Test Dish"):
    return NS(id="D0001", name=name, veg_type=veg, jain_friendly=jain, allergens=list(allergens))


def rest(is_open=True):
    return NS(id="R001", name="Test Kitchen", is_open=is_open)


@pytest.mark.parametrize(
    "diet,veg,jain,allowed",
    [
        ("veg", "veg", False, True),
        ("veg", "egg", False, False),
        ("veg", "nonveg", False, False),
        ("eggetarian", "veg", False, True),
        ("eggetarian", "egg", False, True),
        ("eggetarian", "nonveg", False, False),
        ("jain", "veg", True, True),
        ("jain", "veg", False, False),
        ("jain", "egg", True, False),
        ("jain", "nonveg", True, False),
        ("nonveg", "nonveg", False, True),
        ("nonveg", "egg", False, True),
        ("nonveg", "veg", False, True),
    ],
)
def test_diet_matrix(diet, veg, jain, allowed):
    assert guards.is_dish_safe(user(diet), dish(veg, jain)) is allowed


@pytest.mark.parametrize(
    "user_allergens,dish_allergens,blocked",
    [
        (["peanut"], ["peanut"], True),
        (["Peanut "], ["peanut"], True),
        (["groundnut"], ["peanut"], True),
        (["peanuts"], ["Peanut"], True),
        (["nuts"], ["peanut"], True),
        (["nuts"], ["tree nut"], True),
        (["peanut"], ["tree nut"], False),
        (["tree_nut"], ["cashew"], True),
        (["milk"], ["Dairy"], True),
        (["dairy"], ["paneer"], True),
        (["gluten"], ["wheat"], True),
        (["soya"], ["soy"], True),
        (["prawn"], ["shellfish"], True),
        (["kiwi"], ["Kiwi"], True),  # unknown terms still match by text
        (["kiwi"], ["peanut"], False),
        ([], ["peanut"], False),
        (["peanut"], [], False),
    ],
)
def test_allergen_matching(user_allergens, dish_allergens, blocked):
    v = guards.dish_violation(user("nonveg", user_allergens), dish("veg", allergens=dish_allergens))
    assert (v is not None) is blocked
    if blocked:
        assert v[0] == "ALLERGEN_VIOLATION"


def test_check_dish_raises_stable_codes():
    with pytest.raises(DomainError) as e:
        guards.check_dish(user("veg"), dish("egg"), rest())
    assert e.value.code == "DIET_VIOLATION"

    with pytest.raises(DomainError) as e:
        guards.check_dish(user("veg", ["peanut"]), dish("veg", allergens=["peanut"]), rest())
    assert e.value.code == "ALLERGEN_VIOLATION"
    assert e.value.details["allergens"] == ["peanut"]

    with pytest.raises(DomainError) as e:
        guards.check_dish(user("veg"), dish("veg"), rest(is_open=False))
    assert e.value.code == "RESTAURANT_CLOSED"

    guards.check_dish(user("veg"), dish("veg"), rest())  # no error


def test_unmapped_terms_reported():
    assert guards.unmapped_allergen_terms(["peanut", "Dairy", "kiwi", "tree nut", "nuts"]) == ["kiwi"]
