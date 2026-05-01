# 模块梳理 ↔ 前端映射

逐个清点现有 Python 模块，列出它**已经能做的事**与**Web 上对应的呈现/交互**。

## 1. 数据层（`data/`）

| 后端能力 | 函数 | Web 上长什么样 |
|---------|------|----------------|
| 拉取股票列表 | `data.fetcher.fetch_stock_list()` | Market 页：搜索框背后的索引；Settings 里有"刷新股票列表"按钮 |
| 拉取单股日线 | `data.fetcher.fetch_daily(code, start, end)` | Market 详情页：日 K 线 + 成交量 |
| Parquet 存储 | `data.storage.*` | 不直接暴露；Settings 里展示"已缓存股票数 / 总磁盘占用" |
| 批量下载 | `data.pipeline.download_all_stocks` | Settings 里有"批量下载 watchlist"按钮 + 进度条 |

## 2. 策略库（`strategies/`）

| 后端能力 | 类 | Web 上长什么样 |
|---------|------|----------------|
| 双均线交叉 | `SmaCross(fast, slow, stake)` | 回测/网格搜索表单的策略下拉 + 参数输入 |
| 布林带均值回归 | `MeanReversion(period, devfactor, stake)` | 同上 |

> **设计要求**：策略元信息（参数名、默认值、合理区间）必须由后端通过 `GET /api/strategies` 暴露，
> 前端不能硬编码。这样未来加新策略只改后端注册表，UI 自动出新表单。

## 3. 回测引擎（`backtest/`）

| 后端能力 | 函数 | Web 上长什么样 |
|---------|------|----------------|
| 单股回测 | `cerebro.run` 包装 | Backtest 页：表单 → 进度 → 绩效卡片 + 资金曲线 + 交易明细表 |
| 组合回测 | `run_portfolio_backtest` | Backtest/Portfolio 标签页：multi-select watchlist + 等权/自定义权重 |
| 网格搜索 | `grid_search` | Backtest/Optimize 标签页：参数空间编辑器 → top-N 表格 |
| 绩效报告 | `PerformanceReport` | KPI 卡片：总收益/年化/最大回撤/夏普/胜率/交易次数 |
| 数据馈送 | `load_backtrader_data` | 不直接暴露 |

## 4. 风控（`risk/`）

| 后端能力 | 函数 / 类 | Web 上长什么样 |
|---------|----------|----------------|
| 黑名单 | `RiskRules.blacklist` | Risk 页：黑名单表（增删 + 原因） |
| 单股仓位上限 | `max_position_pct` | Risk 页：滑块 + 当前持仓占比可视化对比 |
| 日亏损熔断 | `daily_loss_limit_pct` | Risk 页：滑块 + 历史触发次数 |
| 信号过滤 | `filter_signals` | Signals 页与 Risk 页：拦截记录列表（rule + reason） |

> **设计要求**：风控规则的修改通过 `PATCH /api/risk/rules` 实现，后端写入 `config.yaml` 并 reload，
> 不直接暴露 yaml 文件路径。

## 5. 模拟账户（`broker/`）

| 后端能力 | 方法 | Web 上长什么样 |
|---------|------|----------------|
| 现金 / 净值 | `get_cash` / `get_portfolio_value` | Dashboard KPI + Account 页顶栏 |
| 持仓快照 | `get_positions(prices)` | Account 页持仓表 + 占比饼图 |
| 当日盈亏 | `get_daily_pnl_pct` | Dashboard / Account 顶栏数字（绿涨红跌） |
| 历史快照 | `list_snapshots(limit)` | Account 页**净值曲线**（折线图 + 区间选择器） |
| 成交流水 | `list_trades(limit)` | Account 页流水表（侧滑详情） |
| 提交订单 | `submit_order` | 不暴露 UI（自动由 daily_signal_scan 调用）；Account 页有"手动模拟买入"二次确认 |
| 当日快照 | `take_snapshot` | 不直接暴露；Settings 有"立即写快照"按钮 |

## 6. 信号扫描（`scripts/daily_signal_scan`）

| 后端能力 | 函数 | Web 上长什么样 |
|---------|------|----------------|
| 全 watchlist 扫描 | `_scan_all` | Signals 页"立即扫描"按钮 → 进度 → 信号列表 |
| 单股单策略扫描 | `_scan_one` | Market 详情页"在该股上跑当前所有策略"按钮 |
| 自动写入 broker | main 流程 | 信号详情 modal：显示对应的成交记录链接 |
| 风控过滤结果 | `filter_signals` | Signals 页区分"放行 / 拦截"两栏；点拦截看原因 |

## 7. 推送（`signals/feishu`）

| 后端能力 | 函数 | Web 上长什么样 |
|---------|------|----------------|
| 单条信号 | `send_feishu_signal` | Settings 有"测试推送"按钮 |
| 每日简报 | `send_daily_summary` | 同上 |
| 回测报告 | `send_backtest_report` | Backtest 页跑完后有"推送到飞书"按钮（默认开） |
| Webhook 解析 | `get_webhook_url` | Settings 显示"已配置 / 未配置"，但**永不显示完整 URL** |

## 8. 配置（`config/config.yaml` / `config/settings.py`）

| 后端能力 | 函数 | Web 上长什么样 |
|---------|------|----------------|
| 加载 yaml | `Settings.from_yaml` | Settings 页：分段表单（portfolio / broker / risk）+ "保存"按钮 |
| 环境变量 | `Settings.from_env` | Settings 页：环境变量只读列表（不允许 Web 改） |
| watchlist | `portfolio.watchlist` | Market 页：watchlist 管理（增删改 + 拖拽排序） |

## 9. 日报脚本（`scripts/account_report` / `scripts/daily_report`）

| 后端能力 | 入口 | Web 上长什么样 |
|---------|------|----------------|
| 账户简报 | `scripts.account_report.main` | Settings/Tasks 页有"立即跑"按钮 + 上次执行时间 |
| watchlist 行情简报 | `scripts.daily_report.main` | 同上 |

## 模块 → 页面 倒查表

| 页面 | 主要模块 |
|------|---------|
| Dashboard | broker + signals + scripts + 全部 KPI 聚合 |
| Market | data + config（watchlist） |
| Backtest | backtest + strategies + signals/feishu |
| Signals | scripts.daily_signal_scan + risk + broker（成交联动） |
| Account | broker（核心） |
| Risk | risk + broker（用真实持仓做可视化对比） |
| Settings | config.settings + signals/feishu + scripts |

## 后端代码与 Web 的边界

### 不重复实现的：

- 业务逻辑（回测、风控、broker） —— FastAPI 路由仅做参数校验 + 调用现有函数
- 数据访问 —— 直接复用 `data.fetcher` / `broker.PaperBroker`
- 配置加载 —— 复用 `config.settings.get_settings()`

### Web 层新增的：

- **任务编排**：`api/tasks.py` 维护后台任务表（id → status / result）
- **聚合查询**：dashboard 一次性返回多模块数据，避免前端发 5 个请求
- **缓存**：股票列表这种半静态数据，FastAPI 用 `lru_cache` 兜底
- **SSE 事件流**：在 daily_signal_scan 主流程的关键步骤 emit 事件，前端实时看到进度

## 暂不接入的模块

- **`broker/protocol.py` 真实券商实现** —— 当前没有；Web 留好"账户类型: PaperBroker"标识，未来加 Real 时切换器自然出现
- **`broker/`** 的多账户 —— 单账户单 SQLite；多账户切换不在第一版
