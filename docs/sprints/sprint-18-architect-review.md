# Sprint 18 Architect Review

> 由 architect agent 对 [sprint-18-ashare-trader-data.md](./sprint-18-ashare-trader-data.md) 进行的独立评审。

## ✅ What's Strong

- **Right strategic framing**: 系统不追求 alpha 自动化，定位"决策辅助"
- **Cache-first principle**: 复用现有 `data/cache.py` JSONCache 模式，不重新发明轮子
- **Parquet daily-snapshot pattern**: 与 `data/daily/{code}.parquet` 一致
- **Slippage as directional bias**: `uniform(0, 1)` 不是 `uniform(-1, 1)` — 抓住了 "买总比 mid 贵" 的现实
- **DSL "只加字段不改名"**: 向后兼容立场正确

---

## ⚠️ Concerns

### CRITICAL

**C1. PaperBroker fee 模型迁移没考虑**
- 现 `trades` 表只有合并的 `commission` 字段（broker/paper.py:88-92）
- 加 `stamp_tax` + `transfer_fee` 需要：
  - schema 迁移：分列存储（精确 PnL）vs 合并（简单）
  - 历史 daily_snapshots 是旧 fee 模型，所有 sharpe/return 不可比
- **缺**：`fee_model_version` 列标记数据世代

**C2. P0-6 walk-forward 必须晚于 P0-4 fee/slippage**
- 当前 doc 标注两者独立，可并行 → **错**
- walk-forward 的价值是 trustworthy out-of-sample sharpe；如果 broker 不真实，walk-forward 只是把过拟合从"参数"转移到"broker 模型"
- **正确顺序**：P0-4 → P0-6（不可并行）

### HIGH

**H1. EasyTrader 没有 CI/test 故事**
- EasyTrader 走 Win32 UI 自动化，**Linux Docker 跑不起来**
- 同花顺客户端自动更新会破坏 selector → 静默失停下单
- 缺：单测协议（`BrokerProtocol` mock）、月度 smoke checklist、live-vs-paper diff 日报
- 缺：心跳/health-check 检测 client 失活

**H2. `BrokerBase` 不存在**
- doc 里 `class EasyTraderBroker(BrokerBase)` 暗示有抽象基类
- 实际 `broker/paper.py` 是具体类，没有 `Protocol` 或 ABC
- 提取 `BrokerProtocol` 是非 trivial 重构，影响 `replay/` `api/routers/` `signals/store.py` 多处
- **缺时间预估**：+1 天

**H3. T+1 lock 在实盘下含义不明**
- `release_t1_locks()` 是 PaperBroker 内部状态机，实盘 T+1 由交易所强制
- LIVE-001 是从真实账户读持仓（慢、脆弱）还是 fire-and-forget（状态漂移）？必须二选一

**H4. DSL whitelist 扩展比看起来大**
- `factor_score` `main_fund_inflow_pct` `stock_in_hot_concept` 是 **point-in-time daily lookups**，不是 OHLCV 序列推导
- `evaluator._compute_indicator_cache` 假设所有指标从 `df` 算 → 新指标需要 **第二个 LookupContext**
- 不是 whitelist append，是深度重构。+1.5 天

**H5. Walk-forward 太简化**
- 缺 **embargo/purge**：DSL 含 `n_day_high(60)` 时训练数据会泄漏到测试
  → 加 `embargo_days >= max_lookback`
- 缺 **anchored vs rolling 模式选择**
- "≥ 0.5 OOS/IS Sharpe ratio" 阈值没引用 → 删除或加文献依据

### MEDIUM

**M1. akshare 时间预估不足**
- akshare 字段名/列名版本间变化（stock_zt_pool_em 列在 2024-2025 改过 2 次）
- 没限频 retry 逻辑
- 没列出 fallback 数据源
- **再估**：P0-1 = 2.5d / P0-2 = 3d / P0-3 = 2d → P0 总 8d → **10-11d**

