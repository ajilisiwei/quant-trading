# Sprint 17 — 信号订阅（标的 × 策略 配置化）

> **目标**：把"自选列表 × 所有 promoted 策略"的笛卡尔积扫描，改为**用户配置的订阅关系**（哪只标的应用哪些策略才进扫描），降低无效信号噪音、控制规模。

---

## 0. 现状

### EOD 扫描（`scripts/daily_signal_scan.py`，每日 17:30）

```
candidates = 自选列表 × (REGISTERED_STRATEGIES + promoted DSL)
            ≈ 100 × (5 + 5) = 1000 次评估
```

### Intraday 扫描（`scripts/intraday_signal_scan.py`，9:30–11:30 + 13:00–15:00 每 5 分钟）

```
candidates = 自选列表 × promoted DSL
            ≈ 100 × 5 ≈ 500 次评估 / 5 分钟
            ≈ 24000 次 / 交易日
```

### 问题

1. **量大且都无差别**：每只自选股票都跑全部策略，但其实并不是每只都适合每个策略
2. **信号噪音**：很多触发命中但根本不是用户关心的标的-策略组合，被风控拦截或人工忽略
3. **无法精细化**：想给某只股票指定特定策略 + 特定参数，目前只能改源码或晋升新策略

---

## 1. 方案设计

### 1.1 核心数据模型

新增独立表 `signal_subscription`（不挂在 `watchlist.db` 内，避免污染自选维度）：

```sql
-- data/signal_subscription.db
CREATE TABLE signal_subscription (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  code            TEXT    NOT NULL,                 -- 6 位股票代码
  strategy_id     TEXT    NOT NULL,                 -- 'sma_cross' / 'macd' / 'dsl_42'
  kind            TEXT    NOT NULL DEFAULT 'both',  -- 'eod' | 'intraday' | 'both'
  enabled         INTEGER NOT NULL DEFAULT 1,
  params_override TEXT,                             -- JSON：覆盖策略默认参数；NULL = 用默认
  note            TEXT,                             -- 备注（可选）
  last_triggered_at TEXT,                           -- 最近一次扫描触发时间（统计用）
  trigger_count_30d INTEGER NOT NULL DEFAULT 0,     -- 近 30 天触发次数（统计用）
  created_at      TEXT    NOT NULL,
  updated_at      TEXT    NOT NULL,
  UNIQUE(code, strategy_id, kind)
);
CREATE INDEX idx_subs_kind_enabled ON signal_subscription(kind, enabled);
CREATE INDEX idx_subs_code ON signal_subscription(code);
```

> `kind='both'` 是一个便捷值；scanner 在查询时过滤 `kind IN ('both', 'eod')` / `kind IN ('both', 'intraday')`。

### 1.2 默认行为（向后兼容）

- **空表 fallback**：如果 `signal_subscription` 一条订阅都没有 → scanner 走老逻辑（自选 × 全部策略）
- **有任何订阅**：scanner 严格只扫订阅表里 `enabled=1` 且 `kind` 匹配的 (code, strategy_id) 对
- **不混合**：避免"有些 code 走订阅，有些 code 走全量"的难解释模式

> 这样初次升级**零迁移**：现有用户不感知；想精细化的人去 UI 里勾就行。

### 1.3 Scanner 改造

抽一个共用 helper：

```python
# scripts/_scan_targets.py
def resolve_scan_targets(kind: Literal["eod", "intraday"]) -> list[ScanTarget]:
    """返回 [(code, name, [strategies_to_run]), ...].

    决策：
    - 订阅表非空 → 严格订阅模式
    - 订阅表为空 → fallback: 自选列表 × 默认策略集
    """
    ...
```

`daily_signal_scan.py` 和 `intraday_signal_scan.py` 都改成：

```python
targets = resolve_scan_targets(kind="eod")  # 或 "intraday"
for t in targets:
    scan_one_stock(t.code, t.name, strategies=t.strategies, ...)
```

### 1.4 API 设计

挂在 `api/routers/signals.py` 下：

| Method | Path | 说明 |
|---|---|---|
| GET | `/api/signals/subscriptions` | 列表，支持 `?kind=&code=&strategy_id=&enabled=` 过滤 |
| GET | `/api/signals/subscriptions/matrix` | 矩阵视图：返回 `{codes, strategies, cells: {code → strategy_id → {enabled, kind, id}}}` |
| POST | `/api/signals/subscriptions` | 单条创建 `{code, strategy_id, kind, enabled?, params_override?, note?}` |
| PUT | `/api/signals/subscriptions/{id}` | 修改：enabled / note / params_override |
| DELETE | `/api/signals/subscriptions/{id}` | 删除 |
| POST | `/api/signals/subscriptions/bulk` | 批量：`{operations: [{op:'upsert'\|'delete', code, strategy_id, kind, enabled, ...}]}` |
| POST | `/api/signals/subscriptions/import-defaults` | 一键将"自选 × 当前所有 promoted 策略"写入订阅表（迁移辅助） |

