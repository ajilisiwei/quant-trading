# UI 通用规范

> 这是产品级强制约束，**所有页面**必须遵守。开发时如果一项做不到，要么改方案，要么写在
> 该页面 spec 里"特例豁免"段落（不能默默忽略）。

`design-system.md` 定义"长什么样"，本文定义"怎么用、什么场景下做什么"。

---

## 1. 数据加载策略

### 列表必须有"分页 / 无限滚动 / 虚拟滚动"之一

| 列表数据规模 | 策略 | 备注 |
|------------|------|------|
| ≤ 50 条静态 | 一次加载，CSS 滚动 | 例如 watchlist |
| 50–500 条 | **服务端分页**，每页 50 | 历史信号、成交流水 |
| > 500 条 | **虚拟滚动**（`@tanstack/react-virtual`） | 全部股票 5512 条 |
| 无限增量 | **游标分页 + 滚到底加载下一页** | activity log |

**禁止**：

- ❌ `SELECT *` 一次性吐 1000+ 条 → 必崩
- ❌ 客户端 sort/filter 巨表 → 全表已下但慢
- ❌ "查看更多"按钮加载 + 又一个查看更多 + ... 用户没耐心点 5 次

### 表格列必须可见性

- 屏幕宽度收缩时**隐藏次要列**（用 `hidden lg:table-cell` 等响应式）
- 永远保留主键 / 关键金额列
- 提供"密度切换"（紧凑 / 默认）

---

## 2. 响应式 / 移动端适配

### 断点（与 Tailwind 默认对齐）

| 断点 | 像素宽 | 主要适配对象 |
|------|--------|-------------|
| `xs` | < 640 | 手机竖屏（最低 360）|
| `sm` | ≥ 640 | 手机横屏 / 小平板 |
| `md` | ≥ 768 | 平板 |
| `lg` | ≥ 1024 | 笔记本（缩窗）|
| `xl` | ≥ 1280 | **设计基准** —— Bloomberg-like 桌面 |
| `2xl` | ≥ 1536 | 大屏 |

### 关键页面在移动端的降级形态

| 桌面 | 移动 (≤ 768) |
|------|------------|
| 240px Sidebar 固定 | Drawer，⌘ 按钮触发 |
| TopBar `⌘K` 命令面板 | 退化为顶部搜索按钮，跳到全屏 sheet |
| KPI Strip 5 列 | 2 列 + 横向滑动 |
| 持仓表（10 列）| 折叠为卡片：每条持仓一张卡片，关键 4 项 |
| 净值曲线 | 高度从 240px → 160px，区间选择器变 select |
| Tabs 4 个 | 横向滚动条 |
| 数字 `text-3xl` (28px) | 降到 `text-2xl` (24px) |
| 数据表 hover 效果 | 改 active（`:active`）|

### 触摸目标最小尺寸

- 任何可点击元素 ≥ **44×44 px**（iOS HIG）
- 表格行点击区域至少 36×width

---

## 3. Loading 状态 — "永不让用户怀疑系统卡住"

### 三档时长，三种反馈

| 时长 | 反馈 | 实现 |
|------|------|------|
| < 200ms | **不显示**任何 loading | 直接展示结果 |
| 200ms – 1s | **Skeleton** 占位（不是 spinner）| `<Skeleton className="h-6 w-32" />` |
| 1s – 5s | Skeleton + 顶部 1px 进度条 | `<TopProgressBar />`（参考 nprogress）|
| > 5s | 进度百分比 + 取消按钮 | 后台任务模式 |

### 强制规则

1. **任何按钮触发的请求** 必须立刻把按钮置 disabled 并加 `<Spinner size="xs" />`
2. **数据卡片刷新** 用 `data-stale` 半透明不闪烁（避免 flash of empty content）
3. **首屏 SSR** 不能空白；用 React Server Components 或 Loading boundary 提供 Skeleton
4. **乐观更新**：watchlist 增删 / 风控规则修改 → UI 先变，失败再 rollback + toast
5. **防止抖动**：宽高确定的卡片，loading 时也保持同样的宽高
6. **避免 spinner-only**：除"按钮内 inline spinner"外，单独一个大 spinner 不允许出现
7. **数据自动刷新** 不可抢焦点 / 不可重置滚动位置 / 不可关闭已打开的 popover

