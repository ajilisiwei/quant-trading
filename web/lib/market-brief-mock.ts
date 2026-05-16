// dev-only — 后端 /api/market-brief/* 未就绪时的兜底假数据
// 上线前可删除。结构与 analytics/market_brief_schema.py 一一对齐。

import type { MarketBriefSnapshot } from "@/lib/types";

export function buildMarketBriefMock(date = "2026-05-02"): MarketBriefSnapshot {
  return {
    date,
    captured_at: `${date}T17:35:00`,
    indices: [
      {
        code: "000001",
        name: "上证指数",
        close: 3245.12,
        change_pct: 0.85,
        volume_yi: 4120,
        amount_change_pct: 1.18,
      },
      {
        code: "399001",
        name: "深证成指",
        close: 10421.5,
        change_pct: 1.02,
        volume_yi: 5230,
        amount_change_pct: 1.22,
      },
      {
        code: "399006",
        name: "创业板指",
        close: 2143.8,
        change_pct: 1.35,
        volume_yi: 1820,
        amount_change_pct: 1.31,
      },
    ],
    market_breadth: {
      advance: 3920,
      decline: 1349,
      flat: 180,
      zt_count: 142,
      dt_count: 8,
      zb_count: 19,
      zb_rate_pct: 12.3,
    },
    zt_pool: {
      total: 142,
      items: [],
      ladder: [
        {
          level: "1板",
          count: 80,
          leaders: [
            {
              code: "600519",
              name: "贵州茅台",
              change_pct: 9.98,
              last_price: 1820.0,
              seal_amount_yi: 2.5,
              first_seal_time: "10:23",
              last_seal_time: "14:55",
              zb_count: 0,
              lianban: 1,
              industry: "白酒",
            },
          ],
        },
        {
          level: "2板",
          count: 38,
          leaders: [
            {
              code: "002594",
              name: "比亚迪",
              change_pct: 9.99,
              last_price: 280.5,
              seal_amount_yi: 3.2,
              first_seal_time: "09:45",
              last_seal_time: "14:58",
              zb_count: 1,
              lianban: 2,
              industry: "新能源车",
            },
          ],
        },
        {
          level: "3板",
          count: 18,
          leaders: [],
        },
        {
          level: "4板+",
          count: 6,
          leaders: [
            {
              code: "300750",
              name: "宁德时代",
              change_pct: 9.97,
              last_price: 220.8,
              seal_amount_yi: 5.8,
              first_seal_time: "09:31",
              last_seal_time: "15:00",
              zb_count: 0,
              lianban: 4,
              industry: "锂电池",
            },
          ],
        },
      ],
      industry_distribution: [
        { industry: "半导体", count: 12, leaders: [] },
        { industry: "数字经济", count: 9, leaders: [] },
        { industry: "新能源", count: 8, leaders: [] },
        { industry: "白酒", count: 5, leaders: [] },
        { industry: "医药", count: 4, leaders: [] },
      ],
    },
    dt_pool: [
      {
        code: "600000",
        name: "浦发银行",
        change_pct: -10.0,
        last_price: 8.5,
        consecutive_dt: 1,
        industry: "银行",
      },
    ],
    industry_top_gain: [
      {
        name: "半导体",
        change_pct: 3.8,
        leader_stock: "中芯国际",
        leader_code: "688981",
        leader_change_pct: 5.2,
        up_count: 80,
        down_count: 5,
      },
      {
        name: "数字经济",
        change_pct: 2.5,
        leader_stock: "东方财富",
        leader_code: "300059",
        leader_change_pct: 4.8,
        up_count: 60,
        down_count: 8,
      },
    ],
    industry_top_loss: [
      {
        name: "银行",
        change_pct: -1.2,
        leader_stock: "工商银行",
        leader_code: "601398",
        leader_change_pct: -1.8,
        up_count: 5,
        down_count: 30,
      },
    ],
    concept_top_gain: [
      {
        name: "AI 算力",
        change_pct: 4.2,
        leader_stock: "寒武纪",
        leader_code: "688256",
        leader_change_pct: 7.5,
        up_count: 30,
        down_count: 2,
      },
    ],
    concept_top_loss: [],
    sector_money_flow_top: [
      { name: "半导体", net_flow_yi: 28.5, change_pct: 3.8 },
      { name: "数字经济", net_flow_yi: 22.1, change_pct: 2.5 },
      { name: "新能源", net_flow_yi: 15.3, change_pct: 1.8 },
    ],
    sector_money_flow_bottom: [
      { name: "银行", net_flow_yi: -12.5, change_pct: -1.2 },
      { name: "保险", net_flow_yi: -8.2, change_pct: -0.8 },
    ],
    north_flow: {
      today_net_inflow_yi: 35.2,
      sh_net_inflow_yi: 18.5,
      sz_net_inflow_yi: 16.7,
      last_5d_net_inflow_yi: 102.4,
      trend: "持续加仓",
    },
    main_money_flow_top: [
      {
        code: "600519",
        name: "贵州茅台",
        change_pct: 2.5,
        last_price: 1820.0,
        main_net_inflow_yi: 5.2,
        main_net_inflow_pct: 8.5,
      },
      {
        code: "002594",
        name: "比亚迪",
        change_pct: 3.8,
        last_price: 280.5,
        main_net_inflow_yi: 4.1,
        main_net_inflow_pct: 6.2,
      },
    ],
    main_money_flow_bottom: [
      {
        code: "600000",
        name: "浦发银行",
        change_pct: -2.1,
        last_price: 8.5,
        main_net_inflow_yi: -3.5,
        main_net_inflow_pct: -5.8,
      },
    ],
    lhb: {
      total: 32,
      famous_seat_count: 8,
      institution_net_buy_yi: 12.5,
      institution_net_sell_yi: 6.8,
      top_net_buy: [
        {
          code: "600506",
          name: "统一股份",
          change_pct: 9.97,
          net_buy_yi: 0.85,
          reason: "日涨幅偏离值达 7%",
          famous_seat: { alias: "章盟主", type: "游资", risk: "high" },
        },
      ],
      famous_seat_active: [
        {
          code: "600506",
          name: "统一股份",
          change_pct: 9.97,
          net_buy_yi: 0.85,
          reason: "日涨幅偏离值达 7%",
          famous_seat: { alias: "章盟主", type: "游资", risk: "high" },
        },
      ],
      data_as_of: null,
    },
    watchlist_observation: [],
    holding_observation: [],
    sentiment: {
      score: 68,
      label: "进攻",
      rationale: "涨停 142 / 跌停 8，北向连续 3 日加仓，主线半导体放量",
    },
    risk_warnings: [
      "ST 板块异动，3 只 ST 涨停（投机情绪过热）",
      "创业板炸板率 18%（接力意愿降低）",
    ],
    headline_news: [],
    ai_summary_md: `## 一句话定调
进攻型节奏，半导体 + 数字经济双主线，跟随龙头不追末位。

## 大盘观察
三大指数全线上涨，量能放大 18%，资金从防御板块切向进攻板块。

## 题材主线
1. **半导体** （+3.8%）领涨，中芯国际带动板块情绪
2. **数字经济** （+2.5%），9 只涨停，AI 算力为核心
3. **新能源** 延续，宁德时代 4 连板

## 聪明钱动向
- 章盟主席位 新进 600506
- 北向连续 3 日加仓中芯国际、宁德时代

## 风险提示
- ST 板块投机情绪过热
- 创业板炸板率上升

## 明日操作倾向
持仓延续，新仓审慎追高，重点跟踪半导体板块龙头。
`,
    sources_status: {
      zt_pool: "ok",
      lhb: "ok",
      north_flow: "ok",
      sector_flow: "ok",
    },
  };
}