### 1.5 前端 UI

新增页面 `/signals/subscriptions`（在「信号」页加一个 tab：扫描订阅）。

**核心视图：矩阵勾选**

```
            sma_cross  macd  mean_reversion  dsl_42  dsl_55
600506 统一    [✓]      [ ]      [ ]          [✓]    [ ]
600519 茅台   [✓]      [✓]      [✓]          [ ]    [ ]
000001 平安    [✓]      [✓]      [ ]          [ ]    [✓]
...
                                                            
[全部 EOD] [全部 Intraday] [全选] [反选] [一键导入默认 →]
```

**辅助视图**：

- **按策略**：选某策略 → 列出所有勾选的 codes，可批量增删
- **按标的**：选某 code → 列出所有勾选的策略，可批量增删
- **统计视图**（v2）：按"近 30 天触发次数"降序，识别"在订阅但从不触发"的死订阅

**入口**：

- 「信号」页 → 「扫描订阅」tab
- 「策略」页详情侧栏 → "应用到这些标的"快捷入口
- 「行情」页自选行 hover → "订阅扫描"按钮

### 1.6 风控/调度协同

- 每条订阅有独立 `params_override`，可让同一策略跑两套不同参数（比如 sma_cross 5/20 给短线，10/30 给长线）
- `signals.db` 写入时 `strategy` 字段保留 `strategy_id`（不带 `params_override` hash），订阅表的 `id` 写到 `strategy_run_id` 列方便回查
- 风控规则不变（`config/risk.yaml`），订阅只决定"哪些 (code, strategy) 对进入扫描"

---

## 2. 工作量拆解

| 步骤 | 文件 | 估时 |
|---|---|---|
| 1. 新建 `data/signal_subscription_store.py` + 迁移 | new | 0.5 天 |
| 2. 改 EOD/Intraday scanner（resolve_scan_targets） | scripts/* | 0.5 天 |
| 3. 后端 API（GET/POST/PUT/DELETE/bulk/matrix/import-defaults） | api/routers/signals.py | 0.5 天 |
| 4. 前端订阅页面（矩阵 + 按策略/按标的视图） | web/components/pages/SubscriptionsPage.tsx | 1 天 |
| 5. 单测：store / API / scanner fallback / 严格模式 | tests/unit | 0.5 天 |
| 6. 文档：part-of-deployment + roadmap | docs/sprints/sprint-16-deployment.md | 0.2 天 |
| 合计 |  | ~3.2 天 |

---

## 3. 待你拍板的几个决策点

| # | 决策点 | 选项 A | 选项 B | 推荐 |
|---|---|---|---|---|
| Q1 | 默认行为 | 空表 fallback 全量（**默认零感知**） | 强制要求订阅，不订阅就不扫 | **A** |
| Q2 | `kind` 维度 | `eod`/`intraday`/`both` 三态 | 拆成两条订阅 | A（少行数、少 UI 操作） |
| Q3 | `params_override` | v1 就支持（同策略多参数） | v2 再加，v1 仅 enabled 开关 | B（先简单，看需求再扩） |
| Q4 | 矩阵 UI 主入口位置 | 「信号」页 tab | 独立顶级菜单 `/subscriptions` | A（信号关联强） |
| Q5 | 是否提供"一键导入"按钮 | 是（把当前自选 × 全 promoted 写入订阅，让用户在此基础上去掉不要的） | 否（让用户从 0 勾） | A（减少冷启动门槛） |
| Q6 | 订阅表是否独立 .db | 独立 `signal_subscription.db` | 合并到 `data/llm.db` 或 `signals.db` | A（边界清晰，备份独立） |

---

## 4. 我的默认计划

如果你直接说"按你写的来"，我会按以下默认实现：

- **A1** 空表 fallback（向后兼容）
- **A2** kind 三态
- **B3** v1 仅 enabled，不做 params_override
- **A4** 「信号」页 tab
- **A5** 提供"一键导入默认"
- **A6** 独立 .db
- 单元测试 + 集成测试覆盖 `resolve_scan_targets` 严格/fallback 两路径

---

## 5. 不在本 sprint 范围

- backtrader 静态策略的分钟级 feed 适配（依旧 EOD-only）
- 订阅"按板块/概念"批量绑定（v3）
- 订阅版本化 / 审计日志
- 推送通道分流（不同订阅推不同频道）