### React Query 默认配置

```ts
{
  staleTime: 30_000,
  gcTime: 5 * 60_000,
  retry: 1,
  refetchOnWindowFocus: true,
  refetchOnReconnect: true,
}
```

实时性高的查询（账户当日盈亏）单独配 `refetchInterval: 5000`，但**仅在 tab 可见时**轮询。

---

## 4. 弹窗 / 对话框 / 通知 —— 三类一律统一

### 必须用 shadcn/ui 提供的，不能自创

| 用途 | 组件 | 触发位置 | 自动消失 |
|------|------|---------|---------|
| **结果反馈**（成功 / 信息）| `Toast`（`Sonner`）| 右下 | 5s |
| **错误反馈**（API 失败、校验未通过）| `Toast` 红色变体 | 右下 | 不消失，需点 X |
| **不可逆操作确认**（删除、清空、强制提交）| `Dialog`（modal） | 中央 | 不消失 |
| **查看 / 编辑详情** | `Sheet`（侧边抽屉） | 右侧 | ESC 或点遮罩关闭 |
| **行内即时校验提示** | `<FormMessage>` 红字 inline | 输入框下方 | 实时 |
| **页面级阻塞错误**（500 / 数据缺失）| `Alert` 嵌入式卡片 | 原位替换 | 持续 |
| **轻量提示信息** | `Tooltip`（hover）| 元素旁 | 鼠标移开 |

### 强制规则

1. 一次同时**最多 3 个 toast**，超过自动堆叠
2. **不可逆操作** 必须 Dialog，且确认按钮要：
   - 显示具体的影响（"将删除 5 条记录" / "现金减少 ¥2,264.57"）
   - 确认按钮**默认不聚焦**（避免误回车）
   - 危险操作的按钮用 `--down` 红色
3. **绝不使用** `window.alert/confirm/prompt` —— 永远 Dialog
4. **Sheet 内嵌套 Dialog 允许**，但不能 Dialog 内嵌 Sheet
5. 所有弹层 ESC 必须关闭（除非内部有未保存的修改，先弹"确认放弃"）

### Toast 文案规范

```
✓ 成交 #1 已写入            (5s)
✓ 风控规则已保存            (5s)
✗ 推送飞书失败：19024 关键词缺失  (要点 X 关闭，提供"复制错误码"按钮)
ℹ 数据更新完成 · 5 只 watchlist  (5s)
```

不允许：

- "操作成功" ❌（不具体）
- "Error: TypeError ..." ❌（用户看不懂）
- "🎉 太棒了！" ❌（夸张语气）

---

## 5. 错误处理（API + 表单 + 渲染）

### API 错误三级处理

| 错误类型 | 表现 | 例子 |
|---------|------|------|
| **网络中断 / 5xx** | inline alert（卡片内）+ "重试"按钮 + 自动 3 次指数退避重试 | broker 短暂不可读 |
| **业务异常 4xx** | toast 错误 + 错误码 + 跳转/操作建议 | INSUFFICIENT_CASH |
| **未处理异常** | Error Boundary 捕获 + 显示 request_id | 用户截图给开发 |

### 显示要求

- 永远展示 `error.code` + `error.message` + `request_id`
- **永远提供 retry**（除非是输入校验问题）
- 部分模块失败时，**不影响其他模块** 渲染

### 表单错误

- **实时校验**（onChange + debounce 200ms）
- 字段下方红字 inline，不弹层
- 提交按钮在表单未通过时 disabled
- 提交失败保留所有已填值（不可清空）

---

## 6. 数字 / 货币 / 日期格式化

集中放 `web/lib/format.ts`，**禁止**散落在组件里写 `value.toFixed(2)`。

### 金额（按 currency 选择符号 + 小数位）

```ts
formatAmount(999999.43, "RMB")  // ¥999,999.43
formatAmount(0.005432, "USDT")  // ₮0.0054
formatAmount(-55.20, "RMB", { sign: true })  // −¥55.20
```

后端来源：`markets/currency.py:format_amount()`。前端镜像实现，规则一致。

### 数量（按 market 选择精度）

