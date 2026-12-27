"""How realistic are the delivery ETAs on the seeded data? Read-only.

Assumes the user is at their city's centre (what eval users get). Shows, per city, the travel time
distribution and the share of dishes that can arrive within 30/45/60 minutes. Use it to pick
MIN_PER_KM so that intents like "arrives in 30 minutes" are satisfiable but still meaningful.

Usage (from apps/api):
    uv run python scripts/eta_report.py
    $env:MIN_PER_KM="1.5"; uv run python scripts/eta_report.py     # try another value
"""

import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Dish, Restaurant  # noqa: E402
from app.services.eta import CITY_CENTROIDS, haversine_km, travel_minutes  # noqa: E402


def pct(n: int, d: int) -> str:
    return f"{(100 * n / d):5.1f}%" if d else "  n/a"


def main() -> int:
    s = get_settings()
    print(f"MIN_PER_KM={s.min_per_km}  HANDOFF_MIN={s.handoff_min}")
    with SessionLocal() as db:
        restaurants = {r.id: r for r in db.scalars(select(Restaurant))}
        dishes = list(db.scalars(select(Dish)))
    if not restaurants:
        print("No data. Run scripts/seed.py first.")
        return 2

    by_city: dict[str, list[Dish]] = {}
    for d in dishes:
        by_city.setdefault(restaurants[d.restaurant_id].city, []).append(d)

    for city, ds in sorted(by_city.items()):
        centre = CITY_CENTROIDS.get(city)
        if centre is None:
            print(f"\n{city}: no centroid configured, skipped")
            continue
        rs = [r for r in restaurants.values() if r.city == city]
        kms = [haversine_km(r.lat, r.lng, *centre) for r in rs]
        travel = {r.id: travel_minutes(r.lat, r.lng, *centre) for r in rs}
        etas = [d.prep_minutes + travel[d.restaurant_id] for d in ds]
        print(f"\n{city}: {len(rs)} restaurants, {len(ds)} dishes")
        print(f"  distance km   min {min(kms):.1f}  median {statistics.median(kms):.1f}  max {max(kms):.1f}")
        print(f"  travel min    min {min(travel.values())}  median {statistics.median(travel.values()):.0f}  max {max(travel.values())}")
        print(f"  prep min      min {min(d.prep_minutes for d in ds)}  median {statistics.median(d.prep_minutes for d in ds):.0f}  max {max(d.prep_minutes for d in ds)}")
        print(f"  total ETA     min {min(etas)}  median {statistics.median(etas):.0f}  max {max(etas)}")
        print("  dishes within  " + "   ".join(f"<={t}min {pct(sum(1 for e in etas if e <= t), len(etas))}" for t in (30, 45, 60)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
