# Sprint 18 Phase B — A 股市场速览（Market Brief）

> **目标**：把『盲眼做 A 股』升级到『有 A 股关键数据武装』 — 每天盘后
> 自动汇总涨停板 / 龙虎榜 / 北向资金 / 资金流向 / 题材板块 / 大盘宽度
> 等核心情绪数据，用专业交易员视角生成日报 + Web 仪表盘 + 飞书推送。
>
> **分支**：`feature/sprint-18-ashare-trader-data`（继续 Phase A 之后）
> **预计工期**：8-10 天（含 FE）
> **状态**：📝 设计 v1（待 review）

---

## 1. 背景 & 用户故事

经过 Phase A，回测数字已经可信（fee_model_version=2）。但**实盘决策仍盲眼**：

> 用户每天 17:30 之后想知道：
> 1. 今天**整体市场**情绪如何？是普涨 / 普跌 / 分化？
> 2. **题材轮动**到哪了？哪些板块在主升浪？
> 3. **聪明钱**（北向 / 游资 / 机构席位）今天买了什么？
> 4. 我的**自选股 / 持仓股**今天处于什么风险水位？
> 5. 明天**操作倾向**该是进攻 / 平衡 / 防御？

现在系统给不了这五个答案。Phase B 解决。

---

## 2. 数据源全景（已探活，AKShare 1.18.59）

> 24 个核心接口已可用，分四类：

### 2.1 涨跌停（情绪温度计）

| 接口 | 用途 | 关键字段 |
|---|---|---|
| `stock_zt_pool_em` | 当日涨停股 | 代码 / 涨幅 / 封板资金 / 首次封板时间 / 最后封板时间 / **连板数** / 炸板次数 / 所属行业 |
| `stock_zt_pool_dtgc_em` | 当日跌停股 | 代码 / 跌幅 / 封单金额 |
| `stock_zt_pool_zbgc_em` | 炸板股（曾涨停后破板） | 代码 / 涨速 / 炸板次数 |
| `stock_zt_pool_strong_em` | 强势股 | 代码 / 涨幅 / 涨速 |

**衍生指标**：
- 涨停家数 / 跌停家数 → 市场宽度
- 连板梯队（1板 / 2板 / 3板 / 4板+）→ 市场赚钱效应
- 涨停板块分布 → 主线板块识别
- 炸板率 = 炸板数 / (涨停 + 炸板) → 接力意愿

### 2.2 龙虎榜（聪明钱跟踪）

| 接口 | 用途 |
|---|---|
| `stock_lhb_detail_em` | 当日上榜股票 + 营业部明细 |
| `stock_lhb_stock_detail_em` | 单股龙虎榜历史 |
| `stock_lhb_jgmmtj_em` | 机构席位买卖统计 |
| `stock_lhb_jgstatistic_em` | 机构席位活跃排名 |

**衍生指标**：
- 知名席位识别（人工白名单 ~50 个）：章盟主、孙哥、葛卫东、赵老哥、欢乐海岸、量化席位等
- 机构净买入 vs 游资净买入对比
- 龙虎榜净买额 Top N
- 热门席位最新动向（"⚠️ 章盟主席位今日新进 600506"）

### 2.3 资金流向（动量跟踪）

| 接口 | 用途 |
|---|---|
| `stock_hsgt_fund_flow_summary_em` | 沪股通 + 深股通当日净流入汇总 |
| `stock_hsgt_hold_stock_em` | 北向持股个股明细（持股市值 / 占比变动） |
| `stock_hsgt_hist_em` | 北向历史净流入序列 |
| `stock_individual_fund_flow_rank` | 全市场主力资金流入榜 |
| `stock_individual_fund_flow` | 单股资金流向（主力 / 大单 / 中单 / 小单） |
| `stock_market_fund_flow` | 大盘资金流向汇总 |
| `stock_sector_fund_flow_rank` | 板块资金流入排名 |
| `stock_sector_fund_flow_hist` | 板块资金流历史 |
| `stock_margin_detail_szse` | 融资融券明细（杠杆资金动向） |

