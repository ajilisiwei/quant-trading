# Sprint 15 — 系统功能完善 + 可用性 / 价值验证

> 起：2026-05-04 · 周期：2-3 周
>
> 不再追加大块新模块，**专注做厚已交付功能、跑真实场景验证「系统是否真的有用」**。
> 多租户改造（原 Sprint 14）押后；本 Sprint 优先级 = 价值证明 > 功能数量。

---

## §0 已修（本 Sprint 启动前的小整理）

- ✅ 顶栏 **刷新** 按钮：之前是死按钮 → 现在 `queryClient.invalidateQueries()` + 进度图标转动 + ⌘+Shift+L 快捷键
- ✅ 顶栏 **搜索框**：扩展 CommandPalette，支持按代码 / 名称搜股票（watchlist + cached），命中跳 `/market?code=xxx`
- ✅ 顶栏 **通知中心**：新增 `NotificationsPopover`，拉今日扫描信号 + LLM 预算告警，点击跳对应页

---

## §1 五条主线（按优先级）

### M1. AI 策略实战验证（优先级最高，2 ~ 3 天）

**为什么先做这个**：Sprint 12-13 投入了大量精力在 LLM 策略生成上，但只在 600506 单只跑过；
真实价值是「能否用自然语言写出比内置策略更赚钱的东西」—— 必须有数据证明。

具体动作：

1. **AI 策略 vs 内置策略全表对比**
   - 选择 5 个典型自然语言描述（趋势跟踪 / 均值回归 / 突破 / 分批加仓 / RSI 反弹）
   - 各跑一遍 build → promote
   - 用 `/api/backtest/sweep` 在全 watchlist 上跑 2025-2026 段
   - 输出对比表：年化 / 最大回撤 / Sharpe / 胜率 / vs 5 个内置策略基准
   - **artifacts**: `e2e_results/sprint15/ai_vs_builtin_sweep.md`
2. **Replay 全流程验证**
   - 把 5 个 AI 策略 + 4 个默认账户混合起来跑 16 个月 replay
   - 验证 `_signals_for_dsl` 在 watchlist 多只股票上 stable
   - 输出 `replay_v15_ai_strategies/`：days.csv + summary.md
3. **bug 修复 buffer**
   - 上面跑过程中肯定会暴露问题（指标计算 / 边界）—— 留 1 天修

DoD：

- ≥ 3 个 AI 策略在真实数据上跑出**正向 alpha**（vs HS300 + vs 同类内置）
- replay 能跑通完整 16 个月 + 多账户 + 多策略，无崩溃

---

### M2. 信号 / 回放可视化补强（2 天）

当前痛点：成交流水 / 信号列表是纯表格，**点不到 K 线**，复盘体验差。

具体动作：

