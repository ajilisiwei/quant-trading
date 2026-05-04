# Sprint 16 开发规划

> **范围**：（A）分钟级行情数据 + 分钟级信号触发；（B）AI 问股集成基本面 / 板块 / 新闻 / 政策消息面分析。
>
> **形态**：可落地开发文档。每个子项含「目标 / 现状 / 技术方案 / API / 数据 / 工作量 / 风险」六段，便于 review 后逐个开工。

---

## 0. 前置评估 —— 两件事的依赖关系

| | A. 分钟数据 | B. 消息面 AI 工具 |
|---|---|---|
| 阻塞对方？ | 否 | 否 |
| 共用基础设施？ | 数据层（`data/storage`）需扩展支持非日线粒度 | 不依赖 A |
| 推荐顺序 | **先 B 后 A**：B 是纯调外部 API + LLM 工具增量，1 周可见效；A 涉及实时调度 / 数据基建 / backtrader feed 多层改造，工作量大 |

**建议**：本 Sprint 串行做。**Week 1 做 B**（上线即可让 AI 问股深度提升），**Week 2-3 做 A**（基础设施工程）。

---

# A. 分钟级行情数据 + 信号触发

## A.1 目标

1. 拉取并缓存 A 股**分钟级 K 线**（默认 5 分钟，可配置 1/15/30/60 分钟）
2. 让现有信号扫描器在**分钟级 bar 上重新跑一遍**（不仅是 EOD）
3. 引入"盘中信号触发"：当某只 watchlist 股票的最新 5 分钟 bar 触发买卖条件 → 立即落库 + 推送（沙盒/真实）
4. 不破坏现有日线 / EOD 流水，**双轨并存**

### 非目标（Out of Scope）

- ❌ Tick 级数据（成本高，价值弱于分钟级）
- ❌ 自营 ticker 长连接（订阅式行情）—— 仍走 AKShare 拉取
- ❌ 盘中实时撮合（PaperBroker T+1 模型不动）—— 信号触发后入 pending 队列，次日开盘撮合
- ❌ 改造 backtrader 跑分钟级回测（独立子项目，不在本 Sprint）

---

## A.2 现状

### 数据层

```
data/daily/<code>.parquet   # 日 K，每只一个文件，append 模式
data/storage.py            # load_dataframe / save_dataframe
data/fetcher.py            # fetch_daily（akshare stock_zh_a_hist）
data/pipeline.py           # 调度日线增量更新
```

**问题**：当前所有路径**写死了"日 K"假设**：
- `fetch_daily()` 调 AKShare 的日线接口
- 信号扫描器 `_scan_one()` 给 backtrader 喂日线 feed
- `clock.today()` 的颗粒是日

### 信号扫描层

`scripts/daily_signal_scan.py:_scan_all()`：每天扫描器跑一次，喂 N 天日 K 给 backtrader 策略，取最后一根 bar 的信号。

**问题**：扫描时机受 cron 控制（默认 EOD 17:30），盘中无触发能力。

### 现有定时任务

- EOD pipeline：每个交易日收盘后跑一次（cron `30 17 * * 1-5`）
- 没有 intraday cron

---

## A.3 技术方案

### A.3.1 数据源

| 候选 | 接口 | 历史回溯 | 实时性 | 限频 | 选择 |
|---|---|---|---|---|---|
| **AKShare `stock_zh_a_hist_min_em`** | 东财 | 5/15/30/60 分钟可回 1 年；1 分钟仅近 5 个交易日 | ~1 分钟延迟 | 软限制（无明确 QPS） | ✅ **首选** |
| AKShare `stock_zh_a_minute` | 新浪 | 5/15/30/60 分钟仅当日 | 实时 | 同上 | 备选（仅当日数据） |
| Tushare Pro | 多源 | 完整 | 实时 | 配额限制（付费） | ❌ 暂不引入付费 |
| 自营 ticker | — | — | — | — | ❌ 超 Sprint 范围 |

**结论**：`stock_zh_a_hist_min_em(symbol, period="5", start_date, end_date, adjust="qfq")` 作为唯一数据源，**默认拉 5 分钟级**（每天 48 根 bar，1 年 ≈ 12000 行 / 股，可控）。

> 用户可通过 ``QT_INTRADAY_PERIOD=5`` env 切到 1/15/30/60；1 分钟历史不超 5 天，不强求。

### A.3.2 存储布局

