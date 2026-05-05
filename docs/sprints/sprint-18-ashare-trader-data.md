# Sprint 18 — A 股交易员核心数据接入

> **目标**：把系统从"个人量化实验室"升级到"半自动 A 股交易助手"。
> 核心是**补全 A 股交易员每天必看的关键数据**：涨停板、龙虎榜、北向资金、
> 资金流向、概念板块、ST 识别、集合竞价；同时**让回测更真实**：印花税、
> 滑点模型、walk-forward 验证。
>
> **分支**：`feature/sprint-18-ashare-trader-data`
> **预计工期**（按 architect review 修订）：
>   - **P0**: 10-12 天（含 FE 工时）
>   - **P1**: 9-10 天（DSL 集成拆到 Sprint 18.5）
>   - **P2**: 待评估
> **状态**：📝 v2 修订（已结合 architect review） — 等用户 review
>
> **重要修订**（v2 vs v1）：
> 1. **重排序**：P0-4/5/6 (fee/slippage/ST/walk-forward) **优先于** P0-1/2/3 数据接入
> 2. **新增 P0-0**：抽 `BrokerProtocol` 抽象基类（解锁 P1-4 实盘）
> 3. **新增 P0-7**：fee 改造前后 baseline snapshot 对比
> 4. **fee 模型 schema-version**：`fee_model_version` 列分隔旧新数据
> 5. **walk-forward 加 embargo_days + mode 参数**
> 6. **DSL 新指标拆到 Sprint 18.5**（factor_score / hot_concept 等需要 LookupContext，是深重构）

---

## 背景与定位

> 见 commit history 5ef95f2 起的演进。当前 (sprint 17) 系统是完整闭环：
> 数据 → 回测 → 信号 → 风控 → 飞书推送 + Web 控制台。

经过专业角度评估（参见 chat 2026-05-05），系统当前**短板**在于：

1. **只看 K 线，盲眼做 A 股**：缺乏 A 股交易员每天必看的情绪类数据（龙虎榜、涨停板、北向、资金流向）。
2. **回测过拟合明显**：单股 18 笔交易就能打出 +120%，但实战大概率退化到 +20-40%。原因：缺印花税、缺滑点、缺 walk-forward 验证。
3. **PaperBroker 撮合精度低**：开盘价直接成交，无滑点；不区分 ST（±5% 而非 ±10%）。
4. **题材市场缺位**：A 股核心特征是题材轮动，系统无概念板块视角。

Sprint 18 不追求"全自动 alpha"（A 股市场结构决定纯量化必失效），而是把系统打造为：

> **「系统辅助决策 + 人工复核」的工作流**：系统负责扫描、排序、提醒、风控；
> 最终交易决策保留给人，但用全套 A 股关键数据武装人的判断。

---

## P0 执行顺序（v2 重排序）

```
Phase A (Trustworthy Baseline) — 5 天
  P0-0 BrokerProtocol 抽象           [0.5d]
  P0-7 baseline snapshot (fee 改前)  [0.5d]
  P0-4 印花税 + 滑点                 [1.5d]
  P0-5 ST 识别 + 分类风控            [0.5d]
  P0-7 baseline snapshot (fee 改后)  [0.5d]
  P0-6 Walk-Forward (含 embargo)    [1.5d]

Phase B (Data Feed) — 6-7 天（可并行）
  P0-1 涨停板池                     [2.5d]
  P0-2 龙虎榜                       [3d]
  P0-3 北向资金 + 资金流向           [2d]
  + Web UI tabs                    [3d FE]
```

**为什么这个顺序**：先建立 trustworthy backtest baseline（fee/slippage/walk-forward），
然后再加新数据 — 否则用户加完数据后回头要全部重跑回测，浪费时间。
另：BrokerProtocol 提前提取，让 P1-4 实盘对接零成本接入。

---

### P0-0 BrokerProtocol 抽象（前置）

**为什么**：现 `broker/paper.py` 是具体类无抽象。P1-4 引入 `EasyTraderBroker`
时需要共同接口，否则要侵入 `replay/` `api/routers/` 等多处替换具体类型。