1. **成交流水 → 跳 K 线**
   - `/account` Trades tab、`/backtest` 单股 Trades、`/replay` 详情：每行 ``code` 列加 StockLink，hover 显示 K 线缩略图
2. **信号 → 跳 K 线 + 高亮触发日**
   - `/signals/today` `/signals/history`：点 code 跳 `/market?code=xxx&highlight=2026-04-23`
   - K 线图加竖线 marker + 信号 emoji（▲BUY / ▼SELL）
3. **净值曲线导出 CSV**
   - `/dashboard` `/account` `/replay` 的曲线右上角加 ⤓ 按钮
   - 客户端组装 CSV blob 下载，命名 `equity_<account>_<date>.csv`
4. **多账户净值对比图加图例右键**
   - 切换账户显示 / 隐藏，本地 localStorage 记忆

DoD：

- 任何成交 / 信号都能 1 click 看 K 线 + 标记
- 曲线能导出 CSV 给 Excel 复盘

---

### M3. AI 问股工具增强（2 天）

当前 10 个工具偏数据查询，缺**「分析 / 对比」类**工具。LLM 经常因为缺 tool 退化成
凭训练数据回答（→ 数字幻觉）。

新加 5 个工具：

| 工具 | 描述 | 实现 |
|------|------|------|
| `compare_stocks` | 对比 N 只股票（同一区间 return / vol / max_dd） | 走 backtest pipeline 计算 |
| `get_sector_overview` | 行业近 30 天表现 + 龙头 | watchlist sector 聚合 |
| `query_ic_history` | 因子 IC 时序，回答「这个因子最近还灵不灵」 | research/ic_monitor 已有 |
| `get_correlation` | 两只股票的 N 天相关性 + beta | 走 daily 合并 |
| `replay_strategy` | 直接对话里跑一段 mini-backtest 给结论 | bridge 到 backtest API |

system prompt v4 更新：每个工具加 1 句「何时该调」+ 鼓励 LLM 在不确定时**追加调用** 而不是猜。

DoD：

- 3 个典型对话问题（"600519 vs 招行哪个回撤更小"、"白酒板块最近怎么样"、"增加 sma_cross 这只股 3 个月回测"）能正确触发 ≥ 2 个工具调用并给出数字带 [来源]

---

### M4. 风控规则细化（1 ~ 2 天）

当前 4 条（仓位 / 日亏 / 行业 / 日交易笔数）够基本，但缺**实战必备**：

1. **大盘止损**：HS300 当日 < -2% 时拒新 BUY（防系统性风险）
2. **持仓相关性熔断**：组合内任意两只股 60 天相关 > 0.8 时禁止再买高相关品种
3. **流动性过滤**：单只股 5 日均成交额 < N 万元（默认 3000 万）拒 BUY（防流动性陷阱）
4. **首仓最小金额**：避免触发卖手续费亏损（< 5000 元的 BUY 拒绝）
5. **风控规则历史**：每条规则的 hit 计数 + 拦截统计，`/risk` 页面显示

后端：`risk/checker.py` 加 5 个新 check，`risk_rules` 表 schema 扩展（已是 SQLite，先加列）。
前端：`/risk` 页 `规则` tab 加新滑块 + 拦截统计列表。

DoD：

- 5 条新规则可启用 / 关闭 + 阈值可调
- 拦截记录页能看到「过去一周拦截 X 次，平均原因 Y」

---

### M5. 报告 / 飞书推送美化（1 天）

当前 飞书简报是纯文本块。加视觉锚点：

1. **每日简报**：加「今日持仓占比」mini bar (用 unicode `█▌▎` 拼)
2. **周报 / 月报**：飞书 interactive card 加封面图（持仓占比饼图 PNG，本地 matplotlib 生成 → 飞书图片上传 API → embed）
3. **回测报告**：净值曲线 PNG 嵌入

ASCII alternative（不引图）：用 `▁▂▃▄▅▆▇█` 拼净值曲线，30 字内表达走势趋势。

DoD：

- 飞书每日简报里能直观看出仓位结构
- 周报 / 回测报告嵌入图片（或 ASCII 替代）

---

## §2 任务排期（10 天）

| 日 | 任务 |
|----|------|
| D1 | M1.1 写 5 个 AI 策略 + 全表 sweep + 对比表 |
| D2 | M1.2 16 个月 replay 多账户 + bug 修 |
| D3 | M1.3 buffer + e2e_results 文档 |
| D4 | M2.1 + M2.2 成交 / 信号点击跳 K 线 + marker |
| D5 | M2.3 + M2.4 CSV 导出 + 图例切换 |
| D6 | M3.1 实现 5 个新 LLM 工具 + system prompt v4 |
| D7 | M3.2 真实对话场景验证 |
| D8 | M4.1 5 条新风控规则后端 |
| D9 | M4.2 + M5 风控 UI + 飞书美化 |
| D10 | 全栈联调 + 提交 |

---

## §3 不做（明确 Out of Scope）

- 多租户 / 登录系统 → 留 Sprint 16+
- LLM 流式输出 (SSE) → 留 Sprint 16+
- 移动端适配 → 不做
- 实时行情接入 → 不做（继续用日线）
- 邮件 / 短信通知 → 不做（飞书够了）

---

## §4 交付清单

- 代码：5 条主线对应 5 ~ 7 个 PR-sized commit
- 数据：`e2e_results/sprint15/`
   - `ai_vs_builtin_sweep.md`
   - `ai_strategies_replay_16mo.md`
   - 各项原始 JSON / CSV
- 文档更新：
   - `docs/web/pages/*.md` 加新交互（CSV 导出、点击跳 K 线）
   - `docs/roadmap.md` 阶段七勾选 ✅
- 测试：覆盖率 ≥ 80% 不降

---

## §5 价值证明（用于回顾）

Sprint 15 跑完后**回答以下问题**（写到结尾的 retrospective）：

1. AI 策略真的比内置策略好吗？好多少？哪个场景下好？
2. 系统现在每天能让用户**省多少时间**？（vs 自己手动看 K 线 / 算分 / 写策略）
3. 数据成本：1 个用户跑一年，需要多少 LLM 费、多少存储、多少算力？
4. 下一步 Sprint 16 应该补什么 —— 数据驱动决策

如果回答模糊 = Sprint 15 没成功，需要补做。