**衍生指标**：
- 北向当日净流入 / 净流出
- 北向连续 N 日加仓 / 减仓的个股 Top N
- 主力资金净流入 Top 20 个股
- 主力净流入板块 Top 5
- 个股主力净占比（主力净流入 / 成交额）
- 持仓股资金面健康度

### 2.4 大盘 + 板块 + 舆情

| 接口 | 用途 |
|---|---|
| `stock_zh_index_spot_em` | 指数实时快照（沪深） |
| `stock_zh_index_daily_em` | 指数日线 |
| `stock_sse_summary` / `stock_szse_summary` | 沪 / 深市场总览（成交额 / 涨家 / 跌家 / 总市值） |
| `stock_board_industry_name_em` | 行业板块涨跌 + 领涨股 |
| `stock_board_concept_name_em` | 概念板块涨跌 + 领涨股 |
| `stock_zh_a_st_em` | 当日 ST 名单 |
| `stock_news_main_cx` | 财联社主要新闻 |

**衍生指标**：
- 上证 / 深证 / 创业板 涨跌幅 + 量比
- 市场宽度（涨家 / 跌家 / 平盘 / 涨停 / 跌停）
- 题材热度排行（行业 + 概念）
- 领涨 / 领跌板块 + 龙头股
- 当日宏观 / 政策头条（财联社）

---

## 3. 架构分层

```
┌────────────────────────────────────────────────────────┐
│  Web UI（Next.js）：「市场速览」新页面                    │
│  ┌──────────────────────────────────────────────────┐  │
│  │  KPI 卡: 大盘 / 涨停数 / 北向 / 情绪指数          │  │
│  │  连板梯队图  ·  板块热力图  ·  资金流向 Top N    │  │
│  │  龙虎榜知名席位  ·  自选 / 持仓股观察            │  │
│  │  AI 综合判断（折叠）  ·  历史对比                │  │
│  └──────────────────────────────────────────────────┘  │
└──────────────────────┬─────────────────────────────────┘
                       │ /api/market-brief/today
                       │ /api/market-brief/{date}
                       ▼
┌────────────────────────────────────────────────────────┐
│  报告层  scripts/market_brief_pipeline.py              │
│  ┌──────────────────────────────────────────────────┐  │
│  │  1. 调聚合层产出 MarketBriefSnapshot              │  │
│  │  2. 调 LLM 生成专业风格『盘后总结』markdown        │  │
│  │  3. 落库 data/market_brief/{YYYY-MM-DD}.parquet   │  │
│  │  4. 飞书推送（卡片摘要 + 链接到 Web）              │  │
│  └──────────────────────────────────────────────────┘  │
└──────────────────────┬─────────────────────────────────┘
                       │
                       ▼
┌────────────────────────────────────────────────────────┐
│  聚合层  analytics/market_brief.py                     │
│  ┌──────────────────────────────────────────────────┐  │
│  │  build_market_snapshot(date) -> MarketSnapshot   │  │
│  │  · 串行调下面 fetcher，失败 fail-open             │  │
│  │  · 衍生指标: market_breadth / lianban_ladder /   │  │
│  │    sentiment_score / sector_rotation             │  │
│  │  · 自选 / 持仓上下文 join                          │  │
│  └──────────────────────────────────────────────────┘  │
└──────────────────────┬─────────────────────────────────┘
                       │
        ┌──────────────┼──────────────────────────┐
        ▼              ▼                          ▼
┌──────────────┐ ┌──────────────┐ ┌──────────────────┐
│ data/zt_pool │ │ data/lhb_    │ │ data/fund_flow   │
│ (P0-1)       │ │ fetcher      │ │ (P0-3)           │
│              │ │ (P0-2)       │ │                  │
│ + 知名席位   │ │              │ │                  │
│ 白名单 yaml  │ │              │ │                  │
└──────────────┘ └──────────────┘ └──────────────────┘
        │              │                          │
        └──────────────┴──────────────────────────┘
                       ▼
              data/cache.py (JSONCache TTL 30min)
                       │
                       ▼
                   AKShare
```

