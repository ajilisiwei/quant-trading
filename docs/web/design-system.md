# 设计系统

## 调性关键词

> **系统、简约、科技** —— 像 Linear 和 Bloomberg Terminal 之间的中点。
> 数据密度高，但留白不吝；元素少，但每个都"有结构感"。

参考：

- Linear（动效与层次）
- Vercel Dashboard（深色调与字体）
- Railway（卡片质感）
- Bloomberg Terminal（数据密度，去其灰土感）
- Sentry / Grafana（图表深色主题）

---

## 配色

### 主调（深色，默认主题）

```
/* 背景层 */
--bg-base       : #08090A   /* 全局底色，比 black 暖一点 */
--bg-surface    : #0E0F11   /* 卡片底色 */
--bg-elevated   : #16181C   /* 弹层 / 浮窗 */
--bg-overlay    : rgba(8,9,10,0.72)   /* 模态遮罩 */

/* 边线层 */
--border-subtle : #1A1D21   /* 卡片边线 */
--border-default: #26292F   /* 输入框/按钮边线 */
--border-strong : #3A3F47   /* 聚焦/选中 */

/* 文字 */
--fg-primary    : #ECEDEE   /* 主要文字 */
--fg-secondary  : #9CA3AF   /* 次要文字 / label */
--fg-tertiary   : #6B7280   /* placeholder / 时间戳 */
--fg-muted      : #4B5563   /* 装饰元素 */

/* 主题色（科技绿）*/
--accent        : #10B981   /* emerald-500 */
--accent-hover  : #34D399
--accent-muted  : rgba(16,185,129,0.12)

/* 语义色 */
--success       : #22C55E
--warning       : #F59E0B
--danger        : #EF4444
--info          : #3B82F6

/* 行情专用（不与语义色混用）*/
--up            : #22C55E   /* 涨 */
--down          : #EF4444   /* 跌 */
--flat          : #9CA3AF   /* 平 */
```

### 浅色主题（次优先）

第一版仅深色；浅色变量保留接口位但不实现。

### 用色规则

1. **80% 中性 / 15% accent / 5% 语义** —— 不让画面变成霓虹灯
2. **accent 仅用于：**主操作按钮、当前选中导航、进度条、数字高亮
3. **行情涨跌用 `--up/--down`，不要复用 success/danger** —— 避免"红色 = 错误"的误导
4. **Hover 不变色**，只改背景透明度（避免按钮在不同语义间跳色）

---

## 字体

### Family

```css
--font-sans : "Geist", "Inter", -apple-system, "PingFang SC", sans-serif;
--font-mono : "Geist Mono", "JetBrains Mono", "SF Mono", monospace;
```

### Type Scale

| Token | px | line | 用途 |
|-------|----|------|------|
| `text-2xs` | 11 | 14 | 标签徽章 |
| `text-xs`  | 12 | 16 | 时间戳、辅助说明 |
| `text-sm`  | 13 | 20 | 表格单元、次要文字 |
| `text-base`| 14 | 22 | 默认正文 |
| `text-lg`  | 16 | 24 | 卡片标题 |
| `text-xl`  | 20 | 28 | 页面区段标题 |
| `text-2xl` | 24 | 32 | 页面 H1 |
| `text-3xl` | 32 | 40 | KPI 大数字 |
| `text-5xl` | 48 | 56 | Dashboard 主净值数字 |

> **数字 / 代码 / 日期一律 `font-mono`** —— 等宽对齐 + 减少认知噪音。

### Tracking

- 普通文本 `letter-spacing: 0`
- 全大写标签 `letter-spacing: 0.06em`
- 大数字 `letter-spacing: -0.02em`（紧凑）

---

## 间距与栅格

### Spacing Scale（4 的倍数）

```
0   →  0px
1   →  4px
2   →  8px
3   →  12px
4   →  16px
5   →  20px
6   →  24px
8   →  32px
10  →  40px
12  →  48px
16  →  64px
```

