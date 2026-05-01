# 信息架构（IA）

## 顶层导航

7 个一级入口，左侧固定竖向导航（Linear / Vercel 风），永远可见。

```
/                       → 重定向到 /dashboard
/dashboard              首页 / 控制台
/market                 市场（股票查询、watchlist）
  /market/[code]        股票详情
/backtest               回测
  /backtest/single      单股回测（默认 tab）
  /backtest/portfolio   组合回测
  /backtest/optimize    网格搜索
  /backtest/runs/[id]   单次回测结果详情
/signals                信号
  /signals/today        今日信号（默认 tab）
  /signals/history      历史信号
  /signals/[id]         单条信号详情
/account                模拟账户
  /account/positions    持仓（默认 tab）
  /account/trades       成交流水
  /account/equity       净值曲线
/risk                   风控
  /risk/rules           规则配置（默认 tab）
  /risk/blocked         拦截记录
/settings               设置
  /settings/general     通用配置（默认 tab）
  /settings/watchlist   watchlist 管理
  /settings/notifications 飞书 Webhook + 测试推送
  /settings/tasks       定时任务状态
  /settings/system      系统健康（数据缓存、SQLite、磁盘）
```

## 导航元素

### 左侧主导航 Sidebar

```
┌──────────────┐
│  ▣ QT        │  品牌缩写 + 版本号 hover 显示
│              │
│  ⌂ Dashboard │
│  ▦ Market    │
│  ⛢ Backtest  │
│  ◉ Signals   │  右上角 badge 显示今日信号数
│  ⊞ Account   │  右上角 badge 显示当日盈亏（绿涨红跌）
│  ⚐ Risk      │  右上角 badge 显示拦截数（异常时高亮）
│  ⚙ Settings  │
│              │
│  ─────────   │
│  ▾ User      │  仅显示账户类型 "PAPER"（提醒不是实盘）
└──────────────┘
```