**分层规则**：
- 每个 fetcher 独立模块，无相互依赖；失败兜底 → 返回空 + WARNING 日志
- 聚合层串行调 fetcher，**单源失败不影响其它源**（fail-open）
- 报告层调 LLM 生成 markdown；LLM 失败时降级到模板化结构化输出
- 落库 parquet（每日一份），Web 直接查；不命中再回源（24h 缓存）

---

## 4. 数据 Schema

### 4.1 文件落地

```
data/
├── zt_pool/{YYYY-MM-DD}.parquet            # 涨停 + 跌停 + 炸板 + 强势
├── lhb/{YYYY-MM-DD}.parquet                # 龙虎榜全表
├── fund_flow/
│   ├── individual/{YYYY-MM-DD}.parquet     # 个股资金流向
│   ├── sector/{YYYY-MM-DD}.parquet         # 板块资金流
│   ├── north/{YYYY-MM-DD}.json             # 北向当日 + 历史
│   └── market/{YYYY-MM-DD}.json            # 大盘资金流
└── market_brief/
    ├── {YYYY-MM-DD}.json                   # 完整 MarketSnapshot（含分析）
    └── reports/{YYYY-MM-DD}.md             # AI 生成的 markdown 日报
```

### 4.2 核心数据结构（Pydantic）

```python
class MarketBriefSnapshot(BaseModel):
    """市场速览快照（一日一份，落 JSON）。"""
    date: date
    captured_at: datetime
    # 1. 大盘
    indices: list[IndexSpot]           # 上证 / 深证 / 创业板 / 科创 50
    market_breadth: MarketBreadth      # 涨家/跌家/平盘/涨停/跌停
    # 2. 涨跌停
    zt_pool: ZTPoolView                # 涨停股列表 + 连板梯队 + 板块分布
    dt_pool: list[DTStock]             # 跌停
    zb_pool: list[ZBStock]             # 炸板
    zb_rate_pct: float                 # 炸板率
    # 3. 题材板块
    industry_top: list[BoardItem]      # 行业 top 涨跌
    concept_top: list[BoardItem]       # 概念 top
    sector_money_flow_top: list[...]   # 资金流入板块 top
    # 4. 资金流向
    north_flow: NorthFlowView          # 北向今日 + 5 日 + 持股变动
    main_money_flow_top: list[...]     # 主力净流入 top 20
    margin: MarginView | None          # 融资融券（深市，best-effort）
    # 5. 龙虎榜
    lhb: LHBView                       # 上榜股 + 知名席位标记
    # 6. 用户上下文
    watchlist_observation: list[...]   # 自选股当日表现
    holding_observation: list[...]     # 持仓股当日表现 + 资金流向
    # 7. 综合分析
    sentiment_score: int               # 0-100 市场情绪指数
    sentiment_label: str               # 进攻 / 平衡 / 防御
    risk_warnings: list[str]           # 风险提示
    headline_news: list[NewsItem]      # 财联社主要头条
    # 8. AI 分析
    ai_summary_md: str                 # 专业视角总结（LLM 生成）
```

---

## 5. Web UI 设计

### 5.1 新页面 `/market-brief`（"市场速览"）

侧栏菜单加一项 `市场速览`，icon 用 `Activity`（lucide-react），徽章
显示『未读市场报告日』数（可选）。

页面布局（top-to-bottom，三屏）：

**第一屏 - 速览仪表盘**

```
┌─────────────────────────────────────────────────────────────┐
│ 市场速览  · 2026-05-07  17:35     [刷新] [查看历史] [推送]   │
├─────────────────────────────────────────────────────────────┤
│ ┌──────────┬──────────┬──────────┬──────────┬──────────┐   │
│ │ 上证      │ 深证      │ 创业板    │ 涨停数    │ 情绪指数  │   │
│ │ 3245.12  │ 10421.5  │ 2143.8   │ 142       │ 68/100   │   │
│ │ +0.85%   │ +1.02%   │ +1.35%   │ ▲23 vs 昨 │ 🟢 进攻  │   │
│ └──────────┴──────────┴──────────┴──────────┴──────────┘   │
│ ┌──────────┬──────────┬──────────┬──────────┬──────────┐   │
│ │ 跌停数    │ 北向资金  │ 量比      │ 涨家/跌家 │ 炸板率    │   │
│ │ 8         │ +35.2亿  │ 1.18      │ 3920/1349│ 12.3%    │   │
│ │ ▼5 vs 昨 │ 加仓     │ 较活跃    │           │           │   │
│ └──────────┴──────────┴──────────┴──────────┴──────────┘   │
└─────────────────────────────────────────────────────────────┘
```

