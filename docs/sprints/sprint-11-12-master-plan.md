# Sprint 11+12 总规划：Paper Trading · Replay · LLM 层

> **状态**：设计稿 (DRAFT)，等待 review。**Sprint 11 已完成 Phase A1（Clock）+ A2（AccountManager），其余尚未开发**。
> **目标读者**：项目所有者、未来 onboard 的开发者。
> **基线**：Sprint 4（Research 模块）+ 之前所有 Sprint。本规划是承接其上的下一阶段。
> **总工程量**：Sprint 11（10-12 天）+ Sprint 12（21 天）= **约 6-7 周**。

---

## 目录

- [Part I — 战略框架](#part-i--战略框架)
  - [§1 目标与定位](#1-目标与定位)
  - [§2 总体架构图](#2-总体架构图)
  - [§3 用户故事（端到端场景）](#3-用户故事端到端场景)
- [Part II — Sprint 11: Paper Trading + Replay 基础设施](#part-ii--sprint-11-paper-trading--replay-基础设施)
  - [§4 模块详细设计](#4-模块详细设计)
  - [§5 API 设计 (Sprint 11)](#5-api-设计-sprint-11)
  - [§6 UI 设计 (Sprint 11)](#6-ui-设计-sprint-11)
  - [§7 数据模型 (Sprint 11)](#7-数据模型-sprint-11)
  - [§8 Sprint 11 任务拆解](#8-sprint-11-任务拆解)
- [Part III — Sprint 12: LLM 策略生成 + 问股](#part-iii--sprint-12-llm-策略生成--问股)
  - [§9 模块详细设计](#9-模块详细设计)
  - [§10 API 设计 (Sprint 12)](#10-api-设计-sprint-12)
  - [§11 UI 设计 (Sprint 12)](#11-ui-设计-sprint-12)
  - [§12 数据模型 (Sprint 12)](#12-数据模型-sprint-12)
  - [§13 Sprint 12 任务拆解](#13-sprint-12-任务拆解)
- [Part IV — 全局](#part-iv--全局)
  - [§14 安全 / 合规 / 成本](#14-安全--合规--成本)
  - [§15 风险与未解决问题](#15-风险与未解决问题)
  - [§16 完整路线图](#16-完整路线图)
  - [§17 完成定义 (DoD)](#17-完成定义-dod)
  - [§18 待 Review 的关键决策](#18-待-review-的关键决策)

---

# Part I — 战略框架

## §1 目标与定位

把系统从「每日扫描 + 推送信号」升级为：

| 层 | 能力 | 解决的痛点 |
|---|---|---|
| Sprint 11 — 严肃模拟 | 多账户 + 严格 A 股撮合 + 真实数据 forward test | 没有「账户严格按信号执行」的反馈闭环；回测只是历史，不能验证未来 |
| Sprint 11 — 时间机器 | 历史数据快进回放（同一套流水） | 改一个参数等 6 个月才知道效果 → 1 小时跑完 2 年 |
| Sprint 12 — NL 策略 | 自然语言写策略 → DSL → 立刻验证 | 编码门槛是散户进不来量化的最大阻碍 |
| Sprint 12 — 问股 | 自然语言问 → LLM 调系统工具 → 数据来源标注 | 同花顺/雪球/研报分散，没法一次问清楚一只股 |

**统一定位**：「**我自己用的、严肃的、决策辅助 + 策略验证工作台**」。
- 不接真实券商，不下真单
- 不替用户做决策，提供数据 + 验证
- 用户始终是决策主体

**不是什么**：
- ❌ 不是 ChatGPT 套壳
- ❌ 不是端到端自动化交易 AI
- ❌ 不是给陌生用户的 SaaS 产品（个人使用）

---

## §2 总体架构图

```
┌──────────────────── Web UI ─────────────────────────────────────────────┐
│ /dashboard /market /research /backtest /signals /risk                    │
│     +  /accounts (S11)  /replay (S11)  /strategies (S12)  /chat (S12)    │
└─────────────────┬────────────────────────────────────────────────────────┘
                  │
            ┌─────▼──────────────────────────────────────────┐
            │          FastAPI                                │
            │  ┌────────────────┐  ┌────────────────┐         │
            │  │ existing routes │  │ new (S11/S12)  │         │
            │  └────────────────┘  └────────────────┘         │
            └─────────────────────┬───────────────────────────┘
                                  │
        ┌─────────────────────────┴────────────────────────────────┐
        │                                                           │
   ┌────▼──────────────────┐                       ┌───────────────▼─────────┐
   │  Sprint 11 — 基础设施     │                  │  Sprint 12 — LLM 层          │
   │ ─────────────────────── │                       │ ─────────────────────── │
   │  utils/clock.py          │                       │  llm/provider/           │
   │   ├ WallClock            │                       │   ├ deepseek (default)   │
   │   └ VirtualClock         │                       │   ├ openai / qwen        │
   │                          │                       │   └ mock                 │
   │  broker/accounts.py      │                       │                          │
   │   └ AccountManager       │                       │  llm/tools/              │
   │     (multi PaperBroker)  │                       │   └ 10+ function-calling │
   │                          │                       │     工具（封装现有 API）   │
   │  broker/paper.py         │                       │                          │
   │   └ 严格 A 股撮合规则      │                       │  llm/qa/                 │
   │     (涨跌停/T+1/费用/      │                       │   └ NL-StockQA Agent      │
   │      流动性/次日开盘价)    │                       │                          │
   │                          │                       │  llm/strategy/            │
   │  scripts/eod_pipeline    │                       │   └ NL→DSL builder        │
   │   └ 每日 EOD 信号流水     │                       │                          │
   │                          │                       │  strategies/dsl/          │
   │  scripts/eod_match       │                       │   ├ spec.py (Pydantic)    │
   │   └ 开盘撮合             │                       │   ├ compiler.py           │
   │                          │                       │   └ registry.py           │
   │  replay/runner.py        │                       │                          │
   │   └ ReplayRunner         │                       │  llm/guardrail/           │
   │     (VirtualClock 驱动)  │                       │   └ schema/sandbox        │
   │                          │                       │                          │
   │  research/ic_monitor     │                       │                          │
   │   └ 因子 IC 跟踪 + 自适应 │                       │                          │
   └──────────┬──────────────┘                       └────────────┬─────────────┘
              │                                                    │
              └────────────────────┬───────────────────────────────┘
                                   │
                  ┌────────────────▼───────────────┐
                  │        现有底层（未变）             │
                  │  data/  research/  signals/        │
                  │  backtest/  strategies/  risk/     │
                  └────────────────────────────────┘
```

**核心耦合关系**：

- Sprint 11 的 **Clock 抽象**是 Replay 的根基 — 所有 `datetime.now()` 必须经过 `utils.clock.now()`
- Sprint 11 的 **AccountManager** 是策略对比的载体 — 不同策略对应不同账户
- Sprint 12 的 **NL-Strategy** 生成 DSL 后，复用 Sprint 11 的 ReplayRunner 立刻验证
- Sprint 12 的 **NL-StockQA** 工具集，半数依赖 Sprint 11 的多账户 / 持仓接口

**Sprint 12 强依赖 Sprint 11**：必须先完成 Sprint 11，再启动 Sprint 12。

---

## §3 用户故事（端到端场景）

### 故事 S0 — 严肃模拟实盘（Sprint 11 核心）

> **周一 17:00**：系统自动收盘扫描 watchlist 全 500 只 → 每个策略账户独立生成信号 → 风控过滤 → 飞书推送一条卡片：「保守账户 (#1) 拟买入 招商银行 100 股 @38.27」。
> **周二 09:30**：开盘撮合任务自动跑：检查招商银行涨跌停 / 停牌 / 流动性 → 按开盘价 38.31 成交 → 写入账户 #1 的 trades 表 + T+1 锁定。
> **周日 19:00**：飞书收到周报：账户 #1 周收益 +0.8%，账户 #2 周收益 -1.2%，HS300 周收益 +0.3%。

### 故事 S1 — 历史快进验证（Sprint 11 核心）

> **想法**：「如果 2024 年 1 月就跑这套系统，结果怎样？」
> **操作**：UI 选 `2024-01-01 ~ 2025-12-31` + 3 个账户（保守 / 进攻 / 等权 HS300 基准）→ 点 [开始回放]
> **过程**：进度条显示「正在处理 2024-03-15…」`VirtualClock` 跑过 500 个交易日
> **结果**：50 秒后展示三条净值曲线 + 关键指标对比表 + 失效因子告警

### 故事 S2 — 自然语言写策略（Sprint 12 核心）

> **用户**：「双均线策略，5 日均线上穿 20 日均线买入，跌破卖出，加 ATR 2 倍止损」
> **系统**：解析 → DSL JSON → 编译 → 立刻 replay 2024Q4-2025Q4 → 报告
> **用户**：「再加个 RSI < 70 才买」
> **系统**：v2 → 重新 replay → 对比 v1
> **左侧版本树**：v1 (年化 +8.3%, sharpe 0.9) → v2 (年化 +6.1%, sharpe 1.1)

### 故事 S3 — 自然语言问股（Sprint 12 核心）

> **用户**（在 K 线页面看招商银行）：「这只股最近怎么样？」
> **系统**：调 `score_stock(600036)` + `get_quote` + `list_trades(account=2, code=600036)` → 回答：
> > 招商银行综合分 78（趋势 85 / 动量 62 / RSI 75）— BUY 信号 [来源:research]
> > 最新价 38.27（-0.6%），距 20 日支撑 1.5% [来源:quote]
> > 你账户 #2 持有 200 股，浮盈 +3.4% [来源:account-2]
> > 风险：临近 39.50 阻力位 [来源:research]

### 故事 S4 — 跨场景串联

> **用户**：「我手里哪只股最值得加仓？」
> **系统**：拉账户 #1 持仓 5 只 → 逐只 score_stock → 排序 → 回答 + 提示「招商银行已是 18% 仓位，注意 max_position_pct 风控」

---

# Part II — Sprint 11: Paper Trading + Replay 基础设施

## §4 模块详细设计

### §4.1 Clock 抽象 (utils/clock.py) ✅ **已完成**

#### 设计目的
让 "现在是什么时候" 成为可注入依赖，使整套日内 / 日级流水能在历史数据上快放运行。

#### 接口

```python
class Clock(Protocol):
    def now() -> datetime: ...
    def today() -> date: ...
    def is_virtual() -> bool: ...

class WallClock: ...        # 生产用
class VirtualClock:          # 回放/测试用
    def __init__(start: date | datetime, intra_day_hour=15, ...)
    def advance(days: int = 1)
    def set_to(target: date | datetime)
    def set_intra_day(hour, minute, second)

# 全局便捷函数（业务代码读时间的唯一入口）
get_clock() / set_clock() / reset_clock()
now() / today() / now_iso() / today_str() / is_virtual()
utc_now()  # 不受全局时钟影响（日志用）
```

#### 强制规则
1. 业务代码**禁止** `import datetime; datetime.now()`，必须 `from utils.clock import now, today`
2. 单测如依赖时间，setup 阶段 `set_clock(VirtualClock(...))`，teardown `reset_clock()`
3. 历史代码逐步迁移；过渡期允许 `datetime.now()` 但仅限生成日志 / 不影响业务判断

#### 已实现
- [x] 完整代码：`utils/clock.py`
- [x] 22 个单测：`tests/unit/test_clock.py`（含线程安全）
- [x] 集成到 PaperBroker (`_now_iso` / `_today_str` 改用 clock)

#### 还需做（含在 Sprint 11.A）
- [ ] 把现有代码里的 `datetime.now()` 调用收敛到 clock（约 30 处，逐个 PR）
- [ ] CI 加 lint 规则禁止业务代码新增 `datetime.now()`

---

### §4.2 多账户 AccountManager (broker/accounts.py) ✅ **已完成**

#### 设计选型
**不**改 PaperBroker schema，改用组合层：每个账户一个独立 SQLite 文件，registry 表记元信息。

理由：
- 复用 PaperBroker 全部既有功能（持仓、流水、T+1、风控接入）
- 物理隔离 → 重置一个不影响其他
- replay 模式可在临时目录开一组账户，跑完即弃

#### 数据模型

```sql
-- data/accounts.db (registry)
CREATE TABLE accounts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    initial_cash  REAL NOT NULL,
    commission    REAL NOT NULL DEFAULT 0.00025,
    strategy_id   TEXT NOT NULL DEFAULT '',
    description   TEXT NOT NULL DEFAULT '',
    archived      INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

-- data/accounts/account_{id}.db (per-account, 沿用 PaperBroker schema)
-- account / positions / trades / daily_snapshots
```

#### 接口

```python
class AccountManager:
    def __init__(registry_path, accounts_dir)
    def create(name, initial_cash, commission, strategy_id, description) -> AccountSpec
    def list(include_archived=False) -> list[AccountSpec]
    def get(account_id) -> AccountSpec
    def get_broker(account_id) -> PaperBroker
    def update_meta(account_id, name?, strategy_id?, description?) -> AccountSpec
    def reset(account_id) -> AccountSpec      # 删 db 重建到 initial_cash
    def archive(account_id) -> AccountSpec
    def delete(account_id) -> None             # 完全删除

# 进程级单例
get_default_manager() / reset_default_manager()
# Replay 用：
temporary_manager(base_dir) / wipe_directory(base_dir)
```

#### 已实现
- [x] 完整代码：`broker/accounts.py`
- [x] 21 个单测：`tests/unit/test_accounts.py`

#### 还需做（含在 Sprint 11.B）
- [ ] 默认 4 个 seed 账户（保守 / 进攻 / 等权 HS300 / 手动）— 首次启动自动建
- [ ] `/api/accounts/*` 路由
- [ ] Web UI `/accounts` 页面

---

### §4.3 严格 A 股撮合规则

**目标**：消灭"模拟 ≠ 真盘"的所有差异，让模拟结果可信。

#### 4.3.1 限制清单

| 规则 | 实现位置 | 当前状态 |
|---|---|---|
| 涨跌停板（主板 ±10% / 创科 ±20% / ST ±5%） | `broker/paper.submit_order` | 部分（只支持主板 10%） |
| T+1（当日买入次日才能卖） | `positions.available_qty` + `release_t1_locks` | ✅ 已实现 |
| 100 股一手 | `submit_order` 入参校验 | ✅ 已实现（仅 A 股） |
| 停牌不可成交 | 新增 `data/halts.py` + `submit_order` 查询 | ❌ 未实现 |
| 印花税 0.05%（卖出单边） | `submit_order` 计算 | ❌ 未实现 |
| 过户费 0.001%（沪市双边） | `submit_order` 计算 | ❌ 未实现 |
| 流动性约束（单笔 ≤ 5 日均额 1%） | `submit_order` + 新增 `liquidity_pct` 入参 | ❌ 未实现 |
| **次日开盘价撮合**（信号 as_of=T close → T+1 open 成交） | 新增 `pending_orders` 表 + `eod_match` 脚本 | ❌ 未实现 |

#### 4.3.2 撮合时序（对照真实 A 股）

```
真实 A 股交易日 T (15:00 收盘后)：
  我们的 EOD pipeline 触发：
    │
    ├─ 拉取 T 日全 watchlist OHLCV
    ├─ 跑研究分 / 信号生成
    ├─ 风控过滤（含黑名单 / 仓位上限 / 行业集中度 / 日亏损熔断）
    ├─ 通过的信号写入 pending_orders 表（state='pending', as_of=T 收盘）
    └─ 飞书推送：N 条信号已待 T+1 开盘撮合

真实 A 股交易日 T+1 (09:30 开盘)：
  我们的 eod_match 触发：
    │
    ├─ broker.release_t1_locks(today=T+1)  # 释放昨日买入的可卖锁
    ├─ for each pending order:
    │   ├ 查 T+1 开盘价 (从 AKShare 实时 / parquet 当日数据)
    │   ├ 检查 T+1 是否停牌 → 停牌则 state='cancelled_halted'
    │   ├ 检查涨跌停（BUY 价 ≥ T+1 涨停价 → 'cancelled_limit_up'）
    │   ├ 检查流动性（qty × open_price ≤ 5d_avg_amt × 1%）→ 截断 qty
    │   ├ 计算费用：佣金 (双边) + 印花税 (卖出) + 过户费 (沪市双边)
    │   ├ broker.submit_order(...) 真实成交
    │   └ state='filled' / 'partial' / 'cancelled_xxx'
    └─ 写入每个账户的 daily_snapshots
```

#### 4.3.3 撮合规则伪代码

```python
def execute_pending_order(order: PendingOrder, account_broker: PaperBroker) -> ExecutionResult:
    # 1. 查 T+1 开盘价 + prev_close + 是否停牌
    open_price = data.get_open(order.code, order.match_date)
    prev_close = data.get_close(order.code, prev_trading_day(order.match_date))
    is_halted = halts.is_halted(order.code, order.match_date)

    if is_halted:
        return cancelled(order, reason="halted")

    # 2. 涨跌停检查（按板块判定上下限百分比）
    limit_pct = ashare_limit_pct(order.code)  # 主板 0.10 / 创科 0.20 / ST 0.05
    upper = round(prev_close * (1 + limit_pct), 2)
    lower = round(prev_close * (1 - limit_pct), 2)

    if order.side == "BUY":
        # BUY 限价 ≤ T+1 涨停 才能成交；以 open_price 为准但不超过 upper
        fill_price = min(open_price, upper)
        if open_price >= upper * 0.999:  # 一字涨停 → 买不到
            return cancelled(order, reason="limit_up")
    else:  # SELL
        fill_price = max(open_price, lower)
        if open_price <= lower * 1.001:
            return cancelled(order, reason="limit_down")

    # 3. 流动性约束
    avg_5d_amount = data.avg_amount_5d(order.code, order.match_date)
    max_amount = avg_5d_amount * order.liquidity_pct  # 默认 1%
    max_qty = (max_amount / fill_price // 100) * 100   # 100 股一手向下取
    actual_qty = min(order.qty, max_qty)
    if actual_qty < 100:
        return cancelled(order, reason="liquidity_too_low")

    # 4. 计算费用
    gross = fill_price * actual_qty
    commission = gross * COMMISSION_RATE
    stamp_duty = gross * STAMP_DUTY_RATE if order.side == "SELL" else 0
    transfer_fee = gross * TRANSFER_FEE_RATE if is_sh_stock(order.code) else 0
    total_fee = commission + stamp_duty + transfer_fee

    # 5. 调用 broker.submit_order（已有 enforce_ashare_rules=True 路径）
    trade = account_broker.submit_order(
        code=order.code, name=order.name, side=order.side,
        price=fill_price, qty=actual_qty,
        commission=total_fee,        # 一次性传入总费用
        prev_close=prev_close,
        is_halted=is_halted,
        enforce_ashare_rules=True,
    )
    return filled(order, trade=trade, partial=actual_qty < order.qty)
```

#### 4.3.4 板块判定函数（新增）

```python
# data/ashare_rules.py
def ashare_limit_pct(code: str) -> float:
    """根据股票代码前缀判定涨跌幅限制."""
    # ST 股（名称含 ST 或 *ST）→ 5%
    # 689 / 688 创业板 / 科创板 → 20%
    # 300xxx 创业板（注册制后） → 20%
    # 其他 → 10%
    ...

def is_sh_stock(code: str) -> bool:
    """沪市判定（用于过户费）."""
    return code.startswith(("60", "68", "90"))
```

---

### §4.4 EOD pipeline（每日信号流水）

#### 4.4.1 触发与位置

- 入口：`scripts/eod_pipeline.py`
- 触发：`launchd` (macOS) / `cron` (Linux) — `35 17 * * 1-5`（工作日 17:35）
- 也可在 Web UI 点 [立即运行] 手动触发

#### 4.4.2 流程

```
1. 拉取数据
   ├─ 全 watchlist 当日 OHLCV (AKShare)
   ├─ HS300 当日 OHLCV (用于基准账户)
   └─ 停牌列表 (AKShare 当日)

2. 数据落库
   ├─ data/daily/{code}.parquet 增量 append
   └─ data/halts/{date}.parquet 全量替换

3. 跑研究分（已有 research/scorer）
   └─ 对每只 watchlist 跑多因子打分 → 写 research_history 表

4. 生成信号（每个账户独立逻辑）
   ├─ 账户 #1 (保守)：score ≥ 75 + signal in (BUY, STRONG_BUY) 才买；持仓 ATR 触发卖
   ├─ 账户 #2 (进攻)：score ≥ 65 + 趋势子分 ≥ 80 才买；MACD 死叉卖
   ├─ 账户 #3 (HS300)：固定持有 HS300 等权（每月再平衡）
   └─ 账户 #4 (手动)：仅生成建议，不自动入 pending_orders

5. 风控过滤（每个账户独立 RiskContext）
   └─ 黑名单 / 仓位 / 行业集中度 / 日亏损熔断 / 单日成交次数

6. 入待执行队列
   └─ pending_orders 表 INSERT，as_of=今日, match_date=下一交易日

7. 推送
   └─ 飞书：每账户一张卡片（拟买入 N 条 / 拟卖出 M 条 / 风控拦截 K 条）
   └─ 写日志摘要到 data/eod_logs/{date}.json
```

#### 4.4.3 失败处理

- 单只数据拉取失败 → 跳过该股，记 warning，继续其他股
- 整个 EOD pipeline 崩溃 → systemd / launchd 自动重试（最多 3 次，间隔 5 分钟）
- 飞书推送失败 → 仅记日志，不阻塞撮合（次日开盘照常）

---

### §4.5 开盘撮合脚本

#### 4.5.1 触发与位置

- 入口：`scripts/eod_match.py`
- 触发：`35 9 * * 1-5`（工作日 09:35，开盘 5 分钟后）

#### 4.5.2 流程

```
1. broker.release_t1_locks(today)  # 所有账户都跑

2. 拉取今日开盘数据（AKShare 实时）
   └─ pending_orders 涉及的全部 code 的 open / 是否停牌

3. for each pending order in (state='pending'):
   ├─ 调用 §4.3.3 撮合规则
   ├─ 成功 → state='filled', 写 filled_trade_id
   ├─ 失败 → state='cancelled_xxx' + reason
   └─ 部分 → state='partial', 记成交数量

4. 推送
   └─ 飞书：今日撮合摘要（总 N 条，成交 X 条，涨停买不到 Y 条，停牌 Z 条）

5. 每账户写 daily_snapshots
```

---

### §4.6 HS300 基准账户

#### 设计目的
不是「策略账户」，而是被动持有等权 HS300 的对照组。所有策略账户的表现都跟它对比。

#### 实现要点
- 账户类型：`strategy_id="benchmark_hs300"` (特殊标记)
- 创建时一次性买入：拉 HS300 当日成分股 → 等权分配资金 → 全部 BUY
- 每月最后一个交易日 16:00 自动再平衡（卖超配 + 买欠配）
- 不参与 EOD pipeline 的信号生成 / 风控过滤
- 支持成分股变动（每季度调整 → 自动卖出剔除股 + 买入新增股）

#### 复杂度估计
中等。HS300 每季度变动一次，且涉及很多股票同时操作。如果数据 / 算力扛不住，**降级方案**：直接持有沪深 300 ETF (510300) 单只 → 简单很多但仍能反映大盘。**默认采用降级方案**。

---

### §4.7 ReplayRunner

#### 4.7.1 接口

```python
@dataclass
class AccountConfig:
    name: str
    initial_cash: float
    strategy_id: str
    description: str = ""

@dataclass
class ReplayConfig:
    start_date: date
    end_date: date
    accounts: list[AccountConfig]
    watchlist: list[str] | None = None  # 缺省 = 跟当前 watchlist 一致的快照
    push_to_feishu: bool = False         # replay 默认禁用推送
    use_temporary_dir: bool = True       # True = 每次跑用临时目录，跑完弃；False = 持久化
    progress_callback: Callable[[ReplayProgress], None] | None = None

@dataclass
class ReplayProgress:
    current_date: date
    total_days: int
    days_processed: int
    elapsed_seconds: float

@dataclass
class ReplayDayResult:
    date: date
    pipeline_signals: int
    matched: int
    cancelled: int
    account_snapshots: dict[int, AccountSnapshot]  # 每账户当日快照

@dataclass
class ReplayReport:
    config: ReplayConfig
    days: list[ReplayDayResult]
    accounts_final: dict[int, AccountSpec]
    metrics: dict[int, PerformanceMetrics]   # 每账户的年化/最大回撤/夏普
    benchmark_metrics: PerformanceMetrics    # HS300
    elapsed_seconds: float
    artifacts_path: Path                     # 临时目录路径

class ReplaySession:
    def __init__(config: ReplayConfig, ...)
    def run() -> ReplayReport       # 同步阻塞，进度通过 callback
    def __enter__ / __exit__         # 自动清理临时目录

def run_replay(config: ReplayConfig) -> ReplayReport: ...   # 函数式 API
```

#### 4.7.2 核心循环

```python
def _run_internal(self):
    # 1. 设置虚拟时钟
    clock = VirtualClock(self.config.start_date, intra_day_hour=15)
    previous_clock = set_clock(clock)
    try:
        # 2. 准备隔离的 AccountManager
        if self.config.use_temporary_dir:
            tmp_dir = Path(tempfile.mkdtemp(prefix="replay_"))
            manager = temporary_manager(tmp_dir)
            self._cleanup_dir = tmp_dir
        else:
            manager = get_default_manager()

        # 3. 创建账户 + benchmark
        account_ids = [
            manager.create(c.name, c.initial_cash, strategy_id=c.strategy_id)
            for c in self.config.accounts
        ]
        benchmark_id = manager.create("HS300 Benchmark", ..., strategy_id="benchmark_hs300")

        # 4. 按交易日推进
        trading_days = generate_trading_days(self.config.start_date, self.config.end_date)
        for i, day in enumerate(trading_days):
            clock.set_to(day)
            clock.set_intra_day(15)  # 收盘
            # 4a. 跑 EOD pipeline（信号生成 + 风控 + 入 pending_orders）
            run_eod_pipeline_for(manager, account_ids, watchlist, push=False)

            # 4b. 时钟前进到 T+1 09:30
            next_day = next_trading_day(day)
            clock.set_to(next_day)
            clock.set_intra_day(9, 30)
            # 4c. 跑撮合
            run_eod_match_for(manager, account_ids)

            # 4d. mark-to-market 收盘
            clock.set_intra_day(15)
            for aid in account_ids + [benchmark_id]:
                broker = manager.get_broker(aid)
                broker.take_snapshot(today_prices)

            # 4e. 进度回调
            if self.config.progress_callback:
                self.config.progress_callback(ReplayProgress(...))

        # 5. 汇总
        return ReplayReport(...)
    finally:
        set_clock(previous_clock)
        if self.config.use_temporary_dir:
            shutil.rmtree(self._cleanup_dir, ignore_errors=True)
```

#### 4.7.3 关键不变量

- **数据切片严格**：`day = T` 时，工具拉的所有数据必须截止到 T，不能含 T+1 及之后
- **状态隔离**：use_temporary_dir=True 时，replay 的账户、pending_orders、daily_snapshots **不**进入生产 db
- **推送禁用**：replay 默认 push_to_feishu=False，避免 365 条骚扰
- **可中断 / 可恢复**：长 replay 用 SSE 流式推进度；中断时已成交的快照保留

---

### §4.8 因子 IC 监控

#### 设计目的
让"AI 越学越聪明"成为机械可验证的过程，而不是浪漫想象。

#### 概念
**Information Coefficient (IC)** = 因子值与未来 N 日收益率的 Spearman 相关系数。
- IC > 0.05 → 因子有效
- IC ≈ 0 → 噪声
- IC < 0 → 反向因子（要么删除，要么取反）

#### 实现

```python
# research/ic_monitor.py
def compute_factor_ic(
    factor_history: pd.DataFrame,  # columns: date, code, factor_name, factor_value
    forward_returns: pd.DataFrame, # columns: date, code, return_5d
    n_days: int = 5,
) -> dict[str, float]:
    """每个 factor → IC 值."""

def auto_adjust_weights(
    current_weights: dict[str, float],
    rolling_ics: dict[str, list[float]],  # 最近 60 日 IC
    floor_pct: float = 0.05,  # 任何因子最少 5%
) -> dict[str, float]:
    """IC 加权再归一化为 100."""

def detect_failing_factors(
    rolling_ics: dict[str, list[float]],
    threshold: float = 0.02,
    consecutive_months: int = 3,
) -> list[str]:
    """连续 N 个月 IC < threshold 的因子要剔除."""
```

#### 触发
- 每月 1 号凌晨 02:00 跑一次
- 输出报告写到 `data/ic_reports/{year}-{month}.json`
- 失效因子告警 → 飞书通知人工审阅
- 人工 approve 后才执行权重调整（不自动改）

---

### §4.9 报告生成

#### 触发
- 每周日 19:00：周报
- 每月 1 号 09:00：月报
- 每年 1 月 1 日：年报

#### 内容（Markdown，飞书推送 + 落库）
- 各账户净值曲线 + 周/月/年收益率
- vs HS300 benchmark
- 关键指标：sharpe / max_drawdown / win_rate / total_trades
- 本周期最赚 / 最亏的 5 笔交易
- 风控触发统计（拦截了多少次 / 哪个规则）
- 月报额外：因子 IC 表 + 失效告警

---

## §5 API 设计 (Sprint 11)

### 5.1 账户管理

```
POST /api/accounts
  body: { name, initial_cash, strategy_id?, description? }
  resp: AccountSpec

GET /api/accounts?include_archived=false
  resp: { items: AccountSpec[], total }

GET /api/accounts/{id}
  resp: { spec: AccountSpec, snapshot: AccountSnapshot, positions: [...], metrics: {...} }

PATCH /api/accounts/{id}
  body: { name?, strategy_id?, description? }
  resp: AccountSpec

POST /api/accounts/{id}/reset
  resp: AccountSpec   # 已重置到初始资金

POST /api/accounts/{id}/archive
DELETE /api/accounts/{id}
```

### 5.2 EOD Pipeline 控制

```
POST /api/eod/run
  body: { force?: bool, account_ids?: [int] }   # 缺省全部账户
  resp: { task_id }   # 异步，状态走 SSE

GET /api/eod/run/{task_id}
GET /api/eod/run/{task_id}/events  # SSE
GET /api/eod/last-run
  resp: { date, accounts: [{ account_id, signals, matched, ... }] }
```

### 5.3 Pending Orders（撮合队列）

```
GET /api/pending-orders?account_id&state
  resp: { items: PendingOrder[], total }

POST /api/pending-orders/{id}/cancel   # 手动取消未成交订单
```

### 5.4 Replay

```
POST /api/replay/start
  body: ReplayConfig
  resp: { task_id, total_days }

GET /api/replay/{task_id}
GET /api/replay/{task_id}/events  # SSE: progress / day_done / done / error
GET /api/replay/{task_id}/report  # 跑完后取最终报告

GET /api/replay/history?limit=20  # 历史 replay 列表
DELETE /api/replay/{task_id}
```

### 5.5 IC 监控

```
GET /api/research/ic/current
  resp: { factor_id: { ic_30d, ic_60d, ic_90d, status: 'healthy' | 'warning' | 'failing' } }

GET /api/research/ic/history?since=YYYY-MM
  resp: 时间序列 IC 数据

POST /api/research/ic/adjust-weights
  body: { proposed_weights: {...}, dry_run: bool }
  resp: { applied: bool, old, new, justification }
```

---

## §6 UI 设计 (Sprint 11)

### 6.1 `/accounts` 新页面

三栏：

| 左 (240px) | 中 (flex) | 右 (320px) |
|---|---|---|
| 账户列表（每行：名称 + 净值 + 当日盈亏 + 累计盈亏）+ [+ 新建] | 选中账户的详情：净值曲线（vs HS300）+ 持仓表 + 交易流水 | 关键指标 + 风控配置 + [重置] [归档] [删除] |

### 6.2 `/replay` 新页面

四区：

```
┌─ 配置区 ────────────────────────────────────────┐
│ [起始日期] [结束日期]                            │
│ Accounts:                                       │
│   ☑ 保守 (SmaCross, 100k)                       │
│   ☑ 进攻 (Macd, 100k)                           │
│   ☑ HS300 (benchmark)                           │
│   [+ 添加账户]                                   │
│ Watchlist: [当前 11 只 / 自定义...]              │
│ [开始回放]                                       │
└─────────────────────────────────────────────────┘
┌─ 进度区 ────────────────────────────────────────┐
│ [████████████░░░░░░░] 65% · 2025-08-15 / 2026-01-15 · 12.3s │
└─────────────────────────────────────────────────┘
┌─ 净值曲线 ──────────────────────────────────────┐
│  4 条曲线叠加（保守/进攻/HS300/手动）              │
└─────────────────────────────────────────────────┘
┌─ 关键指标对比表 ─────────────────────────────────┐
│  account / annual / max_dd / sharpe / win_rate    │
└─────────────────────────────────────────────────┘
```

### 6.3 `/dashboard` 升级

原本是单账户视图 → 升级为多账户摘要：
- 顶部：4 张账户 KPI 卡（净值 / 当日盈亏 / 持仓数 / 7d 收益）
- 中部：4 条净值曲线叠加
- 底部：今日待撮合订单 + 失败订单（停牌 / 涨停） + 飞书最近 3 条推送

### 6.4 Sidebar

新增：「账户」「回放」（共 2 项）

---

## §7 数据模型 (Sprint 11)

新增 5 张表（含已实现的 2 张）：

```sql
-- ✅ data/accounts.db (registry)
accounts (id PK, name, initial_cash, commission, strategy_id, description, archived, created_at, updated_at)

-- ✅ data/accounts/account_{id}.db (per-account, sealed inside PaperBroker)
-- 沿用 PaperBroker 既有的 account / positions / trades / daily_snapshots

-- 新增：数据增量缓存
-- data/halts/{YYYY-MM-DD}.parquet
-- columns: code, name, halt_reason, since, expected_resume

-- 新增 data/pending.db
CREATE TABLE pending_orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id      INTEGER NOT NULL,
    signal_id       INTEGER,                         -- FK signals.id (可选)
    code            TEXT NOT NULL,
    name            TEXT NOT NULL,
    side            TEXT NOT NULL,                    -- BUY / SELL
    qty             REAL NOT NULL,
    target_price    REAL NOT NULL,                    -- 信号下达时的参考价
    stop_loss       REAL,
    take_profit     REAL,
    as_of           TEXT NOT NULL,                    -- 信号生成时间 (T 收盘后)
    match_date      TEXT NOT NULL,                    -- 计划撮合日 (T+1)
    state           TEXT NOT NULL DEFAULT 'pending',  -- pending / filled / partial / cancelled_*
    fill_price      REAL,
    fill_qty        REAL,
    cancelled_reason TEXT,
    filled_trade_id INTEGER,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX ix_pending_state ON pending_orders (state, match_date);
CREATE INDEX ix_pending_account ON pending_orders (account_id, match_date);

-- 新增 data/research_history.db
CREATE TABLE factor_history (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    date            TEXT NOT NULL,
    code            TEXT NOT NULL,
    factor_name     TEXT NOT NULL,
    factor_value    REAL NOT NULL,
    score_total     REAL,                              -- 综合分（snapshot）
    signal          TEXT,                              -- BUY / SELL / HOLD …
    UNIQUE (date, code, factor_name)
);
CREATE INDEX ix_factor_date ON factor_history (date);
CREATE INDEX ix_factor_code ON factor_history (code, date);

CREATE TABLE ic_reports (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    period          TEXT NOT NULL,                     -- '2026-01'
    factor_name     TEXT NOT NULL,
    ic_30d          REAL,
    ic_60d          REAL,
    ic_90d          REAL,
    status          TEXT NOT NULL,                     -- healthy / warning / failing
    created_at      TEXT NOT NULL,
    UNIQUE (period, factor_name)
);

-- 新增 data/replay_history.db
CREATE TABLE replay_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    config_json     TEXT NOT NULL,
    state           TEXT NOT NULL,                     -- running / done / failed
    start_date      TEXT NOT NULL,
    end_date        TEXT NOT NULL,
    elapsed_seconds REAL,
    metrics_json    TEXT,
    artifacts_path  TEXT,
    created_at      TEXT NOT NULL,
    completed_at    TEXT
);
```

---

## §8 Sprint 11 任务拆解

**总工程量：10-12 天**

### Phase A — 基础设施 (4 天) — ✅ 50% 完成

- [x] **A1** Clock 抽象 (`utils/clock.py`)
- [x] **A2** AccountManager (`broker/accounts.py`)
- [ ] **A3** 严格 A 股撮合规则（涨跌停板分类、印花税、过户费、流动性约束）
- [ ] **A4** 停牌列表 (`data/halts.py`)

### Phase B — 信号 + 撮合流水 (3 天)

- [ ] **B1** EOD pipeline (`scripts/eod_pipeline.py`)
- [ ] **B2** 开盘撮合 (`scripts/eod_match.py`)
- [ ] **B3** HS300 基准账户（降级版：直接持有 510300 ETF）
- [ ] **B4** Pending orders DB schema + 仓库层

### Phase C — Replay Mode (2 天)

- [ ] **C1** ReplayRunner (`replay/runner.py`)
- [ ] **C2** `/api/replay` 端点 + Web UI 页面

### Phase D — UI + 报告 (2 天)

- [ ] **D1** 多账户 Dashboard 升级
- [ ] **D2** `/accounts` 页面
- [ ] **D3** 周报 / 月报生成（Markdown + 飞书推送）

### Phase E — 因子 IC 监控 (1 天)

- [ ] **E1** `research/ic_monitor.py`
- [ ] **E2** 月度 IC 报告自动生成 + 失效告警

---

# Part III — Sprint 12: LLM 策略生成 + 问股

## §9 模块详细设计

### §9.1 LLM Provider 层 (`llm/provider/`)

#### 设计目的
将来要切 provider（成本 / 监管 / 性能），要做 mock 测试。

#### 接口

```python
# llm/provider/base.py
@dataclass
class Message:
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_calls: list[ToolCall] | None = None
    tool_call_id: str | None = None  # role='tool' 时必填

@dataclass
class ChatResponse:
    content: str
    tool_calls: list[ToolCall]
    tokens_in: int
    tokens_out: int
    cost_yuan: float
    model: str
    finish_reason: str

class LLMProvider(Protocol):
    def chat(
        self,
        messages: list[Message],
        tools: list[ToolDef] | None = None,
        json_schema: dict | None = None,
        temperature: float = 0.0,
        max_tokens: int = 2000,
    ) -> ChatResponse: ...

    def chat_stream(self, ...) -> Iterator[ChatChunk]: ...
```

#### 实现清单

```
llm/provider/
├── base.py        Protocol + dataclasses
├── deepseek.py    DeepSeek-Chat / DeepSeek-Reasoner（默认）
├── openai.py      gpt-4o-mini / gpt-4o（备用）
├── qwen.py        通义千问（境内备用）
├── mock.py        单测用，可注入预设回复
└── pricing.py     各 provider 单价表 + 计费
```

#### 配置（config.yaml）

```yaml
llm:
  default_provider: "deepseek"
  providers:
    deepseek:
      api_key: "${QT_DEEPSEEK_KEY}"
      base_url: "https://api.deepseek.com"
      model_chat: "deepseek-chat"
      model_reasoning: "deepseek-reasoner"
    openai:
      api_key: "${QT_OPENAI_KEY}"
      base_url: "https://api.openai.com/v1"
      model_chat: "gpt-4o-mini"
  cost_budget:
    daily_yuan: 5.0
    per_call_max_tokens: 4000
    cache_ttl_seconds: 300
```

---

### §9.2 Function Calling 工具集 (`llm/tools/`)

#### 设计原则
- LLM 必须**通过工具**才能拿到数字（防幻觉）
- 入参用 Pydantic schema 严格校验
- 出参带 `source` 字段（如 `"source": "research/score?code=600519&date=2026-05-02"`）
- 失败返回 `{"error": str, "source": str}`，**不抛异常**

#### 工具白名单（10 个）

| 工具 ID | 描述 | 入参 | 数据源 |
|---|---|---|---|
| `get_quote` | 拉某股最新行情 | `code` | AKShare 实时 |
| `get_kline` | 拉 N 天日 K | `code, days=120` | data/daily/*.parquet |
| `score_stock` | 跑多因子研究分 | `code` | research/scorer |
| `list_signals_today` | 当日所有信号 | `type=BUY/SELL` | signals/today |
| `list_signals_history` | 历史信号 | `code?, since?, limit?` | signals/history |
| `list_playbooks` | 策略剧本目录 | `id?` | research/playbooks |
| `get_account` | 账户持仓 + 净值 | `account_id` | broker/accounts |
| `list_trades` | 账户交易流水 | `account_id, since?, limit?` | paper/trades |
| `get_watchlist` | 我的关注股 | — | data/watchlist |
| `compare_accounts` | 多账户净值对比 | `account_ids: [int]` | accounts + snapshots |

#### 工具签名（示例）

```python
# llm/tools/types.py
@dataclass(frozen=True)
class ToolDef:
    id: str
    description: str           # 给 LLM 看的，决定何时调用
    schema: dict               # JSON Schema
    handler: Callable[[dict], dict]

# llm/tools/registry.py
ALL_TOOLS: dict[str, ToolDef] = {
    "score_stock": ToolDef(
        id="score_stock",
        description=(
            "对一只 A 股代码运行多因子研究分（趋势/动量/RSI/量价/乖离/结构），"
            "返回 0-100 综合分 + BUY/SELL 信号 + 文字理由。"
            "用于回答「这只股现在怎么样」「值不值得买」。"
        ),
        schema={
            "type": "object",
            "properties": {
                "code": {"type": "string", "pattern": "^[0-9]{6}$"},
            },
            "required": ["code"],
        },
        handler=lambda args: research_score_handler(args["code"]),
    ),
    # ... 其他 9 个
}
```

---

### §9.3 会话状态管理 (`llm/session/`)

#### 数据模型

```sql
-- data/llm.db
CREATE TABLE chat_sessions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    title           TEXT NOT NULL,
    kind            TEXT NOT NULL,          -- 'qa' | 'strategy_build'
    related_id      INTEGER,                 -- strategy_id when kind='strategy_build'
    archived        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE chat_messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL,
    role            TEXT NOT NULL,           -- 'user' | 'assistant' | 'tool' | 'system'
    content         TEXT NOT NULL,
    tool_calls      TEXT,                     -- JSON of [ToolCall]
    tool_call_id    TEXT,                     -- 当 role='tool'
    tool_name       TEXT,                     -- 当 role='tool'
    tokens_in       INTEGER,
    tokens_out      INTEGER,
    cost_yuan       REAL,
    created_at      TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES chat_sessions(id)
);
CREATE INDEX ix_messages_session ON chat_messages (session_id, id);
```

#### 接口

```python
class SessionStore:
    def create_session(title, kind, related_id?) -> Session
    def append_message(session_id, role, content, ...) -> Message
    def list_sessions(kind?, limit, archived=False) -> list[Session]
    def get_session(session_id) -> Session
    def list_messages(session_id) -> list[Message]
    def archive(session_id) / delete(session_id)
    def daily_cost_yuan(date?) -> float       # 用于预算检查
```

---

### §9.4 Guardrail (`llm/guardrail/`)

3 道闸：

#### 闸 1：JSON Schema 严格校验
- 策略 DSL 输出必须严格匹配 schema，否则要求 LLM 重新生成（最多 retry 2 次）
- 第 3 次仍失败 → 自动切到 reasoning 模型再试一次（DeepSeek-Reasoner）

#### 闸 2：白名单字段
- DSL 中的指标 / 数据源只能从预定义白名单选
- 引用未实现的字段 → 解析器直接拒绝并返回中文错误（让 LLM 知道哪个不支持）

#### 闸 3：静态分析 + 沙箱
- DSL 编译成 `bt.Strategy` 时**只用 `type()` + 闭包，不用 `exec` / `eval`**
- 任何反射 / 动态导入 / 文件 IO / 网络访问 → 编译期 TypeError

#### 数字幻觉防御（NL-StockQA 专用）
- Postprocess 用正则提取 LLM 回答中的所有数字
- 校验每个数字必须出现在某个工具调用结果里
- 不出现的数字 → 在 UI 标红 + 警告 banner

---

### §9.5 Strategy DSL (`strategies/dsl/`)

#### 9.5.1 设计目标

- LLM 容易输出 ✓
- 用户可读懂 ✓
- Python 编译器可机械翻译为 `bt.Strategy` ✓
- 表达 80% 散户常见策略 ✓

**故意不是图灵完备**。复杂策略走代码而非 DSL。

#### 9.5.2 DSL Schema（JSON 形式）

```json
{
  "name": "RSI 超卖反弹 v1",
  "description": "RSI(14) < 30 且 MACD 金叉时买入；RSI > 70 或持仓 10 天卖出",
  "version": 1,
  "parent_id": null,
  "params": {
    "rsi_period": 14,
    "rsi_oversold": 30,
    "rsi_overbought": 70,
    "max_holding_days": 10,
    "stake": 100
  },
  "entry": {
    "all_of": [
      { "indicator": "rsi", "period": "$rsi_period", "op": "<", "value": "$rsi_oversold" },
      { "event": "macd_golden_cross" }
    ]
  },
  "exit": {
    "any_of": [
      { "indicator": "rsi", "period": "$rsi_period", "op": ">", "value": "$rsi_overbought" },
      { "event": "max_holding_reached", "days": "$max_holding_days" }
    ]
  },
  "position_sizing": { "type": "fixed_stake", "size": "$stake" },
  "stop_loss": { "type": "atr", "multiplier": 2.0 },
  "take_profit": { "type": "atr", "multiplier": 3.0 }
}
```

#### 9.5.3 DSL 字段白名单

```
indicator: sma | ema | rsi | macd | atr | bollinger_upper | bollinger_lower
           | bias_ma5 | volume_ratio | n_day_high | n_day_low
event:     macd_golden_cross | macd_death_cross
           | break_n_day_high | break_n_day_low
           | shrink_volume_pullback | heavy_volume_breakout
           | max_holding_reached
op:        < | > | <= | >= | == | !=
           | crosses_above | crosses_below
position_sizing.type: fixed_stake | pct_of_cash | pct_of_portfolio
stop_loss.type / take_profit.type: atr | pct | none
```

不在白名单的字段 → compiler 拒绝，LLM 重试。

#### 9.5.4 编译流程（无 exec/eval）

```python
# strategies/dsl/compiler.py
def compile_dsl(dsl: StrategyDSL) -> type[bt.Strategy]:
    """DSL → 动态生成的 bt.Strategy 子类（type() + 闭包，绝不 exec）"""

    indicator_factories = {
        "sma": lambda data, period: bt.indicators.SMA(data, period=period),
        "rsi": lambda data, period: bt.indicators.RSI(data, period=period),
        "macd": lambda data, fast, slow, signal: bt.indicators.MACD(...),
        # ... 仅 8 种
    }

    event_evaluators = {
        "macd_golden_cross": lambda strat: strat._macd_cross[0] > 0,
        # ... 仅 8 种
    }

    class CompiledStrategy(bt.Strategy):
        params = tuple((k, v) for k, v in dsl.params.items()) + (("log_enabled", True),)

        def __init__(self):
            self._indicators = build_indicators_from_dsl(self, dsl, indicator_factories)
            self._holding_days = 0

        def next(self):
            if not self.position and self._eval(dsl.entry):
                self.buy(size=self._resolve_size(dsl.position_sizing))
                self._holding_days = 0
            elif self.position:
                self._holding_days += 1
                if self._eval(dsl.exit):
                    self.close()

        def _eval(self, predicate):
            # dispatch on all_of / any_of / not / leaf
            ...

    CompiledStrategy.__name__ = sanitize_class_name(dsl.name)
    return CompiledStrategy
```

#### 9.5.5 数据模型

```sql
-- data/llm.db
CREATE TABLE nl_strategies (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    description     TEXT NOT NULL,                  -- 用户原始自然语言
    version         INTEGER NOT NULL,
    parent_id       INTEGER,                         -- 上一版本 id
    dsl             TEXT NOT NULL,                   -- JSON
    llm_session_id  INTEGER,                         -- 关联的对话
    promoted        INTEGER NOT NULL DEFAULT 0,     -- 是否已注册到 _STRATEGY_REGISTRY
    archived        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    UNIQUE (name, version)
);
CREATE INDEX ix_nl_strategies_parent ON nl_strategies (parent_id);

CREATE TABLE nl_strategy_replays (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id     INTEGER NOT NULL,
    start_date      TEXT NOT NULL,
    end_date        TEXT NOT NULL,
    annual_return   REAL,
    max_drawdown    REAL,
    sharpe          REAL,
    total_trades    INTEGER,
    win_rate        REAL,
    artifacts_path  TEXT,
    created_at      TEXT NOT NULL,
    FOREIGN KEY (strategy_id) REFERENCES nl_strategies(id)
);
```

---

### §9.6 NL-StockQA Agent (`llm/qa/`)

#### 9.6.1 对话循环

```python
# llm/qa/agent.py
def ask(
    session_id: int | None,
    question: str,
    context: QAContext,
) -> QAResponse:
    session = get_or_create_session(session_id, kind="qa")
    history = load_messages(session.id)

    # 1. 构造 system prompt（强调数据来源 + 中文 + 可调工具）
    system = build_system_prompt(context)

    # 2. 喂给 LLM + 全部工具
    messages = [system] + history + [Message(role="user", content=question)]
    save_message(session.id, role="user", content=question)

    # 3. Loop until LLM stops calling tools
    for _ in range(MAX_TOOL_ITERS):  # 默认 5
        check_budget()  # 超预算 → raise
        resp = provider.chat(messages, tools=ALL_TOOLS_LIST)
        save_message(session.id, role="assistant", content=resp.content,
                     tool_calls=resp.tool_calls,
                     tokens_in=resp.tokens_in, tokens_out=resp.tokens_out,
                     cost_yuan=resp.cost_yuan)
        if not resp.tool_calls:
            return finalize(resp, session.id)
        # 4. 执行工具
        for call in resp.tool_calls:
            tool_result = execute_tool(call)
            save_message(session.id, role="tool",
                         content=json.dumps(tool_result, ensure_ascii=False),
                         tool_name=call.tool_name, tool_call_id=call.id)
            messages.append(Message(role="tool", ...))
    return error("达到工具调用上限，放弃")

def finalize(resp: ChatResponse, session_id: int) -> QAResponse:
    # 从 history 里找出本轮所有 tool 调用，作为 sources
    sources = extract_sources(session_id)
    # 校验数字幻觉
    warnings = detect_unsourced_numbers(resp.content, sources)
    return QAResponse(answer=resp.content, sources=sources, warnings=warnings, ...)
```

#### 9.6.2 System Prompt

```
你是一个 A 股量化交易助手。你的工作是帮用户分析股票、解读账户、回答市场问题。

严格规则：
1. 任何具体数字（价格、涨跌幅、收益、持仓量）必须来自工具调用，禁止凭记忆生成。
2. 引用数字时必须在末尾标注 [来源:tool_name]。
3. 仅讨论 A 股市场（含港股通标的）；不回答港股、美股、加密货币问题。
4. 如果工具不支持回答某问题，明确告诉用户"系统暂不支持"，不要编造。
5. 使用中文，简洁有力。

可用工具：
{tool_descriptions}

当前上下文：
{user_context}
```

#### 9.6.3 上下文 (QAContext)

```python
@dataclass
class QAContext:
    current_code: str | None = None          # 用户当前在看哪只股
    current_account_id: int | None = None    # 当前选中的账户
    current_date: date | None = None         # 默认 today()
    user_persona: str = "散户"                # 仅作 prompt hint
```

---

## §10 API 设计 (Sprint 12)

### 10.1 NL-Strategy

```
POST /api/llm/strategy/build
  body: { description: string, parent_id?: int, name?: string }
  resp: {
    strategy_id, version, dsl,
    explanation: "我把它解析为...",
    warnings: [...]
  }

POST /api/llm/strategy/iterate/{id}
  body: { instruction: string }
  resp: 同上，version += 1

GET /api/llm/strategy?archived=false
GET /api/llm/strategy/{id}/versions      # 整棵迭代树
GET /api/llm/strategy/{id}/replays       # 所有历史 replay 记录

POST /api/llm/strategy/{id}/replay
  body: ReplayConfig（复用 Sprint 11）
  resp: ReplayReport

POST /api/llm/strategy/{id}/promote      # 注册到 _STRATEGY_REGISTRY
DELETE /api/llm/strategy/{id}             # 软删除
```

### 10.2 NL-StockQA

```
POST /api/llm/chat/ask
  body: { session_id?, question, context? }
  resp: { session_id, answer, sources, warnings, tokens_in, tokens_out, cost_yuan }

POST /api/llm/chat/stream
  // SSE: token / tool_call / tool_result / done

GET /api/llm/chat/sessions?kind&limit
GET /api/llm/chat/sessions/{id}
DELETE /api/llm/chat/sessions/{id}
POST /api/llm/chat/sessions/{id}/archive

GET /api/llm/usage/today
  resp: { calls, tokens_in, tokens_out, cost_yuan, budget_remaining_yuan }

GET /api/llm/tools                        # 列出所有可调工具（管理员调试用）
```

---

## §11 UI 设计 (Sprint 12)

### 11.1 `/strategies` 三栏页面

```
┌──────────────┬────────────────────────────────┬──────────────────┐
│ 我的策略 (260)│ 编辑器 (flex)                    │ 版本树 (320)      │
│ [+ 新建]     │                                  │                  │
│              │ ┌──────────────────────────────┐ │ ● v1 +8.3% / 14% │
│ ▼ RSI 反弹   │ │ 自然语言输入框（5 行 textarea）│ │ ├ ● v2 +6.1%/9% │
│   v3 (active)│ │ "RSI<30 + MACD 金叉…"        │ │ │  └ ● v3        │
│              │ │ [生成]                       │ │ ⊕ Compare…       │
│ ▼ 突破 60 高  │ └──────────────────────────────┘ │                  │
│   v1         │ ┌──────────────────────────────┐ │ 选中 v3 时:      │
│              │ │ LLM 解释：                    │ │ - dsl 详情        │
│              │ │ "买入条件 = RSI<30 AND MACD金叉"│ │ - 上次 replay 摘要│
│              │ │ "卖出条件 = ATR 2x 止损 OR …" │ │                  │
│              │ │ [展开 DSL JSON]              │ │                  │
│              │ │ [立即回放 ▶]                 │ │                  │
│              │ └──────────────────────────────┘ │                  │
│              │ ┌──────────────────────────────┐ │                  │
│              │ │ 上次 replay 结果（如有）       │ │                  │
│              │ │ 净值曲线 + 关键指标对比表       │ │                  │
│              │ └──────────────────────────────┘ │                  │
└──────────────┴────────────────────────────────┴──────────────────┘
```

核心交互：
1. 点 [+ 新建] → 中栏空 textarea 等输入
2. 点 [生成] → 流式调用 `/api/llm/strategy/build` → 中栏实时显示解析过程
3. 点 [立即回放] → 弹对话框选区间 / watchlist / 初始资金 → 触发 ReplayRunner（复用 Sprint 11）
4. 点 [Promote] → 验证至少有 1 次成功 replay → 注册到 `_STRATEGY_REGISTRY`

### 11.2 `/chat` 双栏页面

```
┌─────────────────────────────────────────┬──────────────────┐
│ 对话窗口 (flex)                          │ 上下文 (340)      │
│                                         │                  │
│ [User] 600519 现在怎么样？               │ ▶ 当前股票        │
│                                         │   600519 贵州茅台  │
│ [Asst] 🔧 score_stock(600519)…          │   1384.79 (-1.17%)│
│        贵州茅台综合分 78（趋势 85 / …）  │   [跳 K 线]       │
│        ─[1] research/score_stock        │                  │
│        最新价 1384.79… ─[2] get_quote   │ ▶ 当前账户        │
│                                         │   #1 保守 (50w)   │
│ [User] 我账户里有它吗？                  │   持仓 5 只       │
│                                         │   [跳账户]        │
│ [Asst] 🔧 list_trades(account=1, …)     │                  │
│        没有。最近一次买入是去年 12 月…    │ 历史会话         │
│                                         │ ──────────       │
│ ┌─────────────────────────────────────┐│ 今天 2 条 ▼      │
│ │ [输入]                              ││ ◯ 600519 怎么样   │
│ │                              [发送] ││ ◯ 我持仓哪只值得加│
│ └─────────────────────────────────────┘│ 昨天 3 条 ▼      │
│                                         │                  │
│ Token: 1240/4000 · 今日成本 ¥0.045/¥5.0 │                  │
└─────────────────────────────────────────┴──────────────────┘
```

特性：
- 流式渲染 + 工具调用进度可视化
- 引用 `[N]` 是可点链接，hover 显示工具入参 + 出参快照
- 历史会话恢复 / 删除
- 顶部 / 底部 Token 计数器，超预算自动禁用输入

### 11.3 入口集成

- 单股研究页 (`/research → 单股 tab`)：右下角浮动按钮 [💬 问 AI]，点击新建会话 + 自动带 `current_code`
- 账户页 (`/account`)：[💬 问 AI] 自动带 `current_account_id`
- 顶部 ⌘K 命令面板增加 "问股 / 写策略" 选项

### 11.4 Sidebar

新增：「策略 (LLM)」「问股 (LLM)」共 2 项。**位置在「研究」和「回测」之间**。

---

## §12 数据模型 (Sprint 12)

新增 4 张表（在 `data/llm.db`）：

```sql
chat_sessions       -- §9.3 已列
chat_messages       -- §9.3 已列
nl_strategies       -- §9.5.5 已列
nl_strategy_replays -- §9.5.5 已列
```

迁移：首次启动自动建表，老用户无影响。

---

## §13 Sprint 12 任务拆解

**总工程量：21 天 / 4 周**

### Sprint 12.1 — LLM Provider 层 + DeepSeek (3 天)

- [ ] `llm/provider/base.py` Protocol + dataclasses
- [ ] `llm/provider/deepseek.py`（chat + stream + tools）
- [ ] `llm/provider/mock.py`（单测）
- [ ] `llm/provider/pricing.py`（成本计算）
- [ ] `llm/cost.py`（预算 + 缓存）
- [ ] config.yaml + env vars 集成
- [ ] 单测覆盖率 80%+

### Sprint 12.2 — Function Calling 工具集 (3 天)

- [ ] `llm/tools/types.py` + `registry.py`
- [ ] 10 个工具实现（封装现有 API handler）
- [ ] 每工具的 JSON Schema 严格校验
- [ ] 每工具失败兜底（不抛异常）
- [ ] 单测每个工具

### Sprint 12.3 — NL-StockQA 后端 (4 天)

- [ ] `chat_sessions` / `chat_messages` 表 + 仓库层
- [ ] `llm/qa/agent.py` — 多轮对话循环
- [ ] `/api/llm/chat/ask` + `/stream` + sessions CRUD
- [ ] System prompt 工程
- [ ] 数字幻觉检测 postprocess
- [ ] E2E 测试：mock LLM 跑 5 个典型问股场景

### Sprint 12.4 — DSL + NL-Strategy 后端 (5 天)

- [ ] `strategies/dsl/spec.py` Pydantic schema
- [ ] `strategies/dsl/compiler.py` DSL → bt.Strategy（无 exec）
- [ ] `strategies/dsl/parser.py` LLM 输出 → DSL（带 retry）
- [ ] `strategies/dsl/registry.py` 注册到 `_STRATEGY_REGISTRY`
- [ ] `nl_strategies` / `nl_strategy_replays` 表 + 仓库层
- [ ] `/api/llm/strategy/build` `/iterate` `/list` `/replay` `/promote`
- [ ] 安全测试：注入 / 越权字段 → 全部拒绝

### Sprint 12.5 — Web UI (4 天)

- [ ] `/strategies` 三栏页面
- [ ] `/chat` 双栏页面 + SSE 流式渲染
- [ ] 单股 / 账户页的 [问问 AI] 入口
- [ ] ⌘K 命令面板集成
- [ ] Sidebar 新增 2 项

### Sprint 12.6 — 收尾 (2 天)

- [ ] 端到端测试：真实 DeepSeek API 跑 20 个用例
- [ ] 用户手册 + 提示词工程注解
- [ ] 部署 / 监控：成本看板、预算告警

---

# Part IV — 全局

## §14 安全 / 合规 / 成本

### 14.1 安全（Sprint 11 + 12）

| 威胁 | 缓解 |
|---|---|
| Replay 数据泄漏到生产 db | `use_temporary_dir=True` 默认，跑完 rmtree |
| 撮合规则不严格 → 回测假象 | 强制 §4.3 全套规则；False 仅限单测 |
| 未来函数 / lookahead bias | Clock 抽象 + 数据切片必须经过 `clock.today()` |
| LLM 输出注入代码 | DSL 路径不走 exec；NL-StockQA 不允许 LLM 自定义工具 |
| LLM 幻觉数字 | 强制工具调用 + Postprocess 数字校验 |
| Prompt injection | system prompt 前置 + reject 模式 + content sanitization |
| API key 泄漏 | 仅环境变量；前端 never 直连 LLM provider |
| 滥用 / 高额账单 | 每日 / 每会话 token 预算 + 超限自动降级 |

### 14.2 成本控制（Sprint 12 LLM）

- DeepSeek 估算（2025 年价）：单次问股 ~1500 in + 800 out ≈ ¥0.003
- 单次策略生成（含 retry）：~3000 in + 1500 out ≈ ¥0.006
- 默认日预算：¥5（约 1500 次问答 / 800 次策略生成）
- **缓存层**：相同 question + same context 在 5 分钟内直接返回
- **System prompt 压缩**：仅发工具签名（不发完整描述），省 30%
- **超额降级**：当日只读 + 隔日 0:00 自动重置

### 14.3 失败降级

| 失败 | 降级 |
|---|---|
| AKShare 数据拉不到 | 跳过当日 EOD pipeline，记录日志，明天重试 |
| Replay 跑到一半崩溃 | 已计算的快照保留，可从中断处续跑（v2 功能） |
| LLM 不可用 | 返回明确错误 + 引导用户走 /research 手动 |
| 工具调用失败 | error 喂回 LLM，让它告诉用户哪部分拿不到 |
| 预算耗尽 | 当日只读，0 点自动重置 |

### 14.4 隐私

- 系统**不**把用户对话上传给除选定 provider 外的任何服务
- DeepSeek / 通义境内备份，OpenAI 仅作可选
- `llm.privacy_mode: strict` → 强制只允许境内 provider

---

## §15 风险与未解决问题

请 Reviewer 重点评估这 12 项：

### Sprint 11 相关

#### R1. 涨跌停板分类的工程量
**问**：科创 / 创业板 / ST 各有不同。准确判定需要维护一个股票元信息表（含上市板 / 风险警示状态）。
**当前回答**：先按代码前缀粗略判定（与 `data/ashare_rules.py` 一致），ST 状态不支持。3 个月后看是否需要接入完整元信息表。

#### R2. 流动性约束的参数选择
**问**：5 日均额 1% 是否太严？有些小盘股可能根本买不到 100 股。
**方案**：暴露 `liquidity_pct` 入参，默认 1%；UI 上让用户调整。允许账户级覆盖。

#### R3. HS300 基准账户复杂度
**问**：维护 300 只成分股 + 季度调整代价高。
**方案**：默认降级版（持有 510300 ETF 单只）。如果将来需要真实 300 只，再单独立项。

#### R4. EOD pipeline 失败重试策略
**问**：AKShare 经常凌晨抽风，pipeline 跑空怎么办？
**方案**：systemd / launchd 自动 3 次重试 + 间隔 5 分钟。3 次都失败 → 飞书告警，等下个交易日重新跑。

#### R5. Replay 长跑（5 年） 内存
**问**：5 年 × 500 股 × 多账户，内存能扛住吗？
**方案**：每日处理完后立刻 flush 到临时 db，内存只保留最近 N 天滚动窗口。`MAX_REPLAY_DAYS_IN_RAM=20`。

#### R6. 因子 IC 计算的最小样本量
**问**：IC 需要至少 30-60 个观察期才有统计意义。
**方案**：上线 90 天后才开始正式监控；之前只显示"采样中"。

### Sprint 12 相关

#### R7. DSL 表达力 vs 安全
**问**：用户描述「北向 3 天净流入 + 行业涨幅前 5 + ROE > 15%」这能进 DSL 吗？
**当前回答**：北向 → Sprint 11 的 data/ 接入后可加；行业涨幅 → 需要新工具，Sprint 12 不实现；ROE → 基本面数据，Sprint 12 不实现。**Sprint 12 上线时，可能 30% 用户描述需要 LLM 礼貌拒绝。**

#### R8. LLM 幻觉量化兜底
**方案**：先做保守版 Postprocess（正则提取数字 → 校验是否在工具结果里），3 个月后看准确率再决定要不要升级到 LLM 主动标注 `[源:tool_name]`。

#### R9. 是否需要 Reasoning model
**当前**：先用 deepseek-chat（便宜 + 够用）；DSL 校验失败 retry 2 次仍失败 → 自动升级到 deepseek-reasoner 重试一次。

#### R10. NL 策略与现有 `_STRATEGY_REGISTRY` 的关系
**方案**：默认 NL 策略只在 /strategies 自己的列表里可见。点 [Promote] 后才注册到全局，**前提：必须有至少 1 次成功的 replay**。

#### R11. 多轮对话的工具结果复用
**方案**：LLM 看到完整对话历史 + 之前所有工具结果。但成本随轮次增长，单会话 30 条上限。

#### R12. 国际化 / 英文支持
**当前**：只支持中文。Sprint 12 不做。

---

## §16 完整路线图

```
Week 1-2     Sprint 11 Phase A  (Clock ✅ + AccountManager ✅ + 撮合规则 + 停牌)
Week 2       Sprint 11 Phase B  (EOD pipeline + 撮合 + HS300 + pending_orders)
Week 3       Sprint 11 Phase C  (ReplayRunner + UI)
Week 3-4     Sprint 11 Phase D  (Multi-account dashboard + 报告)
Week 4       Sprint 11 Phase E  (因子 IC 监控)
─────────────────── Sprint 11 完成 ───────────────────
Week 5       Sprint 12.1   LLM Provider 层
Week 5-6     Sprint 12.2   Function Calling 工具集
Week 6-7     Sprint 12.3   NL-StockQA 后端
Week 7-8     Sprint 12.4   DSL + NL-Strategy 后端
Week 8-9     Sprint 12.5   Web UI
Week 9       Sprint 12.6   收尾
─────────────────── Sprint 12 完成 ───────────────────

Week 10+     观察期：
             - 真实墙钟下持续运行 30+ 天
             - 每周对比账户 vs HS300
             - LLM 用例累积 + 提示词调优
             - 因子 IC 持续监控
```

**关键决策点**：
- 第 4 周末（Sprint 11 完成）：真实跑一周 EOD pipeline + replay 验证后，决定是否启动 Sprint 12
- 第 9 周末（Sprint 12 完成）：用一个月看 LLM 实际使用情况 + 成本，决定是否扩展能力

---

## §17 完成定义 (DoD)

### Sprint 11 必须满足

1. ✅ 多账户：能创建 / 列表 / 切换 / 重置 / 删除多个独立账户，互不污染
2. ✅ 严格撮合：模拟成交真实考虑涨跌停 / 停牌 / T+1 / 印花税 / 过户费 / 流动性 / 次日开盘价
3. ✅ EOD pipeline：每天 17:30 自动跑完整流水，飞书收到摘要卡片
4. ✅ Replay：能跑完 2 年区间 (2024-2025) ≤ 90 秒，结果与同期墙钟运行一致（误差 < 1%）
5. ✅ 多账户 Dashboard：4 条净值曲线（保守 / 进攻 / HS300 / 手动）正确叠加
6. ✅ 周报 / 月报自动生成 + 飞书推送
7. ✅ 因子 IC 监控运行 30 天以上，能发现至少 1 个失效因子（即便是合成数据）
8. ✅ 全部测试通过（既有 560 + 新增 ~80 个）

### Sprint 12 必须满足

9. ✅ 我能用中文写「跌破布林带下轨 + RSI<30 时买入，5 日反弹卖出」→ 系统生成可回测策略并跑出 replay 报告
10. ✅ 我能问「600519 现在值得买吗？」→ LLM 调研究分 + 我的持仓回答，每个数字都标了来源
11. ✅ 同一策略能迭代到 v3，三个版本能对比净值曲线
12. ✅ 一次 NL-Strategy 完整流程成本 ≤ ¥0.05
13. ✅ 一次问股成本 ≤ ¥0.005
14. ✅ 所有 LLM 输出通过 schema 校验，没有"代码注入"风险
15. ✅ 端到端测试覆盖率 80%+，单测 90%+

---

## §18 待 Review 的关键决策

请你 review 后明确给出意见（**这是文档生效前的必经流程**）：

### Sprint 11 决策点

1. **HS300 基准默认走 ETF（510300）单只**？还是必须做完整 300 只成分股？
2. **流动性约束默认 1% 5d 均额**是否合理？还是更宽松（5%）/ 更严（0.5%）？
3. **Replay 临时目录 vs 持久化** 哪个为默认？我推荐临时目录（避免 db 膨胀）。
4. **EOD pipeline 时间** 17:30 还是 18:00？AKShare 17:00 后能稳定取到收盘数据，留 30 分钟缓冲。

### Sprint 12 决策点

5. **LLM provider 默认选 DeepSeek**？我推荐（便宜中文好），可接受吗？
6. **DSL 路径 vs 代码生成**：我选 DSL（安全 + 80% 表达力），可接受吗？
7. **Sprint 12 工程量 4 周**，是否可接受？还是先做 MVP（只问股 + 不做策略生成）？
8. **是否同意先做问股、再做策略生成**？问股价值更直接、技术更简单。
9. **预算 ¥5/日** 是否合理？还是更宽松 / 更紧？
10. **策略 promote 前必须 replay** 还是用户自己决定？我推荐前者。

### 整体决策点

11. **Sprint 11 + 12 总耗时 6-7 周**，是否可接受？还是要砍掉一部分（比如 Sprint 11 的 IC 监控延后）？
12. **不接真实券商**这个边界对你还成立吗？还是中后期想要接 QMT / EMTrader？
13. **手动账户**（不自动入 pending_orders，仅作建议）是否需要？还是只做自动账户？
14. **LLM 不仅可用于研究，是否将来会接管"决策"环节**（比如自动调权重 / 自动选 watchlist）？这影响 guardrail 强度。

---

**结尾**：这是 Sprint 11 + 12 的完整设计稿，等你逐章 review 批注。
- **同意**的章节 → 我直接开始按文档执行
- **要改**的章节 → 你写出修改点，我修订后再开工
- **要砍**的章节 → 你删掉，剩下的我跑完

**当前已完成的 Sprint 11 部分**：Clock 抽象 + AccountManager + 22+21 个测试 + 1 份设计文档（即本文）。其余等 review 后启动。