设计要求：
- 折叠态宽度 56px（仅图标 + tooltip），展开 240px
- 图标使用 [Lucide](https://lucide.dev/) 或 [Tabler](https://tabler.io/icons) 单线条
- 不放 emoji；上面用的方块字符仅作占位

### 顶部 TopBar

```
┌────────────────────────────────────────────────────────┐
│  Dashboard                    K  ⓘ 数据更新 14:35 ▾   │
└────────────────────────────────────────────────────────┘
```

- 左：当前面包屑（页面名）
- 中/右：**全局命令面板**触发器（按 `K` 或 `⌘K`）
- 数据更新时间（来自 `daily_snapshots` 最新一条）：超过 1 个交易日红色提醒
- 用户菜单（暂只放"主题切换"和"退出"）

### 全局命令面板（`⌘K`）

参考 Linear / Raycast：

- 跳转：`go` / `dashboard` / `signals/history` ...
- 搜索股票：直接输入代码或拼音首字母（`gzmt` → 贵州茅台）
- 命令：`scan now` / `take snapshot` / `test feishu` / `reload config`

## 页面层级与 hierarchy

每个一级页面遵循统一的 4 层结构：

```
1. PageHeader     —— 标题 + 关键操作（如"立即扫描"按钮）
2. KPI Strip      —— 一行 3-5 个数字卡片（不滚动）
3. Tabs           —— 子页面切换（不超过 5 个 tab）
4. Workspace      —— 主内容区，根据 tab 变化
```

## 页面树详细

### `/dashboard` — 一屏控制台
```
PageHeader: "控制台"
KPI: [净值 / 当日盈亏 / 持仓数 / 今日信号 / 上次扫描距今]
Workspace:
  ├── 净值曲线（占 2/3 宽）
  ├── 今日信号列表（占 1/3 宽，最多 5 条 + 查看全部链接）
  ├── 当前持仓（横向 mini 表，最多 5 行 + 查看全部）
  └── 系统状态（4 个圆点：数据 / Broker / 飞书 / 任务）
```

### `/market` — 市场
```
PageHeader: "市场" + 全局搜索框（已在 TopBar，这里只是放大版）
KPI: [Watchlist 数 / 已下载日线 / 数据完整率 / 最新交易日]
Tabs: [Watchlist | 全部股票]
Workspace:
  ├── 表格：code / name / 最新收盘 / 涨跌幅 / 行业 / 操作（查看 / 移除）
  └── 右上角：[+ 添加 watchlist]、[批量更新数据]
```

### `/market/[code]` — 股票详情
```
PageHeader: 股票名 + 代码 + 加入/移除 watchlist 按钮
KPI: [最新收盘 / 区间涨幅 / 平均成交量 / 已下载样本数]
Workspace:
  ├── 日 K 线图（含成交量副图，可切 1M/3M/6M/1Y/MAX）
  ├── 数据表（最近 60 个交易日）
  └── "在该股上跑回测 / 扫描信号" 快捷入口
```

### `/backtest` — 回测
```
PageHeader: "回测"
KPI: [本月跑次数 / 平均收益 / 夏普分布]
Tabs: [单股 | 组合 | 网格搜索]
Workspace（单股）:
  ├── 左：表单（股票 / 区间 / 策略 / 参数 / 初始资金 / 手续费）
  ├── 右：[运行] 后展示绩效卡片 + 资金曲线 + 交易明细表
  └── 顶部"历史运行"快捷链接
```

### `/backtest/runs/[id]` — 回测结果详情
```
PageHeader: 策略名 + 标的 + 运行时间 + [推送飞书]
KPI: [总收益 / 年化 / 最大回撤 / 夏普 / 胜率 / 交易次数]
Workspace:
  ├── 资金曲线（与基准对比：标的本身的买入持有）
  ├── 持仓占比时间线
  ├── 交易明细表（含每笔 PnL）
  └── 参数 JSON 预览
```

### `/signals` — 信号
```
PageHeader: "信号" + [立即扫描] 按钮
KPI: [今日信号 / 放行 / 拦截 / 命中后 5 日平均收益]
Tabs: [今日 | 历史]
Workspace:
  ├── 信号卡片网格（按策略/股票分组可切换）
  └── 每张卡片：方向徽章 + 标的 + 价 + 触发原因 + 拦截原因（如有）+ 关联成交链接
```

### `/account` — 模拟账户
```
PageHeader: "PAPER 账户" + [手动模拟买入] 按钮（二次确认）
KPI: [净值 / 现金 / 持仓市值 / 当日盈亏 / 累计盈亏 / 持仓占比]
Tabs: [持仓 | 流水 | 净值曲线]
Workspace（持仓）:
  ├── 持仓表（code / name / qty / 成本 / 现价 / 市值 / 浮动盈亏 / 占比）
  └── 右侧：占比饼图 + 现金占比
```

### `/risk` — 风控
```
PageHeader: "风控"
KPI: [当前规则总览 (单股 30% / 熔断 -3%) / 黑名单数 / 累计拦截]
Tabs: [规则 | 拦截记录]
Workspace（规则）:
  ├── 单股仓位上限滑块 + 现状对比可视化
  ├── 日亏损熔断阈值滑块 + 历史触发次数
  └── 黑名单管理（增删 + 原因）
```

### `/settings` — 设置
```
PageHeader: "设置"
Tabs: [通用 | watchlist | 通知 | 任务 | 系统]
Workspace（通用）:
  ├── 配置文件预览（YAML，只读 + "在编辑器打开"）
  └── 环境变量列表（QT_*，只读）
```

## 状态层级（StatusBar 的"健康度"）

每个页面顶部右侧固定一个 4 灯小条：

| 灯 | 含义 | 检测 |
|----|------|------|
| 数据 | 行情数据是否新鲜 | 最新 daily 数据距今 ≤ 1 个交易日 |
| Broker | 模拟账户是否健康 | SQLite 可读写、最新快照 ≤ 1 天 |
| 通知 | 飞书 Webhook 是否可达 | 5 分钟一次后台 ping（可关） |
| 任务 | 定时任务是否按时跑 | 上次扫描距今 < 24h |

异常时灯变红 + tooltip 显示原因 + 一键跳到 Settings。

## 空状态（Empty State）

不绕开任何页面的空态：

| 场景 | 提示 |
|------|------|
| 第一次打开 Dashboard | 占位卡 + "你还没有 watchlist，去添加"链接到 `/settings/watchlist` |
| 没有信号 | "今日 watchlist × 策略未触发任何信号" + 上次扫描时间 |
| 没有持仓 | "PAPER 账户当前空仓 · 现金 ¥1,000,000.00" |
| 网格搜索从未跑过 | 解释这个工具用来"暴露过拟合" |

## 错误页

- `/404` — 简洁单行 + 返回上一页
- `/500` — 同上 + 报错详情可展开
- API 失败：toast（右下角，5s 自动消失）+ 该卡片 inline 显示 retry 按钮，**不破坏整页结构**

## 国际化

第一版仅中文（zh-CN）。
但所有文案集中放 `web/lib/i18n/zh.ts`，便于以后加英文。
日期格式 `YYYY-MM-DD`、数字千分位、百分比保留 2 位小数 —— 全局统一。