```ts
formatQuantity(100, "ASHARE")    // 100
formatQuantity(0.0001, "BINANCE")  // 0.0001
```

### 百分比

```ts
formatPercent(0.27)   // +0.27%
formatPercent(-3.41)  // −3.41%
formatPercent(0)      // ±0.00%
```

**绝不** 用 `+` 号字符表示负号 `-`。**用 Unicode `−`** (U+2212)，等宽更好看。

### 日期 / 时间

| 场景 | 格式 |
|------|------|
| 完整时间戳 | `2026-05-01 14:35:12` |
| 仅日期 | `2026-05-01` |
| 表格内紧凑 | `04-30 14:35` |
| 相对时间（仅"上次扫描" 等场景）| `12 分钟前` / `刚刚` / `昨天 15:30` |

绝对时间用 mono 字体；相对时间允许 sans。**时区** 默认 Asia/Shanghai，UI 不显示但 tooltip 显示 ISO 完整时间戳。

### 涨跌色 + 符号双重传达

```
▲ +0.27%   绿色 #22C55E
▼ −0.06%   红色 #EF4444
±  0.00%   灰色 #9CA3AF
```

颜色弱视用户也能看懂方向。

---

## 7. 空态（Empty State）

每个有数据列表的位置必须设计空态：

```
<EmptyState
  icon={<InboxIcon />}
  title="今日无信号触发"
  description="Watchlist × 策略均未命中。上次扫描 14:35"
  action={{ label: "立即扫描", onClick: scan }}
/>
```

- 永远有**说明文字**（不是空白图）
- 永远有**主操作 CTA**（除非真的无操作可做）
- 不展示空表格 / 空图表

---

## 8. 键盘导航

桌面用户必须能不用鼠标完成所有主要任务。

| 快捷键 | 行为 |
|------|------|
| `⌘K` / `Ctrl+K` | 全局命令面板 |
| `⌘Enter` | 表单提交（在 dialog 中） |
| `Esc` | 关闭 dialog / sheet / popover |
| `?` | 显示快捷键帮助 |
| `⌘1` ~ `⌘7` | 切换 7 个一级页面 |
| `Tab` / `Shift+Tab` | Focus 顺序合理 |
| `↑` / `↓` | 表格行选中（聚焦时）|
| `Enter` | 激活 focus 元素 |
| `Space` | 切换 checkbox / switch |

### 焦点环

所有交互元素 focus 时显示 2px emerald outline（不是浏览器默认的蓝色）。

---

## 9. Optimistic Updates（乐观更新）

写操作触发 UI 立即反映，后端失败回滚。

适用场景：
- ✅ Watchlist 增删（结构清晰，回滚简单）
- ✅ 风控规则保存（PATCH 后 UI 已更新）
- ✅ 标记 / 收藏 / 切换密度

**不适用**：
- ❌ 模拟下单（涉及金额，必须等服务端返回）
- ❌ 网格搜索 / 回测（结果未知）

---

## 10. 长任务（> 5s）

任何耗时超 5 秒的任务必须：

1. 后台执行（异步任务 + task_id）
2. 提供进度（百分比 + 当前步骤文字）
3. **可取消**（DELETE `/api/tasks/{id}`）
4. 完成后通知（toast + Activity Log 一条）
5. 可在"运行中任务"面板看到状态

例：网格搜索 9 组合（耗时 ~30s）：

```
┌─ 网格搜索 · SmaCross @ 600506 ────────────────┐
│ 进度:  ████████████░░░░░░░░  6 / 9            │
│ 当前: fast=8 slow=20  ·  剩余 ~10s            │
│                                  [取消] [后台]│
└──────────────────────────────────────────────┘
```

---

## 11. 数据陈旧提示

如果显示的数据**不是实时**，UI 必须明确标识：

```
净值曲线（含基准对比）              ⓘ 数据最新 04-30
```

- **超过 1 个交易日** 没新数据 → 黄色徽章
- **超过 7 天** → 红色徽章 + 阻塞性 alert

---

## 12. 防误操作 / 二次确认

### 必须 Dialog 二次确认的操作

