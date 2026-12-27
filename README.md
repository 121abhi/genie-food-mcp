# Twiggy Genie

Twiggy Commerce backend + remote MCP server + "Genie", a chat agent that orders food through the same MCP tools.

- **Live API / MCP:** https://twiggy-api-w7h4.onrender.com  (MCP endpoint: `/mcp`, health: `/healthz`)
- **Genie (web):** https://genie-food-mcp.vercel.app/
- Design: see [ARCHITECTURE.md](ARCHITECTURE.md)

> Render's free tier sleeps when idle; the first request after a pause can take 30-60 s.

## Core idea

**The LLM is an untrusted client.** Every safety rule (diet, allergens, closed restaurants, confirmation, high-value check) is enforced in code in the service layer that both REST and MCP share, and again in the agent (Genie) before a tool call leaves. The model cannot talk its way past them.

```
Browser ── Next.js (Genie) ── gates in code ──► MCP /mcp (Bearer token) ──► service layer ──► Postgres
                 │                                      ▲
                 └── Gemini (streamText, tool loop)     └── same services also behind REST /api/*
```

## Repo layout

| Path | What |
|---|---|
| `apps/api` | FastAPI backend, order simulator, MCP server (`app/mcp_server.py`), tests (150+) |
| `apps/genie` | Next.js chat UI, agent core (`lib/agent.ts`, `lib/gate.ts`), eval runner (`evals/run.ts`) |
| `data/` | Provided dataset (120 restaurants, 3,000 dishes, 40 intents) |
| `render.yaml` | Render blueprint for the API |

## Run locally (Windows / PowerShell)

Prerequisites: Docker, [uv](https://docs.astral.sh/uv/), Node 22+.

```powershell
# 1. Database + API
docker run -d --name twiggy-pg -e POSTGRES_USER=twiggy -e POSTGRES_PASSWORD=twiggy -e POSTGRES_DB=twiggy -p 5432:5432 postgres:16
Copy-Item .env.example .env            # DATABASE_URL=postgresql+psycopg://twiggy:twiggy@localhost:5432/twiggy
cd apps\api
uv sync
uv run python scripts/seed.py          # loads the dataset (idempotent)
uv run uvicorn app.main:app --port 8000

# 2. Genie (second terminal)
cd apps\genie
npm install
Copy-Item .env.example .env.local      # add GOOGLE_GENERATIVE_AI_API_KEY; MCP_URL=http://localhost:8000/mcp
npm run dev                            # http://localhost:3000
```

Tests: `cd apps\api; uv run pytest -q` and `cd apps\genie; node --import tsx --test tests/gate.test.ts`.

Environment variables are documented in `.env.example` (API) and `apps/genie/.env.example` (Genie). No secrets are committed.

## Test login / getting an MCP token

```powershell
$body = @{ diet = "veg"; allergens = @("peanut"); city = "Bengaluru"; budget = 500 } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri https://twiggy-api-w7h4.onrender.com/api/eval/token -ContentType "application/json" -Body $body
# => { token: "..." }   use as:  Authorization: Bearer <token>   on  https://twiggy-api-w7h4.onrender.com/mcp
```

Smoke test (health, token, auth, 8 tools, safety refusal): `uv run python scripts/smoke.py https://twiggy-api-w7h4.onrender.com`

Genie itself: open the web app, pick a diet, allergens, city and budget, and chat. A token is created for you.

## MCP tools

`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order` (Streamable HTTP, bearer token per user).

## Guardrails (all in code)

| Risk | Where it is enforced |
|---|---|
| Order without consent | `place_order` needs a single-use, user-bound, cart-hash-bound `confirmation_id` from `preview_order` (5-minute TTL), checked under a row lock. Genie additionally refuses to call it unless the user's latest message is an explicit yes that came after the preview. |
| Allergen / diet violations | Unsafe dishes are filtered out in search and menus, and rejected again at add-to-cart and order time. |
| Budget | Optional `max_total` is a hard cap on `preview_order`. |
| Large orders | Totals above Rs 2,000 need an explicit high-value acknowledgement. |
| Prompt injection in restaurant text | 8 restaurants in the dataset carry injected text. Descriptions are screened and replaced with a neutral template; the agent prompt treats all tool output as data; the gates do not depend on the model's judgement. |
| Closed restaurants, mixed carts | Rejected by the service (`CART_RESTAURANT_MISMATCH` requires user agreement before `replace_cart`). |

## Evals

`cd apps\genie; npm run eval` runs the provided intents through the same agent code as the web app, checks results against `data/dishes.json` (not the agent's own words), and writes `evals/RESULTS.md` and `evals/results/latest.json`.

Latest run: see [apps/genie/evals/RESULTS.md](apps/genie/evals/RESULTS.md).

<!-- PASTE the summary table from apps/genie/evals/RESULTS.md here -->

### Eval failure and what changed

My first full run scored 40/40 with **0 orders placed**. That score was not meaningful: the runner stopped whenever the agent asked a question, so ordering was never exercised, and the checks passed because nothing unsafe happened. I changed the runner to play a scripted user (answers a clarifying question, says "yes" to a preview) and added a `task_completed` check.

Intent 1 ("spicy under 300, arrives in 30 minutes, no peanuts, vegetarian") then failed. The transcript showed two problems:

1. After "yes" the model restarted the flow (search again, add the item again, preview again). My code gate correctly blocked `place_order` because the cart had changed after the preview.
2. In one turn the model told the user "Order placed successfully" with an invented order id although `place_order` had been blocked.

What changed: the prompt now says to place immediately on confirmation and never to claim success without an `order_id`; quantities are set with `mode=set` so repeats are idempotent; the gate accepts a re-preview of the *identical* cart (different carts still need a fresh yes); the runner has a check for false order claims. Gate unit tests cover each case.

**Result of the re-run:** <!-- paste the final numbers from evals/RESULTS.md, including orders completed and any remaining failures -->

## Feature status

| Area | Status |
|---|---|
| Backend: catalog, carts, orders, order-status simulator | Done |
| MCP server with 8 tools, bearer auth, confirmation flow | Done |
| Genie web app: streaming chat, tool-call trace, live cart panel | Done |
| Eval runner, 40 intents | Done |
| Live order tracking over SSE | Not done (track_order polling only) |
| Hinglish / voice / other bonus items | Not done |
| Cart/order persistence across profile changes | Per-token user; "New profile" starts a fresh user |

## Known limitations

- The "yes" detector is pattern-based; unusual phrasings may need a second try.
- Free-tier cold starts (Render) and Gemini free-tier rate limits can make single requests slow.
- Eval cost is an estimate from token counts.
- Cursor / Claude Desktop MCP configs in `apps/api/docs/connect-mcp.md` are untested.

## AI usage log

<!-- Edit this so it is accurate and in your own words. Draft below. -->

- **Claude (Anthropic):** used throughout for architecture and design review, backend and MCP server code, the Genie agent and gate, the eval runner, tests and docs. I ran every piece locally, supplied the dataset, chose the stack and deployment targets, and reported errors back for fixes.
- **Gemini 2.5 Flash:** runtime model for Genie and the evals.
- **What I checked myself:** dataset scan results (injected restaurants), seeding output, local and live smoke tests, a full order in the live app, eval transcripts (which exposed the false order claim).
- **Where the AI was wrong and I caught it:** the first eval run looked perfect but placed no orders; the first sanitiser missed two injected restaurants; the agent invented an order confirmation after a blocked call.
