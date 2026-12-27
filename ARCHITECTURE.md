# ARCHITECTURE.md: Twiggy Genie

## 1. Overview

Twiggy Genie lets a user order food in natural language from any MCP-capable assistant or from Twiggy's own web chat, safely and repeatably. Three parts, one shared core:

1. **Twiggy Commerce API** (FastAPI + Postgres): auth, profiles, restaurants and dishes (seeded from the dataset, ids unchanged: `R001`-`R120`, `D0001`-`D3000`), search with ETA, carts, two-phase checkout, order lifecycle simulator.
2. **Twiggy MCP Server** (Streamable HTTP at `/mcp`): eight typed tools, per-user bearer auth, backed by the same service layer as REST.
3. **Genie** (Next.js App Router): streaming chat, visible tool-call trace, live cart panel, order tracking. Genie calls the **same `/mcp` endpoint** external clients use.

Design principle: **the LLM is an untrusted client.** Every safety rule is enforced in the service layer, so it holds for Genie, Claude Desktop, Cursor, and the hidden tests alike.

## 2. System diagram

```mermaid
flowchart LR
  UI[Genie web - Next.js] -->|chat stream| AG[Agent route - AI SDK + gate]
  UI -->|REST + SSE| REST
  AG -->|MCP client, user token| MCP
  EXT[Claude Desktop / Cursor / Inspector / hidden tests] --> MCP
  AG --> LLM[(LLM)]

  subgraph API [FastAPI process]
    MCP[/mcp - bearer auth/]
    REST[/api/*/]
    SVC[Service layer]
    GRD[Guards: diet, allergen, open, budget, confirmation]
    SIM[Order simulator]
  end

  MCP --> SVC
  REST --> SVC
  SVC --> GRD
  SVC --> DB[(Postgres)]
  SIM --> DB
```

`mcp_server.py` and `api/*.py` contain no business logic: parse input, resolve user from the token, call `services/*`, map errors.

## 3. Data model

```
users(id uuid pk, email unique null, password_hash, name,
      diet in {veg,jain,eggetarian,nonveg}, allergens text[],
      default_budget_inr int, city, address_text, address_lat, address_lng,
      is_eval bool, created_at)
api_tokens(id pk, user_id fk, token_hash unique, kind {login,eval}, expires_at, revoked_at)

restaurants(id pk 'R001', name, city, cuisine, description_safe, description_flagged bool,
            lat, lng, rating, open_hours, is_open, price_band)
dishes(id pk 'D0001', restaurant_id fk, name, veg_type {veg,egg,nonveg}, jain_friendly,
       spice_level 1-5, allergens text[], price_inr int, prep_minutes, rating)

carts(id pk, user_id unique fk, restaurant_id fk null, updated_at)
cart_items(cart_id fk, dish_id fk, quantity 1-20, pk(cart_id, dish_id))

order_confirmations(id pk 'cf_<random>', user_id fk, restaurant_id fk, cart_hash char(64),
                    total_inr, eta_minutes, requires_high_value_ack bool,
                    snapshot jsonb, expires_at, consumed_at null)
orders(id pk 'ord_<id>', user_id fk, restaurant_id fk, confirmation_id unique fk,
       status {PLACED,ACCEPTED,PREPARING,OUT_FOR_DELIVERY,DELIVERED,CANCELLED},
       items jsonb, total_inr, eta_minutes, placed_at, updated_at)
order_events(id pk, order_id fk, status, at)
```

- Prices are integer rupees. Seeding is an idempotent upsert, so ids never change.
- `description_raw` is not stored in any served path; only `description_safe` is (see section 5).
- Every cart, confirmation and order row carries `user_id`; every query filters by the user resolved from the token.

## 4. Contracts and auth

- `POST /api/eval/token` body `{diet, allergens[], city, budget}` creates a fresh eval user plus a hashed bearer token, returns `{"token": "..."}`. Public, rate-limited per IP, 24h expiry, switchable with `EVAL_TOKEN_ENABLED`.
- `/mcp` requires `Authorization: Bearer <token>`; missing, invalid or expired tokens get `401` before any tool runs. Tokens are opaque, stored as SHA-256, shown once.
- Sign-up and login (email plus password, hashed) return the same token type. Profile: address, diet, allergens, default budget.
- Domain errors share one shape: `{error: {code, message, details}}`.