- 删除任何数据（持仓行 / watchlist 项 / 配置文件备份）
- 清空 PaperBroker 数据库
- 关闭日亏损熔断（增加风险）
- 修改单股仓位上限到 > 50%
- 强制突破风控规则下单（"我已知晓"勾选 + 二次确认）
- 推送到生产飞书 webhook（在测试环境时）

### 二次确认 Dialog 要求

```
┌─ 确认操作 ─────────────────────┐
│ 你将清空 PAPER 账户：           │
│  • 持仓 1 只（当前市值 ¥2,264）  │
│  • 流水 2 条                    │
│  • 净值快照 30 条               │
│                                 │
│ 此操作不可撤销。                │
│                                 │
│  键入 PAPER 确认：[       ]    │
│                                 │
│         [取消]  [确认清空]      │
└─────────────────────────────────┘
```

- 显示具体影响范围
- 危险按钮 `--down` 红色
- **不预聚焦**确认按钮
- 重大操作要求"键入特定文字"才能解锁按钮

---

## 13. 表格通用规范

### 必备能力

- 排序（点列头，单列）
- 列宽拖拽（持久化到 localStorage `table:<id>:widths`）
- 密度切换（紧凑 / 默认）
- 列显隐切换（齿轮按钮）
- CSV 导出
- 行点击跳详情 / 行右键 context menu

### 视觉规则

- 行高紧凑型 36px / 默认 48px
- 行 hover：左 4px emerald 边条
- 数字列右对齐 + mono
- 文字列左对齐
- 状态列居中
- 空态行不展示（用 EmptyState）

### 长字段

- 超长文本 truncate + tooltip 显示完整内容
- 不允许折行造成行高跳动

---

## 13.5 列表 / 表格 + 分页 标准布局（强制）

> 这是为了让所有页面**视觉对齐、不漂浮、不跳动**而定的硬性规范。
> 反例：列表只占内容高度，右侧详情区有大段空白；分页器没贴底，悬浮在列表和页脚之间。
>
> 参考良好实例：
> `AccountsPage.tsx · AccountList`、`AccountPage.tsx · 持仓/流水表`、
> `MarketPage.tsx · 全部股票`、`SignalsPage.tsx`、`ResearchPage.tsx`、
> `ChatPage.tsx · AnalysisHistoryList`。

### 1. Frame 布局

所有 "标题 + 列表 / 表格" 都用 `<Frame title meta contentClassName>`：

```tsx
<Frame title="账户列表" meta={`${items.length}`}>
  <div className="px-2 pb-3 overflow-y-auto max-h-[calc(100vh-260px)] min-h-[400px]">
    {/* 列表 */}
  </div>
</Frame>
```

- `title` —— 左上装饰标题 `[ block_name ]`
- `meta` —— 右上元信息（总数 / 状态）
- `contentClassName` —— 自定义内容容器（必要时覆盖默认 `pt-6`）

### 2. 列表容器 `max-h` + `min-h` 计算公式

**容器必须**：`overflow-y-auto`（+ 可选 `overflow-x-auto`）+ `border-t border-line-subtle`（紧贴 Frame 标题下方）+ `max-h-[calc(100vh-XXXpx)]` + `min-h-[260~400px]`。

XXX 的取值参考（含 TopBar / PageHeader / 顶部 KPI 等占用）：

| 场景 | offset | 备注 |
|------|--------|------|
| 顶部仅 PageHeader（窄 sidebar 列表） | 260 ~ 340 | 例：`AccountList` 用 260；`AnalysisHistoryList` 用 340 |
| Header + 单层 KPI 条 | 380 ~ 440 | 例：`MarketPage` 用 420；`SignalsPage` 用 420 |
| Header + KPI + 筛选/选项卡 | 460 ~ 540 | 例：`AccountPage` 持仓表 540；`ResearchPage` 460 |
| Header + 大图表 + 筛选 | 680 ~ 760 | 例：`AccountsPage` 持仓表 680；`BacktestPage` 720~760 |

`min-h` 取值：**侧栏列表用 300~400**（保证视觉占满左侧）；**主区表格用 260~300**（小屏不至于过窄）。

**禁止**：

- ❌ 固定 `max-h-[480px]` 这种像素值（在 1080p / 1440p / 2k 显示器表现不一致）
- ❌ 不设 `max-h` 让内容把页面撑高
- ❌ 不设 `min-h` 让小数据集时列表收缩成两三行

