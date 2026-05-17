# A 股量化交易系统

基于 Python 的 A 股自动化交易系统，支持回测、信号生成、半自动交易。

> **当前阶段**：数据层 ✅ → 回测引擎 ✅ → 飞书信号推送 ✅。
> 进度详见 [docs/roadmap.md](docs/roadmap.md)。

## 项目结构

```
quant-trading/
├── data/             # 行情获取与本地存储 (AKShare → Parquet)
├── markets/          # 市场抽象 (Symbol / Calendar / 货币格式化)
├── strategies/       # Backtrader 策略 (双均线 / 布林带均值回归)
├── backtest/         # 回测引擎 + 绩效 + 网格搜索 + 组合回测
├── risk/             # 风控 (黑名单 / 单股仓位 / 日亏损熔断)
├── signals/          # 飞书 Bot 推送
├── broker/           # 模拟券商 (PaperBroker, SQLite 持久化)
├── api/              # FastAPI 后端 (REST + Bearer Token)
├── config/           # 配置文件与 Settings
├── utils/            # 通用工具
├── notebooks/        # Jupyter 分析笔记
├── scripts/          # 定时任务入口 (cron / supercronic)
├── examples/         # 可执行示例
├── docs/web/         # Web UI 设计文档与原型
├── docker/           # Dockerfile.api/web/cron + crontab + run-job.sh
├── docker-compose.yml# 三服务编排（api / web / cron）
└── tests/            # 单元测试 (覆盖率 ≥ 95%)
```

## 快速开始

### 1. 环境搭建

需要 Python ≥ 3.11。推荐使用项目根目录下的 `.venv`：

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### 2. 配置

所有需要配置的环境变量都集中在仓库根目录的 [`.env.example`](.env.example) 中，
按"必需 / 可选"分组并附用途说明。复制一份再填：

```bash
cp .env.example .env
$EDITOR .env
export $(grep -v '^#' .env | xargs)        # 加载到当前 shell
```

最小可用配置只需一个变量：

```bash
export QT_FEISHU_WEBHOOK="https://open.feishu.cn/open-apis/bot/v2/hook/xxxxxxxx"
```

非敏感参数（watchlist、回测初始资金、手续费等）在 `config/config.yaml` 中调整。
**敏感信息（webhook、token）一律走环境变量，不要写进 yaml。**

### 2.1 首次部署：扩 watchlist + 拉满日线（约 30 分钟）

新仓库初始 watchlist 仅 7 只、`data/daily/` 仅 ~20 只 parquet，所有统计 /
回测 / AI 决策都缺乏样本。提供两个幂等脚本一次性补齐：

```bash
# 1) 把 data/recommended_watchlist.yaml 里推荐的 105 只核心标的入库
#    （HS300 龙头 70 + 创业板 20 + 科创板 15；幂等，重复跑只刷新 name/sector）
.venv/bin/python -m scripts._seed_watchlist

# 2) 批量拉 HS300 + 创业板指 + 科创 50 + 中证 500 前 500 只的 2 年日线
#    （串行 + 限速 0.3s/股，约 30 分钟；失败 code 写 data/daily/_fetch_failed.log）
.venv/bin/python -m scripts._bulk_fetch_daily --limit 500
```

跑完后 watchlist ≥ 100 条，`data/daily/` ≥ 500 只 parquet，可正常使用回测
/ 信号扫描 / AI 推理。后续 cron 用 `scripts.refresh_daily_data` 增量维护即可。

### 3. 运行示例

```bash
# 数据下载演示（拉取贵州茅台 + 平安银行 1 年日线）
python -m examples.demo_data

# 回测演示（双均线 + 均值回归 各跑一遍，结束后自动推送报告到飞书）
python -m examples.run_backtest

# 网格搜索：穷举 SMA 参数组合，按夏普排序，找最优 + 暴露过拟合
python -m examples.run_optimization

# 组合回测：watchlist 多只股票同时跑同一策略，资金等权分配
python -m examples.run_portfolio

# 单条信号推送（飞书 Webhook 已配置时生效）
python -m examples.send_signal

# 每日收盘简报（适合放进 cron）
python -m scripts.daily_report

# 每日信号扫描：扫描 → 风控过滤 → 模拟成交 → 飞书账户简报
python -m scripts.daily_signal_scan

# 账户每日简报（独立于信号扫描，仅查看模拟账户状态）
python -m scripts.account_report
```

### 5. 启动 Web 控制台（可选）

#### 5.1 启动后端 FastAPI

```bash
# 推荐 :3040（与 docker compose 暴露端口对齐）
QT_API_TOKEN=mytoken .venv/bin/uvicorn api.main:app --reload --port 3040

# OpenAPI 文档
open http://localhost:3040/docs

# 健康检查（无需 token）
curl http://localhost:3040/api/health

# 受保护端点
curl -H "Authorization: Bearer mytoken" http://localhost:3040/api/account
```

