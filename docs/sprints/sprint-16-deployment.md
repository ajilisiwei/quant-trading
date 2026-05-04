# Sprint 16 部署 / 运维指南

本文档配套 [sprint-16-minute-data-and-news-ai.md](./sprint-16-minute-data-and-news-ai.md) 的 A 部分（分钟级数据 + 信号触发）。

## 1. 新增 cron 任务

把以下两条加到 `crontab -e`（或集群调度器，例如 systemd timer）：

```cron
# 分钟级数据增量（每个交易日 15:40 拉当日分钟 K，watchlist 全量）
40 15 * * 1-5 cd /opt/quant && .venv/bin/python -m scripts.intraday_data_pipeline >> /var/log/quant/intraday_data.log 2>&1

# 盘中信号扫描（交易时段每 5 分钟，9:30-11:30 + 13:00-15:00）
*/5 9-11,13-14 * * 1-5 cd /opt/quant && .venv/bin/python -m scripts.intraday_signal_scan >> /var/log/quant/intraday_scan.log 2>&1
```

> **说明**：`9-11,13-14` 表示 9 点到 11 点的所有 5 分钟刻度（9:00、9:05、…11:55）和 13 点到 14 点（13:00…14:55）。这覆盖了 A 股 9:30-11:30 + 13:00-15:00 的交易时段，多扫几次没坏处（无新数据时空跑就跳过）。

## 1.5 模块 B（AI 问股消息面）

模块 B **不需要新 cron**——5 个工具按 LLM 调用即时拉数据 + 本地缓存：

| 工具 | 缓存 TTL | AKShare 接口 |
|---|---|---|
| `get_company_financials(code)` | 4 小时 | `stock_financial_abstract` |
| `get_company_info(code)` | 24 小时 | `stock_individual_info_em` + `stock_board_concept_*` |
| `get_sector_news(sector, days)` | 30 分钟 | `stock_news_main_cx` + `stock_news_em` |
| `get_macro_news(category, days)` | 1 小时 | `stock_news_main_cx`（关键字过滤） |
| `get_stock_news(code, days)` | 1 小时 | `stock_news_em` + `stock_zh_a_disclosure_report_cninfo` |

缓存路径：`data/cache/<namespace>/<key>.json`，详见 `data/cache.py`.
失败兜底：每个工具异常时返回 `{"error": ..., "source": ...}`，LLM 看到会自然降级回复。

## 2. 新环境变量（已写入 `.env.example`）

| Key | 默认 | 用途 |
|---|---|---|
| `QT_INTRADAY_PERIOD` | `5min` | 默认分钟粒度，可选 `1min` / `5min` / `15min` / `30min` / `60min` |
| `QT_INTRADAY_PUSH` | `1` | 盘中信号是否自动推飞书（沙盒优先） |

> `1min` 仅近 5 天历史，**长期策略不要选**。

## 3. 手动触发 / 验证

### 拉一次数据（不走 cron）

```bash
# 默认 5min × watchlist × 最近 30 天
.venv/bin/python -m scripts.intraday_data_pipeline

# 指定股票
.venv/bin/python -m scripts.intraday_data_pipeline --codes 600506,002245

# 指定粒度 + 短回看
.venv/bin/python -m scripts.intraday_data_pipeline --period 60min --lookback-days 5
```

### 跑一次扫描

```bash
# 默认（先拉数据 + 推沙盒/真实飞书）
.venv/bin/python -m scripts.intraday_signal_scan

# 跳过推送（仅落库）
.venv/bin/python -m scripts.intraday_signal_scan --no-push

# 跳过拉数据（已经有最新 parquet 时）
.venv/bin/python -m scripts.intraday_signal_scan --no-pull
```

### 走 API 触发（uvicorn 启动后）

```bash
TOKEN=$(grep QT_API_TOKEN .env | cut -d= -f2)

# 拉数据
curl -X POST http://localhost:8765/api/data/refresh-intraday \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"period":"5min","lookback_days":10}'

# 跑扫描
curl -X POST http://localhost:8765/api/signals/scan-intraday \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"period":"5min","push":true,"pull_data_first":true}'

# 查盘中信号
curl http://localhost:8765/api/signals/intraday/today \
  -H "Authorization: Bearer $TOKEN" | jq '.data | {total, items: [.items[0:5][]| {code, name, type, strategy, run_at}]}'

# 查分钟 K 线
curl "http://localhost:8765/api/market/stocks/600506/intraday?period=5min&days=5" \
  -H "Authorization: Bearer $TOKEN" | jq '.data | {code, period, total}'
```