### 3. Pagination 位置（贴底，不悬浮）

`<Pagination>`（`web/components/domain/Pagination.tsx`）**必须放在滚动容器外部**，紧贴列表下边缘：

```tsx
<Frame title="...">
  <div className="overflow-y-auto max-h-[calc(100vh-440px)] min-h-[300px]">
    <table>...</table>
  </div>
  <Pagination
    pageIndex={p} pageSize={ps}
    total={N} totalPages={Math.ceil(N / ps)}
    isFetching={q.isFetching}
    onPageChange={setP}
    onPageSizeChange={setPs}
  />
</Frame>
```

**侧栏列表（带 sticky 底部分页）模式**：当 Frame 高度被 grid 拉满、分页要永远贴底时：

```tsx
<Frame title="历史分析" meta={`${total} 条`}>
  <div className="px-2 pb-2 flex flex-col gap-2">
    <ul className="flex-1 overflow-y-auto max-h-[calc(100vh-340px)] min-h-[300px]">...</ul>
  </div>
  {total > 0 && (
    <div className="px-2 pb-2 mt-auto">
      <Pagination ... pageSizeOptions={[20, 50]} />
    </div>
  )}
</Frame>
```

要点：`flex-col` 让分页位于列表之后；`mt-auto` 把分页推到底部；列表自身 `overflow-y-auto + max-h` 撑满主区。

### 4. 默认 pageSize 选项

`Pagination` 默认 `[20, 50, 100]`。特殊场景：

- **窄侧栏列表**（260~320px 宽）建议传 `pageSizeOptions={[20, 50]}` 避免超长滚动
- **导出场景**（CSV 全量）按真实需要给 `[50, 100, 200]`

`pageSize` 初值 = **20**（不要 10——太小导致频繁翻页）。

### 5. 空态 / 加载态

每个列表必有空态 + 加载态，组件位于 `web/components/domain/States.tsx`：

```tsx
{q.isLoading && <SectionSkeleton height={120} />}
{q.error && <ErrorBanner error={q.error as Error} />}
{!q.isLoading && items.length === 0 && (
  <EmptyState
    title="暂无历史分析"
    description="先在右侧搜索一只股票，分析结果会自动落库"
    action={{ label: "去分析", onClick: ... }}  // 可选
  />
)}
```

- `SectionSkeleton` 用于卡片内 placeholder（不要单独大 spinner）
- `EmptyState` 必含 `title + description`；有可做的操作就加 `action`
- 列表为空时 **绝不渲染表头** 和分页器（避免显示 "0–0 / 0"）

### 6. 多栏对齐（grid 双栏 / 三栏页面）

页面用 `grid grid-cols-[XXXpx_minmax(0,1fr)]` 布局时：

- 左栏（窄侧栏）`max-h` offset **较小**（260~340），让列表填满整列高度
- 右栏（详情区）由内容自然撑高；不要给右栏强制 max-h
- 如需 "左右等高"，给左栏 `Frame` 的内容 `flex-col + flex-1` 列表 + `mt-auto` 分页

---

## 14. 表单通用规范

### 必备能力

- 实时校验 + 提交校验
- 关闭未保存提醒
- 默认值合理
- 错误聚焦到第一个错误字段

### 字段类型规范

| 类型 | 控件 | 占位提示 |
|------|------|----------|
| 整数 | `<input type="number">` + step | `100` |
| 金额 | 自定义带符号 `¥ 1,000.00` | `¥ 0.00` |
| 百分比 | 自定义 `30%` | `0%` |
| 日期 | DatePicker | `2026-01-01` |
| 区间 | DateRangePicker | `2026-01-01 → 2026-04-30` |
| 选择 | Select / Combobox | 必须有 `placeholder` |
| 多选 | Checkbox / MultiSelect | |
| 滑块 | Slider + 数字输入并存 | |

---

## 15. 多市场 UX（为加密扩展预留）

随着 `markets/` 抽象引入，UI 顶部应有：

### Market Switcher（顶部 chip 组）

```
┌─────────────────────────────────────┐
│ MARKETS:  [ALL] [A股] [BINANCE]     │
└─────────────────────────────────────┘
```