### 布局栅格

- AppShell 整体 `padding: 24px 32px`
- 卡片间 gap `16px`
- KPI 横排卡片间 gap `12px`
- 表格行高 `36px`（紧凑）/ `48px`（默认）
- 容器最大宽度 `1440px`，超过居中

---

## 圆角

```
--radius-sm   : 4px    /* 标签、徽章 */
--radius-md   : 8px    /* 输入框、按钮 */
--radius-lg   : 12px   /* 卡片 */
--radius-xl   : 16px   /* 模态、大区块 */
--radius-full : 9999px /* 圆形（用户头像、点状徽章）*/
```

> **不使用 0 圆角**（避免"工业风"过头），也不使用 24px+（避免"消费 app 感"）。

---

## 阴影

深色主题阴影意义不大，主要靠**边线+背景层叠**做层次。仅在弹层使用：

```
--shadow-popover : 0 8px 24px rgba(0,0,0,0.5);
--shadow-modal   : 0 24px 64px rgba(0,0,0,0.6);
```

卡片**不加阴影**，靠 `--bg-surface` + `--border-subtle` 做出"浮起"感。

---

## 动效

| 项 | 时长 | 缓动 |
|----|-----|------|
| Hover/选中变化 | 120ms | `ease-out` |
| 弹层进入 | 180ms | `ease-out` |
| 弹层退出 | 120ms | `ease-in` |
| 页面切换 | 200ms 透明度交叉 | `ease-in-out` |
| 数字滚动（净值变化）| 600ms | `cubic-bezier(0.22, 1, 0.36, 1)` |

减少减少用户偏好（`prefers-reduced-motion`）时全部归零。

---

## 组件清单（基于 shadcn/ui）

### 基础（来自 shadcn）

```
button / input / textarea / label / select / checkbox / switch /
radio-group / slider / tabs / tooltip / popover / dialog / sheet /
toast / alert / badge / avatar / separator / scroll-area / table /
form / command (cmdk) / dropdown-menu / context-menu /
calendar / date-picker / progress / skeleton
```

### 业务组件（自建，放 `web/components/domain/`）

| 组件 | 用途 |
|------|------|
| `KPI` | 单个数字卡片（label + value + delta） |
| `KPIStrip` | 一排 KPI |
| `MetricBadge` | 涨跌幅小徽章（带颜色和上下箭头） |
| `EquityChart` | 净值/资金曲线，含基准对比 |
| `CandleChart` | 日 K 线 + 成交量副图 |
| `PositionTable` | 持仓表 |
| `TradeTable` | 成交流水表 |
| `SignalCard` | 信号卡片（BUY/SELL/BLOCKED 三种态） |
| `BlockedReasonBadge` | 拦截原因 chip |
| `StrategyParamsForm` | 根据策略元数据动态生成参数表单 |
| `WatchlistSelector` | 多选 watchlist + 权重输入 |
| `CodePreview` | 只读 YAML/JSON 预览（带高亮） |
| `StatusDot` | 系统状态四灯小元件 |
| `EmptyState` | 空态卡片（图标 + 文字 + CTA） |
| `RunHistoryList` | 回测历史抽屉 |
| `RuleSlider` | 风控阈值可视化滑块（带历史触发标记） |

### 不引入

- 不用 Material UI / Ant Design / Chakra —— 与设计调性冲突
- 不用 Echarts —— 与 React 心智模型不一致；Recharts 够
- 不用 Framer Motion 重型动效 —— shadcn 自带的 Radix transition 已够

---

## 交互模式

### 表格

- 紧凑型默认，提供"Comfortable / Compact"密度切换（Comfortable 仅在第一版可选）
- 列宽支持拖拽 + 持久化（localStorage per-table-id）
- 排序仅单列，不支持多列嵌套
- 行 hover：左侧出 4px accent 色边条
- **表头文案默认中文**；专业术语 / 国际通用缩写保留英文（``SL/TP``、``Sharpe``、``B&H%``、``α%``、``RSI14``、``MA``、``IC 30d`` …）