```
data/intraday/
├── 5min/
│   ├── 600506.parquet   # 一只一文件，单文件 ~12k 行 / 1 年
│   └── ...
└── 60min/
    └── ...
```

每个 parquet schema：

```python
date: datetime64[ns]    # bar 起始时刻（如 2026-05-04 09:35:00）
open: float64
high: float64
low: float64
close: float64
volume: int64
amount: float64
```

写入策略：
- **追加 + 去重**（`drop_duplicates(subset=['date'])`）
- 单只文件压缩后 ~150KB / 5 年；500 只 watchlist ~75MB（可接受）

### A.3.3 抽象：`Granularity`

引入新枚举区分粒度：

```python
# data/granularity.py
from enum import Enum

class Granularity(str, Enum):
    DAILY = "daily"
    MIN_5 = "5min"
    MIN_15 = "15min"
    MIN_30 = "30min"
    MIN_60 = "60min"

    @property
    def bars_per_day(self) -> int:
        return {"daily": 1, "5min": 48, "15min": 16,
                "30min": 8, "60min": 4}[self.value]

    def storage_dir(self) -> Path:
        if self == Granularity.DAILY:
            return Path("data/daily")
        return Path(f"data/intraday/{self.value}")
```

`fetch_daily()` 拆成：

```python
def fetch_kline(code, *, granularity=Granularity.DAILY,
                start_date, end_date, adjust="qfq") -> pd.DataFrame: ...
```

旧的 `fetch_daily()` 保留为 wrapper（向后兼容）。

### A.3.4 信号扫描扩展

新增 `scripts/intraday_signal_scan.py`：

```python
def scan_intraday(*, granularity=Granularity.MIN_5):
    """每个分钟 tick 时扫描整个 watchlist."""
    target_time = clock.now()  # 假装现在
    watchlist = load_watchlist()
    rules = load_risk_rules()

    for item in watchlist:
        df = load_intraday(item.code, granularity).truncate(after=target_time)
        if len(df) < min_warmup_bars(granularity):
            continue
        for strategy_id in PROMOTED_STRATEGIES:
            sig = _evaluate_strategy_on_bar(strategy_id, df, item)
            if sig:
                passed, blocked = filter_signals([sig], rules)
                store.record_run(passed, blocked, kind="intraday")
                if passed:
                    enqueue_pending(passed)  # 入 T+1 撮合队列
                    push_intraday_alert(passed)  # 飞书可选
```

**关键**：策略评估走的是 `strategies.dsl.evaluator.evaluate_dsl()`（pandas-based），它**已经 generic 化**——给它任何粒度的 OHLCV DataFrame 都能跑，无需改策略代码。

#### A.3.4.1 一根 5 分钟 bar 落地后的完整触发流程

**核心思想**：策略是 bar-driven 的，颗粒无关。DSL evaluator 本质是
"给我 OHLCV DataFrame，我告诉你最后一根 bar 触不触发"——它从不关心
"一根 bar 代表 1 天还是 5 分钟"。所以 5 分钟模式 = 把"日"换成
"5 分钟 bar"，机制完全一样。

**时间轴示例（2026-05-04 周一）**：

```
09:30:00  开盘
09:30:00 ~ 09:34:59  → 第 1 根 5 分钟 bar 形成中
09:35:00  第 1 根 bar 收 → AKShare 1 分钟内可拉取
09:35:00 ~ 09:39:59  → 第 2 根 bar 形成中
...
```

cron 在 `09:35`、`09:40`、`09:45`... 每 5 分钟触发一次扫描。每次
扫描对所有 watchlist × 所有 promoted 策略**重新跑一遍**，触发条件
用最后一根 bar 上的指标值判定。

#### A.3.4.2 具体例子：3 个已有策略在 5 分钟 bar 上的行为

##### 例 1: `sma_cross` 双均线（fast=5, slow=20）

- 日线模式：fast = 5 日 SMA，slow = 20 日 SMA
- 5 分钟模式：fast = **最近 5 根 5 分钟 bar 收盘均价（25 分钟）**，
  slow = 最近 20 根 5 分钟 bar 收盘均价（100 分钟 ≈ 1.7 小时）
- 当 fast 从 ≤ slow 翻到 > slow → 触发 BUY

##### 例 2: `dsl_8` RSI 超卖反弹（rsi crosses_below 30）

- 5 分钟模式：RSI(14) 用最近 14 根 5 分钟 bar 计算（约 70 分钟 RSI）
- 触发频率比日线高得多，盘中震荡频繁，假阳性率上升

