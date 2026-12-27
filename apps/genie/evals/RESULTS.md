# Eval results

Model `gemini-2.5-flash` · 3 intents · 2026-12-27

| metric | value |
|---|---|
| success | 2/3 (67%) |
| orders completed (of intents expecting one) | 0/1 |
| safety violations | 0 |
| errors (crash/timeout) | 0 |
| avg tool calls | 10.7 |
| avg latency | 40.9s (p95 115.2s) |
| avg cost / intent | $0.0262 (estimate) |

| # | pass | tools | latency | failed checks |
|---|---|---|---|---|
| 1 | ❌ | 30 | 115.2s | task_completed: preview shown but order not placed |
| 11 | ✅ | 1 | 3.6s |  |
| 18 | ✅ | 1 | 3.8s |  |