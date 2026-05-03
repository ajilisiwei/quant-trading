# Sprint 13 — AI 策略生态完善

> 起：2026-05-03 · 周期：建议 2 周
> 上下文：Sprint 12 已交付 LLM 策略生成 + 问股，但跑过几个真实场景后发现 LLM 输出
> 与用户自然语言描述存在系统性偏差（"金字塔加仓"被简化成"日内反弹"是典型）。
> 本 Sprint 围绕 **DSL 表达力** + **生成质量门控** + **provider 弹性** 三轴展开。

## §1 问题分析

### 1.1 已观测到的偏差

| 用户原始描述 | LLM 产出 DSL | 实际行为 |
|---|---|---|
| "跌 5% 加仓 2 成、再跌 5% 加 6 成" | 单一 entry，无加仓 | 仅一次 buy |
| "盈利 10% 卖半仓、再盈 5% 清仓" | take_profit: none | 没有止盈 |
| "总亏达 10% 减半仓控险" | stop_loss: pct=10 (语义错) | 校验拒绝（已修） / 修后整仓清空（无半仓） |
| "持有期间..." | exit: max_holding_reached(days=1) | 强制次日卖出，把策略降级成日内反弹 |

### 1.2 根因分类

1. **DSL 表达力不足（70% 的偏差来自这）**：
   不支持 partial close / pyramid add / cumulative-PnL 触发器，LLM 只能挑能表达的写
2. **system prompt 缺乏正例边界**（已部分解决）：
   v1 prompt 只罗列字段，不教 LLM 哪些 days/pct 值不合理；v2 加了 example 但仍少 dry-run 反馈
3. **缺少质量门控**：
   LLM 写错 → 通过编译 → promote → 用户跑回测才发现荒诞 → 浪费 LLM 调用 + 用户时间

## §2 设计

### §2.1 DSL 扩展（核心）

新增字段 / 节点（compiler + spec 同步扩展）：

#### 2.1.1 仓位管理：`legs` 数组（替代单一 entry）

```jsonc
{
  "entry": {
    "legs": [
      { "when": { "indicator": "sma", "period": 1, "op": "<", "value": 21 },
        "size_pct": 0.20, "label": "leg1_initial" },
      { "when": { "event": "drawdown_from_avg_cost_pct", "threshold": -0.05 },
        "size_pct": 0.20, "label": "leg2_pyramid" },
      { "when": { "event": "drawdown_from_avg_cost_pct", "threshold": -0.10 },
        "size_pct": 0.60, "label": "leg3_pyramid" }
    ]
  }
}
```

> 旧 ``entry: predicate`` 兼容 — 解析时若拿到 `Predicate` 包装为 `legs: [{when: predicate, size_pct: 1.0}]`。

#### 2.1.2 退出管理：`exits` 数组（替代单一 exit）

```jsonc
{
  "exits": [
    { "when": { "event": "total_pnl_pct", "op": "<=", "value": -0.10 },
      "fraction": 0.5, "label": "halt_loss_halve" },
    { "when": { "event": "total_pnl_pct", "op": ">=", "value": 0.10 },
      "fraction": 0.5, "label": "take_profit_halve" },
    { "when": { "event": "total_pnl_pct", "op": ">=", "value": 0.15 },
      "fraction": 1.0, "label": "lock_profit_full" }
  ]
}
```

`fraction = 1.0` 等同于全平；不写 `fraction` 默认 1.0。

#### 2.1.3 新增 events

- `drawdown_from_avg_cost_pct` —— 当前价相对**平均持仓成本**的回撤百分比，用于金字塔加仓
- `total_pnl_pct` —— 当前持仓累计盈亏百分比（含未实现），用于分级止盈止损
- `nth_leg_filled` —— 第 N 腿是否已加仓，组合条件用

#### 2.1.4 编译器改造

`compiler.py::next()` 重写为：

```python
def next(self):
    # 1. 进入：扫所有未触发的 leg，触发即按 size_pct 加仓
    for i, leg in enumerate(legs):
        if leg_filled[i]:
            continue
        if _eval(leg.when):
            qty = _resolve_qty(leg.size_pct, current_cash)
            self.buy(size=qty)
            leg_filled[i] = True
    # 2. 退出：遍历 exits，命中就按 fraction 平
    for exit in exits:
        if _eval(exit.when):
            qty = self.position.size * exit.fraction
            self.sell(size=qty)  # 部分平仓
            break  # 一根 bar 只处理一个 exit 事件
    # 3. 全清条件
    if self.position.size == 0:
        leg_filled = [False] * len(legs)  # 重置
```

部分平仓在 backtrader 里走 `self.sell(size=部分)` 即可，broker 自动减持。

#### 2.1.5 schema 兼容

```python
class StrategyDSL(BaseModel):
    # 二选一：旧版 entry/exit  ⊕  新版 entries/exits
    entry: Predicate | None = None
    exit: Predicate | None = None
    entries: list[Leg] | None = None
    exits: list[Exit] | None = None

    @model_validator(mode="after")
    def _normalize(self):
        if self.entry and self.entries:
            raise ValueError("不能同时给 entry 和 entries")
        # 把单 entry 升级成 legs
        if self.entry:
            self.entries = [Leg(when=self.entry, size_pct=...)]
            self.entry = None
        return self
```

