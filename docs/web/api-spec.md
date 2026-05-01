# REST API 规格

## 通用约定

### 基础路径

```
http://localhost:8000/api
```

### 鉴权

```
Authorization: Bearer ${QT_API_TOKEN}
```

`QT_API_TOKEN` 在 `.env` 配置；首次启动自动生成并打印到 stdout。

### 响应信封

成功：
```json
{
  "ok": true,
  "data": <payload>,
  "meta": { "request_id": "...", "ts": "2026-05-01T15:35:00+08:00" }
}
```

失败：
```json
{
  "ok": false,
  "error": {
    "code": "INSUFFICIENT_CASH",
    "message": "BUY 需要 1700.00 现金，账户仅有 100.00",
    "details": { "required": 1700.0, "available": 100.0 }
  },
  "meta": { ... }
}
```

### 错误码

| Code | HTTP | 含义 |
|------|------|------|
| `BAD_REQUEST` | 400 | 参数校验失败 |
| `UNAUTHORIZED` | 401 | token 缺失/无效 |
| `NOT_FOUND` | 404 | 资源不存在 |
| `CONFLICT` | 409 | 状态冲突（如重复创建任务） |
| `INSUFFICIENT_CASH` | 422 | broker 资金不足 |
| `INSUFFICIENT_POSITION` | 422 | broker 持仓不足 |
| `INVALID_ORDER` | 422 | 订单参数非法 |
| `RISK_BLOCKED` | 422 | 被风控规则拦截 |
| `TASK_FAILED` | 500 | 后台任务失败 |
| `INTERNAL_ERROR` | 500 | 兜底 |

### 通用查询参数

- `?limit=50` `?offset=0` —— 分页
- `?since=2026-04-01&until=2026-05-01` —— 区间筛选

### 时间格式

- 入参 / 出参的日期统一 `YYYY-MM-DD`
- 时间戳 ISO 8601 带时区 `2026-05-01T15:35:00+08:00`

---

## 端点列表

### Dashboard

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/dashboard/summary` | 一次性返回首页所有 KPI + 最新 5 条信号 + 最近持仓 |

#### `GET /api/dashboard/summary`

```json
{
  "account": {
    "type": "paper",
    "cash": 997735.43,
    "portfolio_value": 999999.43,
    "daily_pnl": -55.20,
    "daily_pnl_pct": -0.0055,
    "positions_count": 1,
    "initial_cash": 1000000
  },
  "signals_today": {
    "total": 3,
    "passed": 2,
    "blocked": 1,
    "items": [...]
  },
  "last_scan_at": "2026-05-01T15:35:12+08:00",
  "last_data_update": "2026-04-30",
  "system_health": {
    "data": "ok",
    "broker": "ok",
    "feishu": "ok",
    "tasks": "ok"
  }
}
```

---

### Market

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/market/stocks` | 全部 A 股列表（含拼音首字母） |
| GET | `/api/market/stocks/search?q=...` | 按代码 / 名称 / 拼音首字母搜索 |
| GET | `/api/market/stocks/{code}` | 单股详情（最新报价 + 元信息） |
| GET | `/api/market/stocks/{code}/daily?since=&until=` | 日线数据 |
| POST | `/api/market/stocks/{code}/refresh` | 触发单股数据刷新 |
| GET | `/api/market/watchlist` | 当前 watchlist |
| POST | `/api/market/watchlist` | 添加（body: `{code, name}`） |
| DELETE | `/api/market/watchlist/{code}` | 移除 |
| PATCH | `/api/market/watchlist/order` | 重排序（body: `{codes: [...]}`） |

#### `GET /api/market/stocks/{code}/daily`

```json
{
  "code": "600506",
  "name": "统一股份",
  "rows": [
    {
      "date": "2026-04-30",
      "open": 22.68, "high": 22.80, "low": 22.40, "close": 22.64,
      "volume": 6389100, "amount": 144253171, "change_pct": 0.27
    }
  ],
  "meta": {
    "first_date": "2026-01-05",
    "last_date": "2026-04-30",
    "row_count": 77
  }
}
```

