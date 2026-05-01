# Page 07 · Settings

> 配置文件、watchlist、通知、定时任务、系统健康度。

## 路由

- `/settings` → `/settings/general`
- `/settings/general`
- `/settings/watchlist`
- `/settings/notifications`
- `/settings/tasks`
- `/settings/system`

---

## `/settings/general`

### 配置文件预览

```
┌─ config/config.yaml （只读） ────────────────────────────┐
│ portfolio:                                                │
│   watchlist:                                              │
│     - code: "000001"                                      │
│       name: "平安银行"                                     │
│ ...                                                       │
│                                                            │
│ broker:                                                    │
│   paper:                                                   │
│     db_path: "data/paper_account.db"                      │
│     initial_cash: 1000000                                 │
│     commission: 0.00025                                   │
│                                                            │
│ risk:                                                      │
│   max_position_pct: 0.30                                  │
│   daily_loss_limit_pct: -3.0                              │
│   blacklist: []                                            │
└──────────────────────────────────────────────────────────┘
[在编辑器打开] [复制] [重新加载]
```

设计：

- 用 `CodePreview` 组件（深色高亮）
- 不允许 Web 直接编辑全部 yaml；只允许特定字段（watchlist/risk/broker）通过专门页面修改

### 环境变量

```
┌─ QT_* 环境变量 （只读） ─────────────────────────────────┐
│ QT_FEISHU_WEBHOOK    ✓ 已配置（值已脱敏）                 │
│ QT_DATA_DIR          未设置（使用默认 data/）              │
│ QT_AKSHARE_TIMEOUT   未设置（使用默认 30）                 │
│ ...                                                        │
└──────────────────────────────────────────────────────────┘
```

每行一个变量；已配置的右侧显示 ✓ 但不显示值（敏感）。

---

## `/settings/watchlist`

### 主表

| 排序 | code | name | 操作 |
|------|------|------|------|
| ⋮⋮ | 000001 | 平安银行 | 删除 |
| ⋮⋮ | 600519 | 贵州茅台 | 删除 |
| ⋮⋮ | 600506 | 统一股份 | 删除 |

- 拖拽列（⋮⋮）可上下排序
- 顶部右侧 `[+ 添加]` 弹出搜索 popover
- 删除时二次确认（"删除会移除此股票，但不删除已下载的日线数据"）

---

## `/settings/notifications`

### 飞书 Webhook

```
─ 飞书机器人 ────────────────────────────────────────────────
  状态: ✓ 已配置（来源: 环境变量 QT_FEISHU_WEBHOOK）

  Webhook URL 已脱敏:
  https://open.feishu.cn/open-apis/bot/v2/hook/****

  [测试推送一条]   [打开飞书后台 ↗]
```

`[测试推送一条]`：

- 后端调 `send_feishu_signal` 推送一条 demo BUY
- 成功 toast：`已推送 · 请去飞书群确认`
- 失败 toast：显示错误码（如 `19024 Key Words Not Found` 时给出具体建议）

---

## `/settings/tasks`

### 任务总览

```
┌────────────────────────────────────────────────────────┐
│ 任务名             | 上次执行       | 状态  | 操作      │
├────────────────────────────────────────────────────────┤
│ 信号扫描           | 2026-05-01 ... | ✓     | [立即跑] │
│ 账户简报           | 2026-05-01 ... | ✓     | [立即跑] │
│ Watchlist 行情简报 | 2026-04-30 ... | ✓     | [立即跑] │
│ 数据批量下载       | 从未运行       | -     | [立即跑] │
└────────────────────────────────────────────────────────┘
```

### Cron 计划提示

```
建议的 cron 配置（点击复制到剪贴板）：

  35 15 * * 1-5  daily_signal_scan
  50 15 * * 1-5  account_report
  30 15 * * 1-5  daily_report
```

---

## `/settings/system`

### 系统健康

四张大状态卡片，与左侧 sidebar 状态灯一致：

```
┌─ 数据 ──────────────┐  ┌─ Broker ────────────┐
│ ✓                    │  │ ✓                    │
│                      │  │                      │
│ 最新交易日:          │  │ DB: paper_account.db │
│ 2026-04-30           │  │ 大小: 24 KB          │
│                      │  │ 流水: 1 条           │
│ 缓存股票: 3 / 5512   │  │ 快照: 1 条           │
│ 总磁盘: 0.5 MB       │  │                      │
│                      │  │ [立即写快照]         │
│ [刷新股票列表]       │  └──────────────────────┘
│ [清理过期缓存]       │
└──────────────────────┘

┌─ 通知 ──────────────┐  ┌─ 任务 ──────────────┐
│ ✓                    │  │ ✓                    │
│                      │  │                      │
│ 飞书 Webhook 已配置  │  │ 上次扫描: 12 分钟前   │
│ 上次推送: 12 分钟前  │  │ 今日推送: 4 条       │
│                      │  │                      │
│ [测试推送]           │  │ [查看任务列表 ↗]     │
└──────────────────────┘  └──────────────────────┘
```

### 系统操作

危险操作放底部，红色边框 + 二次确认：

```
─ 危险操作区 ────────────────────────────────────────────────
  [清空 PaperBroker 数据库]   重置所有持仓 / 流水 / 快照
  [删除所有日线缓存]           会强制下次扫描重新下载
```

---

## 关联接口

| 用途 | API |
|------|------|
| 配置 | `GET /api/settings/config` |
| 原文 | `GET /api/settings/config/raw` |
| 环境变量 | `GET /api/settings/env` |
| 飞书状态 | `GET /api/settings/feishu` |
| 测试推送 | `POST /api/settings/feishu/test` |
| 系统健康 | `GET /api/settings/system` |
| Watchlist | `GET/POST/DELETE/PATCH /api/market/watchlist` |
