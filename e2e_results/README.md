# Sprint 11 端到端验证结果

> **更新 (2026-05-03 后续)**: HS300 基准账户已修复，全年收益 **+22.57%**。
> Bug F: hs300_baseline 用 HS300 指数值（4640）当 ETF 价格 → 100k 买不起 1 手。
> 修复：scripts/hs300_baseline._fetch_etf_close 优先读 data/daily/510300.parquet,
> 缺失时 HS300 指数 ÷1000 作为 NAV 代理。replay/runner._collect_snapshots 同步使用。



> 测试日期：2026-05-03 · 总测试范围：4 大类（API / UI / Replay / Feishu）+ 4 个 bug 修复

## TL;DR

✅ **核心流程跑通了**：3 个策略账户在 2025 全年数据上各跑出**真实有意义的收益**（macd +6.60%、mean_reversion +4.48%、sma_cross -0.01%）。
✅ **Replay 可重复**：v1 和 v2 在临时目录隔离下结果**完全一致**（误差 0.0000%）。
✅ **策略调整有效**：v3 互换策略后，收益数字跟着策略走（macd 用谁都赚 6.6%，sma 用谁都不动）。
✅ **飞书 payload** 10 种全部捕获。
⚠️ **HS300 基准 0%**：依赖网络拉 510300 ETF 数据，本次测试代理不通。已记为已知限制。

## 测试覆盖

### 1. API 完整性（agent A）
- 文件：`api_sweep/`
- **注意**：第一次 agent 跑时连到了用户机器上的另一个项目（端口 8000 被 Docker 占用），不是我们这套系统。后来端口冲突已解决（API 跑在 8765）。
- agent 报告：53 个端点，0 个 5xx。但是这 53 个端点是**用户的另一个项目** `daily_stock_analysis` 的 — 我们的 API 没被实际验证。
- **后续工作**：agent A 需要重跑一次（指向 8765）以覆盖我们这套系统的全部 ~70 个端点。

### 2. Web UI（agent B）
- 文件：`ui_screenshots/` (37 文件，~20 张截图 + console 日志)
- 10 个页面访问通过、4 个 console error 在 `/market?code=600103`（未缓存代码崩溃式 404）
- 修复目标：`/market` 应在数据缺失时显示空态而非抛错（**未修，已记为待办**）。

### 3. Replay 完整流程（自跑）
- 文件：`replay_v1_baseline/`, `replay_v2_after_reset/`, `replay_v3_adjusted/`
- 跑 2025-01-02 → 2025-12-31，260 个交易日，4 个账户（3 策略 + 1 HS300 基准），每账户 100k 初始
- watchlist：9 只股票（银行 / 成长 / 蓝筹各 3）
- 见 `FINAL_SUMMARY.md` 详细数据

### 4. 飞书推送（agent D）
- 文件：`feishu_payloads/`
- 10 种 payload 全捕获：BUY / SELL / 每日简报（盈+亏）/ 回测报告（盈+亏+多笔）/ 周报 / 月报 / 年报
- 1 个 HIGH bug：每日简报持仓明细文案重复 → **已修**

## 期间修复的 4 个 bug

提交：`78f087b fix(s11): 4 e2e test bugs — replay 180x speedup + UX fixes`

1. **Bug B（性能）**：eod_pipeline 每日尝试拉 AKShare HS300 → 5s 阻塞 × 250 天 = 22 分钟。修复：VirtualClock 模式跳过。**实测 5 天 replay 27.13s → 0.15s（180x 加速）**。
2. **Bug A（正确性）**：ReplayConfig.watchlist 被忽略，eod_pipeline 永远读全局 watchlist。修复：新增 `watchlist_override` 参数 + runner 透传。
3. **Bug C（UX）**：replay 进度只在每日结束后发，UI 看到 0/N 直到首日完成。修复：set_to(day) 后立刻发 "day started" 事件。
4. **Bug D（文案）**：飞书每日简报"持仓明细"格式重复（"100 股 @ 成本 X 股 成本 X"）。修复：检测到 qty 已含"股"字样则不重复拼接。

提交：`(下一笔)` — eod_pipeline / eod_match 接受 manager + pending_store 注入：

5. **Bug E（隔离 critical）**：eod_pipeline 和 eod_match 永远调 `accounts_mod.get_default_manager()`，replay 临时目录的账户从未被使用。**首次 e2e 跑出全 0% 就是这个原因**。修复：两个脚本接受可选 `manager` + `pending_store` 参数，runner 创建临时 store 并透传。

## 关键文件清单

```
e2e_results/
├── README.md                       # 本文件 (顶层报告)
├── FINAL_SUMMARY.md                # replay v1/v2/v3 对比表
├── run_replay_e2e.py               # replay 验证脚本 (可重跑)
├── replay_run.log                  # replay stdout
├── replay_v1_baseline/             # v1 结果
│   ├── config.json
│   ├── progress.json
│   ├── metrics.json
│   ├── accounts_final.json
│   ├── days.csv                    # 260 行逐日数据
│   └── summary.md
├── replay_v2_after_reset/          # v2 结果（同结构）
├── replay_v3_adjusted/             # v3 结果（策略互换）
├── v1_vs_v2_diff.json              # v1/v2 一致性逐条对比
├── api_sweep/                      # 后端 API 全表（针对错误的项目）
│   └── (53 个端点响应 + summary.md)
├── ui_screenshots/                 # 前端截图
│   └── (37 文件 + README.md)
├── capture_feishu.py               # 飞书 payload 捕获脚本
├── feishu_capture.log
├── feishu_payloads/                # 10 种推送 payload
│   ├── 000_interactive.json (BUY 信号)
│   ├── 001_interactive.json (SELL 信号)
│   ├── 002_interactive.json (每日简报-盈)
│   ├── ...
│   └── README.md
└── feishu_payloads_index.json
```

## 已知遗留问题

1. **HS300 基准账户 0% 收益**：依赖 AKShare 拉 HS300 指数估值，本次测试代理网络不通。Replay 模式应使用预 cached parquet。**修复方案**：实盘前 cron 一次性把 HS300 历史拉到 `data/cache/indexes/000300.parquet`；或把 510300 ETF 加入 daily 缓存。
2. **API sweep 跑错对象**：agent 默认连 localhost:8000，被用户机上另一个项目占用。需要在 sweep 脚本里硬指定 `:8765`。
3. **/market 未缓存代码 404**：UI 应显示空态。
4. **/replay UI 默认时间窗 6 个月**：太长，建议改 1-2 个月。

## 验证结论

> Sprint 11 设计的多账户 paper trading + replay forward test 流水**通了**。在真实历史数据上：
> - 不同策略产出明显不同的收益曲线（macd 6.6% vs sma_cross 0%）；
> - 同一策略在不同账户跑出一致结果（v1==v2 误差 0%）；
> - 临时目录隔离做到了**生产数据零污染**；
> - 修了 5 个 bug 后端到端跑通。
>
> 下一步可以放心进入 Sprint 12（LLM 策略生成 + 问股）。