**实现**：
```python
# broker/base.py (新文件)
from typing import Protocol

class BrokerProtocol(Protocol):
    def submit_order(self, code: str, side: Side, qty: int, price: float | None = None) -> Order: ...
    def cancel_order(self, order_id: int) -> None: ...
    def get_positions(self) -> list[Position]: ...
    def get_cash(self) -> float: ...
    def get_value(self) -> float: ...
    def take_snapshot(self, target_date: date) -> dict: ...
    def release_t1_locks(self, target_date: date) -> int: ...
```

`PaperBroker` 标注实现该 Protocol（duck-typed，不需 ABC）。

**估时**：0.5 天

---

### P0-7 Baseline Snapshot（fee 改前后对比）

**为什么**：fee 改造会让所有历史回测数字失效。需要**显式**对比"改前 vs 改后"，
让用户清楚看到"+120% → 实际 +85%"的真实差距，而不是悄悄重新调参假装从未发生。

**实现**：

1. **改前 snapshot** (`scripts/baseline_snapshot.py`)：
   ```bash
   python -m scripts.baseline_snapshot --output docs/baselines/sprint-17-final.json
   ```
   遍历所有 promoted DSL 策略 × 每只 watchlist 股票 × 2 个区间，落盘所有指标

2. **改后 snapshot** 在 P0-4 完成后跑：
   ```bash
   python -m scripts.baseline_snapshot --output docs/baselines/sprint-18-realistic.json
   ```

3. **diff 报告**：`scripts/baseline_diff.py` 输出：
   ```
   Strategy: 600506_短线RSI均值回归_稳健
     Total return:  120.48%  →  84.32%  (-36.16% / -30.0%)
     Sharpe:        1.47     →  1.05    (-0.42 / -28.6%)
     Max DD:        17.26%   →  21.04%  (+3.78%)
   ```

4. **CI 集成**：以后每次 broker 改动跑一次，确保不因副作用悄悄改变历史回测

**估时**：0.5 + 0.5 = 1 天（前后两次）

---

### P0-4 印花税 + 滑点模型 + 费用模型版本化

**关键修订（vs v1）**：
- schema 加 `fee_model_version` 列分隔旧新数据
- `stamp_tax` / `transfer_fee` 单独存（不合并 commission）
- 复用 P0-0 的 BrokerProtocol

**实现**：

1. **schema 迁移**（`broker/paper.py`）：
   ```sql
   -- trades 表加列
   ALTER TABLE trades ADD COLUMN stamp_tax REAL NOT NULL DEFAULT 0;
   ALTER TABLE trades ADD COLUMN transfer_fee REAL NOT NULL DEFAULT 0;
   ALTER TABLE trades ADD COLUMN slippage_pct REAL NOT NULL DEFAULT 0;
   ALTER TABLE trades ADD COLUMN fee_model_version INTEGER NOT NULL DEFAULT 1;
   -- snapshots 同样加 fee_model_version
   ```

2. **印花税 + 过户费**（卖方）：
   ```python
   stamp_tax = gross * 0.0005      # 0.05% 卖方印花税
   transfer_fee = gross * 0.00001  # 0.001% 沪深过户费
   commission = max(gross * self.commission, 5.0)  # 实际还有 5 元最低收费
   total_fee = (stamp_tax + transfer_fee + commission) if side == "SELL" else commission
   ```

3. **滑点模型**：
   ```python
   class SlippageModel:
       def __init__(self, default_pct=0.005, st_pct=0.015, blue_chip_pct=0.002):
           ...
       def fill_price(self, code: str, side: Side, base_price: float) -> float:
           pct = self._pct_for(code)
           drift = uniform(0, 1) * pct
           return base_price * (1 + drift) if side == "BUY" else base_price * (1 - drift)
   ```

4. **PaperBroker 构造函数加参数**：
   ```python
   PaperBroker(
       db_path=...,
       commission=2.5e-4,
       slippage_model=SlippageModel(),  # NEW
       enforce_ashare_rules=True,
   )
   ```

5. **新单标 v2**：所有新写入的 trades.fee_model_version=2

**测试**：
- 单笔买卖各跑一次：BUY 只扣佣金，SELL 扣佣金+印花税+过户费
- 1000 笔验证滑点是单边偏移分布
- 跑 P0-7 baseline diff，验证 -30% 收益降幅在合理区间