**第二屏 - 题材热力 + 资金流向**

- 行业板块热力图（Treemap：成分多少 × 涨幅深浅）
- 概念板块 Top 10 涨幅 / Top 5 跌幅 + 板块龙头股
- 板块资金净流入 Top 5 + 流出 Top 5
- 北向资金分布饼图（金融 / 消费 / 科技 / 周期 / 医药）
- 主力净流入 Top 10 个股 + 净流出 Top 10

**第三屏 - 涨停 + 龙虎榜 + 自选关注**

- 连板梯队：4 板+ / 3 板 / 2 板 / 1 板 / 炸板 五列 + 每列股票
- 龙虎榜上榜股票表格（净买额排序）+ 知名席位标签（章盟主 ⚠️ 等）
- 自选 / 持仓股观察：每只一行，含当日涨跌 / 主力净流入 / 风险提示
- AI 综合判断（默认折叠，点开看详细 markdown）

### 5.2 历史回看

`/market-brief/{date}` 路由 + 顶部日期切换器，可看任一历史日。

### 5.3 飞书每日推送（17:30）

```
📊 2026-05-07 市场速览

🟢 进攻 · 情绪 68/100
━━━━━━━━━━━━━━━
大盘：上证 +0.85% / 深证 +1.02% / 创业板 +1.35%
宽度：3920 涨 / 1349 跌 / 涨停 142 / 跌停 8
北向：+35.2 亿（连续 3 日加仓）

🔥 主线
1. 半导体（+3.8%）领涨，龙头 中芯国际 +5.2%（机构净买 1.2 亿）
2. 数字经济（+2.5%），9 只涨停
3. 新能源延续，宁德时代 +2.8%（北向加仓 8000 万）

💰 聪明钱
· 章盟主席位 新进 600506（净买 0.8 亿）
· 北向 加仓: 中芯国际 / 宁德时代 / 比亚迪
· 主力流入 Top: 600519 / 002594 / 300750

⚠️ 风险
· ST 板块异动，3 只 ST 涨停（投机情绪过热）
· 创业板炸板率 18%（接力意愿降低）

🎯 操作建议: 持仓延续，新仓审慎追高，重点跟踪半导体板块龙头
[查看完整报告] https://localhost:3050/market-brief
```

---

## 6. LLM 分析层（专业视角生成）

### 6.1 触发与调度

- **盘后**：17:30 cron 跑 `market_brief_pipeline` → 完整数据 + AI 分析 + 飞书推送
- **盘中**：可选 12:00 / 14:30 跑『盘中速览』（轻量版，不调 LLM 节省 token）

### 6.2 LLM Prompt 设计

```
角色：你是一个有 10 年 A 股交易经验的资深交易员，正在给你的同事写
盘后总结。

输入数据：
{大盘指标 / 市场宽度 / 涨停板分布 / 板块热点 / 北向资金 / 龙虎榜
聪明钱 / 自选股表现 / 财联社头条}

输出要求：专业风格的 markdown，结构如下：

## 一句话定调
（用一句话定性当日市场，如『分化加剧的诱多反弹，资金切换到题材股』）

## 大盘观察
- 指数走势 + 量能特征
- 市场宽度解读（涨跌家结构）

## 题材主线（最关键，3-4 条）
- 主线 1：板块名 / 涨幅 / 龙头股 / 资金面
- 主线 2、3...
- 每条要有『为什么涨』的可能解读

## 聪明钱动向
- 北向最新动向 + 趋势判断
- 龙虎榜知名席位 + 操作风格分析

## 风险提示
- 局部过热 / 接力意愿 / ST 投机 / 政策风险等

## 明日操作倾向
- 给出明确的『进攻 / 平衡 / 防御』倾向 + 理由
- 推荐重点跟踪的板块 / 个股（≤ 5 只）

约束：
- 数字必带『vs 昨日』『vs 5 日均值』等对比口径
- 避免空话、套话；每个判断必有数据支撑
- 篇幅控制在 800-1200 字
- 末尾加『仅供参考、不构成投资建议』
```

