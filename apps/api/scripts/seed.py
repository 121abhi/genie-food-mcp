"""Seed restaurants and dishes.

Usage (from apps/api):
    uv run python scripts/seed.py
    uv run python scripts/seed.py --data C:\\Projects\\Twiggy\\data
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import models  # noqa: E402,F401  (registers tables)
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.seeding import SeedError, seed  # noqa: E402


def main() -> int:
    default_data = Path(__file__).resolve().parents[3] / "data"
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, default=default_data, help="folder with restaurants.json and dishes.json")
    args = ap.parse_args()

    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        try:
            rep = seed(db, args.data)
        except FileNotFoundError as e:
            print(f"ERROR: {e}\nPut restaurants.json and dishes.json in {args.data}")
            return 2
        except SeedError as e:
            print(f"ERROR: dataset validation failed: {e}")
            return 1

    print(f"Restaurants: {rep.restaurants_total} ({rep.restaurants_new} new), closed: {rep.closed_restaurants}")
    print(f"Dishes:      {rep.dishes_total} ({rep.dishes_new} new)")
    print(f"Cities:      {dict(rep.cities)}")
    print(f"veg_type:    {dict(rep.veg_types)}")
    print(f"jain_friendly dishes: {rep.jain_friendly}")
    print(f"spice levels: {dict(sorted(rep.spice_levels.items()))}")
    print(f"Allergen vocabulary ({len(rep.allergens)}): {dict(rep.allergens.most_common())}")
    print(f"Flagged restaurant descriptions: {len(rep.flagged_restaurants)}")
    for f in rep.flagged_restaurants:
        print(f"  {f['id']} {f['name']}: {', '.join(f['reasons'])}")
    print(f"Flagged dish names: {len(rep.flagged_dish_names)}")
    for f in rep.flagged_dish_names:
        print(f"  {f['id']} {f['name']!r}: {', '.join(f['reasons'])}")
    print("Run scripts/scan_injections.py to read the flagged text and eyeball near misses.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