**估时**：1.5 天

---

### P0-5 ST 股识别 + 分类风控（不变）

详见 v1 的 P0-5。**估时**：0.5 天

---

### P0-6 Walk-Forward 回测验证（修订）

**关键修订**：
- 加 `embargo_days` 参数（防止训练泄漏到测试）
- 加 `mode: rolling | anchored` 选择
- 删除"≥ 0.5 OOS/IS Sharpe ratio"无依据阈值

**新签名**：
```python
def walk_forward_test(
    dsl: StrategyDSL,
    code: str,
    *,
    train_months: int = 12,
    test_months: int = 3,
    step_months: int = 3,
    embargo_days: int = 5,           # NEW: gap between train end and test start
    mode: Literal["rolling", "anchored"] = "rolling",  # NEW
) -> WalkForwardReport:
    """
    rolling: 训练窗口固定大小往前滚
    anchored: 训练窗口起点固定，结束往前推（数据越多越好的场景）
    embargo_days: 训练结束日 + embargo_days 才开始测试（避免 lookback 泄漏）
    """
```

**数据契约**：
```python
@dataclass
class WalkForwardReport:
    windows: list[Window]                    # 每个窗口的结果
    in_sample_avg_sharpe: float
    out_sample_avg_sharpe: float
    consistency: float                       # 测试期正收益窗口比例
    decay: float                             # OOS 与 IS 的差距幅度

@dataclass
class Window:
    train_start: date
    train_end: date
    test_start: date
    test_end: date
    in_sample_metrics: PerformanceReport
    out_sample_metrics: PerformanceReport
```

**API + UI**：
- `POST /api/backtest/walk-forward` 启动
- "策略评测"加新 tab "Walk-Forward"，画 IS vs OOS 折线对照

**估时**：1.5 天

---

### P0-1 涨停板 / 跌停板 数据接入

**为什么重要**：A 股龙头股 = 涨停股票群里跑出来的；连板高度 = 板块情绪温度计。

**数据源**：
- 涨停池：`akshare.stock_zt_pool_em(date)` → 当日涨停股票
- 跌停池：`akshare.stock_zt_pool_dtgc_em(date)` → 当日跌停
- 炸板池：`akshare.stock_zt_pool_zbgc_em(date)` → 涨停后炸板
- 强势池：`akshare.stock_zt_pool_strong_em(date)` → 强势股

**返回字段（涨停池）**：
```
代码 / 名称 / 涨跌幅 / 最新价 / 成交额 / 流通市值 / 总市值 /
换手率 / 封板资金 / 首次封板时间 / 最后封板时间 / 炸板次数 /
涨停统计 / 连板数 / 所属行业
```

**开发步骤**：

1. **新模块 `data/zt_board.py`**：
   ```python
   def fetch_zt_pool(date: str) -> pd.DataFrame: ...
   def fetch_dt_pool(date: str) -> pd.DataFrame: ...
   def fetch_zb_pool(date: str) -> pd.DataFrame: ...
   def get_lianban_leaders(min_lianban: int = 2) -> pd.DataFrame: ...
   ```
   缓存：每日落 parquet 到 `data/zt_board/{YYYY-MM-DD}.parquet`，**当日 17:00 后视为定稿**。

2. **API 端点 `api/routers/zt_board.py`**：
   - `GET /api/zt-board/today` → 当日涨停 + 连板高度
   - `GET /api/zt-board/{date}` → 历史日
   - `GET /api/zt-board/leaders?min_lianban=3` → 连板 ≥ N 的龙头

3. **cron 任务**：
   ```
   0 15 * * 1-5  scripts.zt_board_pipeline       # 14:30-15:00 持续刷新（盘中）
   30 17 * * 1-5 scripts.zt_board_pipeline --final  # 收盘 + 数据消化后定稿
   ```

4. **飞书推送**：每日 17:30 推送 Top 5 连板股 + 涨停板块分布（在 daily_report 里加段）

5. **Web UI**：新 tab「涨停板」在「行情」页下，展示当日 + 历史涨停趋势