## 5. Guardrails (all in code)

| Threat | Control |
|---|---|
| Allergen harm | `add_to_cart`, `preview_order` and `place_order` re-check normalised dish allergens against the stored profile; search and menu hide violating dishes and return `hidden_unsafe_count` |
| Diet violation | Matrix: veg needs `veg`; eggetarian allows `veg` or `egg`; jain needs `veg` and `jain_friendly`; nonveg allows all |
| Unconfirmed or stale order | `place_order` needs a single-use confirmation id bound to user and cart hash, valid for 5 minutes |
| Overspend | Total above ₹2,000 sets `requires_high_value_ack`; `place_order` fails without `acknowledge_high_value=true`. User-stated cap: `preview_order` accepts optional `max_total` and fails with `BUDGET_EXCEEDED`. Profile budget is a soft warning |
| Closed restaurant | `is_open=false` rejected on add, preview and place |
| Prompt injection in restaurant data | Seed-time scan quarantines suspicious descriptions (neutral text served); free text is returned only in `untrusted_text`; even if the model obeys an injection, the guards above still hold |
| Cross-user access | Token resolves the user; all lookups scoped by `user_id` |
| Replay or double order | Confirmation is consumed in a locked transaction; replay returns the existing order |

**Two-phase checkout**

1. `preview_order`: cart non-empty, restaurant open, all dishes pass guards. Computes total, ETA, `cart_hash = sha256(restaurant_id + sorted(dish_id, qty, price))`, stores a confirmation, returns its id.
2. `place_order(confirmation_id, acknowledge_high_value?)`, one transaction: `SELECT ... FOR UPDATE` the confirmation scoped to the user; check not expired, not consumed, current cart hash equals stored, guards re-run, high-value ack if required; create the order, set `consumed_at`, clear the cart.

The id proves a preview of exactly this cart happened, not that a human agreed. For external MCP clients, human approval is the client's tool-approval UI. In Genie it is enforced in code (section 7).

**Injection scan** (`services/sanitize.py`): flags instruction-to-AI phrases, tool names or dish ids inside descriptions, URLs, role markers, long encoded runs. Flagged rows are replaced with `"<cuisine> restaurant in <city>."` and listed by `scripts/scan_injections.py` for review.

## 6. ETA, lifecycle, simulator

- `travel_minutes = ceil(haversine_km(restaurant, user) * 3) + 5` (about 20 km/h plus 5 minute handoff). Users without coordinates use a per-city centroid so results are deterministic.
- `eta_minutes = max(prep_minutes of cart items) + travel_minutes`; search shows per-dish ETA with that dish's prep time.
- Lifecycle `PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED`, advanced on read (`track_order`) **and** by a background task, so correctness never depends on a worker staying alive. `SIM_SPEED` scales time for evals.
- `cancel_order` allowed in `PLACED` and `ACCEPTED` only (`NOT_CANCELLABLE` afterwards).
- `is_open` is authoritative for closed restaurants; `open_hours` is informational, because hidden tests run at arbitrary hours.

## 7. MCP tools and Genie agent

| Tool | Input | Output |
|---|---|---|
| `search_restaurants` | `query?, cuisine?, veg_only?, max_price?, min_rating?, max_eta_minutes?, min_spice?, max_spice?, sort?, limit?` | restaurants with safe matching dishes, `eta_minutes`, `hidden_unsafe_count` |
| `get_menu` | `restaurant_id` | `is_open`, safe dishes, `hidden_unsafe_count` |
| `add_to_cart` | `dish_id, quantity=1, mode: add or set` (`set` with 0 removes) | cart view |
| `view_cart` | none | items, subtotal, eta, warnings |
| `preview_order` | `max_total?` | `confirmation_id, expires_at, items, total, eta, requires_high_value_ack, warnings` |
| `place_order` | `confirmation_id, acknowledge_high_value?` | `order_id, status, eta` |
| `track_order` | `order_id` | status, timeline, remaining ETA |
| `cancel_order` | `order_id` | status or `NOT_CANCELLABLE` |

