# 架构与技术栈

## 部署形态

**单机本地部署**（docker-compose 或两个独立进程）：

```
┌────────────────────────────────────────────────────────────┐
│                    用户浏览器（Chrome）                     │
└─────────────┬──────────────────────────┬───────────────────┘
              │ HTTPS / localhost        │
              ▼                          ▼
   ┌───────────────────────┐  ┌──────────────────────────┐
   │   Next.js (前端)       │  │   FastAPI (后端)          │
   │   :3000                │◀─┤   :8000                   │
   │   - SSR + CSR          │  │   - REST /api/*           │
   │   - shadcn/ui          │  │   - SSE /events/*         │
   │   - Recharts           │  │   - 直接 import 现有代码  │
   └───────────────────────┘  └──────────┬───────────────┘
                                         │ 直接函数调用
                                         ▼
                              ┌──────────────────────────┐
                              │  现有 Python 模块         │
                              │  data / strategies /      │
                              │  backtest / risk /        │
                              │  broker / signals         │
                              └──────────┬───────────────┘
                                         │
                              ┌──────────▼───────────────┐
                              │  本地存储                 │
                              │  - parquet (data/daily)   │
                              │  - SQLite (paper.db)      │
                              │  - YAML (config.yaml)     │
                              └───────────────────────────┘
```

## 前端

| 项 | 选型 | 理由 |
|------|------|------|
| 框架 | **Next.js 15 (App Router)** | TS 一等公民、SSR 提升首屏、与 shadcn/ui 兼容最好 |
| 语言 | **TypeScript 5.x** | 全局严禁 `any` |
| 样式 | **Tailwind CSS 4.x** | 与 shadcn 一致 |
| 组件库 | **shadcn/ui** | 不是 npm 包，是模板源码进项目，便于按设计微调 |
| 图表 | **Recharts** | 轻量、声明式，能配深色主题；有需要时用 visx 补复杂图 |
| 表单 | **React Hook Form + Zod** | 类型安全的表单 + 风控/回测参数校验 |
| 数据获取 | **TanStack Query (React Query)** | 缓存、轮询、SSE 集成 |
| 状态 | **Zustand**（少量全局状态） + **React Context** | 不上 Redux |
| 时间 | **date-fns** | dayjs 备选 |
| 字体 | **Geist + Geist Mono** | Vercel 出品的科技调性默认款 |

## 后端

| 项 | 选型 | 理由 |
|------|------|------|
| 框架 | **FastAPI** | 同 Python，零成本复用现有模块；自动 OpenAPI |
| 服务器 | **Uvicorn**（开发） / **Gunicorn + Uvicorn workers**（生产） | 标准方案 |
| 数据校验 | **Pydantic v2** | 与 FastAPI 原生集成 |
| 后台任务 | **FastAPI BackgroundTasks** | 网格搜索这种单次跑分钟级的，足够；不引入 Celery |
| 实时推送 | **SSE (Server-Sent Events)** | 比 WebSocket 简单，单向推送够用 |
| 鉴权 | **单 token bearer**（环境变量配置） | 单用户场景，不做 OAuth |
| 文档 | **Swagger UI / Redoc**（FastAPI 自带） | `/docs` 自动生成 |

## 关键非功能约束

| 项 | 目标 |
|------|------|
| 首屏时间 | < 1.5s（本机） |
| API 响应 P95 | < 200ms（轻查询） / < 5s（回测） |
| 网格搜索 | 后台任务 + 进度查询，不阻塞 UI |
| 错误处理 | 所有 API 返回统一 `{ ok, data, error }` 信封 |
| 错误展示 | toast + inline error，不弹 alert |
| 时区 | 仅 Asia/Shanghai；后端日期统一 `YYYY-MM-DD` 字符串 |

## 仓库结构（计划）

```
quant-trading/
├── api/                          # 新增：FastAPI 后端
│   ├── __init__.py
│   ├── main.py                   # FastAPI app + CORS + 中间件
│   ├── deps.py                   # 依赖注入（broker / settings 单例）
│   ├── auth.py                   # token 校验
│   ├── schemas/                  # Pydantic 模型
│   │   ├── account.py
│   │   ├── backtest.py
│   │   ├── signal.py
│   │   └── ...
│   ├── routers/                  # 路由分文件
│   │   ├── account.py
│   │   ├── backtest.py
│   │   ├── market.py
│   │   ├── risk.py
│   │   ├── signal.py
│   │   └── system.py
│   └── tasks.py                  # 后台任务（grid search 等）
│
├── web/                          # 新增：Next.js 前端
│   ├── app/                      # App Router
│   │   ├── layout.tsx
│   │   ├── page.tsx              # → /dashboard
│   │   ├── market/page.tsx
│   │   ├── backtest/page.tsx
│   │   ├── signals/page.tsx
│   │   ├── account/page.tsx
│   │   ├── risk/page.tsx
│   │   └── settings/page.tsx
│   ├── components/
│   │   ├── ui/                   # shadcn 注入的原子组件
│   │   ├── charts/               # Recharts 包装
│   │   ├── layouts/              # AppShell / Sidebar / TopBar
│   │   └── domain/               # 业务组件（PositionTable, SignalCard ...）
│   ├── lib/
│   │   ├── api.ts                # fetch 封装 + 信封解包
│   │   ├── format.ts             # 数字/日期/百分比格式化
│   │   └── theme.ts              # 主题常量
│   ├── hooks/
│   ├── public/
│   ├── package.json
│   ├── tsconfig.json
│   └── tailwind.config.ts
│
├── docs/web/                     # 本设计文档
└── ...                            # 现有 backtest / broker / ...
```

## 数据流：典型请求

**查看持仓** —— 一次普通查询：

```
浏览器 GET /api/account/positions
  └─→ FastAPI router.account.list_positions
        └─→ broker = open_paper_broker()
            prices = market.get_last_closes(codes)
            return broker.get_positions(prices)
        ←── Pydantic 序列化 → { ok: true, data: [...] }
  ←── React Query 缓存 → PositionTable 渲染
```

**触发网格搜索** —— 后台任务：

```
POST /api/backtest/grid → 立即返回 task_id
  └─→ BackgroundTasks.add_task(run_grid_search, task_id, params)

进度查询：
GET /api/tasks/{task_id} 轮询 5s 一次
  → status: pending / running / done / failed
  → 当 status=done，返回 result
```

**接收实时事件**（可选） —— SSE：

```
GET /events/signals （EventSource 长连接）
  └─→ 后端在每次 daily_signal_scan 完成后 push 一条
  ←── 前端 useEventSource hook 收到后失效 React Query 缓存
```

## 跨域与安全

- **同源部署优先**：用 nginx 把 `/api` 转发到后端，前后端共用 `:80` 或 `:443`
- **CORS** ：开发环境允许 `localhost:3000`，生产环境同源
- **Bearer Token**：API 走 `Authorization: Bearer ${QT_API_TOKEN}`；前端从浏览器存的 token 读
- **不存敏感数据到 localStorage**：token 只放 sessionStorage 或 HttpOnly cookie

## 与现有 CLI 的关系

Web 是 CLI 的**视图层**，不替代它。

- `scripts/daily_signal_scan` 仍可用（cron 跑）
- Web 仅多了一个"手动触发扫描"按钮，背后调同一段代码
- `config/config.yaml` 仍是单一真理来源；Web 的"风控编辑"是先改文件再 reload，不绕开
