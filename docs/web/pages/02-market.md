# Page 02 · Market

> 股票查询、watchlist 管理、单股行情详情。

## 路由

- `/market` — 列表（默认 tab: Watchlist）
- `/market/[code]` — 单股详情

---

## `/market`

### KPI

| KPI | 显示 |
|-----|------|
| Watchlist | `3` |
| 已下载日线 | `3 / 5512`（仅展示用） |
| 数据完整率 | `100%`（watchlist 都最近一交易日有数据） |
| 最新交易日 | `2026-04-30` |

### Tabs

```
[ Watchlist ]   [ 全部股票 ]
```

### Watchlist 表

| code | name | 最新收盘 | 涨跌幅 | 成交量 | 数据完整 | 操作 |
|------|------|---------|--------|--------|---------|------|
| 600506 | 统一股份 | 22.64 | +0.27% | 6.4M | ✓ | ⋯ |

操作菜单：查看详情 / 跑回测 / 跑信号扫描 / 移除

右上角操作：

- `[+ 添加股票]` 弹出搜索 popover（按 code/name/拼音首字母 fuzzy）
- `[批量更新数据]` —— 触发 watchlist 全部数据刷新，进度条显示

### 全部股票

参考 watchlist 表，但：

- 数据来自 `/api/market/stocks`（约 5500 行）
- **必须开启虚拟滚动**（`@tanstack/react-virtual`）
- 顶部强搜索框（与 ⌘K 共享逻辑）
- 每行没有"涨跌幅"（除非已下载日线）；没下过的显示"未下载 / 立即下载"按钮

### 空态

- watchlist 空：占位卡 + "去添加你关注的股票" + 跳转添加 popover

---

## `/market/[code]`

### 顶部 PageHeader

```
[← 返回] 统一股份 (600506)         [+ 加入 watchlist] [跑回测] [跑信号]
                上海主板 · 食品饮料
```

如已在 watchlist：按钮变 `[移除 watchlist]`。

### KPI

| KPI | 显示 |
|-----|------|
| 最新收盘 | `22.64`（带涨跌幅） |
| 区间涨幅 | `+1.26%`（基于当前选定区间） |
| 平均成交量 | `27.5M` |
| 已下载样本 | `77 个交易日 (2026-01-05 ~ 2026-04-30)` |

### 主图：日 K 线

数据：`GET /api/market/stocks/{code}/daily`

- 主图：蜡烛图（阳/阴线）
- 副图：成交量条形（同色）
- 区间选择：`1M / 3M / 6M / 1Y / MAX` + 自定义日历
- 鼠标移动十字线 + tooltip（OHLCV）
- 缩放：滚轮 / brush
- **可选叠加指标**（v1.5）：MA5 / MA20 / 布林带

### 数据表

最近 60 个交易日，可下钻到 MAX。

| date | open | high | low | close | volume | amount | change% |

支持点击列名排序、列宽拖拽。

### 快捷入口区

- "在该股上跑 SmaCross 默认参数回测"  → 直跳 `/backtest/single?code=600506&strategy=sma_cross`
- "用所有策略扫描该股是否有信号" → 立即调 `_scan_one` 类似接口，结果就地展示

---

## 关联接口

| 用途 | API |
|------|------|
| 全部股票 | `GET /api/market/stocks` |
| 搜索 | `GET /api/market/stocks/search?q=...` |
| 单股详情 | `GET /api/market/stocks/{code}` |
| 日线 | `GET /api/market/stocks/{code}/daily` |
| 单股刷新 | `POST /api/market/stocks/{code}/refresh` |
| Watchlist | `GET /api/market/watchlist` 等 |
