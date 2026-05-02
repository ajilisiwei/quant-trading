# API Sweep Summary

- Total endpoints: **53**
- Passed (2xx): **32**
- Failed (>=400): **0**
- Network errors: **0**
- Skipped: **21**

## tag: `agent`

| method | path | status | latency_ms | size | note |
|---|---|---|---|---|---|
| DELETE | `/api/v1/agent/chat/sessions/{session_id}` | - | - | - | SKIPPED: destructive: deletes session |
| GET | `/api/v1/agent/chat/sessions` | 200 | 13.2 | 852 |  |
| GET | `/api/v1/agent/chat/sessions/{session_id}` | 200 | 4.3 | 32 |  |
| GET | `/api/v1/agent/models` | 200 | 2.7 | 473 |  |
| GET | `/api/v1/agent/strategies` | 200 | 3.2 | 1664 |  |
| POST | `/api/v1/agent/chat` | - | - | - | SKIPPED: triggers LLM call (cost/time) |
| POST | `/api/v1/agent/chat/send` | - | - | - | SKIPPED: triggers LLM + notification side effects |
| POST | `/api/v1/agent/chat/stream` | - | - | - | SKIPPED: SSE streaming, costly LLM call |

## tag: `analysis`

| method | path | status | latency_ms | size | note |
|---|---|---|---|---|---|
| GET | `/api/v1/analysis/status/{task_id}` | 200 | 4.4 | 109 |  |
| GET | `/api/v1/analysis/tasks` | 200 | 5.1 | 6529 |  |
| GET | `/api/v1/analysis/tasks/stream` | - | - | - | SKIPPED: SSE stream, would block |
| POST | `/api/v1/analysis/analyze` | - | - | - | SKIPPED: triggers AI analysis pipeline (cost/time) |

## tag: `auth`

| method | path | status | latency_ms | size | note |
|---|---|---|---|---|---|
| GET | `/api/v1/auth/status` | 200 | 6.1 | 85 |  |
| POST | `/api/v1/auth/change-password` | - | - | - | SKIPPED: would mutate credentials |
| POST | `/api/v1/auth/login` | - | - | - | SKIPPED: would change session state / requires creds |
| POST | `/api/v1/auth/logout` | 204 | 3.7 | - |  |
| POST | `/api/v1/auth/settings` | - | - | - | SKIPPED: mutates auth config |

## tag: `backtest`

| method | path | status | latency_ms | size | note |
|---|---|---|---|---|---|
| GET | `/api/v1/backtest/performance` | 200 | 4.8 | 612 |  |
| GET | `/api/v1/backtest/performance/{code}` | 200 | 5.2 | 610 |  |
| GET | `/api/v1/backtest/results` | 200 | 5.6 | 9539 |  |
| POST | `/api/v1/backtest/run` | 200 | 5.9 | 67 |  |

## tag: `health`

| method | path | status | latency_ms | size | note |
|---|---|---|---|---|---|
| GET | `/api/health` | 200 | 2.3 | 56 |  |

## tag: `history`

| method | path | status | latency_ms | size | note |
|---|---|---|---|---|---|
| DELETE | `/api/v1/history` | - | - | - | SKIPPED: destructive: deletes history |
| GET | `/api/v1/history` | 200 | 7.4 | 3123 |  |
| GET | `/api/v1/history/{record_id}` | 200 | 4.0 | 8426 |  |
| GET | `/api/v1/history/{record_id}/markdown` | 200 | 5.7 | 2623 |  |
| GET | `/api/v1/history/{record_id}/news` | 200 | 4.8 | 2417 |  |

## tag: `portfolio`

| method | path | status | latency_ms | size | note |
|---|---|---|---|---|---|
| DELETE | `/api/v1/portfolio/accounts/{account_id}` | - | - | - | SKIPPED: destructive: deactivates account |
| GET | `/api/v1/portfolio/accounts` | 200 | 3.3 | 206 |  |
| GET | `/api/v1/portfolio/cash-ledger` | 200 | 3.5 | 46 |  |
| GET | `/api/v1/portfolio/corporate-actions` | 200 | 4.4 | 46 |  |
| GET | `/api/v1/portfolio/imports/csv/brokers` | 200 | 2.8 | 212 |  |
| GET | `/api/v1/portfolio/risk` | 200 | 12.3 | 700 |  |
| GET | `/api/v1/portfolio/snapshot` | 200 | 11.0 | 555 |  |
| GET | `/api/v1/portfolio/trades` | 200 | 3.6 | 46 |  |
| POST | `/api/v1/portfolio/accounts` | - | - | - | SKIPPED: creates account (mutating) |
| POST | `/api/v1/portfolio/cash-ledger` | - | - | - | SKIPPED: mutates: records cash event |
| POST | `/api/v1/portfolio/corporate-actions` | - | - | - | SKIPPED: mutates: records corp action |
| POST | `/api/v1/portfolio/fx/refresh` | 200 | 4.4 | 105 |  |
| POST | `/api/v1/portfolio/imports/csv/commit` | - | - | - | SKIPPED: mutates: commits trades to DB |
| POST | `/api/v1/portfolio/imports/csv/parse` | 200 | 9.4 | 95 |  |
| POST | `/api/v1/portfolio/trades` | - | - | - | SKIPPED: mutates: records trade event |
| PUT | `/api/v1/portfolio/accounts/{account_id}` | - | - | - | SKIPPED: mutates account |

## tag: `stocks`

| method | path | status | latency_ms | size | note |
|---|---|---|---|---|---|
| GET | `/api/v1/stocks/{stock_code}/history` | 200 | 6500.1 | 5876 |  |
| GET | `/api/v1/stocks/{stock_code}/quote` | 200 | 2485.0 | 259 |  |
| POST | `/api/v1/stocks/extract-from-image` | - | - | - | SKIPPED: requires multipart image upload |
| POST | `/api/v1/stocks/parse-import` | - | - | - | SKIPPED: requires multipart file upload |

## tag: `systemconfig`

| method | path | status | latency_ms | size | note |
|---|---|---|---|---|---|
| GET | `/api/v1/system/config` | 200 | 13.1 | 56313 |  |
| GET | `/api/v1/system/config/schema` | 200 | 6.7 | 39761 |  |
| POST | `/api/v1/system/config/llm/test-channel` | - | - | - | SKIPPED: calls external LLM provider |
| POST | `/api/v1/system/config/validate` | 200 | 6.8 | 26 |  |
| PUT | `/api/v1/system/config` | - | - | - | SKIPPED: mutates system config |

## tag: `usage`

| method | path | status | latency_ms | size | note |
|---|---|---|---|---|---|
| GET | `/api/v1/usage/summary` | 200 | 5.7 | 259 |  |

## Final Counts

- Total: 53
- Passed: 32
- Failed: 0
- Network errors: 0
- Skipped: 21