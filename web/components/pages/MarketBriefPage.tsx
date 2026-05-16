"use client";

import { useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Calendar,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  RefreshCw,
  TrendingUp,
} from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { changeColor, formatPercent, formatTimestamp } from "@/lib/format";
import { cn } from "@/lib/cn";
import type {
  BoardItem,
  IndustryHotItem,
  LHBStockItem,
  LianbanLadderItem,
  MarketBriefSnapshot,
  NewsItem,
  SectorMoneyFlowItem,
  StockMoneyFlowItem,
  WatchObservationItem,
  ZTStock,
} from "@/lib/types";
import { Frame } from "@/components/domain/Frame";
import { KPI, KPIStrip } from "@/components/domain/KPI";
import { PageHeader } from "@/components/domain/PageHeader";
import { Pagination, type PageSize } from "@/components/domain/Pagination";
import { StockLink } from "@/components/domain/StockLink";
import { Tabs } from "@/components/domain/Tabs";
import { TabPanel } from "@/components/ui/TabPanel";
import {
  EmptyState,
  ErrorBanner,
  SectionSkeleton,
} from "@/components/domain/States";
import { Button } from "@/components/ui/Button";
import { Markdown } from "@/components/ui/Markdown";
import { TrendSparklines } from "@/components/market-brief/TrendSparklines";
import { SortableTh, useSortable } from "@/components/market-brief/sortable";
import { buildMarketBriefMock } from "@/lib/market-brief-mock";

// ─────────────────────────────────────────────────────────── //
// 工具
// ─────────────────────────────────────────────────────────── //

function fmtYi(value: number | null | undefined, precision = 2): string {
  if (value == null || !Number.isFinite(value)) return "—";
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return `${sign}${Math.abs(value).toFixed(precision)} 亿`;
}

function fmtNumber(value: number | null | undefined, precision = 2): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return value.toLocaleString("en-US", {
    minimumFractionDigits: precision,
    maximumFractionDigits: precision,
  });
}

function sentimentBadgeClass(label: string): string {
  if (label === "进攻") return "bg-up/15 text-up border-up/30";
  if (label === "防御") return "bg-down/15 text-down border-down/30";
  return "bg-elevated text-ink-secondary border-line-subtle";
}

function trendBadgeTone(trend: string): string {
  if (trend.includes("加仓")) return "text-up";
  if (trend.includes("减仓")) return "text-down";
  return "text-ink-secondary";
}

function ChangePct({
  value,
  className,
}: {
  value: number | null | undefined;
  className?: string;
}) {
  if (value == null || !Number.isFinite(value)) {
    return <span className="text-ink-tertiary">—</span>;
  }
  return (
    <span className={cn("mono", changeColor(value), className)}>
      {formatPercent(value)}
    </span>
  );
}

// 数据源 key → 中文（用于 sources_status 标签）
// ───── 表格容器统一规范（与 docs/web/ui-conventions.md §13.5 对齐）───── //
//   - grid 主流 Frame（2 列布局，单卡）使用 SCROLL_BOX_MAIN
//   - 长卡片 / Frame 占满一行：SCROLL_BOX_WIDE
//   - 小数据/侧栏式的固定上限：SCROLL_BOX_SIDE
const SCROLL_BOX_MAIN =
  "overflow-x-auto overflow-y-auto border-t border-line-subtle " +
  "max-h-[calc(100vh-540px)] min-h-[260px]";
const SCROLL_BOX_WIDE =
  "overflow-x-auto overflow-y-auto border-t border-line-subtle " +
  "max-h-[calc(100vh-420px)] min-h-[280px]";
const SCROLL_BOX_SIDE =
  "overflow-x-auto overflow-y-auto border-t border-line-subtle " +
  "max-h-[480px] min-h-[220px]";

// 默认分页大小（与 Pagination 一致）。`PageSize` 限制 20|50|100。
const DEFAULT_PAGE_SIZE: PageSize = 20;
// 紧凑分页选项（适用于市场速览这种多卡片网格场景）
const COMPACT_PAGE_SIZE_OPTIONS = [20, 50] as const;

const SOURCE_LABEL: Record<string, string> = {
  zt_pool: "涨停池",
  dt_pool: "跌停池",
  lhb: "龙虎榜",
  north_flow: "北向资金",
  individual_flow: "个股资金流",
  sector_flow: "板块资金流",
  industry_board: "行业板块",
  concept_board: "概念板块",
  indices: "大盘指数",
  headline_news: "头条资讯",
  watchlist_observation: "自选观察",
  holding_observation: "持仓观察",
};
const srcLabel = (k: string) => SOURCE_LABEL[k] ?? k;

// ─────────────────────────────────────────────────────────── //
// KPI 仪表盘（两行 5 列）
// ─────────────────────────────────────────────────────────── //