### 6.3 LLM 失败兜底

- 模板化：用预定义的 markdown 模板把数据填进去（无 AI 解读）
- 标记：`ai_summary_md` 字段加 `*[AI 生成失败，模板兜底]*` 前缀
- 不阻断 pipeline；飞书 / Web 仍可正常显示数据

---

## 7. 调度与缓存

### 7.1 cron 任务（容器 `qt-cron` 内 supercronic）

```cron
# 盘后 17:30 主报告 + 飞书推送
30 17 * * 1-5  cd /app && python -m scripts.market_brief_pipeline

# 盘中 12:00 中场速览（轻量，不调 LLM）
0 12   * * 1-5  cd /app && python -m scripts.market_brief_pipeline --intraday

# 盘中 14:30 收盘前速览（轻量）
30 14  * * 1-5  cd /app && python -m scripts.market_brief_pipeline --intraday
```

### 7.2 缓存策略

- **数据 fetcher 层**：`JSONCache` TTL **30min**（盘中数据变化快）
- **聚合 snapshot**：盘后落 parquet，**当日 17:30 之后视为定稿**，前端命中 24h
- **AI 报告**：盘后单次生成，markdown 落库；用户点『重新生成』可触发重跑（消耗 token）

---

## 8. API 契约

```
GET  /api/market-brief/today                # 当日完整 snapshot（json）
GET  /api/market-brief/{date}               # 历史日，YYYY-MM-DD
GET  /api/market-brief/recent?days=7        # 近 N 日精简列表（情绪指数等）
GET  /api/market-brief/{date}/report        # 仅 markdown 报告
POST /api/market-brief/regenerate           # 重新生成 AI 分析（需 token）

GET  /api/market-brief/zt-pool/{date}       # 单独看涨停池
GET  /api/market-brief/lhb/{date}           # 单独看龙虎榜
GET  /api/market-brief/fund-flow/{date}     # 单独看资金流向
```

---

## 9. 知名席位白名单（人工维护）

`config/lhb_seats.yaml`：

```yaml
# Sprint 18 P0-2：A 股知名游资 / 机构席位
# 字段：name(席位名) / alias(花名) / type(游资/机构/量化) / risk(风险评级)

knowledge_money:
  - name: "中信证券股份有限公司北京金融大街证券营业部"
    alias: "章盟主"
    type: "游资"
    style: "题材龙头 / 大票低吸"
    note: "高频活跃，影响力大"

  - name: "国泰君安证券股份有限公司上海江苏路证券营业部"
    alias: "宁波桑田路"
    type: "游资"
    style: "短线接力"

  - name: "银河证券绍兴营业部"
    alias: "赵老哥"
    type: "游资"

  - name: "东方证券股份有限公司拉萨团结路第二证券营业部"
    alias: "欢乐海岸"
    type: "游资"
    style: "群头"

  # ... 维护到 ~50 条
  # 数据源参考：股海 / 韭研公社 / Choice 历史龙虎榜统计

institutions:
  - name: "机构专用"
    type: "机构"
    note: "公募 / 私募统称"

  - name: "QFII 专用"
    type: "外资"

quantitative:
  - name: "知名量化席位..."
    type: "量化"
```

> 这份 yaml 是**人工维护**的白名单，初期可放 ~30 条最活跃席位，逐步补充。
> 每个席位带 `alias`（花名）让飞书推送可读，带 `style` 提示给 LLM 分析。

---

## 10. 分阶段交付

> 不一锅煮。每个里程碑独立 ship，可单独跑通 + 单测覆盖。

### M1（D+1.5）— 数据 fetcher 三件套

