"use client";

/**
 * 共享的资金 / 板块表格组件。
 *
 * 既给 `SectorFlowDashboard`（板块资金 ➜ 资金流 sub-tab）使用，
 * 也给 `MarketBriefPage` 兜底使用（虽然 MarketBriefPage 已迁出 ThemesAndFlowsSection，
 * 但保留 import 入口，便于后续 task #60 接入 watchlist 等场景复用 ChangePct 工具）。
 *
 * 抽出原因：消除 `板块资金` 与 `市场速览` 5 处数据重合后的代码重复，保证 DRY。
 */

import { cn } from "@/lib/cn";
import { changeColor, formatPercent } from "@/lib/format";
import type {
  BoardItem,
  MarketBriefSnapshot,
  SectorMoneyFlowItem,
  StockMoneyFlowItem,
} from "@/lib/types";
import { EmptyState } from "@/components/domain/States";
import { StockLink } from "@/components/domain/StockLink";
import { SortableTh, useSortable } from "@/components/market-brief/sortable";

// ─────────────────────────────────────────────────────────── //
// 共享小工具
// ─────────────────────────────────────────────────────────── //

export function fmtYi(value: number | null | undefined, precision = 2): string {
  if (value == null || !Number.isFinite(value)) return "—";
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return `${sign}${Math.abs(value).toFixed(precision)} 亿`;
}

export function trendBadgeTone(trend: string): string {
  if (trend.includes("加仓")) return "text-up";
  if (trend.includes("减仓")) return "text-down";
  return "text-ink-secondary";
}

export function ChangePct({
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

// ─────────────────────────────────────────────────────────── //
// 板块表格（行业 / 概念 涨跌榜）
// ─────────────────────────────────────────────────────────── //

export function BoardTable({
  items,
  kind,
}: {
  items: BoardItem[];
  kind: "gain" | "loss";
}) {
  const { sorted, sort, toggle } = useSortable<
    BoardItem,
    "name" | "change_pct" | "leader" | "leader_change_pct" | "up_count"
  >(items, {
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
    <div className="overflow-x-auto">
      <table className="w-full text-[12px]">
        <thead>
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

// ─────────────────────────────────────────────────────────── //
// 板块主力资金净流入 / 净流出
// ─────────────────────────────────────────────────────────── //

export function SectorFlowTable({
  items,
  kind,
}: {
  items: SectorMoneyFlowItem[];
  kind: "in" | "out";
}) {
  const { sorted, sort, toggle } = useSortable<
    SectorMoneyFlowItem,
    "name" | "net_flow_yi" | "change_pct"
  >(items, {
    name: (r) => r.name,
    net_flow_yi: (r) => r.net_flow_yi,
    change_pct: (r) => r.change_pct,
  });
  if (items.length === 0) {
    return <EmptyState title="暂无资金流向数据" />;
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-[12px]">
        <thead>
          <tr className="text-ink-tertiary label-caps border-b border-line-subtle">
            <SortableTh sortKey="name" label="板块" align="left" state={sort} onToggle={toggle} />
            <SortableTh
              sortKey="net_flow_yi"
              label={`净${kind === "in" ? "流入" : "流出"}`}
              align="right"
              state={sort}
              onToggle={toggle}
            />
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

// ─────────────────────────────────────────────────────────── //
// 个股主力资金净流入 / 流出
// ─────────────────────────────────────────────────────────── //

export function StockFlowTable({ items }: { items: StockMoneyFlowItem[] }) {
  const { sorted, sort, toggle } = useSortable<
    StockMoneyFlowItem,
    "code" | "name" | "change_pct" | "main_net_inflow_yi" | "main_net_inflow_pct"
  >(items, {
    code: (r) => r.code,
    name: (r) => r.name,
    change_pct: (r) => r.change_pct,
    main_net_inflow_yi: (r) => r.main_net_inflow_yi,
    main_net_inflow_pct: (r) => r.main_net_inflow_pct,
  });
  if (items.length === 0) {
    return <EmptyState title="暂无个股资金数据" />;
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-[12px]">
        <thead>
          <tr className="text-ink-tertiary label-caps border-b border-line-subtle">
            <SortableTh sortKey="code" label="代码" align="left" state={sort} onToggle={toggle} />
            <SortableTh sortKey="name" label="名称" align="left" state={sort} onToggle={toggle} />
            <SortableTh sortKey="change_pct" label="涨跌" align="right" state={sort} onToggle={toggle} />
            <SortableTh sortKey="main_net_inflow_yi" label="主力净流入" align="right" state={sort} onToggle={toggle} />
            <SortableTh sortKey="main_net_inflow_pct" label="主力占比" align="right" state={sort} onToggle={toggle} />
          </tr>
        </thead>
        <tbody>
          {sorted.map((it) => (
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
  );
}

// ─────────────────────────────────────────────────────────── //
// 北向资金卡片
// ─────────────────────────────────────────────────────────── //

export function NorthFlowCard({ data }: { data: MarketBriefSnapshot }) {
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
        <span className={cn("mono text-[12px]", trendBadgeTone(n.trend))}>
          {n.trend}
        </span>
      </div>
    </div>
  );
}
