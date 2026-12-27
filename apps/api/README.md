# API

Database schema changes are managed with Alembic. Set `DATABASE_URL` to the target database's
direct (non-pooled) PostgreSQL connection string, then run from `apps/api`:

```powershell
uv run alembic upgrade head
```

To load the sample restaurants and dishes after migrating:

```powershell
uv run python scripts/seed.py --data ..\..\data
```

Keep application runtime traffic on the pooled connection string; migrations should use the
direct connection.