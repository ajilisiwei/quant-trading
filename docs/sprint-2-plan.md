# Sprint 2 · 交易员视角修正

> **背景**：基于 [trader-perspective 评估报告](#)（24 项痛点）整理的下一轮开发计划。
> **分支**：`feature/sprint-2-trader-correctness` (off `feature/web-sprint-1`)
> **目标**：把"看起来能用"的 paper-trade 工具升级为"模拟结果可信、对实盘有指导价值"的工具。
>
> **状态**：📝 plan only — 待 review 通过后开始开发。

---

## 0. 验收标准

整个 Sprint 完成后，作为交易员我能：

1. 看回测结果时**能立刻判断"是否跑赢大盘 / 跑赢 buy-and-hold"** —— 而不是看到孤零零一个 Sharpe 数字
2. 跑组合回测时**敢相信 Sharpe / 回撤数字** —— 数学定义符合行业常识
3. 跑模拟成交时**得到的 PnL 与真实交易接近** —— T+1 / 涨跌停 / 100 股粒度都模拟到位
4. 信号扫描后能**事后回看"上周这条信号 5 天后实际涨跌多少"** —— 知道策略是否在退化
5. 选股时**一键看 watchlist × 当前策略的对比表** —— 不用 Python 脚本

不在本 Sprint 范围：除权除息回溯、券商正式 API、机器学习选股、因子库。

---

## 1. 范围切分（4 个 Phase，独立可验收）

### Phase A — Backtest 数学 / 语义修正（P0，必修）

> 这一组都是"现状会让交易员误判"的 bug，应优先。

| ID | 项 | 后端 | 前端 | 测试 | 估时 |
|----|----|------|------|------|------|
| A1 | 真组合 Sharpe / 回撤 | 重写 `backtest/portfolio.py` 计算逻辑：用每日组合 portfolio_value 序列重算 Sharpe / max_drawdown / volatility / Sortino | 字段名兼容（`weighted_*` → `portfolio_*`，前端可同时读两个字段过渡）| 单测对比加权平均 vs 真组合，构造低相关数据点验证 diversification benefit | 0.5 d |
| A2 | 基准对比 | `/api/backtest/single` 返回 `baseline_equity`（同区间 buy-and-hold）+ `index_equity`（沪深 300 ETF 510300 同区间）；先用本地缓存，缺则提示 | EquityChart 多线渲染（accent / muted / dim），KPI strip 加 "vs HS300" 比较 | 单测 baseline equity 计算 | 1.0 d |
| A3 | A 股 100 股粒度提示 | `backtest/portfolio.run_*` 在分配资金 < 1 手价格时 raise PortfolioError 或返回 skipped 列表 | 结果页"已跳过 N 只" 警示 banner | 单测：分配 5 万 + 茅台 1500 → 显式 skipped | 0.3 d |
| A4 | 手动下单走风控 | `/api/account/manual_order` 调用前先 `filter_signals` 拦截 + 返回 422 / blocked 信息 | 弹窗显示 blocked 原因（占位消息） | 单测 manual_order 命中黑名单 / 仓位上限 | 0.5 d |
| A5 | 组合回测 equity 序列 | `/api/backtest/portfolio` 返回 `equity[{date,value}]` | 组合结果加 EquityChart（含基准） | 单测 equity 长度 = 区间交易日数 | 0.5 d |

**Phase A DoD**：
- 单股 + 组合的 EquityChart 都显示三条线（策略 / buy-and-hold / HS300）
- KPI strip 加"超额收益（vs HS300）"
- 重跑评估报告里的 10 只组合，sharpe 数字应**显著不同于** -2.52（真组合应明显高于个股加权平均）

---

### Phase B — A 股交易制度模拟（P1，真实性）

> 不模拟这些，paper-trade 与实盘脱节，参考价值有限。

| ID | 项 | 实现路径 | 估时 |
|----|----|---------|------|
| B1 | T+1 持仓 | `paper.positions` 加 `available_qty` 列；BUY 时 available_qty 不变（仍占用），第 2 个交易日早晨脚本 / 端点把 qty → available_qty。SELL 时检查 available_qty | 0.5 d |
| B2 | 涨跌停拒单 | broker.submit_order 接 `prev_close + market` 上下文；价格 > prev_close × 1.10（创业板/科创板 1.20）触发 LIMIT_HIT，订单不成交 | 0.5 d |
| B3 | 停牌检测 | 回测 + 模拟成交时，若当日 daily 数据缺失 → 跳过该日的下单决策 | 0.3 d |
| B4 | UI 暴露 | manual order 弹窗 + 信号扫描结果显示"今日跌停 / 涨停 / 停牌"提示 | 0.3 d |

**Phase B DoD**：
- 同一只股票当日 BUY 后 SELL → 422 + "T+1 限制"
- 用 ¥X*1.15 价格（涨停外）下单 → 422 + "超过涨跌停"
- 测试覆盖 ≥ 90%

> 范围外：除权除息成本回溯（B5，复杂，留 Sprint 3）

---

### Phase C — 数据 / 体验 / 工程修正

| ID | 项 | 路径 | 估时 |
|----|----|------|------|
| C1 | dashboard 接实时 ticker | `/api/dashboard/summary` 调用 `/api/market/ticker` 拿 last_close 字典 → broker.get_positions(prices=...)；持仓估值与日盈亏使用真实价 | 0.5 d |
| C2 | 持仓表名册 fallback | `account.list_positions` 在响应里用 `data.stock_names.get_name()` 兜底 name 空字段 | 0.2 d |
| C3 | 数据完整性检测 | `data/storage` 加 `verify_completeness(code, start, end)`；CLI 增 `--force-refresh` 选项 | 0.3 d |
| C4 | TickerTape 显示 5/10 排查 | grep 限制原因（CSS `tape-track` 宽度？后端只返 5？）| 0.2 d |
| C5 | Settings 加载警告清理 | `config/settings.py` 接受所有顶层键 | 0.1 d |
| C6 | 短周期 Sharpe 警示 | EquityChart 数据点 < 30 时显示 "样本不足" 而非数字 | 0.2 d |
| C7 | "API Token 来源" 提示 | system_health 加字段告知 token 来自 env / file | 0.2 d |

---

### Phase D — 策略 / 信号增强

| ID | 项 | 路径 | 估时 |
|----|----|------|------|
| D1 | 信号 schema 扩展 | `signals/store.py` 加 `stop_loss / take_profit / suggested_qty / forward_return_5d / forward_return_10d / forward_return_20d` 列；migration 兼容旧表 | 0.5 d |
| D2 | 信号去重（同代码同方向 N 日内）| `daily_signal_scan` 落库前查最近 N 日 → 跳过；N 默认 3，可配置 | 0.3 d |
| D3 | 信号事后表现追踪 | 新 cron 脚本 `scripts/signal_followup.py` 每天回填 N 日前的 forward_return | 0.5 d |
| D4 | RSI 策略 | `strategies/rsi.py` + 接到 `_STRATEGY_REGISTRY` | 0.5 d |
| D5 | Watchlist Sweep Tab | backtest 页加第 4 Tab，watchlist × 当前策略一次跑完 + 排序表 | 0.5 d |

> RSI 选作"第三个策略"是因为它跟双均线/均值回归互补（震荡市 vs 趋势市）。

---

## 2. 时序与依赖

```
Phase A ── 必须先（其他都依赖正确的回测引擎）
   │
   ├──> Phase B（A 股制度，与 A 解耦但都需要 broker 改）
   │
   ├──> Phase C（数据 / 体验，独立）
   │
   └──> Phase D（建立在 A+B 的可信基础上）

并行：A1+A3 / B1+B2 / C1+C2 / D2+D4 各自独立可并行
```

**建议节奏**：
- 第 1 天：Phase A1 + A3（数学 + 粒度），最快见效
- 第 2 天：Phase A2 + A5（基准 + 组合 equity）
- 第 3 天：Phase A4 + Phase B1+B2（风控 + A 股制度）
- 第 4 天：Phase C 全部 + Phase B3
- 第 5 天：Phase D1+D2+D3 (signal 追踪体系)
- 第 6 天：Phase D4+D5（RSI + Watchlist Sweep）+ playwright 验收

---

## 3. 单 Sprint 总估时

| Phase | 估时 |
|-------|------|
| A 数学修正 | 2.8 d |
| B 制度模拟 | 1.6 d |
| C 数据/体验 | 1.7 d |
| D 策略/信号 | 2.3 d |
| **合计** | **~8.4 d** |

按 1 人 50% 投入计 ≈ 2.5 周 / 11-13 自然天。

---

## 4. 风险

| 风险 | 概率 | 影响 | 对策 |
|------|------|------|------|
| HS300 ETF (510300) 数据本地无缓存 | 高 | A2 不可用 | 启动时检测，缺则提示用户先 `python -m examples.demo_data` 拉一次 510300 |
| Backtrader 改 cerebro 的 sizer 影响所有现有回测 | 中 | A3/B1 |  最小侵入：sizer 加 `min_unit=100` 配置；不改默认行为 |
| T+1 让现有单测失败 | 中 | B1 | 先加 fixture 跑当日下单的旧测试要绕开 T+1（标 today_purchase=False）|
| 信号 schema migration 破坏 signals.db | 低 | D1 | ALTER TABLE 加列设默认 NULL；不删旧列 |
| Walk-forward 范围外被加入 | 中 | scope creep | 明文写死"留 Sprint 3" |

---

## 5. 不在本 Sprint（明确剔除）

为避免 scope creep，以下虽然评估报告里也提到，**不做**：

- 除权除息成本回溯（评估 #11）—— 涉及历史除权事件解析，复杂度高
- Walk-Forward 过拟合检测（评估 #6）—— 大改回测引擎
- 唐奇安 / 多因子策略（评估 #22）—— 留作 v1.5
- 行业分类 fetcher（评估 #21）—— 数据源问题，独立任务
- 浅色主题 / 国际化 —— v1.5

---

## 6. 测试 / 验收

每个 Phase 结束：
- 跑 `pytest tests/ -q` 必须全过（含新加的）
- 跑 `pnpm exec tsc --noEmit` 必须无 error
- 跑 `pnpm exec playwright …` 关键路径回归（如组合回测、手动下单）

整 Sprint 结束跑一次 evaluation 报告里的"完整流程"对比：
- 同样 100 万 / 10 只 watchlist / 5/20 双均线
- 输出新的 trader 视角报告，对比 24 项痛点的覆盖率（应 ≥ 19 项）

---

## 7. 确认表

请在 review 时圈出**要 / 不要 / 调整**：

| 是否纳入 | Phase | ID | 备注 |
|:--:|------|----|------|
| ☐ | A | A1 真组合 sharpe |  |
| ☐ | A | A2 基准对比 |  |
| ☐ | A | A3 100 股粒度提示 |  |
| ☐ | A | A4 手动下单走风控 |  |
| ☐ | A | A5 组合 equity 序列 |  |
| ☐ | B | B1 T+1 |  |
| ☐ | B | B2 涨跌停 |  |
| ☐ | B | B3 停牌 |  |
| ☐ | B | B4 UI 暴露 |  |
| ☐ | C | C1 dashboard 实时 ticker |  |
| ☐ | C | C2 持仓表名册 |  |
| ☐ | C | C3 数据完整性 |  |
| ☐ | C | C4 ticker 5/10 排查 |  |
| ☐ | C | C5 settings 警告 |  |
| ☐ | C | C6 短周期 sharpe 警示 |  |
| ☐ | C | C7 token 来源 |  |
| ☐ | D | D1 信号 schema |  |
| ☐ | D | D2 信号去重 |  |
| ☐ | D | D3 事后表现追踪 |  |
| ☐ | D | D4 RSI 策略 |  |
| ☐ | D | D5 Watchlist Sweep |  |

> 默认全部纳入。要砍 / 加项请说明。