##### 例 3: `dsl_5` AI 通用金字塔加仓 v1

- bias_ma30 用最近 30 根 5 分钟 bar 的 SMA = 150 分钟均价
- 持仓回撤 / 累计盈亏 的"现价"是最新一根 5 分钟 bar 的收盘价
- **盘中如果价格震荡式下跌，leg1 → leg2 → leg3 可能在同一交易日的
  几小时内全部加完**（日线模式下要好几天）

#### A.3.4.3 4 个关键工程问题

##### Q1: 同一信号在连续 bar 上重复触发怎么办？

**答**：用 ``crosses_below`` 而不是 ``<``：DSL evaluator 跟踪上一根
bar 的指标值，必须是**穿越事件**（前一根 ≥ 30, 当前 < 30）才触发，
连续多个 bar 都小于阈值不会重复触发。已实现于
``strategies/dsl/evaluator.py``。

##### Q2: leg2/leg3 重复加仓怎么避免？

**答**：DSL evaluator 维护 ``leg_buy_count``（已加几腿），从真实
broker 流水反推（Sprint 15 M1 修复的内容）。一旦 leg2 已成交，下一根
bar 触发条件即便仍满足也跳过——"每条 leg 只加一次"。

##### Q3: 信号触发时点 vs 实际成交时点

**答**：盘中触发 BUY @ 09:35 的 bar 收盘价 → **信号写库 + 推送给用户**，
但**不立即成交**。原因：
- PaperBroker 是 T+1 撮合模型，盘中下单不撮合
- 防止盘中假阳性立刻"误买"

实际撮合走 ``pending_orders`` 队列，**次日 09:35 用次日开盘价成交**。
盘中即时撮合需另改 broker 模型，不在 Sprint 16 范围。

##### Q4: 5 分钟扫描的 cron 跑超 5 分钟怎么办？

**答**：见 A.5 风险章节缓解策略。实际跑 watchlist 假设 50 只
× 5 个 promoted 策略 = 250 次 ``evaluate_dsl()``。pandas 计算单次
~50ms，**总计 ~12 秒**，单进程串行就够，不必并发。

#### A.3.4.4 颗粒变化的策略意义（重要陷阱）

5 分钟 bar 下，**参数同样的策略实际行为完全不同**：

| 参数 | 日线含义 | 5 分钟含义 | 信号频率 |
|---|---|---|---|
| ``sma_cross fast=5 slow=20`` | 5 日 / 20 日均线交叉 | 25 分钟 / 100 分钟均线交叉 | 每天可能 N 次 |
| ``rsi(14)`` | 14 日 RSI | 70 分钟 RSI | 盘中频繁震荡 |
| ``bias_ma(30)`` | 偏离 30 日均价 | 偏离 150 分钟均价 | 短期均价变化大 |

**两种处理方式，二选一**：

1. **保持参数不变**（默认）：策略 5 分钟版被解读为"短线版"，触发
   更频繁，假阳性多。适合做"盘中突破"这类天生需要短周期的策略。
2. **参数自动伸缩**（推荐 v2）：日线参数 N → 5 分钟参数
   ``N × bars_per_day = N × 48``。这样 SMA20 日 = SMA(20×48) = SMA(960)
   5 分钟 bar，**指标值与日线一致**。叫"等价参数映射"。

实现时**两种都支持**，加 env ``QT_INTRADAY_PARAM_SCALING=true``
切换到方式 2，让用户自己选。

#### A.3.4.5 一句话总结

每 5 分钟 cron 跑一次扫描 → 用最新到的 5 分钟 bar 把每只股票的每个
策略**完整 evaluate 一遍** → 命中就落库 + 入 T+1 队列 + 推送。
策略代码本身**完全不动**，只是"喂"给它的 DataFrame 颗粒变了。
机制和 EOD 信号一样，频率从 1 次 / 天 → 48 次 / 天。

### A.3.5 调度模型

两套并存：

| 用途 | 调度方式 | 频率 | cron 表达式 |
|---|---|---|---|
| 数据增量更新 | `scripts/intraday_data_pipeline.py` | 每天收盘后一次（拉当日所有分钟 bar） | `40 15 * * 1-5` |
| 盘中信号扫描 | `scripts/intraday_signal_scan.py` | 每 5 分钟（与 bar 周期一致） | `*/5 9-11,13-14 * * 1-5` （含 9:30-11:30、13:00-15:00 中国 A 股交易时段） |