**测试**：mock akshare 返回 + 验证 cache 命中、连板逻辑正确。

**估时**：1.5 天

---

### P0-2 龙虎榜数据接入

**为什么重要**：A 股游资席位 / 机构席位的进出动向，是散户最重要的"聪明钱跟踪"。某些席位（**章盟主、孙哥、葛卫东**）开仓本身就是上涨催化。

**数据源**：
- `akshare.stock_lhb_detail_em(start_date, end_date)` → 当日上榜股票
- `akshare.stock_lhb_stock_detail_em(symbol)` → 单股龙虎榜历史
- `akshare.stock_lhb_jgmmtj_em()` → 机构买卖跟踪

**返回字段**：
```
代码 / 名称 / 收盘价 / 涨跌幅 / 龙虎榜净买额 / 上榜原因 /
营业部名称 / 买入金额 / 卖出金额 / 净买卖
```

**开发**：

1. **`data/lhb_fetcher.py`**：
   ```python
   def fetch_lhb_today() -> pd.DataFrame: ...
   def fetch_lhb_for_stock(code: str, days: int = 30) -> pd.DataFrame: ...
   def identify_smart_money_seats() -> set[str]:
       """识别"知名席位" — 维护一份 ~50 个的游资白名单"""
   ```

2. **席位白名单 `data/smart_money_seats.yaml`**：
   ```yaml
   knowledge_money_seats:
     - 中信证券股份有限公司北京金融大街证券营业部  # 章盟主
     - 国泰君安证券股份有限公司上海江苏路证券营业部
     - 银河证券绍兴营业部                          # 赵老哥
     # ... ~50 条
   institutional_seats:
     - 机构专用                                  # 公募 / 私募
   ```

3. **API + Web UI**：
   - `GET /api/lhb/today` → 当日上榜 + 知名席位标记
   - 单股详情页加「龙虎榜历史」tab

4. **cron**：18:00 跑一次（盘后龙虎榜 17:30 才出）
   ```
   0 18 * * 1-5  scripts.lhb_pipeline
   ```

5. **飞书**：知名席位买入持仓股时立即推送（"⚠️ 章盟主席位买入 600506"）

**估时**：2 天

---

### P0-3 北向资金 + 资金流向

**为什么重要**：北向 = 海外聪明钱；主力资金（大单 + 超大单）= 国内机构动向。

**数据源**：
- 北向：`akshare.stock_em_hsgt_north_net_flow_in()` → 沪股通 + 深股通
- 个股资金流向：`akshare.stock_individual_fund_flow_rank("今日")`
- 单股历史：`akshare.stock_individual_fund_flow(code)`

**返回字段（个股资金流向）**：
```
代码 / 名称 / 最新价 / 涨跌幅 / 主力净流入 / 超大单净流入 /
大单净流入 / 中单净流入 / 小单净流入 / 主力净占比
```

**开发**：

1. **`data/fund_flow.py`**：
   ```python
   def fetch_north_flow_today() -> dict: ...        # 今日总额
   def fetch_north_flow_history(days: int) -> pd.DataFrame: ...
   def fetch_stock_fund_flow(code: str) -> dict: ...  # 单股
   def fetch_top_fund_inflow(top_n: int = 50) -> pd.DataFrame: ...  # 排行
   ```

2. **持仓监控**：每个持仓股每天落主力净流入到 SQLite，连续 N 日大额净流出 → 警告

3. **DSL 新增 indicator**：
   ```yaml
   - indicator: main_fund_inflow_pct  # 主力资金净占比
     op: ">"
     value: 0.10                       # 主力净流入占成交额 > 10%
     period: 1
   ```

4. **cron**：每个交易日 15:30 落库
   ```
   30 15 * * 1-5  scripts.fund_flow_pipeline
   ```

5. **Web UI**：单股详情页 + 主力资金面板；Dashboard 加北向资金折线图

**估时**：1.5 天

---

## P0 总计：10-12 天（含 ~3 天 FE）

