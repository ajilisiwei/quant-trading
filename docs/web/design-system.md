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

#### 表格高度与滚动（强制）

按"是否分页"区分两条规则——**只能选一种高度边界**，避免双重压缩造成行间空白。

##### 1) 非分页表（一次性渲染，行数可能膨胀）

容器 **必须** 设 `max-h` + 内部滚动，避免无限增长把页面撑出 viewport。

- 容器 `max-h-[420px]`（默认）/ `max-h-[60vh]`（Detail / 主区表）/ `max-h-[300px]`（dashboard 侧栏 mini 表）
- 容器 `overflow-y-auto`；横向数据多时同时 `overflow-x-auto + min-w-[N]px`
- `<thead>` 必须 `sticky top-0 z-[1]` + 显式背景（`bg-surface` 或 `bg-elevated`）防止滚动穿透
- 容器须有 1px `border-line-subtle` 让滚动区视觉闭合

```tsx
<div className="overflow-x-auto overflow-y-auto max-h-[420px] border border-line-subtle">
  <table className="w-full text-[11px] min-w-[640px]">
    <thead className="sticky top-0 z-[1] bg-surface">…</thead>
    <tbody>…</tbody>
  </table>
</div>
```

##### 2) 分页表（pagination 已限定每页行数）

**不要再叠 `max-h` / `overflow-y` / `sticky thead`**——pagination 已经是唯一高度边界。
叠加会出现"20 行 × 28px = 560px 被压到 max-h=420px 内部滚动"的尴尬效果，
下方看起来留白过多，并破坏 pagination 的语义。页面级别滚动负责整体溢出。

- 容器 仅 `overflow-x-auto`（窄屏横向数据多时）+ 1px `border-line-subtle`
- 不设 `max-h`、`overflow-y`、`sticky thead`
- 高度由 `pageSize × 行高` 决定；pageSize 选项（20 / 50 / 100）隐含视觉规模

```tsx
<div className="overflow-x-auto border border-line-subtle">
  <table className="w-full text-[11px] min-w-[640px]">
    <thead>…</thead>
    <tbody>…</tbody>
  </table>
</div>
<Pagination ... />
```

##### 3) 行数 ≤ 单屏（≈ 12 行）的小表

两种规则都不必。直接渲染，让自然高度收尾。

### 受控控件 — 严禁裸用 `<select>`

> **所有下拉框必须使用 `components/domain/Select`**；裸用 native `<select>` 会带入操作系统默认外观，与 design tokens 完全不协调（macOS 灰色立体按钮 / Windows 白底箭头），且暗色主题下基本不可读。

`Select` 组件内部仍使用原生 `<select>`，但通过 `appearance: none` 抹掉系统外观，保留：

- 键盘可达性（`Tab`/方向键全部正常）
- 移动端 native picker（iOS / Android 各自的滚轮）
- 屏幕阅读器语义

视觉规范与 `<input>` 完全对齐：mono / 12px / `bg-base` / 1px `border-line-subtle` / focus 收缩到 accent。右侧自绘 lucide `ChevronDown` 替代系统箭头。

```tsx
import { Select } from "@/components/domain/Select";

<Select value={v} onChange={(e) => setV(e.target.value)} wrapperClassName="w-full">
  <option value="a">A</option>
  <option value="b">B</option>
</Select>
```

尺寸：`size="md"` (h-8，默认表单用) / `size="sm"` (h-7，分页器 / topbar 用)。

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