- 切换后所有 KPI / 列表 / 图表自动 filter
- 默认 `ALL`
- 每个 chip 旁带"启用 / 禁用"小图标（来自 config.markets）

### 货币符号 / 数量精度自动切换

- KPI / 表格不再硬编码 `¥` —— 从 `Symbol.quote` 读
- 数量列按 `Symbol.market` 决定小数位
- 实施：`<Amount value={...} quote={symbol.quote} />` 等业务组件包装

### 市场状态徽章

- 顶部状态灯增加"当前市场"项（A 股 OPEN / BINANCE OPEN）
- 状态来自 `markets.calendar.status()`
- 跨市场（多个市场都启用）时显示混合状态

---

## 16. 性能预算

| 指标 | 目标 |
|------|------|
| 首屏 LCP | < 1.5s（本机）|
| 交互响应 | < 100ms |
| 路由切换 | < 200ms |
| 单查询 API | < 200ms（不含网络） |
| 表格渲染 50 行 | < 50ms |
| 净值曲线 1 年（~250 点） | < 100ms |

超过这些预算的页面必须分析 + 优化；不允许"慢就慢"。

---

## 17. 可访问性

### WCAG AA 最低标准

- 文字对比度 ≥ 4.5:1
- 大文字（≥ 18.66px / 14pt 加粗）≥ 3:1
- **不只用颜色传达** 状态 / 涨跌（永远配箭头 / 图标）
- 所有图片有 `alt`
- Focus ring 永远可见
- 键盘可达所有交互元素

### 屏幕阅读器友好

- 表格 `<th scope="col">`
- 表单 label 关联 input
- 状态变化有 `aria-live="polite"` 通知
- 数字大字号要 `aria-label="¥999,999.43 净值"`

---

## 18. 国际化（i18n） — v1 仅做骨架

第一版仅中文（zh-CN），但所有文案放 `web/lib/i18n/zh.ts`，组件 import key 而非硬编码字符串。

```ts
// 不要：<button>立即扫描</button>
// 要：<button>{t.scan_now}</button>
```

未来加英文 / 繁体只需新增字典。

---

## 19. 主题（暗 / 亮）

- v1 仅暗色，但**所有颜色必须用 CSS variable**
- 不允许 `text-white` / `bg-black` 直接写死
- 切换暗 / 亮只改 `:root` 变量值

---

## 20. 文件下载（CSV / JSON）

- CSV 包含 BOM（防中文 Excel 乱码）
- 文件名带时间戳：`account-trades-20260501-1435.csv`
- 大文件（> 5MB）使用 streaming download
- 下载触发后按钮短暂 disabled + spinner

---

## 21. 安全

### 表单

- 密码 / token 等字段使用 `<input type="password">` 或 mask 显示
- **绝不**回显完整 webhook URL，永远脱敏：`https://...hook/****`

### 危险操作

- 必须 Dialog + 二次确认
- 涉及不可逆变化的按钮必须用 `--down` 红色
- 表单字段写"`y`-然后回车"不算二次确认

### XSS 防护

- 用户输入永远经过 React 自动转义
- `dangerouslySetInnerHTML` **零使用**（除非渲染受信任的 markdown / yaml）

---

## 22. 一致性 checklist（PR Review 时核对）

- [ ] 列表是否有合适分页 / 虚拟滚动
- [ ] 移动端 ≤ 768 是否可用（不是好用，是可用即可）
- [ ] Loading 是否覆盖 4 档（< 200ms / Skeleton / 进度 / 长任务）
- [ ] 弹窗是否用项目统一组件（Toast / Dialog / Sheet / Alert）
- [ ] 错误处理是否给出 retry + 错误码 + request_id
- [ ] 数字 / 日期 / 货币是否走统一 format 函数
- [ ] 空态文案 + CTA 是否有
- [ ] 键盘可达 + ESC 关闭弹层
- [ ] 涨跌色 + 箭头双重传达
- [ ] 表格列宽 / 排序 / 密度切换是否齐全
- [ ] 不可逆操作是否有 Dialog 二次确认
- [ ] 数据陈旧提示是否生效
- [ ] 文案没有"成功 ✓ 太棒了"等夸张语气
- [ ] 性能预算（LCP / 响应）满足