- `data/zt_pool_fetcher.py`：涨停 / 跌停 / 炸板 / 强势 4 表 + parquet 缓存
- `data/lhb_fetcher.py`：龙虎榜 + 席位白名单识别 + parquet 缓存
- `data/fund_flow_fetcher.py`：北向 + 个股资金流 + 板块资金流 + parquet 缓存
- 各模块单测（mock akshare）
- **DoD**：`scripts/zt_pool_pipeline.py` / `lhb_pipeline.py` / `fund_flow_pipeline.py` 跑通，每天落 parquet

### M2（D+3）— 聚合层 + API + 简版 Web

- `analytics/market_brief.py`：`build_market_snapshot(date) -> MarketBriefSnapshot`
- `api/routers/market_brief.py`：5 个 GET endpoint
- Web 页面骨架：`/market-brief` 路由 + KPI 卡 + 数据表格（无图表）
- **DoD**：跑 `GET /api/market-brief/today` 返回完整 JSON；Web 页能看到数据

### M3（D+5）— 衍生指标 + 图表 + 飞书推送

- 衍生指标：`market_breadth` / `lianban_ladder` / `sentiment_score` / `sector_rotation`
- Web 增强：连板梯队图 / 板块热力图 / 资金流向 Top
- 飞书每日推送（无 AI 段落）
- **DoD**：17:30 cron 跑通 → 飞书收到完整数据卡片

### M4（D+7）— LLM 分析层

- `analytics/market_brief_llm.py`：prompt + 调 LLM + 解析
- AI 段落写入 snapshot.ai_summary_md
- Web 折叠区显示 markdown
- 飞书加 AI 摘要段（≤200 字）
- **DoD**：每天 17:30 飞书收到含 AI 段的卡片

### M5（D+8.5）— 历史回看 + 体验优化

- 历史日切换器
- 自选 / 持仓股观察 join
- 风险提示规则集（高位放量 / ST 投机异动 / 板块过热等）
- **DoD**：能切换到任一历史日，自选股观察显示主力净流入

### M6（可选 D+9.5）— 盘中速览 + Recent 趋势

- 盘中 12:00 / 14:30 轻量更新（不调 LLM）
- `/api/market-brief/recent?days=7` 近 7 日情绪指数 / 北向 / 涨停数趋势
- Web 加 sparkline

---

## 11. 风险 & 兜底

| 风险 | 影响 | 缓解 |
|---|---|---|
| akshare 接口限流 / 失效 | 数据断更 | 多源 fallback 不可行（单源），但每源独立 try/except + 30min 缓存 |
| 龙虎榜席位名 akshare 返回不稳定 | 知名席位漏识别 | 用 fuzzy match（包含子串）+ 持续维护白名单 |
| LLM 失败 / token 超额 | AI 分析缺失 | 模板化兜底；前端用 `ai_summary_md == ''` 判断展示降级文案 |
| 单日数据 ~5MB 累积太大 | 数据目录膨胀 | 90 天后压缩归档；MarketBriefSnapshot 提供 `slim` 版本（去掉 raw 表） |
| 主线判定主观性强 | LLM 输出不稳定 | prompt 严格规定输出结构 + 单次 token 上限；前端可手动 regenerate |
| 飞书消息长度限制 | 卡片被截 | 用『摘要 + Web 链接』模式；AI 段限 ≤200 字 |
| 用户没配置 LLM | 整个 AI 段落缺失 | 检测 `LITELLM_MODEL` 是否配置；缺则跳过 LLM 步骤，用模板 |

---

## 12. Out of Scope（明确不做）

- ❌ 实时 Tick 级 / 分钟级速览（5 min 已够，盘中 cron 也只跑 12:00 / 14:30）
- ❌ 跨市场（港股 / 美股）—— focus A 股
- ❌ 自动交易触发（仅观察 + 提示，决策保留给人）
- ❌ 多用户独立报告（系统单租户）
- ❌ AI 生成的『推荐买入名单』必须严格降级为『重点关注名单』并加风险声明
- ❌ ML 模型预测 —— 用规则 + LLM 解读，不引入 sklearn / xgboost

---

## 13. 测试覆盖目标

