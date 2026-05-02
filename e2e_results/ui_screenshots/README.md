# Web UI Smoke Test - 2026-05-02

测试环境：Next.js dev @ http://localhost:3000，FastAPI @ http://localhost:8765
浏览器视口：1440 x 900（playwright-cli chromium 默认）
认证：localStorage `qt:api_token` = `mytoken`（来自环境变量 `QT_API_TOKEN`）

> 说明：`data/.api_token` 文件中存储的 token (`caf159a3...`) 已**失效**，
> 当前后端启动时使用的是环境变量 `QT_API_TOKEN=mytoken`。建议把任务说明
> 中"读 `data/.api_token`"改成同时检查 `.env`，或调用方负责保持二者同步。

## 页面状态汇总

| 页面 | URL | 状态 | 控制台错误 | 备注 |
|------|-----|------|------------|------|
| 控制台 | /dashboard | ✓ rendered | 0 | KPI / 多账户 / pending / EOD 摘要均渲染；EOD 摘要显示"尚无快照数据"（预期，EOD pipeline 未运行）|
| 账户管理 | /accounts | ✓ rendered | 0 | 4 个账户卡片正常；"新建账户"对话框打开关闭无误；点击账户行进入详情 |
| 行情 | /market | ✓ rendered | 0 | watchlist / cached / K线 三 tab 渲染；带 `?code=600103` 时**有错误**，见下 |
| 研究 | /research | ✓ rendered | 0 | 评分扫描运行成功；策略手册 11 条 playbook，bull_trend 详情可展开；IC 监控 tab 存在 |
| 回测 | /backtest | ✓ rendered | 0 | 单股 / 组合 / 网格搜索 / 全表扫描 4 tab；600519 单股回测启动正常 |
| 信号 | /signals | ✓ rendered | 0 | 今日 / 待审核 / 历史 3 tab 切换正常 |
| 风控 | /risk | ✓ rendered | 0 | 规则 / 黑名单 / 拦截记录 渲染 |
| 回放 | /replay | ⚠ render with warnings | 0 | 配置 / progress / result / history 4 区均渲染；**回放任务卡在 0%**，见下 |
| 设置 | /settings | ✓ rendered | 0 | 渲染正常 |

## 控制台错误（按页面）

### dashboard / accounts / market(无code) / research / backtest / signals / risk / replay / settings
全部 **0 errors**（除 React DevTools 的提示信息）。

### /market?code=600103&tab=detail （从 dashboard 点 600103 跳转）
**4 errors**，均为 404：
```
GET /api/market/stocks/600103/daily?limit=120&order=asc       → 404
GET /api/market/stocks/600103/daily?limit=20&offset=0&order=desc → 404
（同一对请求重复一次，可能是 React 19 strict-mode 重复触发或两个 effect 各请求一次）
```
原因：600103 这只股票在数据库 `data/processed/` 中没有缓存日线。
影响：行情 K 线展示空白；功能未崩溃，但用户体验差。
建议：404 时前端给出"该标的暂无缓存数据"占位，而非把 404 直接抛到 console。

## 点击交互测试结果

| 步骤 | 结果 |
|------|------|
| /accounts → 点 "+ 新建账户" | 对话框打开（标题"新建账户"+ 取消/创建按钮），截图 `accounts_new_dialog.png` |
| /accounts → 点账户行 #1 (保守组合) | 详情面板展开，含"重置到初始资金 / 归档此账户 / 彻底删除"按钮，截图 `accounts_detail.png` |
| /research → 评分扫描 → 运行扫描 | 调用成功，无错误，截图 `research_scan_result.png` |
| /research → 策略手册 → 点 bull_trend | 详情展开，截图 `research_playbook_detail.png` |
| /signals → 待审核 tab | 切换成功，截图 `signals_pending.png` |
| /backtest → 单股 → 输入 600519 → 运行回测 | 启动成功，等待 8s 后截图 `backtest_single_run.png` |
| /replay → 配置 2025-01-01 ~ 2025-01-31 4 账户 → 开始回放 | 任务创建（job 47b9ec47, 23 天），但 25s 后**仍然 0% / 0/23 天** ⚠ |
| dashboard 点 600103 → /market?code=600103 | 路由跳转成功，但目标页 K 线 API 404（见上节） |

## 视觉/交互问题

1. **侧边栏导航有重复条目**：`/accounts` (账户管理) 与 `/account` (账户) 同时存在于 nav，
   `/accounts` 是主入口，`/account` 是旧版。建议删除 `/account` 链接或合并。
2. **/replay 起始日期默认值不合理**：默认值 `2025-11-03 ~ 2026-05-02`（约 6 个月），
   非常容易超时；建议默认 30 天或 7 天。
3. **/replay 回放进度卡死**：23 天的小任务跑了 25s+ 仍然 0/23。需要后端调查
   replay-worker 是否有阻塞或缺数据导致死循环。控制台无错误信息，所以前端 SSE
   状态正常但后端没有推进。
4. **TokenGate UI 文案误导**：提示框说"控制台会打印 token"，但实际当 `QT_API_TOKEN`
   env 已设置时，文件 `data/.api_token` 不会被覆盖更新——会和真实 token 不一致。

## 文件清单

页面截图（10）：
- dashboard.png / accounts.png / market.png / research.png / backtest.png /
  signals.png / risk.png / replay.png / settings.png / dashboard_pre_stock_click.png

交互截图（10）：
- accounts_new_dialog.png / accounts_detail.png /
  research_scan_result.png / research_playbook_detail.png /
  signals_pending.png / backtest_single_run.png /
  replay_progress.png / replay_progress2.png / replay_progress_30s.png /
  market_after_stock_click.png

控制台日志（13 个 `*_console.txt`）。