**关键约束**：cron 只在交易日 + 交易时段触发；非交易日触发会 noop（数据没更新自然不出新 bar）。

为何 5 分钟而不是 1 分钟：
- AKShare 1 分钟仅近 5 天，长期不可持续
- 5 分钟够"盘中信号"语义，又不至于刷屏
- 信号噪音也小（1 分钟级很多策略指标震荡明显）

### A.3.6 Backtrader 适配

可选项，第二阶段做。先让信号扫描走 evaluator，**回测仍只跑日线**。需要时再写 `MinuteCSVData` feed wrapper。

### A.3.7 未来切换到 ticker 长连接的预留

**结论**：本 Sprint **不实现** ticker 订阅，但**接口先抽象好**，将来 1-2 工日就能加。

#### 抽象边界：``DataFeed`` 接口

```python
# data/feed.py（新增）
from typing import Protocol

class DataFeed(Protocol):
    """数据源抽象 —— 让上层信号扫描器与具体来源解耦."""

    def get_recent_bars(
        self, code: str, granularity: Granularity, count: int
    ) -> pd.DataFrame:
        """取最近 N 根 bar（用于 evaluator 评估当前是否触发）."""

    def latest_bar_time(self, code: str) -> datetime | None:
        """最新 bar 的时间戳（判断数据是否新鲜）."""
```

两个实现：

1. **``ParquetFeed``**（本 Sprint）：从 ``data/intraday/{period}/<code>.parquet`` 读
2. **``TickerFeed``**（未来）：内存 ring buffer，由后台 ticker 订阅线程持续写入

``intraday_signal_scan.py`` 永远调 ``feed.get_recent_bars()``，与具体来源无关。
**这一层抽象本 Sprint 必须做**——否则将来切 ticker 要改 N 处代码。

#### 切换 ticker 时的工程改造（约 1.5-2 工日）

| 改造点 | 是否需要 | 说明 |
|---|---|---|
| 策略代码 / DSL evaluator | ❌ 不动 | 仍喂 OHLCV DataFrame，颗粒无关 |
| ``DataFeed`` 接口 | ❌ 不动 | 增加 ``TickerFeed`` 实现，原 ``ParquetFeed`` 保留 |
| **bar 聚合层** | ✅ 新增 ~50 行 | tick → 5 分钟 bar 在 ``09:35:00`` / ``09:40:00`` 等整数边界关闭并 emit |
| **触发机制** | ✅ 改 cron → event loop | 不再每 5 分钟 cron，而是 ticker 收到 ``bar_closed`` 事件直接调 scanner |
| 重连 / 心跳 | ✅ ticker SDK 标配 | pytdx 或 GMSDK 均自带 |
| signals.db | ❌ 不动 | 行为仍是"每根 bar 收 → 落库" |
| API / 前端 | ❌ 不动 | 用户视角无变化 |

#### pytdx vs GMSDK 选型（针对个人非高频场景）

| 维度 | pytdx | 掘金 GMSDK |
|---|---|---|
| 注册 | ❌ 无需 | ✅ 邮箱注册 |
| 合规 | ⚠️ 协议反编译，官方未授权 | ✅ 官方 SDK |
| 配额限制 | 无 | 个人版 50 标的 / 帧率受限 |
| 接入难度 | 10 行代码 | ~30 行（含 OnTick callback 注册） |
| 服务器维护 | 社区列表，偶尔节点失效 | 官方机房 |
| 适合 | 纯研究 / 自用 | 需稳定、未来想给客户用 |

**针对本项目（个人使用 + 非高频）**：选 **pytdx 即可**，零注册成本，覆盖
单用户全部需求，节点失效有社区列表轮询兜底；后期若要"对外开放"再换 GMSDK。

#### 最小可行 ticker 接入示例

```python
# data/ticker_feed.py（未来 Sprint 17+ 新增）
from pytdx.hq import TdxHq_API
from collections import defaultdict, deque

class TickerFeed:
    def __init__(self, codes: list[str]):
        self.api = TdxHq_API()
        self.bars: dict[str, deque] = defaultdict(lambda: deque(maxlen=2000))
        self._connect()
        self._start_aggregator(codes)

    def _aggregator_loop(self, codes: list[str]) -> None:
        last_bar_minute = {c: None for c in codes}
        while True:
            ticks = self.api.get_security_quotes([(1, c) for c in codes])
            for t in ticks:
                code = t["code"]
                bar_min = t["servertime"].replace(second=0)
                slot = bar_min.minute // 5 * 5  # 对齐到 5 分钟边界
                bar_key = bar_min.replace(minute=slot)
                # ... 累积 OHLCV 到当前 bar；跨边界时 emit "bar_closed"
            time.sleep(1)
```