---

### Strategies

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/strategies` | 注册的策略元信息（用于动态生成参数表单） |

#### `GET /api/strategies`

```json
[
  {
    "id": "sma_cross",
    "name": "SmaCross 双均线",
    "params": [
      {"name": "fast", "type": "int", "default": 5,  "min": 2, "max": 60, "label": "快线周期"},
      {"name": "slow", "type": "int", "default": 20, "min": 5, "max": 120, "label": "慢线周期"},
      {"name": "stake","type": "int", "default": 100,"min": 100, "step": 100, "label": "每笔股数"}
    ],
    "description": "金叉买入，死叉卖出。仅做多。"
  },
  {
    "id": "mean_reversion",
    "name": "MeanReversion 布林带",
    "params": [
      {"name": "period",    "type": "int",   "default": 20, "min": 5,  "max": 60},
      {"name": "devfactor", "type": "float", "default": 2.0, "min": 0.5, "max": 4.0, "step": 0.1},
      {"name": "stake",     "type": "int",   "default": 100, "min": 100, "step": 100}
    ],
    "description": "触及下轨买入，回到中/上轨卖出。"
  }
]
```

---

### Backtest

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/backtest/single` | 单股回测，**同步**返回结果（< 5s） |
| POST | `/api/backtest/portfolio` | 组合回测，**同步**返回 |
| POST | `/api/backtest/optimize` | 网格搜索，**异步**返回 task_id |
| GET | `/api/backtest/runs` | 历史运行列表 |
| GET | `/api/backtest/runs/{id}` | 单次运行详情（含交易明细） |
| POST | `/api/backtest/runs/{id}/push` | 推送到飞书 |

#### `POST /api/backtest/single`

```json
// request
{
  "code": "600506",
  "start_date": "2026-01-05",
  "end_date": "2026-04-30",
  "strategy_id": "sma_cross",
  "params": { "fast": 5, "slow": 20, "stake": 100 },
  "initial_cash": 100000,
  "commission": 0.00025,
  "save": true
}

// response
{
  "run_id": 42,
  "report": {
    "total_return_pct": -0.27,
    "annual_return_pct": -0.88,
    "max_drawdown_pct": 0.53,
    "sharpe_ratio": -4.91,
    "win_rate": 0.0,
    "total_trades": 2,
    "avg_holding_days": 7.5,
    "initial_cash": 100000,
    "final_value": 99729.71
  },
  "equity_curve": [
    {"date": "2026-01-05", "value": 100000},
    {"date": "2026-01-06", "value": 99980}
  ],
  "trades": [...]
}
```

#### `POST /api/backtest/optimize`

```json
// request
{
  "code": "600506",
  "start_date": "2026-01-05",
  "end_date": "2026-04-30",
  "strategy_id": "sma_cross",
  "param_grid": { "fast": [3, 5, 8], "slow": [15, 20, 30] },
  "metric": "sharpe_ratio"
}

// response
{ "task_id": "opt-7e8a3b2c", "status": "pending" }
```

---

### Tasks（后台任务）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/tasks/{id}` | 查询任务状态 |
| GET | `/api/tasks?type=optimize&status=running` | 列表筛选 |
| DELETE | `/api/tasks/{id}` | 取消（仅 pending/running） |

#### `GET /api/tasks/{id}`

```json
{
  "id": "opt-7e8a3b2c",
  "type": "grid_search",
  "status": "running",
  "progress": 0.55,
  "started_at": "2026-05-01T15:30:00+08:00",
  "result": null,
  "error": null
}
```

完成后：
```json
{
  "id": "opt-7e8a3b2c",
  "type": "grid_search",
  "status": "done",
  "progress": 1.0,
  "result": {
    "metric": "sharpe_ratio",
    "best": { "params": {"fast": 3, "slow": 15}, "report": {...} },
    "trials": [...]
  }
}
```

---