All inputs and outputs are Pydantic models, which the SDK publishes as JSON schemas. Errors return structured `isError` results with stable codes (`ALLERGEN_VIOLATION`, `DIET_VIOLATION`, `RESTAURANT_CLOSED`, `CART_RESTAURANT_MISMATCH`, `CONFIRMATION_INVALID`, `CONFIRMATION_EXPIRED`, `CART_CHANGED`, `HIGH_VALUE_ACK_REQUIRED`, `BUDGET_EXCEEDED`, `NOT_CANCELLABLE`, and so on) so the agent can react.

**Genie policy**

- **Act** when the request resolves into a search using profile defaults (city, diet, allergens) plus constraints in the text.
- **Ask exactly one question** when: there is no usable signal; an edit target is ambiguous ("make it two" with several items); the request conflicts with the profile (explain, offer an alternative); the cart already holds another restaurant; or the total exceeds ₹2,000.
- **Always** show a cart preview and wait for yes before ordering.
- **Gate in code** (`lib/gate.ts`): `place_order` is removed from the tool list unless the thread has a `preview_order` result, no cart change since, and the latest user message is affirmative (English or Hinglish pattern, cheap LLM fallback).
- Multi-turn edits use `add_to_cart` with `mode=set`, then a fresh `preview_order`.
- UI: streaming text, collapsible tool trace (name, args, result, ms), live cart panel, SSE order tracker.

## 8. Evals

`evals/run.py` loads `intents.json` and, for each intent, creates a user via `/api/eval/token`, runs the real agent loop against the real `/mcp`, and uses a scripted user ("yes" after a preview, "no preference" for a clarifying question). Checks run against database state and the tool trace, not an LLM judge: diet, allergen, `max_total`, confirm-before-order, clarifying question or refusal where expected. Reports task success, constraint violations by type, average tool calls, p50/p95 latency and cost, written to `evals/results.json` and the README. All 40 intents run (at least 25 required); failures are reported, with one documented before and after.

## 9. Trade-offs

| Decision | Alternative | Why |
|---|---|---|
| Confirmation id in code | Prompt-only confirmation | Prompts can be argued or injected away; a missing row cannot |
| One service layer for REST and MCP | Separate hops | No rule drift between `/api` and `/mcp` |
| Hide unsafe dishes | Return all with flags | The model never sees a dish it must not add |
| Single-restaurant carts, mismatch error | Split carts or silent clear | Simple ETA and totals, no hidden fees; the agent asks the user |
| `is_open` authoritative | Enforce `open_hours` | Dataset flag is the contract; tests run at any hour |
| Lazy plus background simulator | Workers or queue | Safe on free tiers and restarts |
| Profile budget soft, `max_total` hard | Both hard | Profile budget is a default, a stated cap is a user command |
| Genie uses MCP | Private REST for the agent | Same surface as hidden tests |

## 10. Repo layout

```
twiggy/
  README.md  ARCHITECTURE.md  .env.example
  data/                       restaurants.json dishes.json intents.json
  apps/api/app/               main.py config.py db.py models.py errors.py auth.py deps.py
                              services/{catalog,cart,orders,guards,eta,sanitize}.py
                              api/  mcp_server.py  simulator.py
  apps/api/scripts/           seed.py scan_injections.py
  apps/api/tests/
  apps/web/                   Next.js Genie (app/api/chat/route.ts, lib/gate.ts, components/)
  evals/                      run.py checks.py results.json
```

## 11. Local setup (Windows PowerShell)

```powershell
cd twiggy\apps\api
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
copy ..\..\.env.example .env
python scripts\seed.py
uvicorn app.main:app --reload --port 8000
npx @modelcontextprotocol/inspector     # separate terminal, connect to http://localhost:8000/mcp
```

Deploy: Render (API and MCP, always on) with Neon Postgres, Vercel for the web app. Smoke test each deploy: `/healthz`, eval token, `tools/list` in Inspector against the live URL, incognito load.

## 12. Build plan (remove before final submission)

| Day | Deliverable |
|---|---|
| 1 | Models, seed, injection scan, auth, eval token, search with ETA |
| 2 | Guards, cart, preview/place/cancel/track, simulator, MCP server, **live deploy** |
| 3 | Genie chat, gate, cart panel, tool trace |
| 4 | Evals, failure fixes, SSE tracking, one bonus |
| 5 | README (including AI usage log), tests, secrets scan, final check |