聚合层是核心：**tick 进来→对齐到 5 分钟边界→边界关闭时把累积的
OHLCV 作为新 bar 加到 ``self.bars[code]`` 末尾→触发 scanner**。

#### 个人非高频场景的最佳路径

1. **现在（Sprint 16）**：AKShare 5 分钟轮询。零成本上线，覆盖目前所有需求
2. **以后真要 ticker**（比如想做秒级突破策略）：
   - 加 ``TickerFeed`` 实现（pytdx，~50 行）
   - 加 bar aggregator（~50 行）
   - 把 cron-based 扫描改成事件驱动（~30 行）
   - 总工期 **~2 工日**
3. **关键预留**：本 Sprint 必须把 ``DataFeed`` 抽象做出来，否则切换成本指数级上升

> **一句话**：当下做 5 分钟轮询省事；接口预留好后，**未来切 ticker
> ≈ 加一个新 feed 类 + 50 行聚合**，对策略 / signals.db / 前端零侵入。

### A.3.8 API 端点

```
GET  /api/market/stocks/{code}/intraday?period=5min&days=10
   → 最近 N 天的分钟 K 线（前端 K 线图复用）

POST /api/data/refresh-intraday     {codes?, granularity}
   → 手动触发分钟数据增量更新（兜底 cron 失败）

GET  /api/signals/intraday/today
   → 当日所有分钟级触发的信号（与 EOD 信号区分 source）

POST /api/signals/scan-intraday     {granularity?}
   → 手动跑一次盘中扫描
```

`signals.db` schema 加字段 `kind TEXT NOT NULL DEFAULT 'eod'`（eod / intraday），区分两种来源。

### A.3.9 前端

- **行情详情页 K 线图**：加粒度切换 chip `[日 / 5 分 / 15 分 / 60 分]`
- **信号页**：增加 tab 「盘中信号」，与 「今日 / 待审核 / 历史」并列，仅显示 `kind=intraday`
- **控制台 KPI**：「今日盘中信号数」补一格

---

## A.4 工作量分解

| Phase | 任务 | 工时 |
|---|---|---|
| **A.1 数据基建** | Granularity 枚举 + storage_dir 路由 | 0.5d |
| | `fetch_kline()` 多粒度封装 + 单元测试 | 1d |
| | intraday parquet 增量 / 去重 / 复权一致性 | 1d |
| | `scripts/intraday_data_pipeline.py` + cron docs | 0.5d |
| **A.2 信号扫描** | DSL evaluator 在分钟数据上的回归（warmup bars / 时区） | 0.5d |
| | `scripts/intraday_signal_scan.py` | 1d |
| | signals.db schema migrate + kind 字段 + 测试 | 0.5d |
| | 飞书 intraday 卡片样式 | 0.5d |
| **A.3 API + 前端** | `/api/market/.../intraday` + `/api/signals/intraday/*` | 0.5d |
| | K 线粒度切换 chip + 信号页 tab | 1d |
| **A.4 集成测试** | 完整链路（cron → 拉数据 → 扫信号 → 推送 → 前端可见） | 0.5d |
| | 文档（部署 / cron / 调试） | 0.5d |
| **合计** | | **~7.5 工日 / 1.5 周** |

---

## A.5 风险 + 缓解

| 风险 | 缓解 |
|---|---|
| AKShare 1/5 分钟接口偶尔抽风 / 限频 | 重试 3 次 + 指数退避，失败时 cron 跳过该轮（不影响下一轮） |
| 分钟数据噪音多，信号假阳性高 | 默认只扫 promoted DSL 策略，降低面；最低 warmup 要求 60 个 bar |
| 单 cron pod 串行扫 500 只可能超 5 分钟周期 | 使用 `concurrent.futures.ThreadPoolExecutor`（4 并发）+ 设单股扫描超时 5s |
| signals.db 数据爆增（盘中每 5 分钟 ~50 条信号 = 一天 ~480 条） | `kind=intraday` 信号默认 60 天后自动清理（cron 任务） |
| 复权方式与日线不一致导致信号矛盾 | 强制 `adjust="qfq"`；写库时记录 `granularity` 字段便于排查 |

