# Web 开发路线图

> 本文是把 IA / 模块映射 / API 规格 / 页面规格 → 切成可执行的开发阶段。
> 每个阶段都有"definition of done"，避免半成品摆门面。

## 总体节奏

```
Sprint 0  · 基础设施（API 骨架 + Web 骨架 + CI）   1 周
Sprint 1  · Account + Dashboard 走通端到端          1 周
Sprint 2  · Signals + Risk                          1 周
Sprint 3  · Backtest（单股 + 组合）                 1 周
Sprint 4  · Backtest（网格搜索）+ Market            1 周
Sprint 5  · Settings + 系统健康 + 打磨              1 周
─────────────────────────────────────────────────
合计：约 6 周（按 1 人专注 50% 时间估算）
```

每个 Sprint 末**必须能本地跑通对应页面**，并通过页面截图（自测）发到飞书群留档。

---

## Sprint 0 · 基础设施

### Backend

- [ ] 新增 `api/` 目录与 FastAPI 入口
- [ ] 鉴权中间件（Bearer Token）+ 启动时打印 token
- [ ] 响应信封（success/failure 统一）+ 异常处理器
- [ ] `/api/health` 简单存活检查
- [ ] OpenAPI 自动文档（`/docs`）
- [ ] `pyproject.toml` 加 `fastapi` `uvicorn` `pydantic` `python-multipart` 等依赖
- [ ] 单测：1 个完整端点跑通（如 `/api/health`）

### Frontend

- [ ] 在 `web/` 目录初始化 Next.js 15（pnpm + TS + Tailwind）
- [ ] 接入 shadcn/ui
- [ ] 配置 Geist 字体
- [ ] AppShell（左侧 Sidebar + TopBar + 主区）
- [ ] `lib/api.ts` 封装 fetch + 信封解包 + token
- [ ] React Query Provider
- [ ] 暗色主题变量落到 `globals.css`
- [ ] 7 个空白路由占位（每个页面只有 PageHeader）
- [ ] 全局 `⌘K` Command 占位（暂无内容）
- [ ] 单测：lib/format / lib/api 的单元测试

### Tooling

- [ ] `pnpm build` / `pnpm test` 通过
- [ ] FastAPI Pytest 接入现有 pytest 体系
- [ ] `docker-compose.yml`（前后端两个 service）
- [ ] README 加 `## Web UI` 章节，说明启动方式

### Definition of Done

- 浏览器打开 `http://localhost:3050` 看到完整 AppShell
- 7 个左侧菜单都能跳转到对应空页面
- 调用 `/api/health` 能返回 `{ ok: true }`

---

## Sprint 1 · Account + Dashboard

> 这两个页面共用最多数据，先打通能让"开发体验"立刻有反馈。

### Backend

- [ ] `routers/account.py`：综合 / positions / trades / snapshots / manual_order / snapshot
- [ ] `routers/dashboard.py`：summary 聚合接口
- [ ] schemas/account.py 完整定义
- [ ] 单测：每个端点至少 1 个 happy path + 1 个 error case

### Frontend

- [ ] `/account/positions` 持仓表 + 占比饼图
- [ ] `/account/trades` 流水表 + 筛选
- [ ] `/account/equity` 净值曲线（含日盈亏柱形 + 回撤水下图）
- [ ] `/dashboard` 全部组件
- [ ] 通用 `KPI` / `KPIStrip` / `MetricBadge` / `EquityChart` 组件落地
- [ ] React Query 5s 轮询 dashboard summary

### DoD

- 一名用户从打开浏览器到看到自己的真实持仓 < 5 秒
- 手动模拟买入按钮跑通：dialog → 下单 → 列表刷新

---

## Sprint 2 · Signals + Risk

### Backend

- [ ] `routers/signals.py`：scan / today / history / detail
- [ ] `routers/risk.py`：rules / blacklist / blocked
- [ ] **任务系统**：`api/tasks.py` 内存任务表 + 后台扫描任务
- [ ] SSE：`/events/scan` 推送扫描进度
- [ ] config.yaml 写回逻辑（保留注释；用 ruamel.yaml）
- [ ] 单测覆盖

### Frontend