- 每个 fetcher 至少 3 个单测（成功 / akshare 异常 / 字段缺失）
- 聚合层 5 个集成测试（mock 全部 fetcher 验证 snapshot 完整性）
- API endpoint 端到端测试（含 404 / 历史日 / 缓存命中）
- LLM prompt 用 mock 模型验证结构化输出解析
- Web E2E：playwright 切到 `/market-brief` 验证 KPI 卡渲染

**估计新增测试 ~80 个**

---

## 14. 度量指标

> Phase B 收尾时验证以下数据是否落地：

- 每个交易日 17:30 后 `data/market_brief/{date}.json` 自动生成
- Web `/market-brief` 当日页面打开 < 2s
- 飞书每日推送送达率 ≥ 99%（一周看）
- 知名席位识别覆盖率 ≥ 80%（人工抽查 ~50 条龙虎榜记录）
- AI 分析 markdown 长度 800-1200 字（按 prompt 约束）
- 用户每周打开 `/market-brief` 至少 5 次（盘后习惯）

---

## 15. 与 Phase A / 其它 Sprint 的关系

- **不依赖 Phase A**：fee_model / Walk-Forward 与 market brief 独立
- **复用 Phase A** 的 `data.ashare_rules.is_st_stock`（识别 ST 风险）
- **复用现有** `data.news_fetcher`（财联社头条）+ `data.cache`（JSONCache）
- **复用 Phase B 之前的 P1-1 因子选股**（如 `factor_score` 已有，可在『重点关注名单』里 cross-reference）
- **Sprint 18.5 后续**：DSL 接 `factor_score` / `stock_in_hot_concept`（依赖 LookupContext，本 Sprint 不做）

---

## 16. 待 Review 决策点（请用户拍板）

1. **AI 分析每日生成 vs 用户手动触发？**
   - 推荐：盘后 17:30 自动生成一次（消耗 token：估计 ~6000 input + 1500 output ≈ 0.05 元/天）
   - 用户可点『重新生成』触发 second pass

2. **历史数据保留多久？**
   - 推荐：原始 fetcher parquet 保留 90 天；`market_brief/{date}.json` 永久保留（每天 ~50KB）

3. **席位白名单初期规模？**
   - 推荐：M1 先放 30 条最活跃；后续每周按龙虎榜热度补 5-10 条

4. **盘中速览要不要做？**
   - 推荐：先不做，M6 看用户反馈再启动；省 cron 资源

5. **用户当前 AI 配置 token 预算？**
   - 推荐：每日报告占 < 5% 当日 token 配额；超过则降级模板

6. **Web 页面优先级：仪表盘 vs 历史回看 vs 趋势 sparkline？**
   - 推荐：M2 先仪表盘（最高频使用） → M5 历史回看 → M6 趋势（可选）

---

## 17. 交付里程碑总览

| 里程碑 | 交付物 | 累计天数 |
|---|---|---|
| **M1** | 三件 fetcher + parquet 缓存 + 单测 | D+1.5 |
| **M2** | 聚合层 + API + 简版 Web | D+3 |
| **M3** | 衍生指标 + 图表 + 飞书 | D+5 |
| **M4** | LLM 分析 + AI 摘要 | D+7 |
| **M5** | 历史回看 + 自选股 join | D+8.5 |
| **M6**（可选） | 盘中速览 + 趋势 | D+9.5 |

---

## 待用户 Review

请反馈：

1. ✅ **整体方向**是否符合预期？
2. ✅ **数据源覆盖**够不够？是否要加（如同花顺概念热度）？
3. ✅ **报告内容设计**（KPI 卡 + 主线 + 聪明钱 + 风险 + 操作倾向）是否抓到了关键？
4. ✅ **Web UI 三屏布局**是否合理？还是要拆 tab？
5. ✅ **LLM Prompt 风格**是否合适？长度控制 800-1200 字是否合适？
6. ✅ **里程碑节奏** M1-M6 是否需要调整优先级？
7. ✅ **席位白名单** 初期 30 条是否够？是否要先在 § 9 列出具体名单再开发？
8. ✅ **第 16 节决策点** 全部拍板？