固定 token：在 `.env` 中设置 `QT_API_TOKEN=<your-secret>`，否则每次启动会自动生成。

#### 5.2 启动前端 Next.js

```bash
cd web
cp .env.local.example .env.local       # 首次需要，确认 API 端口一致
pnpm install                            # 首次需要
pnpm dev --port 3050                    # 默认 :3050（与 docker 对齐）

# 浏览器打开 http://localhost:3050
# 第一次会要求填 API token（与上面 QT_API_TOKEN 一致）
```

> **常见坑：端口冲突**
>
> 默认前端把 `/api/*` 转发到 `http://localhost:3040`。如果你机器上 `:3040` 被占用、
> 或后端跑在别的端口，请改 `web/.env.local` 的 `NEXT_PUBLIC_API_BASE`，并保持后端
> `--port` 一致。
>
> Web 上看到 `WRONG_BACKEND` 错误码 = 前端请求被转发到了别的服务（比如 docker 容器），
> 检查端口配置即可。

## 模拟账户

`scripts/daily_signal_scan` 跑出的信号会自动在本地模拟账户上成交：

- 持久化在 `data/paper_account.db`（SQLite，`.gitignore` 已忽略）
- 默认初始资金 100 万，双边手续费万 2.5（在 `config.yaml` 的 `broker.paper` 段调整）
- 风控规则使用真实账户上下文 —— 黑名单、单股仓位上限、日亏损熔断三条全部生效

查看当前账户状态：

```python
from broker import open_paper_broker
b = open_paper_broker()
print("现金:", b.get_cash())
print("持仓:", b.get_positions({}))
print("最近成交:", b.list_trades(limit=10))
print("历史快照:", b.list_snapshots(limit=10))
```

> 当前是**纯本地模拟**。macOS 同花顺客户端没有公开 API，EasyTrader/xtquant 仅 Windows，
> 接入真实账户需要走正式券商 API（华泰 PTrade / 中信 Q-API / 盈透 IB Gateway）。

## 风控规则

`config/config.yaml` 中的 `risk:` 段控制 `daily_signal_scan` 推送前的过滤：

```yaml
risk:
  max_position_pct: 0.30        # 单股最大仓位占比（接入实盘后生效）
  daily_loss_limit_pct: -3.0    # 当日组合亏损 ≤ 此值时熔断 BUY 信号
  blacklist:
    - code: "688999"
      reason: "ST 风险"
```

规则顺序（短路）:
1. **黑名单** — 对 BUY/SELL 都生效；
2. **日亏损熔断** — 仅拦截 BUY，SELL（止损/平仓）总是放行；
3. **单股仓位上限** — 仅对 BUY 生效，需要真实账户净值才会启用。

### 4. 测试

```bash
# 全部单测
pytest

# 带覆盖率报告
pytest --cov=config --cov=data --cov=signals --cov=scripts \
       --cov=strategies --cov=backtest --cov-report=term-missing

# 仅跑快速单测
pytest -m unit
```

## 部署：Docker Compose（推荐）

整个系统打包为三个容器，由 `docker-compose.yml` 编排：

| 服务 | 镜像 | 端口 | 角色 |
|------|------|------|------|
| `api` | `quant-trading-api`（FastAPI + uvicorn） | `8765` | REST 后端 + SSE 流 |
| `web` | `quant-trading-web`（Next.js 15 standalone） | `3000` | 前端控制台 |
| `cron` | `quant-trading-cron`（api 镜像 + supercronic） | — | 按 `docker/crontab` 跑所有 `scripts/*.py` |

数据完全外置 —— `data/` `logs/` `config/` 都通过 bind mount 挂宿主机，**容器删了数据还在**。

### 1. 准备环境变量

```bash
cp .env.example .env
$EDITOR .env       # 至少填 QT_FEISHU_WEBHOOK
```

可选：通过 `QT_API_PORT` / `QT_WEB_PORT` 改宿主端口（默认 3040 / 3050；容器内端口固定 8765 / 3000 不变）。

### 2. 启动

```bash
docker compose up -d --build
```

首次构建约 3–5 分钟（akshare/pandas/pyarrow + Next.js 编译）。之后 layer cache 命中，重建只需几秒。

启动后：

- 控制台：http://localhost:3050
- API：http://localhost:3040/api/health
- cron 容器后台运行 supercronic，按 `docker/crontab` 调度

### 3. 运维常用命令

```bash
# 查看实时日志
docker compose logs -f api
docker compose logs -f cron        # 看每条定时任务的执行结果

# 重启某个服务
docker compose restart api

# 改完 docker/crontab 后只重启 cron（无需重建镜像）
docker compose restart cron

# 进容器排查
docker compose exec api bash

# 一次性手动跑某个脚本（不影响 cron）
./docker/run-job.sh daily_signal_scan
./docker/run-job.sh intraday_signal_scan --period 5min

# 全停 + 清掉容器（数据保留在宿主机 ./data）
docker compose down

# 升级代码后重建
git pull && docker compose up -d --build
```