## 4. 数据 / 存储分布

```
data/
├── daily/<code>.parquet           # 日 K（Sprint 0+，无变化）
└── intraday/                      # 分钟级（Sprint 16 新增）
    ├── 5min/<code>.parquet
    ├── 15min/<code>.parquet
    ├── 30min/<code>.parquet
    └── 60min/<code>.parquet
```

单只股票每个粒度一个文件，`append + 去重`（按 `date` 唯一）。  
体积参考：5min × 1 年 ≈ 12k 行 × 8 列 ≈ 150KB（压缩后）；500 只 watchlist 全开 ≈ 75MB。

## 5. signals.db 字段变更

新增两列：

| 列 | 类型 | 含义 |
|---|---|---|
| `kind` | `TEXT NOT NULL DEFAULT 'eod'` | `'eod'` 日线扫描 / `'intraday'` 盘中扫描 |
| `granularity` | `TEXT` | 仅 intraday 写入：`'5min'` / `'15min'` ... |

**首次启动会自动迁移**（`SignalStore._migrate` 检测列不存在就 `ALTER TABLE ADD COLUMN`），不需要人工操作。已有信号自动归类为 `kind='eod'`。

## 6. 前端入口

- **行情页 → K 线详情** → 标题旁的 chip `[日 5分 15分 30分 60分]`（持久化到 `localStorage["market.detail.granularity"]`）
- **信号页** → 新增「盘中」tab → 自动每 10s 刷新，列表展示 `kind=intraday` 信号

## 6.5 扫描订阅（Sprint 17）

> 控制"哪些标的应用哪些策略"才进入扫描，避免笛卡尔积。

- **页面**：信号 → 「扫描订阅」tab → 矩阵勾选
- **数据库**：`data/signal_subscription.db`（独立 .db）
- **行为**：
  - 表为空时 fallback 全量自选 × 全策略（向后兼容）
  - 有任意订阅时严格按订阅扫描
- **kind 推导**：
  - 静态策略（sma_cross / macd / mean_reversion / donchian / rsi_reversal）→ 默认 `kind=eod`
  - AI/DSL 策略（`dsl_*`）→ 默认 `kind=intraday`
- **一键导入**：页面右上 [导入静态默认 (EOD)] / [导入 AI 默认 (盘中)]
- **API**：
  - `GET /api/signals/subscriptions[?kind=&code=&strategy_id=&enabled=]`
  - `GET /api/signals/subscriptions/matrix`
  - `POST /api/signals/subscriptions`（upsert）
  - `PUT /api/signals/subscriptions/{id}`（enabled/note）
  - `DELETE /api/signals/subscriptions/{id}`
  - `POST /api/signals/subscriptions/bulk`
  - `POST /api/signals/subscriptions/import-defaults`

## 7. 故障排查

### 扫描没出信号

1. 确认 watchlist 有数据：`ls data/intraday/5min/`
2. 检查 promoted DSL 策略：`/strategies` 页或 `select * from nl_strategies where promoted=1`
3. 看日志：`tail -50 /var/log/quant/intraday_scan.log`，`bars_loaded` 应非 0

### 拉数据失败（AKShare 超时 / 限频）

- pipeline 自带重试（3 次指数退避，见 `data.fetcher._retry`）
- 仍失败时减小 `--workers`（默认 4 → 改 1）：高并发更易触发限频
- 节假日 / 休市日 fetcher 返回空 → pipeline 报"无数据"是正常的

### 不希望盘中真推飞书

```bash
# 法 1: env 关闭整体推送
QT_INTRADAY_PUSH=0

# 法 2: 沙盒模式（推送只入内存 buffer，前端 TopBar 烧瓶徽章可看）
QT_FEISHU_SANDBOX=1
```

## 8. 下一步（Sprint 17+）

- backtrader 分钟级回测 feed
- 等价参数映射（`QT_INTRADAY_PARAM_SCALING`）
- ticker 长连接接入（pytdx / 掘金 GMSDK）
- 信号清理 cron（kind=intraday 60 天后自动归档）