function MarketBriefKPI({ data }: { data: MarketBriefSnapshot }) {
  const [sh, sz, cyb] = data.indices;
  const breadth = data.market_breadth;
  const sentiment = data.sentiment;
  const north = data.north_flow;

  return (
    <div className="space-y-px">
      <KPIStrip cols={5}>
        {[sh, sz, cyb].map((idx, i) => (
          <KPI
            key={idx?.code ?? `idx-${i}`}
            label={idx?.name ?? "—"}
            value={
              idx ? (
                <span>{fmtNumber(idx.close, 2)}</span>
              ) : (
                <span className="text-ink-tertiary">—</span>
              )
            }
            hint={
              idx ? (
                <span className="flex items-center gap-2">
                  <ChangePct value={idx.change_pct} />
                  {idx.volume_yi != null && (
                    <span className="text-ink-tertiary">
                      {fmtNumber(idx.volume_yi, 0)} 亿
                    </span>
                  )}
                </span>
              ) : undefined
            }
          />
        ))}
        <KPI
          label="涨停数"
          value={
            <span className="text-up">
              {breadth.zt_count}
            </span>
          }
          hint={`炸板 ${breadth.zb_count}`}
        />
        <KPI
          label="情绪指数"
          value={
            <span>
              <span>{sentiment.score}</span>
              <span className="text-ink-tertiary text-[14px]"> / 100</span>
            </span>
          }
          badge={
            <span
              className={cn(
                "mono text-[10px] px-1.5 h-4 inline-flex items-center border tracking-wider",
                sentimentBadgeClass(sentiment.label),
              )}
            >
              {sentiment.label}
            </span>
          }
          hint={sentiment.rationale || undefined}
        />
      </KPIStrip>
      <KPIStrip cols={5}>
        <KPI
          label="跌停数"
          value={<span className="text-down">{breadth.dt_count}</span>}
          hint={`平盘 ${breadth.flat}`}
        />
        <KPI
          label="北向资金"
          value={
            north.today_net_inflow_yi != null ? (
              <span className={changeColor(north.today_net_inflow_yi)}>
                {fmtYi(north.today_net_inflow_yi, 2)}
              </span>
            ) : (
              <span className="text-ink-tertiary">—</span>
            )
          }
          hint={
            <span className={trendBadgeTone(north.trend)}>{north.trend}</span>
          }
        />
        <KPI
          label="量比"
          value={<span className="text-ink-tertiary">—</span>}
          hint="TODO: schema 暂未提供市场量比"
        />
        <KPI
          label="涨家 / 跌家"
          value={
            <span>
              <span className="text-up">{breadth.advance}</span>
              <span className="text-ink-tertiary"> / </span>
              <span className="text-down">{breadth.decline}</span>
            </span>
          }
          hint={`平盘 ${breadth.flat}`}
        />
        <KPI
          label="炸板率"
          value={
            breadth.zb_rate_pct != null ? (
              <span>{breadth.zb_rate_pct.toFixed(1)}%</span>
            ) : (
              <span className="text-ink-tertiary">—</span>
            )
          }
          hint={`炸板 ${breadth.zb_count}`}
        />
      </KPIStrip>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 板块表格（行业 / 概念）
// ─────────────────────────────────────────────────────────── //

function BoardTable({ items, kind }: { items: BoardItem[]; kind: "gain" | "loss" }) {
  const { sorted, sort, toggle } = useSortable<BoardItem, "name" | "change_pct" | "leader" | "leader_change_pct" | "up_count">(items, {
    name: (r) => r.name,
    change_pct: (r) => r.change_pct,
    leader: (r) => r.leader_stock,
    leader_change_pct: (r) => r.leader_change_pct,
    up_count: (r) => r.up_count,
  });
  if (items.length === 0) {
    return <EmptyState title="暂无板块数据" />;
  }
  return (
    <div className={SCROLL_BOX_MAIN}>
      <table className="w-full text-[12px]">
        <thead className="sticky top-0 bg-base z-[1]">
          <tr className="text-ink-tertiary label-caps border-b border-line-subtle">
            <SortableTh sortKey="name" label="板块" align="left" state={sort} onToggle={toggle} />
            <SortableTh sortKey="change_pct" label="涨跌" align="right" state={sort} onToggle={toggle} />
            <SortableTh sortKey="leader" label="龙头" align="left" state={sort} onToggle={toggle} />
            <SortableTh sortKey="leader_change_pct" label="龙头涨跌" align="right" state={sort} onToggle={toggle} />
            <SortableTh sortKey="up_count" label="涨/跌家" align="right" state={sort} onToggle={toggle} />
          </tr>
        </thead>
        <tbody>
          {sorted.map((it) => (
            <tr
              key={`${kind}-${it.name}`}
              className="border-b border-line-subtle/60 hover:bg-elevated/40"
            >
              <td className="px-3 py-1.5">{it.name}</td>
              <td className="px-3 py-1.5 text-right">
                <ChangePct value={it.change_pct} />
              </td>
              <td className="px-3 py-1.5 text-ink-secondary">
                {it.leader_stock ? (
                  it.leader_code ? (
                    <StockLink
                      code={it.leader_code}
                      name={it.leader_stock}
                      show="name"
                    />
                  ) : (
                    it.leader_stock
                  )
                ) : (
                  "—"
                )}
              </td>
              <td className="px-3 py-1.5 text-right">
                <ChangePct value={it.leader_change_pct} />
              </td>
              <td className="px-3 py-1.5 text-right mono text-[11.5px]">
                {it.up_count != null && it.down_count != null ? (
                  <>
                    <span className="text-up">{it.up_count}</span>
                    <span className="text-ink-tertiary"> / </span>
                    <span className="text-down">{it.down_count}</span>
                  </>
                ) : (
                  <span className="text-ink-tertiary">—</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SectorFlowTable({
  items,
  kind,
}: {
  items: SectorMoneyFlowItem[];
  kind: "in" | "out";
}) {
  const { sorted, sort, toggle } = useSortable<SectorMoneyFlowItem, "name" | "net_flow_yi" | "change_pct">(items, {
    name: (r) => r.name,
    net_flow_yi: (r) => r.net_flow_yi,
    change_pct: (r) => r.change_pct,
  });
  if (items.length === 0) {
    return <EmptyState title="暂无资金流向数据" />;
  }
  return (
    <div className={SCROLL_BOX_MAIN}>
      <table className="w-full text-[12px]">
        <thead className="sticky top-0 bg-base z-[1]">
          <tr className="text-ink-tertiary label-caps border-b border-line-subtle">
            <SortableTh sortKey="name" label="板块" align="left" state={sort} onToggle={toggle} />
            <SortableTh sortKey="net_flow_yi" label={`净${kind === "in" ? "流入" : "流出"}`} align="right" state={sort} onToggle={toggle} />
            <SortableTh sortKey="change_pct" label="涨跌" align="right" state={sort} onToggle={toggle} />
          </tr>
        </thead>
        <tbody>
          {sorted.map((it) => (
            <tr
              key={`${kind}-${it.name}`}
              className="border-b border-line-subtle/60 hover:bg-elevated/40"
            >
              <td className="px-3 py-1.5">{it.name}</td>
              <td className="px-3 py-1.5 text-right mono">
                <span className={changeColor(it.net_flow_yi)}>
                  {fmtYi(it.net_flow_yi, 2)}
                </span>
              </td>
              <td className="px-3 py-1.5 text-right">
                <ChangePct value={it.change_pct} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function StockFlowTable({ items }: { items: StockMoneyFlowItem[] }) {
  const { sorted, sort, toggle } = useSortable<StockMoneyFlowItem, "code" | "name" | "change_pct" | "main_net_inflow_yi" | "main_net_inflow_pct">(items, {
    code: (r) => r.code,
    name: (r) => r.name,
    change_pct: (r) => r.change_pct,
    main_net_inflow_yi: (r) => r.main_net_inflow_yi,
    main_net_inflow_pct: (r) => r.main_net_inflow_pct,
  });
  const [pageIndex, setPageIndex] = useState(0);
  const [pageSize, setPageSize] = useState<PageSize>(DEFAULT_PAGE_SIZE);
  const total = sorted.length;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const pageRows = useMemo(
    () => sorted.slice(pageIndex * pageSize, (pageIndex + 1) * pageSize),
    [sorted, pageIndex, pageSize],
  );
  const showPagination = total > pageSize;

  if (items.length === 0) {
    return <EmptyState title="暂无个股资金数据" />;
  }
  return (
    <>
      <div className={SCROLL_BOX_MAIN}>
        <table className="w-full text-[12px]">
          <thead className="sticky top-0 bg-base z-[1]">
            <tr className="text-ink-tertiary label-caps border-b border-line-subtle">
              <SortableTh sortKey="code" label="代码" align="left" state={sort} onToggle={toggle} />
              <SortableTh sortKey="name" label="名称" align="left" state={sort} onToggle={toggle} />
              <SortableTh sortKey="change_pct" label="涨跌" align="right" state={sort} onToggle={toggle} />
              <SortableTh sortKey="main_net_inflow_yi" label="主力净流入" align="right" state={sort} onToggle={toggle} />
              <SortableTh sortKey="main_net_inflow_pct" label="主力占比" align="right" state={sort} onToggle={toggle} />
            </tr>
          </thead>
          <tbody>
            {pageRows.map((it) => (
              <tr
                key={it.code}
                className="border-b border-line-subtle/60 hover:bg-elevated/40"
              >
                <td className="px-3 py-1.5 mono text-[11.5px]">
                  <StockLink code={it.code} name={it.name} show="code" />
                </td>
                <td className="px-3 py-1.5">
                  <StockLink code={it.code} name={it.name} show="name" />
                </td>
                <td className="px-3 py-1.5 text-right">
                  <ChangePct value={it.change_pct} />
                </td>
                <td className="px-3 py-1.5 text-right mono">
                  {it.main_net_inflow_yi != null ? (
                    <span className={changeColor(it.main_net_inflow_yi)}>
                      {fmtYi(it.main_net_inflow_yi, 2)}
                    </span>
                  ) : (
                    <span className="text-ink-tertiary">—</span>
                  )}
                </td>
                <td className="px-3 py-1.5 text-right mono text-[11.5px]">
                  {it.main_net_inflow_pct != null ? (
                    <span className={changeColor(it.main_net_inflow_pct)}>
                      {it.main_net_inflow_pct.toFixed(2)}%
                    </span>
                  ) : (
                    <span className="text-ink-tertiary">—</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {showPagination && (
        <div className="px-3">
          <Pagination
            pageIndex={pageIndex}
            pageSize={pageSize}
            total={total}
            totalPages={totalPages}
            onPageChange={setPageIndex}
            onPageSizeChange={(s) => {
              setPageSize(s);
              setPageIndex(0);
            }}
            pageSizeOptions={COMPACT_PAGE_SIZE_OPTIONS}
          />
        </div>
      )}
    </>
  );
}

// ─────────────────────────────────────────────────────────── //
// 第二屏：题材热力 + 资金流向
// ─────────────────────────────────────────────────────────── //

function ThemesAndFlowsSection({ data }: { data: MarketBriefSnapshot }) {
  return (
    <div className="grid grid-cols-1 xl:grid-cols-2 gap-4 mt-5">
      <Frame
        title="行业涨幅榜 Top 10"
        meta={`${data.industry_top_gain.length} 项`}
      >
        <BoardTable items={data.industry_top_gain} kind="gain" />
      </Frame>
      <Frame
        title="行业跌幅榜 Top 5"
        meta={`${data.industry_top_loss.length} 项`}
      >
        <BoardTable items={data.industry_top_loss} kind="loss" />
      </Frame>
      <Frame
        title="概念涨幅榜 Top 10"
        meta={`${data.concept_top_gain.length} 项`}
      >
        <BoardTable items={data.concept_top_gain} kind="gain" />
      </Frame>
      <Frame title="北向资金">
        <NorthFlowCard data={data} />
      </Frame>
      <Frame
        title="板块主力净流入 Top 5"
        meta={`${data.sector_money_flow_top.length} 项`}
      >
        <SectorFlowTable items={data.sector_money_flow_top} kind="in" />
      </Frame>
      <Frame
        title="板块主力净流出 Top 5"
        meta={`${data.sector_money_flow_bottom.length} 项`}
      >
        <SectorFlowTable items={data.sector_money_flow_bottom} kind="out" />
      </Frame>
      <Frame
        title="个股主力净流入 Top 10"
        meta={`${data.main_money_flow_top.length} 项`}
      >
        <StockFlowTable items={data.main_money_flow_top} />
      </Frame>
      <Frame
        title="个股主力净流出 Top 10"
        meta={`${data.main_money_flow_bottom.length} 项`}
      >
        <StockFlowTable items={data.main_money_flow_bottom} />
      </Frame>
    </div>
  );
}

function NorthFlowCard({ data }: { data: MarketBriefSnapshot }) {
  const n = data.north_flow;
  const Row = ({
    label,
    value,
  }: {
    label: string;
    value: number | null | undefined;
  }) => (
    <div className="flex items-center justify-between py-1.5 border-b border-line-subtle/60 last:border-b-0">
      <span className="text-[12px] text-ink-secondary">{label}</span>
      <span className="mono text-[12px]">
        {value != null ? (
          <span className={changeColor(value)}>{fmtYi(value, 2)}</span>
        ) : (
          <span className="text-ink-tertiary">—</span>
        )}
      </span>
    </div>
  );
  return (
    <div className="px-3 pb-3">
      <Row label="今日合计" value={n.today_net_inflow_yi} />
      <Row label="沪股通" value={n.sh_net_inflow_yi} />
      <Row label="深股通" value={n.sz_net_inflow_yi} />
      <Row label="近 5 日累计" value={n.last_5d_net_inflow_yi} />
      <div className="flex items-center justify-between py-1.5">
        <span className="text-[12px] text-ink-secondary">趋势</span>
        <span
          className={cn("mono text-[12px]", trendBadgeTone(n.trend))}
        >
          {n.trend}
        </span>
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 第三屏：连板梯队 + 龙虎榜 + 自选关注 + AI
// ─────────────────────────────────────────────────────────── //

function LianbanLadderColumn({ item }: { item: LianbanLadderItem }) {
  return (
    <div className="bg-base border border-line-subtle p-3 flex flex-col gap-2 min-h-[180px]">
      <div className="flex items-center justify-between border-b border-line-subtle pb-1.5">
        <span className="mono text-[12px] font-medium text-up">
          {item.level}
        </span>
        <span className="mono text-[11px] text-ink-tertiary">
          {item.count} 只
        </span>
      </div>
      {item.leaders.length === 0 ? (
        <div className="text-[11px] text-ink-tertiary py-2">无龙头数据</div>
      ) : (
        <ul className="flex flex-col gap-1">
          {item.leaders.slice(0, 6).map((s: ZTStock) => (
            <li key={s.code} className="flex items-center justify-between gap-2 text-[12px]">
              <div className="min-w-0 flex flex-col leading-tight">
                <StockLink
                  code={s.code}
                  name={s.name}
                  show="name"
                  className="truncate"
                />
                <span className="mono text-[10px] text-ink-tertiary">
                  {s.code}
                  {s.industry ? ` · ${s.industry}` : ""}
                </span>
              </div>
              <ChangePct value={s.change_pct} className="text-[11.5px]" />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function LianbanLadder({ items }: { items: LianbanLadderItem[] }) {
  if (items.length === 0) {
    return <EmptyState title="今日暂无连板数据" />;
  }
  return (
    <div
      className={cn(
        "overflow-y-auto border-t border-line-subtle",
        "max-h-[calc(100vh-420px)] min-h-[280px]",
      )}
    >
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 p-3">
        {items.map((it) => (
          <LianbanLadderColumn key={it.level} item={it} />
        ))}
      </div>
    </div>
  );
}

function IndustryDistribution({ items }: { items: IndustryHotItem[] }) {
  const top = useMemo(() => items.slice(0, 5), [items]);
  const { sorted, sort, toggle } = useSortable<IndustryHotItem, "industry" | "count">(top, {
    industry: (r) => r.industry,
    count: (r) => r.count,
  });
  if (items.length === 0) return <EmptyState title="暂无行业分布" />;
  return (
    <div className={SCROLL_BOX_SIDE}>
      <table className="w-full text-[12px]">
        <thead className="sticky top-0 bg-base z-[1]">
          <tr className="text-ink-tertiary label-caps border-b border-line-subtle">
            <SortableTh sortKey="industry" label="行业" align="left" state={sort} onToggle={toggle} />
            <SortableTh sortKey="count" label="涨停数" align="right" state={sort} onToggle={toggle} />
          </tr>
        </thead>
        <tbody>
          {sorted.map((it) => (
            <tr
              key={it.industry}
              className="border-b border-line-subtle/60 hover:bg-elevated/40"
            >
              <td className="px-3 py-1.5 text-ink-primary">{it.industry}</td>
              <td className="px-3 py-1.5 text-right mono text-[11.5px] text-up">
                {it.count} 只
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function FamousSeatBadge({ item }: { item: LHBStockItem }) {
  if (!item.famous_seat) return null;
  const tone =
    item.famous_seat.risk === "high"
      ? "text-down border-down/40 bg-down/10"
      : "text-warn border-warn/40 bg-warn/10";
  return (
    <span
      className={cn(
        "mono text-[10px] px-1.5 h-4 inline-flex items-center border tracking-wider",
        tone,
      )}
      title={`${item.famous_seat.type} · ${item.famous_seat.risk}`}
    >
      {item.famous_seat.alias}
    </span>
  );
}

function LHBTable({ items }: { items: LHBStockItem[] }) {
  const { sorted, sort, toggle } = useSortable<LHBStockItem, "code" | "name" | "change_pct" | "net_buy_yi" | "famous_seat">(items, {
    code: (r) => r.code,
    name: (r) => r.name,
    change_pct: (r) => r.change_pct,
    net_buy_yi: (r) => r.net_buy_yi,
    famous_seat: (r) => r.famous_seat?.alias ?? null,
  });
  const [pageIndex, setPageIndex] = useState(0);
  const [pageSize, setPageSize] = useState<PageSize>(DEFAULT_PAGE_SIZE);
  const total = sorted.length;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const pageRows = useMemo(
    () => sorted.slice(pageIndex * pageSize, (pageIndex + 1) * pageSize),
    [sorted, pageIndex, pageSize],
  );
  const showPagination = total > pageSize;

  if (items.length === 0) return <EmptyState title="暂无龙虎榜数据" />;
  return (
    <>
      <div className={SCROLL_BOX_MAIN}>
        <table className="w-full text-[12px]">
          <thead className="sticky top-0 bg-base z-[1]">
            <tr className="text-ink-tertiary label-caps border-b border-line-subtle">
              <SortableTh sortKey="code" label="代码" align="left" state={sort} onToggle={toggle} />
              <SortableTh sortKey="name" label="名称" align="left" state={sort} onToggle={toggle} />
              <SortableTh sortKey="change_pct" label="涨跌" align="right" state={sort} onToggle={toggle} />
              <SortableTh sortKey="net_buy_yi" label="净买入" align="right" state={sort} onToggle={toggle} />
              <SortableTh sortKey="famous_seat" label="席位 / 原因" align="left" state={sort} onToggle={toggle} />
            </tr>
          </thead>
          <tbody>
            {pageRows.map((it) => (
              <tr
                key={`${it.code}-${it.famous_seat?.alias ?? "x"}`}
                className="border-b border-line-subtle/60 hover:bg-elevated/40"
              >
                <td className="px-3 py-1.5 mono text-[11.5px]">
                  <StockLink code={it.code} name={it.name} show="code" />
                </td>
                <td className="px-3 py-1.5">
                  <StockLink code={it.code} name={it.name} show="name" />
                </td>
                <td className="px-3 py-1.5 text-right">
                  <ChangePct value={it.change_pct} />
                </td>
                <td className="px-3 py-1.5 text-right mono">
                  {it.net_buy_yi != null ? (
                    <span className={changeColor(it.net_buy_yi)}>
                      {fmtYi(it.net_buy_yi, 2)}
                    </span>
                  ) : (
                    <span className="text-ink-tertiary">—</span>
                  )}
                </td>
                <td className="px-3 py-1.5">
                  <div className="flex flex-col gap-0.5">
                    <FamousSeatBadge item={it} />
                    {it.reason && (
                      <span className="text-[11px] text-ink-tertiary truncate">
                        {it.reason}
                      </span>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {showPagination && (
        <div className="px-3">
          <Pagination
            pageIndex={pageIndex}
            pageSize={pageSize}
            total={total}
            totalPages={totalPages}
            onPageChange={setPageIndex}
            onPageSizeChange={(s) => {
              setPageSize(s);
              setPageIndex(0);
            }}
            pageSizeOptions={COMPACT_PAGE_SIZE_OPTIONS}
          />
        </div>
      )}
    </>
  );
}

function WatchlistTable({ items }: { items: WatchObservationItem[] }) {
  const { sorted, sort, toggle } = useSortable<WatchObservationItem, "code" | "name" | "change_pct" | "main_net_inflow_yi" | "flags">(items, {
    code: (r) => r.code,
    name: (r) => r.name,
    change_pct: (r) => r.change_pct,
    main_net_inflow_yi: (r) => r.main_net_inflow_yi,
    flags: (r) =>
      // 优先级排序：涨停 > 跌停 > 龙虎榜 > 风险数 > 无
      (r.is_zt ? 4 : 0) + (r.is_dt ? 3 : 0) + (r.on_lhb ? 2 : 0) + (r.risk_warnings.length > 0 ? 1 : 0),
  });
  const [pageIndex, setPageIndex] = useState(0);
  const [pageSize, setPageSize] = useState<PageSize>(DEFAULT_PAGE_SIZE);
  const total = sorted.length;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const pageRows = useMemo(
    () => sorted.slice(pageIndex * pageSize, (pageIndex + 1) * pageSize),
    [sorted, pageIndex, pageSize],
  );
  const showPagination = total > pageSize;

  if (items.length === 0) {
    return (
      <EmptyState
        title="自选股暂无观察项"
        description="后端汇总自选 / 持仓股盘后表现后会出现在这里"
      />
    );
  }
  return (
    <>
      <div className={SCROLL_BOX_MAIN}>
        <table className="w-full text-[12px]">
          <thead className="sticky top-0 bg-base z-[1]">
            <tr className="text-ink-tertiary label-caps border-b border-line-subtle">
              <SortableTh sortKey="code" label="代码" align="left" state={sort} onToggle={toggle} />
              <SortableTh sortKey="name" label="名称" align="left" state={sort} onToggle={toggle} />
              <SortableTh sortKey="change_pct" label="涨跌" align="right" state={sort} onToggle={toggle} />
              <SortableTh sortKey="main_net_inflow_yi" label="主力净流入" align="right" state={sort} onToggle={toggle} />
              <SortableTh sortKey="flags" label="标记" align="left" state={sort} onToggle={toggle} />
            </tr>
          </thead>
          <tbody>
            {pageRows.map((it) => (
            <tr
              key={it.code}
              className="border-b border-line-subtle/60 hover:bg-elevated/40"
            >
              <td className="px-3 py-1.5 mono text-[11.5px]">
                <StockLink code={it.code} name={it.name} show="code" />
              </td>
              <td className="px-3 py-1.5">
                <StockLink code={it.code} name={it.name} show="name" />
              </td>
              <td className="px-3 py-1.5 text-right">
                <ChangePct value={it.change_pct} />
              </td>
              <td className="px-3 py-1.5 text-right mono">
                {it.main_net_inflow_yi != null ? (
                  <span className={changeColor(it.main_net_inflow_yi)}>
                    {fmtYi(it.main_net_inflow_yi, 2)}
                  </span>
                ) : (
                  <span className="text-ink-tertiary">—</span>
                )}
              </td>
              <td className="px-3 py-1.5 flex flex-wrap gap-1">
                {it.is_zt && (
                  <span className="mono text-[10px] px-1 h-4 inline-flex items-center bg-up/15 text-up">
                    涨停
                  </span>
                )}
                {it.is_dt && (
                  <span className="mono text-[10px] px-1 h-4 inline-flex items-center bg-down/15 text-down">
                    跌停
                  </span>
                )}
                {it.on_lhb && (
                  <span className="mono text-[10px] px-1 h-4 inline-flex items-center bg-accent/15 text-accent">
                    龙虎榜
                  </span>
                )}
                {it.risk_warnings.map((rw, i) => (
                  <span
                    key={`${it.code}-rw-${i}-${String(rw).slice(0, 16)}`}
                    className="mono text-[10px] px-1 h-4 inline-flex items-center bg-warn/15 text-warn"
                  >
                    {rw}
                  </span>
                ))}
              </td>
            </tr>
          ))}
          </tbody>
        </table>
      </div>
      {showPagination && (
        <div className="px-3">
          <Pagination
            pageIndex={pageIndex}
            pageSize={pageSize}
            total={total}
            totalPages={totalPages}
            onPageChange={setPageIndex}
            onPageSizeChange={(s) => {
              setPageSize(s);
              setPageIndex(0);
            }}
            pageSizeOptions={COMPACT_PAGE_SIZE_OPTIONS}
          />
        </div>
      )}
    </>
  );
}

function ZTAndLHBSection({ data }: { data: MarketBriefSnapshot }) {
  return (
    <div className="space-y-4 mt-5">
      <Frame title="连板梯队" meta={`总 ${data.zt_pool.total} 只`}>
        <LianbanLadder items={data.zt_pool.ladder} />
      </Frame>
      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        <Frame
          title="龙虎榜 · 净买额 Top"
          meta={
            data.lhb.data_as_of
              ? `${data.lhb.top_net_buy.length} 项 · ${data.lhb.data_as_of}`
              : `${data.lhb.top_net_buy.length} 项`
          }
        >
          <LHBTable items={data.lhb.top_net_buy} />
        </Frame>
        <Frame
          title="龙虎榜 · 知名席位"
          meta={
            data.lhb.data_as_of
              ? `${data.lhb.famous_seat_active.length} 项 · ${data.lhb.data_as_of}`
              : `${data.lhb.famous_seat_active.length} 项`
          }
        >
          <LHBTable items={data.lhb.famous_seat_active} />
        </Frame>
        <Frame
          title="涨停行业分布 Top 5"
          meta={`${data.zt_pool.industry_distribution.length} 项`}
        >
          <IndustryDistribution items={data.zt_pool.industry_distribution} />
        </Frame>
        <Frame
          title="自选 / 持仓观察"
          meta={`${data.watchlist_observation.length} 项`}
        >
          <WatchlistTable items={data.watchlist_observation} />
        </Frame>
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 头条新闻列表（满 20 条自动分页）
// ─────────────────────────────────────────────────────────── //

function HeadlineNewsList({ items }: { items: NewsItem[] }) {
  const [pageIndex, setPageIndex] = useState(0);
  const [pageSize, setPageSize] = useState<PageSize>(DEFAULT_PAGE_SIZE);
  const total = items.length;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const pageRows = useMemo(
    () => items.slice(pageIndex * pageSize, (pageIndex + 1) * pageSize),
    [items, pageIndex, pageSize],
  );
  const showPagination = total > pageSize;

  if (total === 0) {
    return (
      <EmptyState
        title="暂无头条资讯"
        description="盘后任务拉取财经头条后会出现在这里"
      />
    );
  }
  return (
    <>
      <ul
        className={cn(
          "overflow-y-auto border-t border-line-subtle",
          "max-h-[calc(100vh-540px)] min-h-[260px]",
          "divide-y divide-line-subtle/60",
        )}
      >
        {pageRows.map((n, i) => {
          const key = `${n.url ?? n.title}-${i}`;
          const titleEl = (
            <span className="text-[12.5px] text-ink-primary leading-snug">
              {n.title}
            </span>
          );
          return (
            <li key={key} className="px-3 py-2 hover:bg-elevated/40">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0 flex flex-col gap-1">
                  {n.url ? (
                    <a
                      href={n.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="hover:text-accent"
                    >
                      {titleEl}
                    </a>
                  ) : (
                    titleEl
                  )}
                  {n.summary && (
                    <span className="text-[11.5px] text-ink-tertiary line-clamp-2">
                      {n.summary}
                    </span>
                  )}
                </div>
                <div className="shrink-0 flex flex-col items-end gap-0.5 mono text-[10.5px] text-ink-tertiary">
                  <span>{n.source || "—"}</span>
                  {n.publish_at && (
                    <span title={n.publish_at}>
                      {formatTimestamp(n.publish_at)}
                    </span>
                  )}
                </div>
              </div>
            </li>
          );
        })}
      </ul>
      {showPagination && (
        <div className="px-3">
          <Pagination
            pageIndex={pageIndex}
            pageSize={pageSize}
            total={total}
            totalPages={totalPages}
            onPageChange={setPageIndex}
            onPageSizeChange={(s) => {
              setPageSize(s);
              setPageIndex(0);
            }}
            pageSizeOptions={COMPACT_PAGE_SIZE_OPTIONS}
          />
        </div>
      )}
    </>
  );
}

function AISummarySection({
  data,
  onGenerate,
  isGenerating,
  generateError,
  aiStatus,
}: {
  data: MarketBriefSnapshot;
  onGenerate: () => void;
  isGenerating: boolean;
  generateError: string | null;
  aiStatus: string | null;
}) {
  const hasContent = !!data.ai_summary_md?.trim();

  return (
    <Frame
      title="AI 综合判断"
      meta={hasContent ? "MARKDOWN" : "PENDING"}
    >
      <div className="px-3 pb-3 space-y-3">
        <div className="flex items-center justify-between gap-3 py-2 border-b border-line-subtle">
          <div className="text-[12px] text-ink-tertiary">
            基于本日所有数据（指数 / 涨跌停 / 龙虎榜 / 板块 / 资金流 / 自选持仓 / 头条新闻）一次性出 AI 解读，~10-20s。
          </div>
          <Button
            variant="primary"
            leftIcon={
              <RefreshCw
                strokeWidth={2}
                className={isGenerating ? "animate-spin" : undefined}
              />
            }
            onClick={onGenerate}
            disabled={isGenerating}
          >
            {isGenerating ? "生成中…" : hasContent ? "重新生成" : "生成 AI 综合判断"}
          </Button>
        </div>
        {generateError && (
          <div className="px-2 py-1.5 bg-down/5 border border-down/30 mono text-[11px] text-down">
            ⚠ AI 生成失败：{generateError}
          </div>
        )}
        {aiStatus && aiStatus.startsWith("error") && (
          <div className="px-2 py-1.5 bg-warn/10 border border-warn/30 mono text-[11px] text-warn">
            ⚠ AI 段状态：{aiStatus}
          </div>
        )}
        {hasContent ? (
          <div className="pt-2">
            <Markdown>{data.ai_summary_md}</Markdown>
          </div>
        ) : (
          <EmptyState
            title="AI 综合判断尚未生成"
            description="点击右上『生成 AI 综合判断』即可，或等待盘后聚合任务（M4）自动产出"
          />
        )}
      </div>
    </Frame>
  );
}

// ─────────────────────────────────────────────────────────── //
// 主页面
// ─────────────────────────────────────────────────────────── //

type BriefSubTab = "overview" | "ai";

export default function MarketBriefPage() {
  const queryClient = useQueryClient();
  const [briefTab, setBriefTab] = useState<BriefSubTab>("overview");
  const router = useRouter();
  const searchParams = useSearchParams();
  const [useMockFallback, setUseMockFallback] = useState(false);

  // M5: 历史回看 — URL ?date=YYYY-MM-DD 指定历史日；缺省 = 今日
  const dateParam = searchParams?.get("date") || null;
  const isHistoryView = dateParam !== null;

  const today = useQuery({
    queryKey: ["market-brief", dateParam ?? "today"],
    queryFn: () =>
      api<MarketBriefSnapshot>(
        isHistoryView
          ? `/api/market-brief/${dateParam}`
          : "/api/market-brief/today",
      ),
    // 历史日数据已定稿，无需自动刷新；今日盘后 5min 刷一次
    refetchInterval: isHistoryView ? false : 5 * 60_000,
    retry: 1,
  });

  const regenerate = useMutation({
    mutationFn: async () =>
      api<MarketBriefSnapshot>(
        `/api/market-brief/regenerate${
          isHistoryView ? `?date=${dateParam}` : ""
        }`,
        { method: "POST" },
      ),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["market-brief"] });
    },
  });

  // AI 综合判断：手动触发（不重跑数据，仅跑 sentiment + LLM）
  const generateAi = useMutation({
    mutationFn: async () => {
      const path = isHistoryView
        ? `/api/market-brief/${dateParam}/ai-summary`
        : `/api/market-brief/today/ai-summary`;
      return api<MarketBriefSnapshot>(path, { method: "POST" });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["market-brief"] });
    },
  });

  // 历史日导航：上一日 / 下一日 / 跳到今天
  const navigateToDate = (newDate: string | null) => {
    const url = newDate ? `/market-brief?date=${newDate}` : "/market-brief";
    router.push(url);
  };
  const shiftDate = (days: number) => {
    const base = dateParam ?? today.data?.date ?? new Date().toISOString().slice(0, 10);
    const d = new Date(base + "T00:00:00");
    d.setDate(d.getDate() + days);
    // 跳过周末（粗略：周六往前推 1 天到周五；周日往前推 2 天到周五；周日 +1 跳到周一）
    const dow = d.getDay();
    if (days < 0) {
      if (dow === 6) d.setDate(d.getDate() - 1);   // Sat → Fri
      else if (dow === 0) d.setDate(d.getDate() - 2);  // Sun → Fri
    } else {
      if (dow === 6) d.setDate(d.getDate() + 2);   // Sat → Mon
      else if (dow === 0) d.setDate(d.getDate() + 1);  // Sun → Mon
    }
    navigateToDate(d.toISOString().slice(0, 10));
  };

  const error = today.error as ApiError | null;
  // 后端未就绪时用 mock 兜底（dev fallback）
  const fallback = error && useMockFallback ? buildMarketBriefMock() : null;
  const data = today.data ?? fallback;

  return (
    <div>
      <PageHeader
        title="市场速览"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            市场速览
          </span>
        }
        meta={
          data ? (
            <span>
              <span className="text-ink-secondary">{data.date}</span>
              <span className="px-1.5 text-ink-tertiary">·</span>
              <span>更新于 {formatTimestamp(data.captured_at)}</span>
              {!isHistoryView && (
                <>
                  <span className="px-1.5 text-ink-tertiary">·</span>
                  <span className="text-ink-tertiary" title="snapshot 由 17:35 cron 生成；前端每 5 分钟自动重新获取一次缓存">
                    自动 5 分钟刷新
                  </span>
                </>
              )}
              {(() => {
                const entries = Object.entries(data.sources_status ?? {});
                if (entries.length === 0) return null;

                const isOk = (s: string) => s === "ok" || s === "cached";
                const isWarn = (s: string) =>
                  s === "stale" || s === "empty" || s === "skipped";
                const failures = entries.filter(([, s]) => !isOk(s) && !isWarn(s));
                const warnings = entries.filter(([, s]) => isWarn(s));

                // 全部 ok：折叠为简洁单标签
                if (failures.length === 0 && warnings.length === 0) {
                  return (
                    <>
                      <span className="px-1.5 text-ink-tertiary">·</span>
                      <span
                        className="ml-1.5 mono text-[10px] px-1.5 h-4 inline-flex items-center gap-1 border bg-ok/10 text-ok border-ok/30"
                        title={entries.map(([k, v]) => `${srcLabel(k)}: ${v}`).join("\n")}
                      >
                        ✓ 数据源 {entries.length}/{entries.length}
                      </span>
                    </>
                  );
                }

                // 有问题：只显示 warn / error 标签，ok 折叠为计数
                const okCount = entries.length - failures.length - warnings.length;
                return (
                  <>
                    <span className="px-1.5 text-ink-tertiary">·</span>
                    {okCount > 0 && (
                      <span
                        className="ml-1.5 mono text-[10px] px-1.5 h-4 inline-flex items-center border bg-ok/10 text-ok border-ok/30"
                        title={entries
                          .filter(([, s]) => isOk(s))
                          .map(([k, v]) => `${srcLabel(k)}: ${v}`)
                          .join("\n")}
                      >
                        ✓ {okCount} 正常
                      </span>
                    )}
                    {warnings.map(([src, status]) => (
                      <span
                        key={src}
                        className="ml-1.5 mono text-[10px] px-1.5 h-4 inline-flex items-center border bg-warn/10 text-warn border-warn/30"
                        title={`${srcLabel(src)}: ${status}`}
                      >
                        ⚠ {srcLabel(src)}
                      </span>
                    ))}
                    {failures.map(([src, status]) => (
                      <span
                        key={src}
                        className="ml-1.5 mono text-[10px] px-1.5 h-4 inline-flex items-center border bg-danger/10 text-danger border-danger/30"
                        title={`${srcLabel(src)}: ${status}`}
                      >
                        ✗ {srcLabel(src)}
                      </span>
                    ))}
                  </>
                );
              })()}
            </span>
          ) : (
            <span>尚无数据</span>
          )
        }
        actions={
          <div className="flex items-center gap-2">
            {/* 历史日导航 */}
            <button
              type="button"
              onClick={() => shiftDate(-1)}
              className="h-7 w-7 mono text-[11.5px] border border-line-subtle hover:border-line text-ink-secondary inline-flex items-center justify-center"
              title="上一交易日"
            >
              <ChevronLeft className="w-3.5 h-3.5" strokeWidth={1.5} />
            </button>
            <input
              type="date"
              value={dateParam ?? today.data?.date ?? ""}
              onChange={(e) => navigateToDate(e.target.value || null)}
              max={new Date().toISOString().slice(0, 10)}
              className="h-7 px-2 mono text-[11.5px] bg-elevated border border-line-subtle text-ink-secondary focus:border-accent outline-none"
              title="选择历史日期"
            />
            <button
              type="button"
              onClick={() => shiftDate(1)}
              className="h-7 w-7 mono text-[11.5px] border border-line-subtle hover:border-line text-ink-secondary inline-flex items-center justify-center"
              title="下一交易日"
            >
              <ChevronRight className="w-3.5 h-3.5" strokeWidth={1.5} />
            </button>
            {isHistoryView && (
              <button
                type="button"
                onClick={() => navigateToDate(null)}
                className="h-7 px-2.5 mono text-[11.5px] border border-accent/60 text-accent hover:bg-accent/10 inline-flex items-center gap-1"
                title="回到今日"
              >
                <Calendar className="w-3 h-3" strokeWidth={1.5} />
                今日
              </button>
            )}
            <Button
              variant="primary"
              leftIcon={
                <RefreshCw
                  strokeWidth={2}
                  className={regenerate.isPending ? "animate-spin" : undefined}
                />
              }
              onClick={() => regenerate.mutate()}
              disabled={regenerate.isPending}
            >
              {regenerate.isPending ? "重新生成中…" : "重新生成"}
            </Button>
          </div>
        }
      />

      {regenerate.error && (
        <div className="mt-3 px-3 py-2 bg-down/5 border border-down/30 mono text-[11.5px] text-down">
          ⚠ 重新生成失败：{(regenerate.error as Error).message}
        </div>
      )}

      {today.isLoading && !data && (
        <>
          <SectionSkeleton height={120} />
          <SectionSkeleton height={240} />
          <SectionSkeleton height={240} />
        </>
      )}

      {error && !data && (
        <div className="space-y-2">
          <ErrorBanner error={error} />
          <div className="px-3">
            <button
              type="button"
              onClick={() => setUseMockFallback(true)}
              className="h-7 px-3 mono text-[11.5px] border border-accent/60 text-accent hover:bg-accent/10 inline-flex items-center gap-1.5"
            >
              <TrendingUp className="w-3.5 h-3.5" strokeWidth={1.5} />
              使用 Mock 数据预览（dev 兜底）
            </button>
          </div>
        </div>
      )}

      {data && (
        <div className="space-y-4">
          {fallback && (
            <div className="px-3 py-2 bg-warn/10 border border-warn/40 mono text-[11px] text-warn">
              当前显示 dev mock 数据，后端 /api/market-brief 未就绪。
            </div>
          )}

          <Tabs
            active={briefTab}
            onChange={(id) => setBriefTab(id as BriefSubTab)}
            tabs={[
              { id: "overview", label: "市场速览" },
              {
                id: "ai",
                label: data.ai_summary_md?.trim()
                  ? "AI 综合判断"
                  : "AI 综合判断 ·待生成",
              },
            ]}
          />

          <TabPanel active={briefTab === "overview"}>
            <div className="space-y-5">
              <MarketBriefKPI data={data} />
              {!isHistoryView && <TrendSparklines days={7} />}
              {data.risk_warnings.length > 0 && (
                <Frame title="风险提示">
                  <ul className="px-3 pb-3 space-y-1">
                    {data.risk_warnings.map((rw, i) => (
                      <li
                        key={`brief-rw-${i}-${String(rw).slice(0, 24)}`}
                        className="text-[12px] text-warn flex gap-2"
                      >
                        <span className="text-ink-tertiary mono">·</span>
                        <span>{rw}</span>
                      </li>
                    ))}
                  </ul>
                </Frame>
              )}
              <ThemesAndFlowsSection data={data} />
              <ZTAndLHBSection data={data} />
              <Frame
                title="头条资讯"
                meta={`${data.headline_news.length} 条`}
              >
                <HeadlineNewsList items={data.headline_news} />
              </Frame>
            </div>
          </TabPanel>

          <TabPanel active={briefTab === "ai"}>
            <AISummarySection
              data={data}
              onGenerate={() => generateAi.mutate()}
              isGenerating={generateAi.isPending}
              generateError={
                generateAi.error ? (generateAi.error as Error).message : null
              }
              aiStatus={data.sources_status?.ai_summary ?? null}
            />
          </TabPanel>
        </div>
      )}
    </div>
  );
}