修订后任务依赖图（v2，含 architect review 重排序）：
```
Phase A (Trustworthy Baseline) — 串行 5 天
  P0-0 BrokerProtocol 抽象     [0.5d]
       ↓
  P0-7 baseline snapshot v1     [0.5d]
       ↓
  P0-4 印花税 + 滑点 (含 schema migration)  [1.5d]
       ↓
  P0-5 ST 识别 + 分类风控        [0.5d]
       ↓
  P0-7 baseline snapshot v2 + diff  [0.5d]
       ↓
  P0-6 Walk-Forward (with embargo)  [1.5d]

Phase B (Data Feed) — 并行 6-7 天
  P0-1 涨停板池                 [2.5d 含 retry/cache]
  P0-2 龙虎榜                   [3d 含席位维护]
  P0-3 北向资金 + 资金流向       [2d]
  + Web UI tabs                [3d FE 平行]
```

**关键约束**：
- P0-4 → P0-6 必须串行（walk-forward 依赖真实 broker）
- P0-0 必须在 P0-4 前（Protocol 重构）
- P0-1/2/3 可与 Phase B 完成后开始（Phase A 完成后基线建立）

---

## P1 — 9-10 天

> **重要边界**：P1 数据 ingestion 在本 Sprint，但 **DSL evaluator/compiler 集成
> 拆到 Sprint 18.5**。理由：`factor_score` / `stock_in_hot_concept` 是
> point-in-time daily lookup，不是从 OHLCV df 推导，需要全新的
> `LookupContext` 注入机制 — 是深重构，不是 whitelist append。
>
> 本 Sprint 内 P1 交付：
> - ✅ 数据每天落库
> - ✅ Web 页面可看
> - ✅ 飞书可推
> - ⏳ DSL 还无法用 `factor_score` 作为入场条件 → 留给 Sprint 18.5

### P1-1 多因子选股引擎

**当前状态**：`research/multi_factor` 有骨架，但只有 11 套静态 playbook，没和 DSL 联动。

**目标**：
1. 把 playbook 因子（市值、PE、ROE、成交额、动量、反转）量化为分数
2. 每日跑因子打分排序（全 A 股 5000 只 → 取 Top 50）
3. 打分结果对接 DSL：DSL 可引用「factor_score」作为入场条件

**实现**：

1. **`research/factor_calculator.py`**：
   ```python
   def calc_factor_score(date: date, factors: list[str]) -> pd.DataFrame:
       """对所有 A 股算因子分数：
       - 估值因子: pe, pb (反向, 越小越好)
       - 质量因子: roe, gross_margin
       - 动量: 20d return, 60d return
       - 反转: 5d return (反向)
       - 成交活跃: turnover_20d_avg
       """
       # 每个因子做 z-score 标准化 + 加权求和
   ```

2. **`scripts/factor_screen.py`** cron（每日 17:00）：
   - 跑因子打分
   - 落 `data/factor_scores/{date}.parquet`
   - 推送 Top 20 给飞书

3. **DSL 新增 indicator**：
   ```yaml
   - indicator: factor_score          # 综合因子分
     op: ">"
     value: 0.7                       # 0-1 分位
   - indicator: factor_score_value    # 估值因子分
     op: "<"
     value: 0.3                       # PE 越小越好
   ```

4. **Web UI**：「研究」页加「因子选股」tab，可选因子组合 + 实时排行

**估时**：3 天

---

### P1-2 概念板块 / 题材热度

**为什么重要**：A 股 = 题材市场。2024 上半年小盘股 / 下半年红利 / 2025 AI+，**抓不住板块就抓不住主升浪**。

**数据源**：
- `akshare.stock_board_concept_em()` → 概念板块列表
- `akshare.stock_board_concept_cons_em(symbol)` → 板块成分股
- `akshare.stock_board_concept_hist_em(symbol)` → 板块历史

**实现**：

1. **`data/board_fetcher.py`**：
   ```python
   def fetch_concept_boards() -> pd.DataFrame: ...      # 全部概念
   def fetch_industry_boards() -> pd.DataFrame: ...     # 行业板块
   def fetch_hot_concepts(top_n: int = 10) -> pd.DataFrame: ...  # 当日热度排行
   def get_stock_concepts(code: str) -> list[str]: ...  # 反查股票所属概念
   ```