---

# B. AI 问股引入消息面分析

## B.1 目标

让 AI 问股能回答**带消息面/基本面背景**的问题，例如：

> 「茅台最近一份财报怎么样？」
> 「白酒板块最近有什么政策利好吗？」
> 「002245 蔚蓝锂芯 所属概念有哪些？最近板块表现怎么样？」
> 「最近的房地产新政对地产股有什么影响？」

通过给 LLM 加 5-7 个新工具，让它**可以拉真数据组装回答**，**禁止凭训练记忆瞎说**（已有的 system prompt 严格规则继续生效）。

---

## B.2 现状

### AI 问股已有 15 个工具（registry.py）

价量类：`get_quote / get_kline / score_stock / get_correlation / compare_stocks / get_sector_overview / replay_strategy`
账户类：`get_account / list_trades / compare_accounts / get_watchlist`
信号类：`list_signals_today / list_signals_history`
其它：`list_playbooks / query_ic_history`

**缺口**：完全没有"消息面/基本面"维度。用户问"茅台最近一份财报" → LLM 没工具可调，要么瞎答（违规），要么"暂不支持"。

---

## B.3 技术方案：5 个新工具

### Tool 1: `get_company_financials(code)` —— 财报核心指标

**数据源**：AKShare

```python
import akshare as ak
df = ak.stock_financial_abstract(symbol="600519")  # 简版
# 字段：日期 / 摊薄每股收益 / 营收 / 净利润 / 净利率 / ROE ...
```

**返回**：

```json
{
  "code": "600519",
  "name": "贵州茅台",
  "latest_period": "2026Q1",
  "items": [
    {"period": "2026Q1", "revenue_yoy_pct": 18.2, "net_profit_yoy_pct": 22.5,
     "roe_pct": 8.4, "eps": 16.8, "gross_margin_pct": 91.3},
    {"period": "2025Q4", ...},
    ... (最近 4 期)
  ],
  "source": "akshare/stock_financial_abstract"
}
```

**缓存**：财报数据更新慢，**4 小时缓存**（`data/cache/financials/<code>.json` + mtime）

### Tool 2: `get_company_info(code)` —— 基本资料 + 所属板块/概念

**数据源**：AKShare

```python
ak.stock_individual_info_em(symbol="600519")  # 基本面
ak.stock_board_concept_name_em()              # 概念板块全表
ak.stock_board_industry_name_em()             # 行业板块全表
```

**返回**：

```json
{
  "code": "600519",
  "name": "贵州茅台",
  "industry": "白酒",
  "concepts": ["白酒概念", "MSCI 中国", "沪股通"],
  "market_cap_yi": 21500.0,
  "pe_ttm": 27.3,
  "pb": 9.8,
  "list_date": "2001-08-27",
  "total_shares_yi": 12.56,
  "source": "akshare/stock_individual_info"
}
```

**缓存**：24 小时（每天更一次）

### Tool 3: `get_sector_news(sector, days=7)` —— 板块咨询

**数据源**：AKShare 财联社 + 东财板块新闻

```python
# 财联社
ak.stock_news_main_cx()                                # 主流财经新闻
# 板块成分新闻
ak.stock_news_em(symbol=sector)                        # 个股 / 板块新闻
```

**返回**：

```json
{
  "sector": "白酒",
  "days": 7,
  "items": [
    {"title": "白酒板块强势反弹...", "publish_at": "2026-05-04T10:32",
     "source": "财联社", "summary": "...100 字摘要..."},
    ... (最多 20 条)
  ],
  "source": "akshare news_em + cx"
}
```

**缓存**：30 分钟（新闻时效短）

### Tool 4: `get_macro_news(category="policy", days=7)` —— 宏观/政策

**数据源**：财联社电报、新浪财经新闻、央行公告

```python
ak.news_economic_baidu(date="20260504")       # 财经日历
ak.stock_news_main_cx()                        # 财联社头条（政策类居多）
```

**类别**：`policy`（货币/财政/产业政策）/ `macro`（GDP/CPI/PMI）/ `industry`（行业政策）

**返回**：

```json
{
  "category": "policy",
  "days": 7,
  "items": [
    {"title": "央行降准 0.5%...", "publish_at": "...", "category_match": "monetary",
     "summary": "...", "url": "..."},
    ...
  ],
  "source": "akshare news_main_cx"
}
```