#### 默认表格组件 = `<ResizableTable>`（强制）

> **`ResizableTable` 是全站表格的唯一默认实现** —— 任何新增表格必须使用它，
> 不允许直接写裸 ``<table><th><td>``。这是技术债零容忍的硬性规则，code review
> 会拒掉绕开的 PR.

为什么强制？
- **统一交互**：列宽拖动 / 双击重置 / `localStorage` 持久化 / sticky 表头 / hover 高亮 / 行高 一次实现，所有表格自动获得
- **统一视觉**：`label-caps` 表头 / 行高 36 / 边线 / spacer 列右对齐填充 等细节内置
- **不再"右侧空白" / "列宽不一致" / "刷新就忘"** —— 这类 UX 退步几乎全部源于裸表格自己写

唯一豁免：**带行级拖拽排序的表格**（如 `MarketPage` watchlist 用 `dnd-kit` 排序）暂保留
裸 `<table>` 实现，因为 ResizableTable 当前不支持 row reorder。后续 v2 会统一这部分.

```tsx
import { ResizableTable, type ResizableColumn } from "@/components/ui/ResizableTable";

interface Trade {
  filled_at: string;
  code: string;
  side: "BUY" | "SELL";
  price: number;
  qty: number;
}

const cols: ResizableColumn<Trade>[] = [
  { key: "date",  header: "日期", cell: r => r.filled_at, width: 110 },
  { key: "side",  header: "方向", cell: r => r.side, width: 60 },
  { key: "code",  header: "代码", cell: r => <StockLink code={r.code} />, width: 80 },
  { key: "price", header: "价格", cell: r => r.price.toFixed(2), width: 80, align: "right" },
  { key: "qty",   header: "数量", cell: r => r.qty, width: 80, align: "right" },
];

<ResizableTable
  storageKey="account.trades"
  columns={cols}
  rows={trades}
  emptyState={<EmptyState title="尚无成交" />}
/>
```

特性（自动获得）：

- **拖动**：表头右边线（``hover`` 显隐 1px accent 高亮），鼠标按下拖动调整宽度
- **双击**：双击同一边线重置该列为 ``column.width`` 默认值
- **持久化**：``localStorage["tableWidths.<storageKey>"]`` 存 ``{ colKey: pxWidth }``
- **末尾 spacer 列**：父容器更宽时自动吸收余白，不出现"右侧空白" bug
- **sticky 表头** / 行高 36 / hover 高亮 / ``label-caps`` 表头样式 全部内置
- 移动端可水平滚动（``overflow-x-auto``）

API 速查：

| Prop | 必需 | 说明 |
|---|---|---|
| `storageKey` | ✓ | 列宽持久化 key，全站唯一，命名 ``<page>.<table>`` (如 `account.trades`) |
| `columns` | ✓ | `ResizableColumn<T>[]`：每列 `key/header/cell/width/align?/className?` |
| `rows` | ✓ | 数据数组 |
| `rowKey` | 推荐 | 行 React key 取值器；默认用 index（数据顺序变会触发不必要 re-render） |
| `onRowClick` | 可选 | 行点击回调 |
| `rowClassName` | 可选 | 按行计算 className（活跃 / 选中态） |
| `emptyState` | 可选 | 空数据态自定义 ReactNode（推荐用 `<EmptyState>` 组件） |
| `stickyHeader` | 默认 true | sticky 表头（关闭场景：表格被外层 sticky 覆盖时） |
| `rowHeightPx` | 默认 36 | 行高，需密集表（如 K 线明细）可调到 28 |

迁移状态（v1）：