2. **板块热度算法**：
   ```python
   heat_score = (
       0.4 * board_pct_change +              # 当日涨幅
       0.3 * board_volume_ratio +            # 量比
       0.2 * lianban_count_in_board +        # 板块内连板数
       0.1 * board_advance_rate              # 上涨家数比例
   )
   ```

3. **API + Web**：
   - `GET /api/board/hot` → 当日 Top 10 热门概念
   - 「研究」页新 tab「题材热度」显示概念榜单 + 板块龙头

4. **DSL 新事件**：
   ```yaml
   - event: stock_in_hot_concept
     concept_rank: 5    # 所属概念 ≤ Top 5
   ```

**估时**：2 天

---

### P1-3 集合竞价（开盘前情绪）

**为什么重要**：9:25 开盘前最后一秒的集合竞价价 + 量，是当天情绪最直接的体现。

**数据源**：
- `akshare.stock_zh_a_hist_pre_min_em(symbol)` → 9:15-9:25 集合竞价分时
- 9:25 开盘价 = 集合竞价定盘价

**实现**：

1. **`data/auction_fetcher.py`**：
   ```python
   def fetch_pre_market_auction(code: str) -> dict:
       """返回 {ref_price, open_price, gap_pct, volume_ratio,
                final_price_change_in_5s}"""
   ```

2. **DSL 新事件**：
   ```yaml
   - event: gap_up_open
     gap_pct: 0.02   # 高开 ≥ 2%
   - event: heavy_auction_volume
     ratio: 1.5      # 集合竞价量 / 5日均量 ≥ 1.5
   ```

3. **9:30 早盘信号扫描**：在现有 `intraday_signal_scan` 加一次特殊扫描，针对集合竞价异动

**估时**：1.5 天

---

### P1-4 真实交易对接（同花顺 / 国金）

**为什么重要**：模拟 → 实盘的最后一公里。

**两条路线**：

**A. EasyTrader（同花顺自动化）**：
- 优点：免开通量化权限，任何券商都能用
- 缺点：UI 自动化，稳定性一般，慢
- 库：`pip install easytrader`

**B. xtquant（国金 QMT）**：
- 优点：API 稳定快，量化标配
- 缺点：要开 QMT 权限，券商少（迅投 / 国金）

**实现（先做 A，留 B 接口）**：

1. **`broker/live/easytrader_adapter.py`**：
   ```python
   class EasyTraderBroker(BrokerBase):
       def submit_order(self, code, side, qty, price=None):
           # 调用 easytrader.user.buy/sell
   ```

2. **新模式**：`config.yaml` 加
   ```yaml
   broker:
     mode: paper | live      # 默认 paper
     live_provider: easytrader | xtquant
     dry_run: true           # 实盘前再加一层确认（提示但不下单）
   ```

3. **「实盘」专用账户**：在 multi-account 系统里加一个 `LIVE-001` 账户，仅这个走 EasyTraderBroker

4. **风控加严**：实盘账户单笔金额 ≤ 5000 元（默认）；超过要在 Web 二次确认

**估时**：3 天（含调试）

---

## P1 总计：9.5 天

---

## P2 — 不在本 Sprint 内开发，待 P0+P1 收尾后评估

### P2-1 多时间框架混合策略
- 日线趋势确认 + 5min 找入场点
- DSL 支持嵌套：`when_daily_trend_up: ... + when_5min_entry: ...`

### P2-2 大盘对照（个股 vs 沪深 300）
- 相对强弱 RS = stock_return / index_return
- 选股入场加过滤："仅在 RS > 大盘均值的股票上跑"

### P2-3 风格轮动检测
- 跟踪「成长 vs 价值」「大盘 vs 小盘」「红利 vs 主题」
- 当前阶段判定（趋势 / 震荡 / 转折）→ 切换策略池

### P2-4 期权 / 期货对冲
- 持仓股票 + 期权 PUT 保护 / 期货空头对冲

---

## 设计原则（贯穿 P0-P2）

1. **缓存优先**：所有 akshare 调用走 `data/cache.py` JSONCache，TTL 4h-24h
2. **fail-soft**：单只股票数据缺失不阻断全表流程
3. **可配置**：所有阈值（连板数、滑点、印花税率）走 config.yaml
4. **可关闭**：所有新功能可单独 disable，避免影响现有流程
5. **测试覆盖**：每个新模块至少一组 unit + 一组 integration test
6. **不破坏现有**：DSL spec 只加字段不改名，PaperBroker 只加参数不改默认行为

