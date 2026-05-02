# API Sweep — quant-trading API (port 8765)

> 重新跑了一次，针对**我们这套系统**（不是用户机器上另一个 daily_stock_analysis 项目）。

## 统计

- 总 GET 端点数：**48**
- 2xx：**45**
- 4xx：**3**（全是合理 404）
- 5xx：**0**

## 4xx 列表（全部是预期行为）

| 端点 | 状态 | 原因 |
|---|---|---|
| `GET /api/replay/{task_id}/report` | 404 | 传入 dummy task_id `00000000` 不存在 |
| `GET /api/reports/{period}/{label}` | 404 | 传入 dummy `2025-W18` 周报未生成 |
| `GET /api/reports/{period}/{label}/markdown` | 404 | 同上 |

这些是**正确的 404**（对未存在资源应返回 NOT_FOUND），不是 bug。

## 涵盖的路由组

- account (单账户旧版)：`/api/account/*` — snapshot/snapshots/positions/trades/manual_order
- accounts (多账户新版)：`/api/accounts/*` — list/{id}/snapshots
- backtest：single/portfolio/walk_forward/sweep/optimize
- data：health/refresh
- dashboard：summary
- eod：last/logs/match/match/last/run
- ic：current/history
- market：watchlist/stocks/{code}/daily/cached
- replay：history/list/{task_id}/{task_id}/report
- reports：list/{period}/{label}/{period}/{label}/markdown
- research：playbooks/score/{code}/scan/weights/ic/current/ic/history
- risk：rules/blacklist/blocked
- settings：system/runtime
- signals：today/history/runs/pending/scan/{task_id}
- strategies：list

## 文件

- `openapi.json` — 完整 OpenAPI 规格
- `results.json` — 每个端点的 (status, size, latency_ms)

**结论**：API 表面 100% 健康（除了三个合理 404）。