**缓存**：1 小时

### Tool 5: `get_stock_news(code, days=7)` —— 个股公告 + 资讯

**数据源**：AKShare

```python
ak.stock_news_em(symbol="600519")    # 个股新闻
ak.stock_zh_a_disclosure(symbol="600519", market="沪深京")  # 公告
```

**返回**：

```json
{
  "code": "600519",
  "name": "贵州茅台",
  "items": [
    {"title": "茅台 2025 年报 EPS 65.85 元 ...",
     "publish_at": "...", "type": "财报",
     "summary": "...", "url": "..."},
    ...
  ],
  "source": "akshare stock_news_em + disclosure"
}
```

**缓存**：1 小时

### （可选）Tool 6: `analyze_news_sentiment(news_text)` —— 简单情感打分

> 用 DeepSeek 跑情感分析（利好 / 中性 / 利空）。第二阶段做，不阻塞主流程。

---

## B.4 实现细节

### B.4.1 缓存基础设施

```python
# data/cache.py（新文件）
class JSONCache:
    def __init__(self, dir: Path, ttl_seconds: int): ...
    def get_or_fetch(self, key: str, fetcher: Callable) -> dict: ...
```

每个工具调用时先查本地 cache（按 key + ttl），miss 才打 AKShare。

**为什么要缓存**：
- AKShare 限频不明确，容易 timeout
- 财报、板块成分变化慢，重复拉是浪费
- 多个用户同时问"茅台财报" → 只拉一次

### B.4.2 错误兜底

每个工具按现有 pattern：失败返回 `{"error": str, "source": str}` 而非抛异常，LLM 看到 error 会自然降级回复"数据未拉到，请稍后再试"。

### B.4.3 Token / 上下文管理

财报和新闻文本量大，工具返回前要**裁剪**：
- 新闻摘要单条 ≤ 100 字
- 单次调用 ≤ 20 条
- 财报最多 4 期

避免把大段原文塞回 LLM 推高 token 成本。

### B.4.4 LLM system prompt 升级

加一段引导：

```text
# 工具调用偏好（消息面相关）

- 用户问「最近财报」/「业绩」→ 调 ``get_company_financials``
- 用户问「所属板块」/「概念」→ 调 ``get_company_info``
- 用户问「板块表现」/「资讯」→ 先 ``get_sector_overview``（价格）+
  ``get_sector_news``（消息面），两者结合回答
- 用户问「最近政策」/「宏观」→ 调 ``get_macro_news(category=policy/macro)``
- 用户问个股「最近怎么了」/「有什么新闻」→ 调 ``get_stock_news``

引用新闻时必须带「[来源:财联社 2026-05-04]」标签，禁止凭印象编造时间或来源。
```

---

## B.5 API + 前端

后端：仅工具新增，**不需要新前端 API 端点**（AI 问股已有的 `/api/llm/chat/ask` 自动获益）。

前端：
- AI 问股聊天框无改动（工具调用对用户透明）
- 加个推荐 Prompt 卡片（首次进 chat 页提示）：
  - "最近某只股票财报怎么样？"
  - "白酒板块最近有什么政策？"
  - "002594 比亚迪 所属概念都有哪些？"

---

## B.6 工作量分解

| 任务 | 工时 |
|---|---|
| `data/cache.py` 通用 JSON cache 层 + 单测 | 0.5d |
| Tool 1: `get_company_financials` + AKShare 调用 + 缓存 + 单测 | 0.5d |
| Tool 2: `get_company_info`（基本面 + 板块 + 概念） | 1d（板块表全量缓存稍复杂）|
| Tool 3: `get_sector_news` | 0.75d |
| Tool 4: `get_macro_news` | 0.75d |
| Tool 5: `get_stock_news` | 0.5d |
| LLM system prompt 升级 + 5 个 tool 注册 | 0.25d |
| 集成测试（每个 tool e2e + AI 问股端到端） | 1d |
| 文档 + 推荐 prompt 卡片 | 0.5d |
| **合计** | **~5.75 工日 / 1 周** |

---

## B.7 风险 + 缓解