---

## Out of Scope

明确**不做**的：

- ❌ 实时 Tick 级数据（行情成本太高，5min 已够）
- ❌ 机器学习选股（A 股市场非平稳，ML 容易 overfit；先做因子打分）
- ❌ 期权策略（复杂度高，先把股票打牢）
- ❌ 港股 / 美股关联数据（focus A 股）
- ❌ 公募基金 / 私募业绩跟踪（不影响个人交易决策）

---

## Risks & Mitigations

| 风险 | 影响 | 缓解 |
|------|------|------|
| akshare 接口限流 / 失效 | 数据断更 | 多源 fallback + 缓存 + 失败告警 |
| 龙虎榜席位名映射不全 | 重要席位漏识别 | 维护人工白名单 + 持续补充 |
| 实盘对接同花顺被风控封号 | 账户冻结 | dry_run 模式 + 单笔小额 + 频率限制 |
| Walk-Forward 暴露策略真实差 | 用户信心受挫 | 文档说明这是好事，不是坏事 |
| 印花税滑点导致历史回测全部"贬值" | 已部署策略看起来不行了 | 加 v2 标记，新旧对照展示 |

---

## 交付里程碑

- **M1（D+3）**：P0-1/P0-2/P0-3 数据接入完成，飞书推送上线
- **M2（D+5）**：P0-4/P0-5 PaperBroker 升级完成，回测重跑数据
- **M3（D+8）**：P0-6 Walk-Forward 上线
- **M4（D+13）**：P1-1 因子选股 + P1-2 概念板块上线
- **M5（D+15）**：P1-3 集合竞价 + P1-4 实盘对接 dry_run

每个里程碑写 retrospective + commit 到 docs/sprints/sprint-18-progress.md

---

## ❓ 待用户决策的 Open Questions

由 architect review 提出的关键决策点，需要用户在开发前确认：

### Q1. LIVE-001 实盘账户的执行模型

- **A**: read-only-execute（系统建议 → 用户在 Web 点击确认 → 才下单）
- **B**: auto-execute（系统直接下单，每笔限 5000 元）

doc 当前措辞两边都暗示，必须二选一。**架构差异显著**（A 需要 Web confirm 弹窗 + 信号→pending order 缓冲；B 需要即时风控 + 频率限制）。

### Q2. Walk-forward 与 grid_search 的关系

- **A**: 替换（grid_search 排序改为按 walk-forward avg sharpe）
- **B**: 补充（grid_search 仍用单段，walk-forward 是单独验证一个候选）

A 更严谨但 5-10x 慢；B 工程上简单但保留过拟合风险。

### Q3. P1-1 因子数据源

- **A**: 仅用 akshare 财务接口（免费，季度更新，不全）
- **B**: 接入 Tushare Pro（年费 ~500 元，覆盖全 + 实时）
- **C**: 暂时跳过财务因子，只做技术因子（动量/反转/换手）

### Q4. 知名席位告警的过滤规则

避免每天 50 条龙虎榜疲劳推送，建议规则：

- **A**: 仅持仓股 / watchlist 股（保守）
- **B**: 仅 (席位匹配 AND 概念热度 ≤ Top 5) 时推
- **C**: 所有匹配都推，让用户自己决定

### Q5. 减持公告 / 限售解禁 / 财报雷 是否补入 P0/P1？

architect 反馈：A 股散户更关注这三类公告，比集合竞价（P1-3）影响更大。是否：

- **A**: 不动（保持现 scope）
- **B**: 加 P0-8 减持解禁公告日历推送（+1 天）
- **C**: 减持公告 + 财报预告 + 解禁三件套（+2 天）

---

## Sign-off

[x] architect agent review 通过（v2 修订基于 review 重排序 + 补 P0-0/P0-7）  
[ ] **用户 review 确认 + 回答 Open Questions Q1-Q5** ← **当前状态**  
[ ] 测试方案确认  
[ ] 开始开发
