"""Cart rules. One live cart per user, one restaurant per cart, every add goes through guards."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..domain import CartLine, CartOut
from ..errors import DomainError
from ..models import Cart, CartItem, Dish, Restaurant, User
from . import guards
from .catalog import safe_label, user_travel_minutes
from .eta import eta_minutes

MAX_LINE_QTY = 20


@dataclass
class CartSummary:
    lines: list[CartLine]
    subtotal: int
    eta: int | None
    restaurant: Restaurant | None


def get_cart(db: Session, user: User, create: bool = False) -> Cart | None:
    cart = db.scalar(select(Cart).where(Cart.user_id == user.id))
    if cart is None and create:
        cart = Cart(user_id=user.id)
        db.add(cart)
        db.flush()
    return cart


def summarize(db: Session, user: User, cart: Cart | None) -> CartSummary:
    if cart is None or not cart.items:
        return CartSummary(lines=[], subtotal=0, eta=None, restaurant=None)
    restaurant = db.get(Restaurant, cart.restaurant_id)
    lines = [
        CartLine(
            dish_id=i.dish_id,
            name=safe_label(i.dish.name, f"Dish {i.dish_id}"),
            quantity=i.quantity,
            unit_price_inr=i.dish.price_inr,
            line_total_inr=i.dish.price_inr * i.quantity,
            spice_level=i.dish.spice_level,
            veg_type=i.dish.veg_type,
            prep_minutes=i.dish.prep_minutes,
        )
        for i in sorted(cart.items, key=lambda x: x.dish_id)
    ]
    subtotal = sum(line.line_total_inr for line in lines)
    eta = eta_minutes(max(line.prep_minutes for line in lines), user_travel_minutes(user, restaurant))
    return CartSummary(lines=lines, subtotal=subtotal, eta=eta, restaurant=restaurant)


def cart_warnings(user: User, cart: Cart | None, summary: CartSummary) -> list[str]:
    warnings: list[str] = []
    if cart is None or not cart.items:
        return warnings
    s = get_settings()
    if summary.restaurant is not None and not summary.restaurant.is_open:
        warnings.append(f"{summary.restaurant.name} is closed, so this cart cannot be ordered right now.")
    for item in cart.items:
        v = guards.dish_violation(user, item.dish)
        if v:
            warnings.append(f"{v[1]} Remove it before ordering.")
    if user.default_budget_inr and summary.subtotal > user.default_budget_inr:
        warnings.append(f"Total ₹{summary.subtotal} is above the user's default budget of ₹{user.default_budget_inr}.")
    if summary.subtotal > s.high_value_limit:
        warnings.append(f"Total is above ₹{s.high_value_limit}: ask the user to confirm explicitly before ordering.")
    return warnings


def to_out(db: Session, user: User, cart: Cart | None) -> CartOut:
    summary = summarize(db, user, cart)
    rest = summary.restaurant
    return CartOut(
        restaurant_id=rest.id if rest else None,
        restaurant_name=safe_label(rest.name, f"Restaurant {rest.id}") if rest else None,
        is_open=rest.is_open if rest else None,
        items=summary.lines,
        item_count=sum(line.quantity for line in summary.lines),
        subtotal_inr=summary.subtotal,
        eta_minutes=summary.eta,
        warnings=cart_warnings(user, cart, summary),
    )


def view_cart(db: Session, user: User) -> CartOut:
    return to_out(db, user, get_cart(db, user))


def _clear(cart: Cart) -> None:
    for item in list(cart.items):
        cart.items.remove(item)
    cart.restaurant_id = None


def clear_cart(db: Session, user: User) -> None:
    cart = get_cart(db, user)
    if cart is not None:
        _clear(cart)
        db.commit()


def add_to_cart(
    db: Session,
    user: User,
    dish_id: str,
    quantity: int = 1,
    mode: str = "add",
    replace_cart: bool = False,
) -> CartOut:
    """mode="add": add `quantity` more. mode="set": make the line exactly `quantity` (0 removes it)."""
    if mode not in ("add", "set"):
        raise DomainError("INVALID_MODE", "mode must be 'add' or 'set'.", status=422)
    dish = db.get(Dish, dish_id)
    if dish is None:
        raise DomainError("DISH_NOT_FOUND", f"No dish with id {dish_id}.", status=404)
    if mode == "add" and quantity < 1:
        raise DomainError("INVALID_QUANTITY", "quantity must be at least 1 when adding.", status=422)
    if quantity < 0:
        raise DomainError("INVALID_QUANTITY", "quantity cannot be negative.", status=422)

    cart = get_cart(db, user, create=True)
    line = next((i for i in cart.items if i.dish_id == dish_id), None)

    # Removing is always allowed, even for a dish that has since become unsafe or closed.
    if mode == "set" and quantity == 0:
        if line is not None:
            cart.items.remove(line)
        if not cart.items:
            cart.restaurant_id = None
        db.commit()
        return to_out(db, user, cart)

    restaurant = db.get(Restaurant, dish.restaurant_id)
    guards.check_dish(user, dish, restaurant)

    if cart.items and cart.restaurant_id and cart.restaurant_id != dish.restaurant_id:
        if not replace_cart:
            current = db.get(Restaurant, cart.restaurant_id)
            raise DomainError(
                "CART_RESTAURANT_MISMATCH",
                f"The cart already has items from {current.name}. Ask the user whether to start a new cart "
                f"with {restaurant.name}, then retry with replace_cart=true.",
                status=409,
                details={
                    "current_restaurant_id": cart.restaurant_id,
                    "requested_restaurant_id": dish.restaurant_id,
                },
            )
        _clear(cart)
        line = None

    new_qty = quantity if mode == "set" else (line.quantity if line else 0) + quantity
    if new_qty > MAX_LINE_QTY:
        raise DomainError(
            "QUANTITY_LIMIT", f"At most {MAX_LINE_QTY} of one dish per order.", status=422, details={"max": MAX_LINE_QTY}
        )
    if line is None:
        cart.items.append(CartItem(dish_id=dish_id, quantity=new_qty))
    else:
        line.quantity = new_qty
    cart.restaurant_id = dish.restaurant_id
    db.commit()
    return to_out(db, user, cart)