- ✅ 已迁：replay 历史、replay 结果指标、dashboard pending、market 已缓存、risk 黑名单、research 评分扫描、signals 待审核 / 历史
- 🚧 待迁（陆续替换）：market K 线、account 持仓 / 流水、accounts 持仓简表、backtest trades / 网格 / sweep、research IC monitor
- 🔒 永久豁免：
  - **market 自选** —— DnD 行排序，等 v2 ResizableTable 支持 row reorder
  - **replay 配置 - 账户** —— 单元格内嵌 input/select/delete 按钮的**编辑型表格**，与 ResizableTable 的 read-only 数据展示定位不符；用专用编辑表格组件（保留裸 `<table>` 但加 storageKey 注释）

**新表格强制规则**：从此 PR 起，code review 拒绝任何**纯展示型**裸 `<table>`（编辑型 / DnD 类需在 PR 中说明豁免理由）。
现有未迁的表格按"哪个改 bug 顺手就迁哪个"原则增量替换，不做大批量纯重构 PR.

#### 表单 / 卡片底部 action 按钮必须右对齐 + 自适应宽度（强制）

> **任何表单 / 卡片底部的主操作按钮（运行回测、运行扫描、Promote、保存、提交…）
> 必须钉在右侧（或右下角），按钮宽度由文案自适应**。
> 不允许 ``w-full`` / ``flex-1`` 把按钮拉成横条。

不允许：

```tsx
// ✗ 横条按钮（视觉沉重 + 跨页面不一致）
<Button variant="primary" className="w-full mt-2">运行回测</Button>
```

正确写法（统一通过 ``<FormActions>`` 容器）：

```tsx
import { FormActions } from "@/components/ui/FormActions";
import { Button } from "@/components/ui/Button";

// 单个主操作 —— 默认右对齐 + 顶部 1px divider + ``mt-1 pt-3`` 透气
<FormActions>
  <Button variant="primary" leftIcon={<Play />}>运行回测</Button>
</FormActions>

// 主操作 + 取消（左 ↔ 右分布）
<FormActions align="between">
  <Button variant="ghost">取消</Button>
  <Button variant="primary">提交</Button>
</FormActions>

// 不需要 divider（如已经有 textarea 等显式视觉分块）
<FormActions divider={false}>
  <Button variant="primary">迭代生成</Button>
</FormActions>
```

强制点：

- 按钮**必须**用 ``<Button>`` 组件，不要再写 ``className="bg-accent ..."``
- 按钮宽度由文字 + icon 自适应；不传 ``w-full`` / ``flex-1``
- 多个按钮间距 8px（``gap-2``，由 ``FormActions`` 内置）
- 主操作（绿）**永远在最右**；次要 / 危险操作在其左侧

适用范围（强制）：

- 回测页（单股 / 组合 / 网格 / 全表扫描）4 处运行按钮
- 研究页 评分扫描 / 单股研究
- AI 策略页 Promote 注册 / 迭代生成
- 信号页 立即扫描、风控页 添加黑名单、设置页 保存
- **新增任何 form / config card / 弹窗的底部按钮，必须使用 ``<FormActions>``**

#### 股票代码 / 名称必须可点击跳转 K 线（强制）

> **任何渲染股票代码或股票名称的位置（表格 cell、卡片、tooltip、流水、信号、持仓…）
> 必须使用 `<StockLink>` 包裹**，点击后跳转 `/market?code=<code>&tab=detail` 直接打开
> K 线详情。

不允许：

- 用 `<span className="mono">{code}</span>` / `<td>{name}</td>` 平铺纯文本
- 自己拼 `Link` —— 会丢失 ``highlight``/``hl_label`` 等约定 query 参数

正确写法：

```tsx
import { StockLink } from "@/components/domain/StockLink";

// 仅展示代码
<StockLink code={s.code} />

// 仅展示名称
<StockLink code={s.code} name={s.name} show="name" />

// 信号 / 成交流水跳转：把触发日期带过去高亮 K 线
<StockLink code={t.code} highlightDate={t.filled_at} highlightLabel="BUY" />

// 自己已是 K 线详情页 —— 避免循环跳转
<StockLink code={code} disabled />
```

