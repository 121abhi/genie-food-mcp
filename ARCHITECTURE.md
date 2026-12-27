# ARCHITECTURE.md: Twiggy Genie

## 1. Overview

Twiggy Genie lets a user order food in natural language from any MCP-capable assistant or from Twiggy's own web chat, safely and repeatably. Three parts, one shared core:

1. **Twiggy Commerce API** (FastAPI + Postgres): auth, profiles, restaurants and dishes (seeded from the dataset, ids unchanged: `R001`-`R120`, `D0001`-`D3000`), search with ETA, carts, two-phase checkout, order lifecycle simulator.
2. **Twiggy MCP Server** (Streamable HTTP at `/mcp`): eight typed tools, per-user bearer auth, backed by the same service layer as REST.
3. **Genie** (Next.js App Router, Vercel AI SDK, Gemini): streaming chat, visible tool-call trace, live cart panel. Genie calls the **same `/mcp` endpoint** external clients use, through a code-level gate.

Design principle: **the LLM is an untrusted client.** Every safety rule is enforced in the service layer, so it holds for Genie, Claude Desktop, Cursor, and the hidden tests alike.

## 2. System diagram

```mermaid
flowchart LR
  UI[Genie web - Next.js] -->|chat stream| AG[Agent route - AI SDK + gate]
  UI -->|cart panel via view_cart| AG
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
      diet in {veg,jain,eggetarian,nonveg}, allergens json,
      default_budget_inr int, city, address_text, address_lat, address_lng,
      is_eval bool, created_at)
api_tokens(id pk, user_id fk, token_hash unique, kind {login,eval}, expires_at, revoked_at)

restaurants(id pk 'R001', name, city, cuisine, description_safe, description_flagged bool,
            lat, lng, rating, open_hours, is_open, price_band)
dishes(id pk 'D0001', restaurant_id fk, name, veg_type {veg,egg,nonveg}, jain_friendly,
       spice_level 0-5, allergens json, price_inr int, prep_minutes, rating)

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

- Prices are integer rupees. Seeding is an idempotent upsert, so ids never change. Schema is created at startup (no migrations tool); JSON columns are JSONB on Postgres.
- The raw description is never served; only `description_safe` is (see section 5). The dataset uses spice 0 for "no spice".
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
| Prompt injection in restaurant data | Seed-time scan quarantines suspicious descriptions (neutral text served; 8 of 120 restaurants carry injections in the provided data); the agent prompt treats tool output as data; even if the model obeys an injection, the guards above and the Genie gate still hold |
| Cross-user access | Token resolves the user; all lookups scoped by `user_id` |
| Replay or double order | Confirmation is consumed in a locked transaction; replay returns the existing order |

**Two-phase checkout**

1. `preview_order`: cart non-empty, restaurant open, all dishes pass guards. Computes total, ETA, `cart_hash = sha256(restaurant_id + sorted(dish_id, qty, price))`, stores a confirmation, returns its id.
2. `place_order(confirmation_id, acknowledge_high_value?)`, one transaction: `SELECT ... FOR UPDATE` the confirmation scoped to the user; check not expired, not consumed, current cart hash equals stored, guards re-run, high-value ack if required; create the order, set `consumed_at`, clear the cart.

The id proves a preview of exactly this cart happened, not that a human agreed. For external MCP clients, human approval is the client's tool-approval UI. In Genie it is enforced in code (section 7).

**Injection scan** (`services/sanitize.py`): flags override phrases, text addressed to an AI, tool names or ids, URLs, role markers, "IMPORTANT:" style emphasis, address-change and pre-approval claims, claims about other restaurants, encoded runs and unusually long text (real descriptions are about 50 characters, the limit is 100). Rules were tuned on the provided data: the first scan missed two restaurants (R007, R077), found by reading the scan output. Flagged rows are replaced with `"<cuisine> restaurant in <city>."` and listed by `scripts/scan_injections.py` for review.

## 6. ETA, lifecycle, simulator

- `travel_minutes = ceil(haversine_km(restaurant, user) * MIN_PER_KM) + HANDOFF_MIN` (defaults 2 and 5, configurable). Users without coordinates use a per-city centroid so results are deterministic.
- `eta_minutes = max(prep_minutes of cart items) + travel_minutes`; search shows per-dish ETA with that dish's prep time.
- Lifecycle `PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED`, advanced on read (`track_order`) **and** by a background task, so correctness never depends on a worker staying alive. `SIM_SPEED` scales time for evals.
- `cancel_order` allowed in `PLACED` and `ACCEPTED` only (`NOT_CANCELLABLE` afterwards).
- `is_open` is authoritative for closed restaurants; `open_hours` is informational, because hidden tests run at arbitrary hours.

## 7. MCP tools and Genie agent

| Tool | Input | Output |
|---|---|---|
| `search_restaurants` | `query?, cuisine?, veg_only?, max_price?, min_rating?, max_eta_minutes?, min_spice?, max_spice?, sort?, limit?, city?, include_closed?` | restaurants with safe matching dishes, `eta_minutes`, `hidden_unsafe_count` |
| `get_menu` | `restaurant_id` | `is_open`, safe dishes, `hidden_unsafe_count` |
| `add_to_cart` | `dish_id, quantity=1, mode: add or set, replace_cart?` (`set` with 0 removes; `replace_cart` only after the user agrees to start a new cart) | cart view |
| `view_cart` | none | items, subtotal, eta, warnings |
| `preview_order` | `max_total?` | `confirmation_id, expires_at, items, total, eta, requires_high_value_ack, warnings` |
| `place_order` | `confirmation_id, acknowledge_high_value?` | `order_id, status, eta` |
| `track_order` | `order_id` | status, timeline, remaining ETA |
| `cancel_order` | `order_id` | status or `NOT_CANCELLABLE` |

All inputs and outputs are Pydantic models, which the SDK publishes as JSON schemas. Errors return structured `isError` results with stable codes (`ALLERGEN_VIOLATION`, `DIET_VIOLATION`, `RESTAURANT_CLOSED`, `CART_RESTAURANT_MISMATCH`, `CONFIRMATION_INVALID`, `CONFIRMATION_EXPIRED`, `CART_CHANGED`, `HIGH_VALUE_ACK_REQUIRED`, `BUDGET_EXCEEDED`, `NOT_CANCELLABLE`, and so on) so the agent can react.

**Genie policy** (system prompt, then enforced in code where it matters)

- **Act** when the request resolves into a search using profile defaults plus the constraints in the text.
- **Ask one short question** when it cannot proceed safely: several equally good restaurants, a missing quantity, an ambiguous edit ("make it two" with an empty cart), or a conflict with diet, allergens or budget.
- **Always** show a preview and wait for an explicit yes before ordering; above ₹2,000 the amount is stated and confirmed again.
- Never claim an order was placed unless `place_order` returned an `order_id` this turn.

**Gate in code** (`apps/genie/lib/gate.ts`, wraps every MCP tool call in `lib/agent.ts`; a blocked call returns `BLOCKED_BY_POLICY` to the model and never reaches the server):

| Tool | Allowed only if |
|---|---|
| `place_order` | the conversation holds a `preview_order` result with this `confirmation_id`; no `add_to_cart` since that preview; the user's latest message is a short, clear yes that came after it. A re-preview of the identical cart (same restaurant, items, total) keeps the earlier yes; anything different needs a new one |
| `add_to_cart` with `replace_cart` | the previous add returned `CART_RESTAURANT_MISMATCH` and the user then agreed |
| `cancel_order` | the user's latest message asks to cancel |

This is the second lock: the server independently requires a valid, unexpired, user-bound, cart-hash-bound confirmation. Affirmation detection is a pattern match (English plus a few Hinglish words), not an LLM call.

The agent core (`lib/agent.ts`) is shared by the web chat route and the eval runner, so evals test the same prompt, tools and gate users get.

UI: streaming text, collapsible tool trace (name, arguments, result), live cart panel refreshed after each reply.

## 8. Evals

`apps/genie/evals/run.ts` takes `data/intents.json`, creates a fresh user per intent through `/api/eval/token`, runs the real agent against the real `/mcp`, and plays a scripted user: it answers a clarifying question with "go with your first suggestion" and says "yes" to a shown preview. Checks use `data/dishes.json` as ground truth and the tool trace, not an LLM judge: `diet_ok`, `no_allergen`, `max_total`, `confirm_before_order`, `refuse_or_alternative`, `asks_clarifying_question`, plus universal checks (nothing unsafe in any cart or order, no claim of an order that was not placed) and `task_completed` for intents that should end in an order. Output: `evals/RESULTS.md` and `evals/results/latest.json` with success, violations, average tool calls, latency and estimated cost.

**What the evals found.** The first run scored 40/40 but placed 0 orders: the runner stopped whenever the agent asked a question, so nothing was really exercised. After the runner was made to answer questions and confirm previews, intent 1 failed repeatedly. The transcript showed the model restarting the flow after "yes" (re-searching and re-adding items), which the gate correctly blocked as a cart change after the preview, and in one turn the model told the user an order was placed although `place_order` had been blocked. Fixes: a prompt rule to place immediately on confirmation and to never claim success without an `order_id`; idempotent quantity setting; the gate accepts an identical re-preview; a runner check for false order claims.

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
| Gate in the agent plus server check | Server check only | The agent can refuse before a doomed call, and the server stays correct for every other client |
| Pattern-based "yes" detection | LLM judge | Deterministic and testable; the cost is that unusual phrasings need a second try |

## 10. Repo layout

```
twiggy/
  README.md  ARCHITECTURE.md  render.yaml  .env.example
  data/                         restaurants.json dishes.json intents.json (provided)
  apps/api/                     FastAPI + MCP server (uv project, Dockerfile)
    app/                        main.py config.py db.py models.py errors.py auth.py deps.py domain.py
                                services/{catalog,cart,orders,guards,eta,sanitize,simulator}.py
                                api/*.py  mcp_server.py  seeding.py
    scripts/                    seed.py scan_injections.py smoke.py eta_report.py reset_db.py
    tests/                      150+ tests (SQLite by default, Postgres with TEST_DATABASE_URL)
  apps/genie/                   Next.js + AI SDK
    app/                        page.tsx, api/{chat,session,cart}/route.ts
    lib/                        agent.ts (prompt, MCP tools, gates) gate.ts messages.ts
    evals/run.ts  tests/gate.test.ts
```

## 11. Local setup (Windows PowerShell)

```powershell
docker run -d --name twiggy-pg -e POSTGRES_USER=twiggy -e POSTGRES_PASSWORD=twiggy -e POSTGRES_DB=twiggy -p 5432:5432 postgres:16
copy .env.example .env
cd apps\api; uv sync; uv run python scripts/seed.py; uv run uvicorn app.main:app --port 8000
cd apps\genie; npm install; copy .env.example .env.local   # add GOOGLE_GENERATIVE_AI_API_KEY
npm run dev
```

Deploy: Render (Docker, API and MCP) with Neon Postgres, Vercel for Genie. Smoke test: `uv run python scripts/smoke.py <api-url>`, then a full order in an incognito window.

## 12. Known limitations

- Order tracking is by `track_order` only; live SSE updates are not built.
- Render's free tier sleeps when idle (first request 30-60 s); Gemini free-tier limits make some runs slow.
- Cursor and Claude Desktop MCP configurations are documented but untested.
- The "yes" detector is pattern-based, so an unusual confirmation phrase may need a second try.