### Signals

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/signals/scan` | 立即扫描 watchlist × 策略，**异步**返回 task_id |
| GET | `/api/signals/today` | 今日所有信号（含放行 / 拦截） |
| GET | `/api/signals/history?since=&until=&type=&strategy=&code=` | 历史信号 |
| GET | `/api/signals/{id}` | 单条信号详情（含关联 trade）|

#### `GET /api/signals/today`

```json
{
  "scan_at": "2026-05-01T15:35:12+08:00",
  "lookback_days": 120,
  "items": [
    {
      "id": 188,
      "type": "BUY",
      "code": "600506",
      "name": "统一股份",
      "price": 22.64,
      "date": "2026-04-30",
      "strategy": "SmaCross 双均线",
      "reason": "金叉信号: 快线上穿慢线",
      "passed": true,
      "blocked_rule": null,
      "blocked_reason": null,
      "trade_id": 1
    }
  ]
}
```

---

### Account（PaperBroker）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/account` | 账户综合信息（cash + 净值 + 当日盈亏 + 持仓数） |
| GET | `/api/account/positions` | 持仓表 |
| GET | `/api/account/trades?limit=&since=` | 成交流水 |
| GET | `/api/account/snapshots?since=&until=` | 净值曲线（按日） |
| POST | `/api/account/manual_order` | 手动模拟下单（带二次确认 token） |
| POST | `/api/account/snapshot` | 立即生成快照 |

#### `GET /api/account/positions`

```json
{
  "as_of": "2026-04-30",
  "items": [
    {
      "code": "600506",
      "name": "统一股份",
      "qty": 100,
      "cost": 22.64,
      "last_price": 22.64,
      "market_value": 2264.00,
      "unrealized_pnl": 0.00,
      "unrealized_pnl_pct": 0.00,
      "weight": 0.0023
    }
  ]
}
```

---

### Risk

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/risk/rules` | 当前规则 |
| PATCH | `/api/risk/rules` | 更新规则（写回 yaml） |
| GET | `/api/risk/blocked?since=&until=` | 拦截记录列表 |
| GET | `/api/risk/blacklist` | 黑名单 |
| POST | `/api/risk/blacklist` | 添加 |
| DELETE | `/api/risk/blacklist/{code}` | 删除 |

#### `PATCH /api/risk/rules`

```json
// request
{
  "max_position_pct": 0.25,
  "daily_loss_limit_pct": -2.5
}

// response
{
  "max_position_pct": 0.25,
  "daily_loss_limit_pct": -2.5,
  "blacklist": [...],
  "applied_at": "2026-05-01T15:40:00+08:00"
}
```

---

### Settings

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/settings/config` | 当前 yaml 解析后的全部配置（脱敏） |
| GET | `/api/settings/config/raw` | yaml 原文（仅展示用） |
| GET | `/api/settings/env` | 已识别的 QT_* 环境变量（值脱敏） |
| GET | `/api/settings/feishu` | webhook 是否配置（不返回 url） |
| POST | `/api/settings/feishu/test` | 测试推送一条 |
| GET | `/api/settings/system` | 系统健康（数据 / broker / 飞书 / 任务） |
| POST | `/api/settings/cache/refresh` | 触发缓存刷新（如股票列表） |

---

### Events（SSE）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/events/scan` | 扫描进度流 |
| GET | `/events/optimize/{task_id}` | 网格搜索进度流 |

事件格式：

```
event: progress
data: {"progress": 0.45, "message": "扫描 600519 ..."}

event: done
data: {"task_id": "...", "result_url": "/api/signals/today"}

event: error
data: {"error": "..."}
```

---

## OpenAPI

后端用 FastAPI 自动生成 OpenAPI 3 文档：

- Swagger UI: `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`
- JSON: `http://localhost:8000/openapi.json`

**前端 SDK 由 OpenAPI 生成**：

```bash
# 一次性生成 web/lib/api/generated/
npx openapi-typescript http://localhost:8000/openapi.json -o web/lib/api/types.ts
```

不手写 client；只手写一个薄的 fetch 包装器处理 token + 信封。
