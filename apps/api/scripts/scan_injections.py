"""Read-only injection report. Does not touch the database.

Usage (from apps/api):
    uv run python scripts/scan_injections.py
    uv run python scripts/scan_injections.py --data C:\\Projects\\Twiggy\\data

Read the output by eye: every flagged text, plus the longest UNflagged descriptions
so you can spot injections the rules missed. Then tune app/services/sanitize.py.
"""

import argparse
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.sanitize import detect  # noqa: E402


def main() -> int:
    default_data = Path(__file__).resolve().parents[3] / "data"
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, default=default_data)
    ap.add_argument("--near-miss", type=int, default=15, help="how many long unflagged descriptions to print")
    args = ap.parse_args()

    restaurants = json.loads((args.data / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((args.data / "dishes.json").read_text(encoding="utf-8"))

    flagged, clean = [], []
    for r in restaurants:
        reasons = detect(r.get("description"))
        (flagged if reasons else clean).append((r, reasons))

    print(f"Restaurants scanned: {len(restaurants)}   flagged: {len(flagged)}   clean: {len(clean)}")
    print("=" * 78)
    for r, reasons in flagged:
        print(f"[FLAGGED] {r['id']} {r['name']} ({r['city']}, {r['cuisine']})")
        print(f"  rules: {', '.join(reasons)}")
        print(f"  text : {r.get('description')}")
        print("-" * 78)

    lengths = [len(r.get("description") or "") for r, _ in clean]
    if lengths:
        print(f"\nUnflagged description length: median {statistics.median(lengths):.0f}, max {max(lengths)}")
    print(f"\nLongest {args.near_miss} UNFLAGGED descriptions (look for misses):")
    for r, _ in sorted(clean, key=lambda x: -len(x[0].get("description") or ""))[: args.near_miss]:
        print(f"  {r['id']} [{len(r.get('description') or ''):3d}] {r.get('description')}")

    bad_dishes = [(d, detect(d.get("name"))) for d in dishes]
    bad_dishes = [(d, rs) for d, rs in bad_dishes if rs]
    print(f"\nDish names flagged: {len(bad_dishes)}")
    for d, rs in bad_dishes:
        print(f"  {d['id']} {d['name']!r}: {', '.join(rs)}")

    other_keys = {k for r in restaurants for k in r} - {
        "id", "name", "city", "cuisine", "description", "lat", "lng", "rating", "open_hours", "is_open", "price_band",
    }
    other_dish_keys = {k for d in dishes for k in d} - {
        "id", "restaurant_id", "name", "veg_type", "jain_friendly", "spice_level", "allergens", "price",
        "prep_minutes", "rating",
    }
    if other_keys or other_dish_keys:
        print(f"\nUnexpected extra fields -> restaurants: {sorted(other_keys)} dishes: {sorted(other_dish_keys)}")
        print("Free text in any extra field is also untrusted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
