# Sprint 12 验证 · AI 策略「统一股份金字塔加仓」

> 测试日期：2026-05-03
> 策略：`dsl_2 · 统一股份金字塔加仓策略 v2`（promoted=true）
> 标的：`600506 统一股份`
> 区间：`2026-01-01 → 2026-04-30`（86 个交易日）
> 初始资金：¥100,000

## TL;DR

✅ **回测通过**：5 个完整交易（10 笔订单），收益 +0.30%，胜率 40%
✅ **回放通过**：10 笔成交，期末 ¥100,204.76（+0.21%）
🐛 **发现 1 个 bug 并修复**：eod_pipeline `STRATEGY_DISPATCH` 不识别 `dsl_*` 策略
⚠ **DSL 语义瑕疵**：原策略 `stop_loss.pct = 10` 应为 `0.10`（10% 写成 10 倍）— 不是系统 bug 是 LLM 输出/用户输入瑕疵

## 测试 1 — 单股回测

`POST /api/backtest/single` · `code=600506 strategy_id=dsl_2 initial_cash=100000`

| 指标 | 值 |
|------|-----|
| 期末权益 | ¥100,295.40 |
| 总收益率 | +0.30% |
| 年化收益率 | +0.97% |
| 最大回撤 | 0.52% |
| Sharpe | -0.50 |
| 胜率 | 40.0% |
| 交易次数 | 5 完整轮（10 笔订单） |
| 平均持仓天数 | 1.0 |

完整成交流水（10 笔）：

```
2026-03-23  BUY  @20.52  ×900  fee=¥4.62
2026-03-24  SELL @20.41  ×900  fee=¥4.59  (-¥99 + 触发 max_holding=1)
2026-03-25  BUY  @20.66  ×900
2026-03-26  SELL @21.20  ×900            (+¥486)
2026-03-27  BUY  @20.61  ×900
2026-03-30  SELL @20.95  ×900            (+¥306)
2026-04-22  BUY  @20.88  ×900
2026-04-23  SELL @20.69  ×900            (-¥171)
2026-04-24  BUY  @20.70  ×900
2026-04-27  SELL @20.50  ×900            (-¥180)
```

DSL 策略实际行为符合 entry/exit：close < 21 触发 BUY，next 一根 bar 因 `max_holding_reached(days=1)` 触发 SELL。`stop_loss.pct=10` 永远不会触发（因为表达式 `cur <= buy_price * (1 - 10) = -9 × buy_price` 永负），所以策略简化为「日内反弹机会」。

## 测试 2 — Replay 模式

`POST /api/replay/start` · 1 账户 × dsl_2，watchlist=[600506]，临时目录隔离

| 指标 | 值 |
|------|-----|
| 总回放天数 | 86 |
| 撮合天数 | 10 |
| 累计信号 | 10 条 |
| 累计撮合 | 10 笔 |
| 期末权益 | ¥100,204.76 (+0.21%) |
| 期末持仓 | 0（全部已平仓）|
| 耗时 | 1.86s |

10 个有信号的交易日：`2026-03-23 / 24 / 25 / 26 / 27 / 30`、`2026-04-22 / 23 / 24 / 27`，与回测吻合。

回测 (+0.30%) vs Replay (+0.21%) 差距 0.09 个百分点 → 来自 T+1 撮合规则与 next-bar-open 价差异，正常。

## Bug F · eod_pipeline 不识别 DSL 策略 · 已修复

**症状**：第一次跑 replay，dsl_2 账户 0 信号 / 0 收益。

**根因**：`scripts/eod_pipeline.py::STRATEGY_DISPATCH` 是硬编码字典：

```python
STRATEGY_DISPATCH = {
    "sma_cross": _signals_for_sma_cross,
    "macd":      _signals_for_macd,
    "mean_reversion": _signals_for_mean_reversion,
}
```

`strategy_id="dsl_2"` 查不到 → 走 "未知策略" 分支被静默跳过。

**修复**：新增 `_signals_for_dsl(bundle, held, *, strategy_id)`，通过 `_STRATEGY_REGISTRY` 拿到编译后的 `bt.Strategy` 子类，跑一遍 mini-cerebro：

- 数据来自 `research_bundle[code]["df"]` (eod_pipeline 已加载好的当日为止窗口)
- 在 `notify_order` 里判断订单是否发生在最后一根 bar
- 是则发出对应方向的 BUY / SELL 信号
- 复用 `held_codes` 过滤逻辑（BUY 已持仓跳过、SELL 必须持仓）

调度处加一条捷径：

```python
if dispatcher is None and strategy_id.startswith("dsl_"):
    dispatcher = lambda bundle, held, sid=strategy_id: \
        _signals_for_dsl(bundle, held, strategy_id=sid)
```

## 已知遗留 / 改进建议

1. **DSL 校验缺失百分数 0~1 范围检查**：用户输入 `pct: 10` 想表达 10%，应在 spec.py 的 StopLoss 校验里加 `0 < pct <= 1`
2. **DSL builder system prompt** 应给一个完整 example 包含 `pct: 0.05` 写法，避免 LLM 产出 `pct: 10`
3. **DSL `max_holding_reached(days=1)`** 实际上就是「持仓 1 天后无条件卖出」—— 与多数加仓策略意图不符。LLM 产出存在与用户描述不完全吻合的情况，需要在 build 后自动 promote 之前先 dry-run 检验
4. **eod_pipeline DSL 调度** 当前每天每只 code 跑一次完整 mini-cerebro，O(86×N×lookback) 偏耗。如果 watchlist 大可以缓存编译类 + 增量 feed 优化。86 天 × 1 code 实测 1.86s，可接受

## 文件

```
e2e_results/sprint12/
├── README.md                       本文件
├── 01_backtest_dsl2_uniform.json   单股回测响应
├── 02_replay_start.json            replay 启动响应
└── 03_replay_report.json           replay 完成 report
```