- [ ] `/signals/today` 信号卡片网格
- [ ] `/signals/history` 主表 + 筛选 + 虚拟滚动
- [ ] `/signals/[id]` 详情
- [ ] `/risk/rules` 三个规则区块
- [ ] `/risk/blocked` 拦截记录
- [ ] `SignalCard` / `BlockedReasonBadge` / `RuleSlider` 业务组件

### DoD

- 在 Web 上点 `[立即扫描]` 后实时看到进度
- 修改风控规则保存后，下次扫描真实生效

---

## Sprint 3 · Backtest（单股 + 组合）

### Backend

- [ ] `routers/strategies.py`：策略元信息端点
- [ ] `routers/backtest.py`：single / portfolio
- [ ] 持久化历史运行（SQLite，与 PaperBroker 共用 db 或单独）
- [ ] 单测

### Frontend

- [ ] `/backtest/single` 表单 + 结果
- [ ] `/backtest/portfolio` 表单 + 结果
- [ ] `/backtest/runs/[id]` 详情
- [ ] `StrategyParamsForm`（动态生成）
- [ ] 资金曲线含基准对比

### DoD

- 在 Web 上跑一次单股回测耗时 ≤ 5s
- 跑完可以一键推送飞书

---

## Sprint 4 · Backtest（网格）+ Market

### Backend

- [ ] `/api/backtest/optimize` 异步任务
- [ ] SSE `/events/optimize/{task_id}` 推送进度
- [ ] `routers/market.py`：stocks / search / detail / daily / refresh
- [ ] 股票列表 lru_cache
- [ ] 单测

### Frontend

- [ ] `/backtest/optimize` 表单 + 异步进度 + 结果表（+ 散点图占位）
- [ ] `/market` 列表（watchlist + 全部股票虚拟滚动）
- [ ] `/market/[code]` 详情（K 线 + 数据表）
- [ ] `CandleChart` 业务组件

### DoD

- 网格搜索 9 组合可以异步跑完，进度条流畅
- 全部股票 5500+ 行流畅滚动

---

## Sprint 5 · Settings + 打磨

### Backend

- [ ] `routers/settings.py`：config / env / feishu / system / tasks
- [ ] 飞书测试推送
- [ ] 危险操作端点（清空 broker / 清缓存）

### Frontend

- [ ] `/settings/general`
- [ ] `/settings/watchlist` 含拖拽排序
- [ ] `/settings/notifications`
- [ ] `/settings/tasks`
- [ ] `/settings/system`
- [ ] AppShell 状态灯接入真实数据
- [ ] 全局 `⌘K` 真实化（搜索 + 跳转 + 命令）

### Polish

- [ ] 所有空态文案就位
- [ ] 所有错误处理就位
- [ ] 所有 loading / skeleton 就位
- [ ] 关键交互的 a11y 检查（keyboard / contrast）
- [ ] README 更新 + 截图

### DoD

- 使用三天，没有遇到"功能存在但 UI 不连贯"的死角
- 每页都有完整的空态、加载态、错误态
- 飞书后台改 webhook → Settings 测试 → toast 立刻反馈

---

## v1.5（不阻塞 v1）

- 信号触发后 5/10/20 日的实际表现追踪
- 网格搜索散点图（参数 ↔ 绩效热力）
- 浅色主题
- 多账户切换
- 真实券商对接（Broker Protocol 切换器）
- 国际化（en）
- Widget Dashboard 自定义布局

---

## 版本依赖

| 项 | 版本 |
|----|------|
| Python | 3.11+（已确定） |
| Node | 20+ |
| pnpm | 9+ |
| Next.js | 15.x |
| FastAPI | 0.115+ |
| shadcn/ui | latest |

## 风险与对策

| 风险 | 概率 | 影响 | 对策 |
|------|------|------|------|
| 网格搜索大组合（>200）超时 | 中 | 用户体验差 | 异步任务必须，进度条；UI 上限制最大组合数 |
| K 线图性能 | 中 | 单股 MAX 数据 1000+ 点卡顿 | 用 visx + canvas 渲染，或限制默认 6M |
| 全部股票 5500+ 行 | 高 | 不虚拟滚动会卡 | 虚拟滚动是硬要求 |
| token 误暴露 | 低 | 安全 | 启动时只打印一次，不写到日志文件 |
| YAML 写回丢注释 | 中 | 配置维护性差 | 用 ruamel.yaml round-trip mode |