视觉：默认色继承父级、hover 转 accent 绿、底部 dotted underline 提示可点。
URL 参数同步由 `MarketPage.useEffect([searchParams])` 完成，无需 next/navigation 路由。

适用对象（强制）：

- 自选 / 已缓存表格、持仓表、成交流水、信号列表、回测明细、信号扫描、研究评分
- AI 问股答复中的引用、Risk 黑名单、回放轨迹、所有报表 / CSV 渲染前的 cell
- **新增任何展示股票 code / name 的页面或组件，必须使用 `<StockLink>`**

#### 顶部栏 — 永不被滚出（强制）

> **TickerTape + TopBar 必须放在 `<main>` 滚动容器之外**。这两条信息条是用户随时
> 想看的（实时报价 + 当前页面 + ⌘K），如果跟随页面内容一起滚动，长页面下会被
> 滚到 viewport 之外，体验非常糟糕。

正确结构（见 `components/layouts/AppShell.tsx`）：

```tsx
<div className="flex h-screen overflow-hidden">         {/* 整个屏幕，不滚 */}
  <Sidebar />
  <div className="flex-1 flex flex-col min-w-0">        {/* 内容列 */}
    <TickerTape />                                       {/* 永远在顶 */}
    <TopBar />                                           {/* 永远在顶 */}
    <main className="flex-1 overflow-y-auto">            {/* 唯一滚动区 */}
      {children}
    </main>
  </div>
</div>
```

错的写法（不要再回退）：把 TickerTape / TopBar 放进 main 里然后给 TopBar 加
`sticky top-0` —— TickerTape 仍会被滚出，且 sticky 在某些 flex 上下文下表现不一致。

#### 列表必须分页（强制）

> **所有可能膨胀的列表都必须分页**——不论数据来源是后端响应还是内联（回测结果、网格 trials）。
> 默认每页 20，可选 50/100。分页器始终摆放在滚动容器**外侧**。

##### 工具

- **`components/domain/Pagination`** — 通用分页 UI。同时适用服务端 / 客户端分页。
- **`lib/usePagination`** — 客户端切片 hook，配合 `Pagination` 使用（数据已全量在内存时）。

##### 服务端分页（推荐 · 数据从后端拉）

后端端点必须支持 `?limit=N&offset=M`，返回 `{ items, total, limit, offset }`。
前端 React Query key 包含 `[page, size]`，配 `placeholderData: (prev) => prev`
让翻页不闪屏。

```tsx
const [page, setPage] = useState(0);
const [size, setSize] = useState<PageSize>(20);
const list = useQuery({
  queryKey: ["account", "trades", page, size],
  queryFn: () =>
    api<ListResult<TradeItem>>(
      `/api/account/trades?limit=${size}&offset=${page * size}`,
    ),
  placeholderData: (prev) => prev,
});
// ...table renders list.data.items...
<Pagination
  pageIndex={page}
  pageSize={size}
  total={list.data.total}
  totalPages={Math.max(1, Math.ceil(list.data.total / size))}
  isFetching={list.isFetching}
  onPageChange={setPage}
  onPageSizeChange={(s) => { setSize(s); setPage(0); }}
/>
```

##### 客户端分页（数据内联，如回测 trades / trials）

```tsx
const pager = usePagination(allTrials, {
  defaultPageSize: 20,
  resetKey: allTrials.length,  // 数据替换时回第 0 页
});
// pager.sliced — 当前页切片
// pager.pageIndex / pageSize / totalPages / setPageIndex / setPageSize
<Pagination
  pageIndex={pager.pageIndex} pageSize={pager.pageSize}
  total={allTrials.length} totalPages={pager.totalPages}
  onPageChange={pager.setPageIndex}
  onPageSizeChange={pager.setPageSize}
/>
```

##### 豁免（不必分页）

只有当列表内容**结构性短**且**用户不会感觉需要翻页**时，可不分页：

