"""Drop and recreate all tables (use when models change; create_all never alters existing tables).

Usage (from apps/api):
    uv run python scripts/reset_db.py            # refuses on non-local databases
    uv run python scripts/reset_db.py --force    # you really mean it (for example Neon)
Then re-run scripts/seed.py.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import models  # noqa: E402,F401
from app.config import get_settings  # noqa: E402
from app.db import Base, engine  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    url = get_settings().database_url
    local = any(h in url for h in ("localhost", "127.0.0.1", "sqlite"))
    if not local and not args.force:
        print("Refusing to reset a non-local database without --force.")
        return 2
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    print("All tables dropped and recreated. Now run: uv run python scripts/seed.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