### 4. 数据卷与目录结构

```
quant-trading/
├── data/                # ← 全部 SQLite + Parquet 数据，挂载到 /app/data
│   ├── *.db             #   accounts / signals / llm / signal_subscription / pending
│   ├── daily/           #   日线 Parquet
│   ├── intraday/        #   分钟级 Parquet
│   └── cache/           #   akshare 抓取缓存（新闻/财报）
├── logs/                # ← 容器日志补录，挂载到 /app/logs
├── config/              # ← config.yaml 等只读配置，挂为 :ro
└── docker/
    ├── Dockerfile.api
    ├── Dockerfile.web
    ├── Dockerfile.cron
    ├── crontab          # ← 改这里，重启 cron 容器即生效
    └── run-job.sh       # ← 手动跑脚本入口
```

**只要保留 `data/` 目录的备份，就能完整迁移到任意一台 Docker 主机。**

### 5. 定时任务调度（docker/crontab）

容器时区固定为 `Asia/Shanghai`。完整排程：

| 时间 (cron) | 频率 | 脚本 | 作用 |
|-------------|------|------|------|
| `35 9 * * 1-5` | 每个交易日 1 次 | `eod_match` | 09:35 集合竞价后撮合昨日 PaperBroker 挂单 |
| `35 9 / 35 11 / 35 13 / 5 15 * * 1-5` | 每个交易日 4 次 | `intraday_data_pipeline` | 拉 watchlist 全部股票的分钟级 K 线（默认 5min）|
| `35-55/5 9 / */5 10-11,13-14 * * 1-5` | 09:35–14:55 每 5 分钟 | `intraday_signal_scan` | 盘中 DSL 策略信号扫描 + 飞书推送 |
| `20 15 * * 1-5` | 每个交易日 | `refresh_daily_data` ⭐**新增** | 收盘后强制刷新 watchlist 全量日线缓存 |
| `30 15 * * 1-5` | 每个交易日 | `daily_signal_scan` | EOD 信号扫描（静态 + DSL 策略全跑）|
| `0 17 * * 1-5` | 每个交易日 | `eod_pipeline` | EOD 流水：本日撮合、持仓快照、净值落库 |
| `30 17 * * 1-5` | 每个交易日 | `daily_report` | 日报飞书推送（净值 / 信号 / 持仓） |
| `30 17 * * 1-5` | 每个交易日 | `account_report` | 多账户 P&L 报告飞书推送 |
| `0 18 * * 1-5` | 每个交易日 | `signal_followup` | T+1 / T+3 / T+5 信号事后表现追踪 |
| `0 19 * * 0` | 每周日 1 次 | `period_report --period weekly` | 周报飞书推送 |
| `0 9 1 * *` | 每月 1 号 | `period_report --period monthly` | 月报飞书推送 |
| `0 2 1 * *` | 每月 1 号 | `ic_monthly` | 月度 IC 因子分析 |
| `30 9 1 1 *` | 每年 1 月 1 号 | `period_report --period yearly` | 年报飞书推送 |

**说明**：

- A 股交易日历由代码层判断 —— **非交易日 cron 仍会触发，脚本内部快速 noop**，不会推送或落库。
- 数据缓存自动刷新有两条路径：
  - **主动**：`refresh_daily_data`（15:20 cron）+ `intraday_data_pipeline`（4 个时段 cron）
  - **被动懒加载**：用户跑回测 / 信号扫描时，`backtest/feed.py::_need_refresh` 自动检查本地数据是否落后于 `end_date - 1 天`，过期则增量拉取。
- 改完 `docker/crontab` 后只需 `docker compose restart cron` 即生效，无需重建镜像。

### 6. 不用 Docker 的本地裸跑

如果你不想跑 Docker，仍然支持原始 `python -m scripts.*` + 系统 cron / launchd。示例：

```cron
30 15 * * 1-5 cd /path/to/quant-trading && \
  .venv/bin/python -m scripts.daily_signal_scan >> logs/scan.log 2>&1
```

具体每个脚本的 cron 写法见对应 `scripts/*.py` 文件头 docstring。

## 技术栈

| 层级 | 方案 |
|------|------|
| 语言 | Python 3.11 |
| 数据源 | AKShare（新浪 → 主，东财 → 备）|
| 回测 | Backtrader |
| 存储 | Parquet（按股票分文件）|
| 通知 | 飞书 Bot Webhook |
| 实盘 | 同花顺客户端（EasyTrader / xtquant，规划中）|

## 文档

- [docs/roadmap.md](docs/roadmap.md) — 阶段化进度看板
- [docs/reference-projects.md](docs/reference-projects.md) — A 股量化开源生态调研

## License

MIT — 仅供个人学习与研究使用，**不构成投资建议**。