- Dashboard 顶部 KPI 摘要（5 个卡片，固定）
- Settings 环境变量列表（QT_* 前缀 · ≤ 10）
- 单股回测的 portfolio detail 段落、4 行 Account 摘要 dl

但**这些容器仍要遵守"viewport-tracked max-h + overflow-y"**（见下节）。

#### 内容容器高度与滚动（强制 · 适用所有页面）

> **所有可能膨胀的内容容器（表格、卡片网格、列表、长文本预览…）统一采用
> "viewport-tracked max-h + 内部 v-scroll + sticky 表头"模式**：高度随窗口变化、
> 底部到 viewport 底保留 ≥ 24px 可见 margin、内容少时自然收尾、内容多时容器内滚动。
>
> **不使用 `max-h-[420px]` 这类硬编码像素值** —— 在 1080p / 4K / 折叠屏观感差异大。
>
> **新增任何含可膨胀数据的容器，必须按此模板**；现有页面已全部对齐
> （dashboard / account / market / signals / risk / backtest / settings）。

适用对象（不限于）：

- `<table>` —— 表格
- 卡片网格（`grid-cols-N`，如 SignalGrid）
- DnD 列表（如 watchlist 的 SortableContext）
- 长 `<ul>` / 列表（如 recent_runs / env vars）
- 多行只读文本框（如 config_yaml `<pre>`）

##### 标准模板

```tsx
{/* offset = 表上方占用 + 表下方占用 + 底部 ~56px 可见 margin
    （TickerTape 28 + TopBar 48 是 100vh 的一部分，要算进上方占用）
    具体取值见下方表；min-h 兜底小屏 / 折叠态。 */}
<div className="overflow-x-auto overflow-y-auto border border-line-subtle
                max-h-[calc(100vh-760px)] min-h-[300px]">
  <table className="w-full text-[11px] min-w-[640px]">
    <thead className="sticky top-0 z-[1] bg-surface">…</thead>
    <tbody>…</tbody>
  </table>
</div>
{/* pagination / footer 必须放在滚动容器外，才能"贴底" */}
<Pagination ... />
```

约束：

- `max-h` **必须**用 `calc(100vh - Npx)`；N = 表**上方**占用 + 表**下方**占用 + 底部 margin (≥ 24px)
- `min-h-[300px]` 兜底（小屏 / 横向折叠态 / dev tools 占走垂直空间时仍可读）
- `<thead>` 必须 `sticky top-0 z-[1]` + 显式背景（`bg-surface` / `bg-elevated`）
- 容器 1px `border-line-subtle` 让滚动区视觉闭合
- 横向数据多时同时 `overflow-x-auto + min-w-[N]px`
- pagination / footer 控件 **必须放在滚动容器外**，否则就不再"贴底"
- TickerTape (28) + TopBar (48) 已在 main 之外，**仍要计入** offset 的"上方占用"
  （因为 viewport-relative 计算从 `100vh` 出发）

##### 常见 offset 参考（含底部 ~56px margin；自行 fine-tune）

| 场景 | offset 取值 | 估算公式 |
|------|------------|----------|
| 主区表，紧跟 PageHeader（无 chart） | `calc(100vh-360px)` | 76 + 20 + 70 + 88 + 50 + 56 |
| 主区表，PageHeader + Tabs | `calc(100vh-420px)` | + 64 |
| 主区表，PageHeader + Tabs + KPIStrip | `calc(100vh-540px)` | + 120 |
| 详情页表，PageHeader + Tabs + Stats + Chart(320px) | `calc(100vh-760px)` | + 102_stats + 320_chart |
| Dashboard 侧栏 mini 表（col-span-4） | `calc(100vh-340px)` `min-h-[260px]` | 父级有自己的内容堆叠 |

