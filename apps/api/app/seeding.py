"""Load the provided dataset into the database. Idempotent: ids are never changed or duplicated."""

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import insert, select, update
from sqlalchemy.orm import Session

from .models import Dish, Restaurant
from .services.sanitize import detect, scan_description

_VEG_ALIASES = {
    "veg": "veg",
    "vegetarian": "veg",
    "egg": "egg",
    "eggetarian": "egg",
    "nonveg": "nonveg",
    "non-veg": "nonveg",
    "non_veg": "nonveg",
    "non veg": "nonveg",
    "non-vegetarian": "nonveg",
}


class SeedError(Exception):
    pass


@dataclass
class SeedReport:
    restaurants_total: int = 0
    restaurants_new: int = 0
    dishes_total: int = 0
    dishes_new: int = 0
    closed_restaurants: int = 0
    flagged_restaurants: list[dict[str, Any]] = field(default_factory=list)
    flagged_dish_names: list[dict[str, Any]] = field(default_factory=list)
    veg_types: Counter = field(default_factory=Counter)
    allergens: Counter = field(default_factory=Counter)
    jain_friendly: int = 0
    spice_levels: Counter = field(default_factory=Counter)
    cities: Counter = field(default_factory=Counter)


def load_json(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise SeedError(f"{path.name}: expected a JSON list")
    return data


def _as_bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    return str(v).strip().lower() in ("true", "1", "yes", "y")


def _as_allergens(v: Any) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        v = re.split(r"[;,]", v)
    out: list[str] = []
    for a in v:
        a = str(a).strip().lower()
        if a and a not in out:
            out.append(a)
    return out


def build_rows(
    restaurants_raw: list[dict[str, Any]], dishes_raw: list[dict[str, Any]], report: SeedReport
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    errors: list[str] = []
    r_rows: list[dict[str, Any]] = []
    seen_r: set[str] = set()

    for raw in restaurants_raw:
        try:
            rid = str(raw["id"]).strip()
            if not re.fullmatch(r"R\d{3}", rid):
                errors.append(f"restaurant id '{rid}' does not match R###")
            if rid in seen_r:
                errors.append(f"duplicate restaurant id {rid}")
            seen_r.add(rid)
            cuisine = str(raw["cuisine"]).strip()
            city = str(raw["city"]).strip()
            res = scan_description(raw.get("description"), cuisine, city)
            if res.flagged:
                report.flagged_restaurants.append(
                    {"id": rid, "name": raw.get("name"), "reasons": res.reasons, "text": str(raw.get("description"))}
                )
            is_open = _as_bool(raw.get("is_open", True))
            if not is_open:
                report.closed_restaurants += 1
            report.cities[city] += 1
            r_rows.append(
                {
                    "id": rid,
                    "name": str(raw["name"]).strip(),
                    "city": city,
                    "cuisine": cuisine,
                    "description_safe": res.safe_text,
                    "description_flagged": res.flagged,
                    "lat": float(raw["lat"]),
                    "lng": float(raw["lng"]),
                    "rating": None if raw.get("rating") is None else float(raw["rating"]),
                    "open_hours": raw.get("open_hours"),
                    "is_open": is_open,
                    "price_band": None if raw.get("price_band") is None else int(raw["price_band"]),
                }
            )
        except (KeyError, ValueError, TypeError) as e:
            errors.append(f"restaurant {raw.get('id')}: {type(e).__name__}: {e}")

    d_rows: list[dict[str, Any]] = []
    seen_d: set[str] = set()
    for raw in dishes_raw:
        try:
            did = str(raw["id"]).strip()
            if not re.fullmatch(r"D\d{4}", did):
                errors.append(f"dish id '{did}' does not match D####")
            if did in seen_d:
                errors.append(f"duplicate dish id {did}")
            seen_d.add(did)
            rid = str(raw["restaurant_id"]).strip()
            if rid not in seen_r:
                errors.append(f"dish {did}: unknown restaurant_id {rid}")
            vt_raw = str(raw["veg_type"]).strip().lower()
            vt = _VEG_ALIASES.get(vt_raw)
            if vt is None:
                errors.append(f"dish {did}: unknown veg_type '{vt_raw}'")
                continue
            spice = int(raw["spice_level"])
            if not 0 <= spice <= 5:
                errors.append(f"dish {did}: spice_level {spice} outside 0-5")
            price = int(round(float(raw["price"])))
            if price <= 0:
                errors.append(f"dish {did}: non-positive price")
            allergens = _as_allergens(raw.get("allergens"))
            jain = _as_bool(raw.get("jain_friendly", False))
            name = str(raw["name"]).strip()
            name_reasons = detect(name)
            if name_reasons:
                report.flagged_dish_names.append({"id": did, "name": name, "reasons": name_reasons})
            report.veg_types[vt] += 1
            report.spice_levels[spice] += 1
            report.jain_friendly += 1 if jain else 0
            for a in allergens:
                report.allergens[a] += 1
            d_rows.append(
                {
                    "id": did,
                    "restaurant_id": rid,
                    "name": name,
                    "veg_type": vt,
                    "jain_friendly": jain,
                    "spice_level": spice,
                    "allergens": allergens,
                    "price_inr": price,
                    "prep_minutes": int(raw["prep_minutes"]),
                    "rating": None if raw.get("rating") is None else float(raw["rating"]),
                }
            )
        except (KeyError, ValueError, TypeError) as e:
            errors.append(f"dish {raw.get('id')}: {type(e).__name__}: {e}")

    if errors:
        shown = "\n  ".join(errors[:25])
        more = f"\n  ... and {len(errors) - 25} more" if len(errors) > 25 else ""
        raise SeedError(f"{len(errors)} data problems:\n  {shown}{more}")
    return r_rows, d_rows


def _upsert(db: Session, model: Any, rows: list[dict[str, Any]]) -> int:
    existing = set(db.scalars(select(model.id)))
    new = [r for r in rows if r["id"] not in existing]
    old = [r for r in rows if r["id"] in existing]
    if new:
        db.execute(insert(model), new)
    if old:
        db.execute(update(model), old)
    return len(new)


def seed(db: Session, data_dir: Path) -> SeedReport:
    report = SeedReport()
    restaurants_raw = load_json(data_dir / "restaurants.json")
    dishes_raw = load_json(data_dir / "dishes.json")
    r_rows, d_rows = build_rows(restaurants_raw, dishes_raw, report)
    report.restaurants_total = len(r_rows)
    report.dishes_total = len(d_rows)
    report.restaurants_new = _upsert(db, Restaurant, r_rows)
    report.dishes_new = _upsert(db, Dish, d_rows)
    db.commit()
    return report
