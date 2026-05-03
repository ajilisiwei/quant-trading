# A 股量化交易系统 — 项目进度

> 项目路径: /Users/daiweiwei/workbench/ai/quant-trading
> 更新时间: 2026-05-05

## 总览

- ✅ 已完成
- 🔄 进行中
- ❌ 未开始 / 暂停

---

## 阶段一：基础设施 ✅

| 任务 | 状态 | 文件 | 说明 |
|------|:----:|------|------|
| 项目初始化 | ✅ | `.gitignore`, `README.md` | Git 仓库 + 目录结构 |
| 开源项目调研 | ✅ | `docs/reference-projects.md` | vnpy/QUANTAXIS/AKShare 等参考 |
| 配置管理 | ✅ | `config/settings.py` | dataclass + YAML + 环境变量 |

## 阶段二：数据层 ✅

| 任务 | 状态 | 文件 | 说明 |
|------|:----:|------|------|
| 股票列表获取 | ✅ | `data/fetcher.py` | 5512 只 A 股，AKShare 新浪数据源 |
| 日线行情获取 | ✅ | `data/fetcher.py` | 前复权日线，新浪数据源（兼容 Clash TUN） |
| 本地存储 | ✅ | `data/storage.py` | Parquet 格式，按股票代码分文件 |
| 批量下载 | ✅ | `data/pipeline.py` | 支持已有数据跳过（单线程，mini_racer 限制） |
| 行业分类数据 | ❌ | — | 东财接口被 Clash TUN 拦截，待换数据源 |

## 阶段三：回测引擎 ✅

| 任务 | 状态 | 文件 | 说明 |
|------|:----:|------|------|
| Backtrader 数据馈送 | ✅ | `backtest/feed.py` | 自动下载 + 本地缓存 + PandasData 适配 |
| 绩效分析 | ✅ | `backtest/metrics.py` | 夏普/回撤/胜率/年化收益/持仓天数 |
| 双均线策略 | ✅ | `strategies/sma_cross.py` | 金叉买/死叉卖，A 股仅做多 |
| 布林带均值回归策略 | ✅ | `strategies/mean_reversion.py` | 触及下轨买/回到中轨卖 |
| 回测演示 | ✅ | `examples/run_backtest.py` | `python -m examples.run_backtest` 一键运行 |

## 阶段四：策略扩展 🔄

| 任务 | 状态 | 文件 | 说明 |
|------|:----:|------|------|
| 组合回测（多股票同时运行） | ✅ | `backtest/portfolio.py` | 资金分桶 + 加权汇总 + 飞书推送 |
| 参数优化（网格搜索） | ✅ | `backtest/optimizer.py` | 笛卡尔积穷举 + 多指标排序 |
| RSI 超买超卖策略 | ❌ | | |
| 趋势跟踪策略（唐奇安通道） | ❌ | | |
| 多因子选股（PE/PB/ROE + 动量） | ❌ | | |

## 阶段五：信号推送 ✅

| 任务 | 状态 | 文件 | 说明 |
|------|:----:|------|------|
| 飞书 Bot 通知 | ✅ | `signals/feishu.py` | 交易信号卡片推送（BUY/SELL/HOLD） |
| 每日收盘简报 | ✅ | `scripts/daily_report.py` | 定时任务入口，支持 cron 调度 |
| 回测报告推送 | ✅ | `signals/feishu.py` | 回测完成后自动推送到飞书 |
| 回测 → 飞书集成 | ✅ | `examples/run_backtest.py` | 回测结束后自动调用 `send_backtest_report` |
| 每日信号扫描 | ✅ | `scripts/daily_signal_scan.py` | watchlist × 所有策略扫描当日信号并推送 |
| 测试覆盖率 ≥ 80% | ✅ | `tests/` | 139 个单测，整体 85% / 核心模块 ≥ 90% |
| 环境变量集中管理 | ✅ | `.env.example` | 所有 `QT_*` 变量集中说明 |

## 阶段六：实时数据 + 交易 🔄

| 任务 | 状态 | 文件 | 说明 |
|------|:----:|------|------|
| 风控模块 | ✅ | `risk/checker.py` | 黑名单 / 单股仓位上限 / 日亏损熔断 |
| 模拟券商账户 | ✅ | `broker/paper.py` | SQLite 持久化；信号 → 风控 → 模拟成交 → 飞书简报 |
| 账户每日简报 | ✅ | `scripts/account_report.py` | 独立的账户净值/持仓/日内盈亏推送 |
| 同花顺实时行情接入 | ❌ | | macOS 客户端无公开 API；可考虑 iFinD / TuShare |
| 分钟线/实时 tick 数据 | ❌ | | |
| 自动下单（券商正式 API） | ❌ | | EasyTrader/QMT 仅 Windows；macOS 走券商 REST API |
| 半自动交易（信号确认 → 人工下单） | ❌ | | 先用飞书通知，人工决策 |

## 阶段七：进阶 ❌

| 任务 | 状态 | 说明 |
|------|:----:|------|
| 因子研究 + 因子库 | ❌ | Alpha 因子工程 |
| 机器学习选股（XGBoost/LightGBM） | ❌ | |
| 回测过拟合检测 | ❌ | Walk-Forward 分析 |
| Web 管理界面 | ✅ | Sprint 0–10 已完成（Next.js + FastAPI）|

## 阶段八：AI 策略生态完善 🔄

> Sprint 12 上线后发现 LLM 经常把多腿仓位管理（金字塔加仓 / 分批止盈）简化为最小 DSL，
> 导致跑出来的策略与用户自然语言描述不符。详见 `docs/sprints/sprint-13-plan.md`。

| 任务 | 状态 | 说明 |
|------|:----:|------|
| DSL 扩展 — partial_close（卖半仓） | ❌ | 表达「盈利 10% 卖半仓、再盈 5% 清仓」 |
| DSL 扩展 — pyramid_add（金字塔加仓） | ❌ | 表达「跌 5% 加仓 2 成，再跌 5% 加 6 成」 |
| DSL 扩展 — total_pnl_reached event | ❌ | 持仓累计盈亏触发器（vs entry-price-only）|
| Build 后 dry-run + 异常告警 | ❌ | promote 前自动跑历史，胜率 / 交易频次异常弹 warning |
| Iterate UI 智能模板 | ❌ | 输入框默认带 dry-run 发现的问题 + 修改建议 |
| LLM 流式输出（SSE） | ❌ | `/api/llm/chat/stream` 已留位 |
| LLM 多 provider（OpenAI / Qwen 备份） | ❌ | 当前仅 DeepSeek + Mock |
| LLM 工具结果数字脱敏（多租户准备） | ❌ | tool 出参里的账户余额 / 持仓数对 LLM 上下文做脱敏 |

---

## 技术栈

| 层级 | 方案 |
|------|------|
| 语言 | Python 3.11 |
| 数据源 | AKShare（新浪 → 主，东方财富 → 备）|
| 回测 | Backtrader |
| 存储 | Parquet（原型）|
| 通知 | 飞书 Bot |
| 实盘 | 同花顺客户端（EasyTrader / xtquant）|
| 运行 | macOS（本地）|