> 公式中：`76` = TickerTape 28 + TopBar 48；`88` = pagination ≈ 52 + frame pb + page pb；
> `50` = Frame pt-6 装饰 + 周边间距；`56` = 底部到 viewport 底的可见 margin。
> 具体某页测不准时，先用上表起点，再在 1080p / 1440p 两个视口实测调到底部留白舒服。

##### 行数 ≤ 单屏（≈ 8 行）的小表

可不设上述约束，直接渲染让自然高度收尾。但若可能动态增长（用户操作可加行），
仍按上面的标准模板处理。

### 受控控件 — 严禁裸用 `<select>`

> **所有下拉框必须使用 `components/domain/Select`**。裸用 native `<select>`（即使套
> `appearance: none`）只能改触发器外观，**弹出列表仍是 OS 原生**（macOS 灰色卡片
> / Windows 白底），与 design tokens 完全不协调。

`Select` 组件**完全自绘**（不依赖 native select 的弹层）：

- **触发器**：button 元素，mono / 12px / `bg-base` / 1px `line-subtle` 边线 /
  hover `line` / focus + open 时收到 `accent` / 右侧 lucide `ChevronDown` 旋转 180°
- **弹层**：`<ul role="listbox">` 绝对定位 `top-full mt-1`，`bg-elevated` / 1px `line` /
  popover shadow / 自定义滚动条 / 最大高度 `max-h-60`
- **选项**：hover / 键盘高亮 → `bg-accent/10 text-accent`；当前选中 → 右侧 ✓ accent
  / disabled 项透明度 40%

可达性：

- ARIA：触发器 `role="combobox" aria-expanded aria-haspopup="listbox"`；
  弹层 `role="listbox"`；选项 `role="option" aria-selected`
- 键盘：Tab 进入；空格/Enter/↓ 打开；↑↓ 移动；Home/End 头/尾；Enter 选中；Esc 关闭
- 鼠标：触发器点开/关；点击外部自动关闭；hover 即同步键盘高亮
- 隐藏 `<input type="hidden" name>` 让原生表单 submit 仍可拿到 value（传 `name` 时）

API（与 native event 不同 —— ``onChange`` 直接收 value 字符串）：

```tsx
import { Select } from "@/components/domain/Select";

// 1) <option> children — 与 native 习惯一致
<Select
  value={strategyId}
  onChange={setStrategyId}              // 直接 (value: string) => void
  wrapperClassName="w-full"
  aria-label="策略"
>
  <option value="sma_cross">sma_cross</option>
  <option value="mean_reversion">mean_reversion</option>
</Select>

// 2) options 数组 — label 可以是任意 ReactNode（图标 / 复合排版）
<Select
  value={pageSize}
  onChange={(v) => setPageSize(Number(v) as PageSize)}
  options={[
    { value: "20", label: "20" },
    { value: "50", label: "50" },
    { value: "100", label: "100" },
  ]}
  size="sm"
/>
```

尺寸：`size="md"` (h-8，默认表单用) / `size="sm"` (h-7，分页器 / 工具栏用)。

##### 触发器宽度规则

- 默认 wrapper 是 `relative inline-flex`，**按内容自然收**——不会强行撑宽
- 表单场景需要表单字段满宽时，传 `wrapperClassName="w-full"`
- 工具栏 / 分页器场景**不传宽度**，让 trigger 按内容紧凑（如分页 "20" 选项 ≈ 60px）

##### 弹层宽度规则（避免"trigger 窄、面板宽"的违和）

弹层使用 `min-w-full + w-max + max-w-[20rem]`：

- `min-w-full` —— 至少和触发器一样宽，对齐 left edge
- `w-max` —— 内容更长时按内容自然撑（如 strategy label 比触发器长）
- `max-w-[20rem]` —— 兜底，防止极端长 label 撑出 viewport

> **不要给弹层硬编码 `min-w-[Npx]`**：旧版本曾叠加 `min-w-[7rem]`，导致分页器
> trigger 60px 宽、弹层却被强行撑到 112px，看着特别违和。