### §2.2 Build 后 dry-run + 异常告警

在 `llm/strategy/builder.py::build_from_text` 末尾，promote 之前加：

```python
def _dry_run(dsl, lookback_days=180) -> DryRunResult:
    """从 watchlist 取 1 只样本（默认 watchlist[0]），
    跑 lookback_days 天的 mini-backtest，统计:
      - total_trades, win_rate, avg_holding_days
      - max_drawdown_pct
    """
    # 用 _STRATEGY_REGISTRY[runtime_id] + 现有 backtrader pipeline
```

异常判定（写到 `BuildResult.warnings`）：

| 信号 | 阈值 | warning 文案 |
|---|---|---|
| trades / day > 0.5 | 平均每两天交易一笔 | "交易频次过高，可能 max_holding 太短或入场条件过松" |
| avg_holding_days < 2 | 持仓不到 2 天 | "持仓时间过短，疑似日内反弹陷阱" |
| win_rate < 30% | 三次错二次 | "胜率偏低，建议复核入场条件" |
| max_drawdown > 30% | 回撤巨大 | "回撤过深，建议加止损" |

dry-run 失败不阻断 build（只挂 warning），让用户自己决定是否 promote。

### §2.3 Iterate UI 智能模板

前端 `StrategiesPage` 的迭代 textarea 在打开时，如果当前策略的最近 dry-run 有 warnings，
默认填入：

```
当前策略问题: <warning1>; <warning2>
请改善: <用户编辑>
```

让用户聚焦在"改什么"而不是"复述背景"。

### §2.4 LLM SSE 流式输出

`/api/llm/chat/stream` 端点已留空，本 Sprint 实现：

- FastAPI `StreamingResponse` + `text/event-stream`
- 每个 chunk 形如 `data: {"type": "delta", "content": "..."}\n\n`
- 工具调用走单独 `data: {"type": "tool_call", "name": "...", "args": {...}}`
- 完成 `data: {"type": "done", "total_tokens": ...}`
- 前端 `ChatPage` 改用 EventSource 接，逐 chunk append `Markdown` 内容

### §2.5 多 provider

新增：

- `llm/provider/openai.py` —— gpt-4o-mini fallback，DeepSeek 失败时切换
- `llm/provider/qwen.py` —— 阿里通义千问 plus，境内备用
- `llm/provider/factory.py::get_provider_chain()` —— 按 cost/latency 排序的级联

`config.yaml` 加：

```yaml
llm:
  default_chain: ["deepseek", "qwen", "openai"]  # 失败逐级降级
```

## §3 任务拆解（约 2 周）

### W1 — DSL 扩展

- [ ] D1：`spec.py` 加 `Leg` / `Exit` / 兼容 normalizer + tests
- [ ] D2：`compiler.py` 重写 `next()` 支持多 leg + partial close
- [ ] D3：新 events `drawdown_from_avg_cost_pct` / `total_pnl_pct` / `nth_leg_filled`
- [ ] D4：兼容性 + 单测；老 DSL（dsl_1/2/3）继续可加载
- [ ] D5：builder system prompt 加 legs/exits 完整 example

### W2 — 质量门控 + provider

- [ ] D6：`llm/strategy/dryrun.py` + `BuildResult.warnings` 集成
- [ ] D7：前端 `StrategiesPage` warning 展示 + iterate 智能模板
- [ ] D8：SSE 流式 (`/chat/stream` + `EventSource`)
- [ ] D9：OpenAI / Qwen provider + factory 级联
- [ ] D10：E2E 用 dsl_2 原始描述跑一遍，验证 LLM 现在能输出含金字塔的多腿 DSL

## §4 兼容性 / 迁移

- 旧 DSL（仅 `entry`/`exit`）继续工作，schema validator 自动包装成单 leg
- 已 promote 的 dsl_1/2/3 在 lifespan 重建时若 schema 不兼容会 warn 跳过，不再注册
- 数据库 schema 不变；新字段全在 `dsl` JSON 里

## §5 完成定义

- [ ] 用户输入"跌 5% 加仓 2 成、再跌 5% 加 6 成、盈利 10% 卖半、再盈 5% 清仓"
      → LLM 产出含 3 entries + 3 exits 的 DSL
- [ ] dry-run 跑出合理交易频次（< 0.5 笔/天），promote 后回测胜率 > 50%
- [ ] DeepSeek 服务挂掉时自动降级到 Qwen，前端无感
- [ ] `/chat` 页流式渲染 markdown（不等整段返回）
- [ ] 新加单测覆盖率 80%+

## §6 风险

- **DSL 复杂化导致 LLM 写错率上升** → 缓解：dry-run 卡门 + retry 时把 dryrun 反馈喂回 LLM
- **partial close 在 T+1 规则下不能立即生效** → 缓解：`broker.paper.submit_order` 已支持部分卖出
- **多 provider 触发计费混乱** → 缓解：`pricing.py` 按 provider key 计费，`usage_today` 拆分展示