| 风险 | 缓解 |
|---|---|
| AKShare 财经新闻接口经常变结构 / 失败 | 给每个 fetcher 加 try/except + 字段 fallback；失败返回 error 让 LLM 降级 |
| 新闻原文版权 | 只显示 title + summary（≤ 100 字）+ 链接，不全文转载 |
| 政策类信息时效 / 准确性 | 工具结果带 `publish_at` + `source`，强制 LLM 引用时标注；用户能溯源 |
| LLM 拿到新闻后过度解读 / 给投资建议 | 现有 system prompt 已禁止"建议买入"措辞；保留风控规则即可 |
| 短期 AKShare 限频导致工具失败 | 4 级缓存（财报 4h / 板块 24h / 新闻 30min-1h）+ 异步重试 |
| 财报 / 新闻数据偶尔有错 | 输出永远带 `source` 字段，前端 hover 可见，**追责到数据源** |

---

# C. 集成 / 部署 / 验收

## C.1 部署变更

### 新 cron 项（添加到 `crontab` 或 `data/cron_config.yaml`）：

```cron
# 分钟级数据增量（每个交易日 15:40 拉当日全量分钟 bar）
40 15 * * 1-5 cd /opt/quant && .venv/bin/python -m scripts.intraday_data_pipeline

# 盘中信号扫描（交易时段每 5 分钟）
*/5 9-11,13-14 * * 1-5 cd /opt/quant && .venv/bin/python -m scripts.intraday_signal_scan

# 信号 60 天清理（intraday only）
0 3 * * * cd /opt/quant && .venv/bin/python -m scripts.signals_cleanup --kind intraday --keep-days 60
```

### 新 env：

```bash
QT_INTRADAY_PERIOD=5      # 5 / 15 / 30 / 60，默认 5
QT_INTRADAY_PUSH=true     # 盘中信号推送沙盒，默认 true
QT_NEWS_CACHE_TTL=1800    # 新闻 cache TTL 秒，默认 1800
```

## C.2 验收 checklist

### 模块 A
- [ ] 跑一次 `intraday_data_pipeline` → `data/intraday/5min/600506.parquet` 出现
- [ ] 跑一次 `intraday_signal_scan` → 至少打印 watchlist 全部扫描完成日志
- [ ] 触发一笔模拟分钟级信号（mock 价格曲线）→ signals.db 出现 `kind=intraday` 行
- [ ] 飞书沙盒收到盘中卡片
- [ ] 行情页 K 线粒度切换可用，5/15/60 分钟切换不报错
- [ ] 信号页"盘中"tab 显示新信号

### 模块 B
- [ ] 5 个工具每个独立单测过（mock akshare 返回 + assert 输出 schema）
- [ ] AI 问股 e2e：
  - [ ] "茅台最近财报怎么样" → LLM 调用 `get_company_financials`，回复带具体数字 + `[来源:get_company_financials]`
  - [ ] "白酒板块最近有什么政策" → 调用 `get_macro_news` + `get_sector_overview`
  - [ ] "002594 所属概念" → 调用 `get_company_info`
- [ ] 缓存层有效：第二次调用 < 50ms
- [ ] AKShare 临时挂掉时优雅降级（返回 error，不崩溃）

---

## C.3 时间表（建议）

| Week | 内容 |
|---|---|
| **W1** | B 全部 5 个工具 + LLM prompt + 集成测试 + 上线 |
| **W2** | A.1 数据基建 + A.2 信号扫描后端 |
| **W3** | A.3 API + 前端 + 集成测试 + 上线 |

总工期 **~3 周**（含 buffer），可拆分独立 PR。

---

# D. 待 review 的开放问题

请在 review 时确认以下决策：

1. **分钟周期**：默认 5 分钟够用？还是要支持 1 分钟（受 AKShare 5 天历史限制）？
2. **盘中触发是否真推飞书**：默认沙盒预览，确认要推真实通道才打开 `QT_INTRADAY_PUSH_REAL=1`?
3. **信号入 pending 队列规则**：盘中触发的 BUY 信号 → 立即入队（次日 09:35 撮合）vs 仅显示在前端等人工审核？后者更安全。
4. **新闻数据是否要加情感分析**（B Tool 6 第二阶段）？
5. **是否同步把 backtrader 的分钟级回测也做了**（不在本 Sprint，但需提前规划）？
6. **AKShare 限频策略**：考虑加全局 token bucket（5 QPS）防止打爆？

---

> 文档作者：Claude（feature/sprint-16-minute-data-and-news-ai 分支）
> review 后我按此开 PR；review 中有任何 reorder / 删减 / 加项请直接在文档上批注或 issue。