> **不要回退到"裸 native + appearance:none"**：那种方案下弹层是 OS 原生外观，
> 违反"系统统一"原则。所有新代码必须用 `Select` 组件。

##### 公共复用清单（其他形似下拉的场景）

凡是"按下打开浮层、选项列表里挑一个"的交互，**统一用 `Select`**，不要再造轮子：

- 表单字段（策略选择、metric 选择…）
- 工具栏 / 分页器（页大小、排序方向…）
- TopBar / 设置区（账户切换、主题切换、语言切换…）
- 弹窗内的二级选择（如 ManualOrderDialog 的 side BUY/SELL）

如出现 "需要可搜索 / 多选 / 异步加载" 的需求，再单独扩展 `Select` 组件，不要在调用处
hack 出第二种自定义弹层。

### 数字格式化

| 类型 | 示例 |
|------|------|
| 金额 | `¥1,000,000.00`（千分位 + 2 位小数） |
| 百分比 | `+0.27%` / `-3.41%`（带正负号） |
| 数量 | `1,234` |
| 时间 | `2026-05-01 15:35`（24h 制） |
| 相对时间 | `5 分钟前`（仅"上次扫描"等场景） |

### 状态徽章

```
[BUY]    绿色
[SELL]   红色
[HOLD]   灰色
[BLOCKED-BUY]  红框 + 内文红色（与 BUY 区分）
[BLOCKED-SELL] 红框 + 内文红色
```

### 日期范围选择

- 预设按钮：`1M / 3M / 6M / 1Y / YTD / MAX`
- 自定义：日历弹层
- 默认：3M

---

## 可视化（图表）规范

### 通用

- 网格线 `--border-subtle`
- 坐标轴文字 `--fg-tertiary`
- Tooltip 背景 `--bg-elevated`，圆角 `--radius-md`，含日期 + 完整数值
- 图例（legend）放图右上角，hover 单独 highlight 一条

### EquityChart（净值曲线）

- 主线：`--accent` 1.5px
- 基准线（若展示对比）：`--fg-muted` 1px 虚线
- 区域填充：`--accent` 5% 透明度
- 缩放：滚轮 / brush 选区
- 标记：手动模拟买入/卖出点显示在曲线上

### CandleChart（日 K）

- 阳线 `--up` 实心
- 阴线 `--down` 实心
- 上下影线 1px
- 副图：成交量条形（同涨跌色）

### 饼图 / 占比图

- 持仓占比 ≥ 5 段时改用条形图
- 颜色循环：`--accent` 系 → `--info` → `--warning` → ...（避免红绿同时出现）

---

## 可访问性

- 所有交互元素 focus 可见（`outline: 2px solid var(--accent)`）
- 涨跌色配合**箭头符号**（▲/▼），不只靠颜色传达
- 所有图表必须可通过键盘 tab 进入并查看 tooltip
- 对比度 ≥ AA（4.5:1 文本，3:1 大文本）

---

## 视觉资产

- 图标库：[Lucide](https://lucide.dev/) 一种就够
- Logo / 品牌：暂用 `▣ QT` 文字标识，留 `web/public/logo.svg` 占位
- 不引入 illustration 插画

---

## 一个完整组件举例：KPI 卡片

```
┌─────────────────────────────────┐
│ 净值                       PAPER │  ← label + 右上角 hint badge
│                                  │
│ ¥999,999.43                      │  ← 大数字 mono / 字体 text-3xl
│                                  │
│ ▼ -0.06%   今日                  │  ← MetricBadge + 时间标签
└─────────────────────────────────┘
```

- 卡片：`bg-surface` + 1px `border-subtle` + 12px 圆角
- 内边距：`20px 24px`
- 数字若变化：右上角短暂 highlight 1.2 秒（accent 描边脉冲）
- 不可点击；如需点击改为 `<Card asChild><Link>` 包裹

---

## 多主题策略

仅深色（v1）；变量化已就绪。
未来加浅色时只改 `--*` 值，组件不动。