**M2. 知名席位 YAML 是运营债务**
- 50 个席位需要持续维护（券商改名/游资换券商）
- 缺 SOP：季度 review issue 模板 / 社区维护源（Tushare）

**M3. 缓存 TTL 语义错误**
- "当日 17:00 后视为定稿" — 现有 JSONCache 是固定 ttl_seconds
- 需要不同 cache key（`f"{date}_intraday"` vs `f"{date}_final"`）而非 TTL

**M4. Web UI 工时没估**
- 每个新数据 tab = 0.5-1 天 FE
- P0 缺 ~3 FE 天

### LOW

- L1. money 用 float（已有问题，未来需 Decimal）
- L2. 缺 logging/observability（cron 失败要走飞书告警）

---

## 🔧 Concrete Suggestions

1. **重排 P0**：先做 P0-4/5/6（fee/ST/walk-forward）= 4-5 天，再并行 P0-1/2/3 数据接入。理由：先建立 trustworthy baseline 再加新数据。

2. **`BrokerProtocol` 在 P0-4 引入**（不是 P1-4）。用 `typing.Protocol`。便宜做，让 P1-4 只关心 EasyTrader 本身。

3. **Schema-version broker**：
   ```sql
   ALTER TABLE trades ADD COLUMN fee_model_version INTEGER NOT NULL DEFAULT 1;
   ALTER TABLE daily_snapshots ADD COLUMN fee_model_version INTEGER NOT NULL DEFAULT 1;
   ```
   新单 = v2，报告按版本筛选。

4. **DSL 扩展拆到 Sprint 18.5**：P1-1/P1-2 数据 ingestion 在 Sprint 18 做，DSL 集成到 evaluator/compiler 留 follow-up。

5. **更新 walk_forward_test 签名**：
   ```python
   def walk_forward_test(
       dsl, code, *,
       train_months: int = 12,
       test_months: int = 3,
       step_months: int = 3,
       embargo_days: int = 5,           # NEW: purge gap
       mode: Literal["rolling", "anchored"] = "rolling",
   ) -> WalkForwardReport
   ```

6. **加 P0-7：baseline snapshot**
   - 改 fee 前：snapshot 全部策略到 `docs/baselines/sprint-17-final.json`
   - 改 fee 后：snapshot 到 `sprint-18-realistic.json`
   - 差值就是"真实成本"

7. **EasyTrader CI plan**：
   - `tests/integration/test_easytrader_contract.py` 用 fake 同花顺 client mock
   - `make smoke-live` 需要 env `LIVE_BROKER=1`，月度手动跑

---

## ❓ Open Questions for User

1. **LIVE-001 实盘账户**：read-only-execute（系统建议+你点）还是 auto-execute？
   - dry_run=true 暗示前者，"单笔 ≤ 5000" 暗示后者
   - 必须二选一，会显著影响架构

2. **Walk-forward 替换还是补充 grid search？**
   - WF 比单段回测慢 5-10x
   - 要么网格大幅缩减，要么 WF 成为 bottleneck

3. **P1-1 因子数据源**：PE/PB/ROE 需要财务数据
   - akshare 财务接口慢且不全
   - 接受季度更新的 stale 数据，还是上 Tushare 付费？

4. **知名席位告警**的误报容忍度？
   - "章盟主买入 600506" 每天发 → 疲劳很快
   - 加规则：仅在 (席位匹配 AND watchlist) OR (席位匹配 AND concept_rank ≤ 5) 时推送

5. **out-of-scope 缺项**：减持公告 / 限售解禁 / 财报雷 — A 股散户更关注的，故意排除？比集合竞价（P1-3）影响更大

---

## Bottom Line

文档**方向对，工时乐观**。P0 实际 10-12 天而非 8。两个最大未处理风险：
- Walk-forward 无 purge 比无 walk-forward 还差
- EasyTrader 无可持续的测试/健康检查方案

**修订要点**：
- 重排序：P0-4/5/6 优先于 P0-1/2/3
- BrokerProtocol 提前
- fee 模型版本化
- DSL 扩展拆到 Sprint 18.5
- 加 baseline snapshot 任务
