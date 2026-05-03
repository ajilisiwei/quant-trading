"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Camera, Plus } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import {
  formatAmount,
  formatPercent,
  formatQuantity,
  formatTimestamp,
  formatChangeArrow,
  changeColor,
} from "@/lib/format";
import type {
  AccountSummary,
  ListResult,
  PositionItem,
  SnapshotItem,
  TradeItem,
} from "@/lib/types";
import { Frame } from "@/components/domain/Frame";
import { Tabs } from "@/components/domain/Tabs";
import { TabPanel } from "@/components/ui/TabPanel";
import { AllocationBar } from "@/components/domain/AllocationBar";
import { EquityChart } from "@/components/domain/EquityChart";
import { ExportCsvButton } from "@/components/ui/ExportCsvButton";
import { ManualOrderDialog } from "@/components/domain/ManualOrderDialog";
import { StockLink } from "@/components/domain/StockLink";
import {
  Pagination,
  type PageSize,
} from "@/components/domain/Pagination";

type TabId = "positions" | "trades" | "equity";

export default function AccountPage() {
  const [tab, setTab] = useState<TabId>("positions");
  const [orderOpen, setOrderOpen] = useState(false);
  const queryClient = useQueryClient();

  const account = useQuery({
    queryKey: ["account"],
    queryFn: () => api<AccountSummary>("/api/account"),
  });

  const [posPage, setPosPage] = useState(0);
  const [posSize, setPosSize] = useState<PageSize>(20);
  const positions = useQuery({
    queryKey: ["account", "positions", posPage, posSize],
    queryFn: () =>
      api<ListResult<PositionItem>>(
        `/api/account/positions?limit=${posSize}&offset=${posPage * posSize}`,
      ),
    placeholderData: (prev) => prev,
  });

  const [tradePage, setTradePage] = useState(0);
  const [tradeSize, setTradeSize] = useState<PageSize>(20);
  const trades = useQuery({
    queryKey: ["account", "trades", tradePage, tradeSize],
    queryFn: () =>
      api<ListResult<TradeItem>>(
        `/api/account/trades?limit=${tradeSize}&offset=${tradePage * tradeSize}`,
      ),
    placeholderData: (prev) => prev,
  });

  const snapshots = useQuery({
    queryKey: ["account", "snapshots", 60],
    queryFn: () =>
      api<ListResult<SnapshotItem>>("/api/account/snapshots?limit=60"),
    enabled: tab === "equity",
  });

  const takeSnapshot = useMutation({
    mutationFn: () =>
      api("/api/account/snapshot", { method: "POST", body: {} }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["account"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
    },
  });

  const a = account.data;

  return (
    <div className="space-y-5">
      {/* PageHeader */}
      <header className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-3 border-b border-line-subtle pb-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2.5 mb-1">
            <h1 className="text-[18px] font-medium tracking-tight whitespace-nowrap">PAPER 账户</h1>
            <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
              SQLite
            </span>
            {(account.isFetching || takeSnapshot.isPending) && (
              <span className="mono text-[10px] text-accent pulse-soft">
                同步中…
              </span>
            )}
          </div>
          <div className="flex items-center gap-2 mono text-[10.5px] text-ink-tertiary">
            <span>data/paper_account.db</span>
            {a && (
              <>
                <span className="w-1 h-1 rounded-full bg-ink-muted" />
                <span>{a.currency}</span>
                <span className="w-1 h-1 rounded-full bg-ink-muted" />
                <span>初始 {formatAmount(a.initial_cash, a.currency)}</span>
              </>
            )}
          </div>
        </div>

        <div className="flex items-center gap-2 flex-shrink-0">
          <button
            type="button"
            onClick={() => takeSnapshot.mutate()}
            disabled={takeSnapshot.isPending}
            className="h-8 px-3 border border-line-subtle hover:border-line bg-surface text-[12px] text-ink-secondary flex items-center gap-1.5 disabled:opacity-50 whitespace-nowrap"
          >
            <Camera className="w-3.5 h-3.5" strokeWidth={1.5} />
            {takeSnapshot.isPending ? "写入中…" : "立即快照"}
          </button>
          <button
            type="button"
            onClick={() => setOrderOpen(true)}
            className="h-8 px-3 bg-accent hover:bg-accent-hover text-base text-[12px] font-medium flex items-center gap-1.5 whitespace-nowrap"
          >
            <Plus className="w-3.5 h-3.5" strokeWidth={2} />
            手动模拟买入
          </button>
        </div>
      </header>

      {/* Hero NAV */}
      {a && <NavHero account={a} />}

      {/* Allocation */}
      {a && positions.data && (
        <Frame title="组合构成" meta={`${positions.data.total} 条持仓 + 现金`}>
          <div className="px-4 pb-4">
            <AllocationBar
              segments={[
                { label: "现金", value: a.cash, color: "#3A3F47" },
                ...positions.data.items.map((p, i) => ({
                  label: `${p.name} (${p.code})`,
                  value: p.market_value,
                  color: ["#10B981", "#3B82F6", "#F59E0B", "#A855F7"][i % 4],
                })),
              ]}
              total={a.portfolio_value}
              currency={a.currency}
            />
          </div>
        </Frame>
      )}

      {/* Tabs */}
      <Tabs
        active={tab}
        onChange={(id) => setTab(id as TabId)}
        tabs={[
          { id: "positions", label: "持仓", badge: positions.data?.total ?? 0 },
          { id: "trades", label: "成交", badge: trades.data?.total ?? 0 },
          { id: "equity", label: "净值" },
        ]}
      />

      {/* Tab content */}
      <TabPanel active={tab === "positions"}>
        <Frame title="当前持仓" meta="纸面账户">
          {positions.isLoading && <SkeletonRow />}
          {positions.error && <ErrorBanner error={positions.error} />}
          {positions.data && positions.data.items.length === 0 && (
            <EmptyState
              title="PAPER 账户当前空仓"
              description={
                a
                  ? `现金 ${formatAmount(a.cash, a.currency)} · 等下次扫描触发买入`
                  : "等下次扫描触发买入"
              }
              ctaLabel="手动模拟买入"
              onCta={() => setOrderOpen(true)}
            />
          )}
          {positions.data && positions.data.items.length > 0 && a && (
            <>
              <PositionsTable items={positions.data.items} totalValue={a.portfolio_value} />
              <div className="px-3">
                <Pagination
                  pageIndex={posPage}
                  pageSize={posSize}
                  total={positions.data.total}
                  totalPages={Math.max(1, Math.ceil(positions.data.total / posSize))}
                  isFetching={positions.isFetching}
                  onPageChange={setPosPage}
                  onPageSizeChange={(s) => {
                    setPosSize(s);
                    setPosPage(0);
                  }}
                />
              </div>
            </>
          )}
        </Frame>
      </TabPanel>

      <TabPanel active={tab === "trades"}>
        <Frame title="成交流水" meta={`${trades.data?.total ?? 0} 笔成交`}>
          {trades.isLoading && <SkeletonRow />}
          {trades.error && <ErrorBanner error={trades.error} />}
          {trades.data && trades.data.items.length === 0 && (
            <EmptyState
              title="无成交记录"
              description="点 [手动模拟买入] 或等扫描信号自动成交"
              ctaLabel="手动模拟买入"
              onCta={() => setOrderOpen(true)}
            />
          )}
          {trades.data && trades.data.items.length > 0 && (
            <>
              <TradesTable items={trades.data.items} />
              <div className="px-3 flex items-center justify-between">
                <Pagination
                  pageIndex={tradePage}
                  pageSize={tradeSize}
                  total={trades.data.total}
                  totalPages={Math.max(1, Math.ceil(trades.data.total / tradeSize))}
                  isFetching={trades.isFetching}
                  onPageChange={setTradePage}
                  onPageSizeChange={(s) => {
                    setTradeSize(s);
                    setTradePage(0);
                  }}
                />
                <ExportCsvButton
                  rows={trades.data.items.map((t) => ({
                    submitted_at: t.submitted_at,
                    code: t.code,
                    name: t.name,
                    side: t.side,
                    qty: t.qty,
                    price: t.price,
                    commission: t.commission,
                    notional: (t.qty * t.price).toFixed(2),
                  }))}
                  filename={`trades_paper_page${tradePage + 1}`}
                  columns={["submitted_at", "code", "name", "side", "qty", "price", "commission", "notional"]}
                />
              </div>
            </>
          )}
        </Frame>
      </TabPanel>

      <TabPanel active={tab === "equity"}>
        <Frame title="净值曲线" meta="60d snapshots">
          <div className="px-3 pb-4 flex flex-col gap-2">
            {snapshots.data && snapshots.data.items.length > 0 && (
              <div className="flex justify-end">
                <ExportCsvButton
                  rows={snapshots.data.items.map((s) => ({
                    date: s.date,
                    portfolio_value: s.portfolio_value,
                    cash: s.cash,
                    positions_value: s.positions_value,
                    currency: s.currency,
                  }))}
                  filename={`equity_paper_${snapshots.data.items[0].date}_${
                    snapshots.data.items[snapshots.data.items.length - 1].date
                  }`}
                  columns={["date", "portfolio_value", "cash", "positions_value", "currency"]}
                />
              </div>
            )}
            {snapshots.isLoading && (
              <div className="h-[280px] bg-elevated/30 animate-pulse" />
            )}
            {snapshots.error && <ErrorBanner error={snapshots.error} />}
            {snapshots.data && (
              <EquityChart
                data={snapshots.data.items}
                currency={a?.currency ?? "RMB"}
                baseline={a?.initial_cash}
                height={280}
              />
            )}
          </div>
        </Frame>
      </TabPanel>

      <ManualOrderDialog
        open={orderOpen}
        onClose={() => setOrderOpen(false)}
        defaultCurrency={a?.currency ?? "RMB"}
        cash={a?.cash}
      />
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
function NavHero({ account: a }: { account: AccountSummary }) {
  const pnlColor = changeColor(a.daily_pnl_pct);
  const arrow = formatChangeArrow(a.daily_pnl_pct);
  return (
    <div className="grid grid-cols-2 md:grid-cols-12 bg-surface border border-line-subtle">
      <div className="col-span-2 md:col-span-12 lg:col-span-4 px-4 sm:px-6 py-4 sm:py-5 border-b md:border-b-0 lg:border-r border-line-subtle">
        <div className="label-caps mb-2">net asset value</div>
        <div className="mono num-tight text-[28px] sm:text-[36px] lg:text-[42px] leading-none">
          <DimDecimal value={a.portfolio_value} currency={a.currency} bigDec />
        </div>
        <div className={cn("mt-3 mono text-[12.5px] flex items-center gap-2", pnlColor)}>
          <span>{arrow}</span>
          <span>{formatPercent(a.daily_pnl_pct, { sign: false })}</span>
          <span className="text-ink-muted">·</span>
          <span>{formatAmount(a.daily_pnl, a.currency, { sign: true })}</span>
        </div>
      </div>
      <Cell label="现金" value={formatAmount(a.cash, a.currency)} sub={`${((a.cash / a.portfolio_value) * 100).toFixed(2)}% 占比`} />
      <Cell label="持仓市值" value={formatAmount(a.positions_value, a.currency)} sub={`${a.positions_count} 个仓位`} />
      <Cell label="持仓数" value={String(a.positions_count)} sub="watchlist" />
      <Cell label="账户类型" value={a.type.toUpperCase()} sub={`${a.currency} · 单用户`} last />
    </div>
  );
}

function Cell({
  label,
  value,
  sub,
  last,
}: {
  label: string;
  value: React.ReactNode;
  sub?: string;
  last?: boolean;
}) {
  return (
    <div
      className={cn(
        "col-span-1 md:col-span-3 lg:col-span-2 px-4 sm:px-5 py-4 sm:py-5 border-line-subtle",
        // mobile 每行底部分隔；md 起靠右边线分隔
        "border-t md:border-t-0",
        // mobile 第 1/3 个 Cell（nth-child 2/4，左列）画右分隔线
        "[&:nth-child(even)]:border-r md:[&:nth-child(even)]:border-r-0",
        !last && "md:border-r",
      )}
    >
      <div className="label-caps mb-2">{label}</div>
      <div className="mono num-tight text-[18px] leading-none whitespace-nowrap">
        {value}
      </div>
      {sub && (
        <div className="mt-2 mono text-[10.5px] text-ink-tertiary">{sub}</div>
      )}
    </div>
  );
}

function DimDecimal({
  value,
  currency,
  bigDec = false,
}: {
  value: number;
  currency: string;
  bigDec?: boolean;
}) {
  const formatted = formatAmount(value, currency);
  const dotIdx = formatted.lastIndexOf(".");
  if (dotIdx < 0) return <span>{formatted}</span>;
  return (
    <span>
      {formatted.slice(0, dotIdx)}
      <span className={cn("text-ink-tertiary", bigDec ? "text-[26px]" : "")}>
        {formatted.slice(dotIdx)}
      </span>
    </span>
  );
}

function PositionsTable({
  items,
  totalValue,
}: {
  items: PositionItem[];
  totalValue: number;
}) {
  return (
    <div className="overflow-x-auto overflow-y-auto border-t border-line-subtle max-h-[calc(100vh-540px)] min-h-[300px]">
      <table className="w-full text-[12px] min-w-[760px]">
        <thead className="sticky top-0 z-[1] bg-surface">
          <tr className="border-b border-line-subtle bg-base/40">
            <Th>code</Th>
            <Th>name</Th>
            <Th right>qty</Th>
            <Th right>cost</Th>
            <Th right>last</Th>
            <Th right>mkt val</Th>
            <Th right>pnl</Th>
            <Th right>pnl%</Th>
            <Th>weight</Th>
          </tr>
        </thead>
        <tbody>
          {items.map((p) => {
            const pnl = p.market_value - p.qty * p.cost;
            const pnlPct = p.cost > 0 ? (pnl / (p.qty * p.cost)) * 100 : 0;
            const weight = totalValue > 0 ? (p.market_value / totalValue) * 100 : 0;
            return (
              <tr
                key={`${p.market}:${p.code}`}
                className="h-9 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30"
              >
                <td className="mono text-ink-primary pl-4">
                  <StockLink code={p.code} />
                </td>
                <td>
                  <StockLink code={p.code} name={p.name} show="name" />
                  <span className="ml-1.5 mono text-[10px] text-ink-muted">
                    {p.market}
                  </span>
                </td>
                <td className="mono text-right">
                  {formatQuantity(p.qty, p.market)}
                </td>
                <td className="mono text-right text-ink-secondary">
                  {p.cost.toFixed(2)}
                </td>
                <td className="mono text-right">
                  {(p.market_value / Math.max(p.qty, 1)).toFixed(2)}
                </td>
                <td className="mono text-right">
                  {formatAmount(p.market_value, p.currency)}
                </td>
                <td
                  className={cn(
                    "mono text-right",
                    pnl > 0 && "text-up",
                    pnl < 0 && "text-down",
                    pnl === 0 && "text-ink-tertiary",
                  )}
                >
                  {formatAmount(pnl, p.currency, { sign: true })}
                </td>
                <td
                  className={cn(
                    "mono text-right",
                    pnlPct > 0 && "text-up",
                    pnlPct < 0 && "text-down",
                    pnlPct === 0 && "text-ink-tertiary",
                  )}
                >
                  {formatPercent(pnlPct)}
                </td>
                <td className="pl-4 pr-4">
                  <div className="flex items-center gap-2">
                    <div className="flex-1 h-1.5 bg-line-subtle max-w-[120px] overflow-hidden">
                      <div
                        className="h-full bg-accent"
                        style={{
                          width: `${Math.max(weight, 0.5)}%`,
                          minWidth: 2,
                        }}
                      />
                    </div>
                    <span className="mono text-[10.5px] text-ink-secondary w-12 text-right">
                      {weight.toFixed(2)}%
                    </span>
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function TradesTable({ items }: { items: TradeItem[] }) {
  return (
    <div className="overflow-x-auto overflow-y-auto border-t border-line-subtle max-h-[calc(100vh-540px)] min-h-[300px]">
      <table className="w-full text-[12px] min-w-[760px]">
        <thead className="sticky top-0 z-[1] bg-surface">
          <tr className="border-b border-line-subtle bg-base/40">
            <Th>#</Th>
            <Th>时间</Th>
            <Th>side</Th>
            <Th>code</Th>
            <Th right>price</Th>
            <Th right>qty</Th>
            <Th right>commission</Th>
            <Th right>cash Δ</Th>
            <Th>note</Th>
          </tr>
        </thead>
        <tbody>
          {items.map((t) => (
            <tr
              key={t.id}
              className="h-9 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30"
            >
              <td className="mono pl-4 text-ink-tertiary">{t.id}</td>
              <td className="mono text-ink-secondary">
                {formatTimestamp(t.submitted_at)}
              </td>
              <td>
                <span
                  className={cn(
                    "mono text-[10px] font-medium px-1.5 h-4 inline-flex items-center tracking-wider",
                    t.side === "BUY"
                      ? "bg-up/15 text-up"
                      : "bg-down/15 text-down",
                  )}
                >
                  {t.side}
                </span>
              </td>
              <td className="mono">
                <StockLink
                  code={t.code}
                  className="text-ink-tertiary"
                  highlightDate={t.submitted_at?.slice(0, 10)}
                  highlightLabel={t.side}
                />
                <span className="ml-1.5">
                  <StockLink
                    code={t.code}
                    name={t.name}
                    show="name"
                    highlightDate={t.submitted_at?.slice(0, 10)}
                    highlightLabel={t.side}
                  />
                </span>
              </td>
              <td className="mono text-right">{t.price.toFixed(2)}</td>
              <td className="mono text-right">
                {formatQuantity(t.qty, t.market)}
              </td>
              <td className="mono text-right text-ink-tertiary">
                {formatAmount(t.commission, t.currency, { precision: 4 })}
              </td>
              <td
                className={cn(
                  "mono text-right",
                  t.cash_delta >= 0 ? "text-up" : "text-down",
                )}
              >
                {formatAmount(t.cash_delta, t.currency, { sign: true })}
              </td>
              <td className="mono text-[10px] text-ink-tertiary pr-4 truncate max-w-[200px]">
                {t.note || "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Th({
  children,
  right,
}: {
  children: React.ReactNode;
  right?: boolean;
}) {
  return (
    <th
      className={cn(
        "label-caps py-2 font-medium",
        right ? "text-right pr-3" : "text-left pl-4",
      )}
    >
      {children}
    </th>
  );
}

function SkeletonRow() {
  return <div className="h-20 bg-elevated/30 animate-pulse mx-3 my-3" />;
}

function ErrorBanner({ error }: { error: unknown }) {
  const e = error as ApiError;
  return (
    <div className="bg-down/5 border border-down/30 mx-3 my-3 px-4 py-3">
      <div className="text-[12px] mono text-down mb-1">
        ⚠ {e.code ?? "ERROR"}
      </div>
      <div className="text-[12px] text-ink-secondary">
        {e.message ?? String(error)}
      </div>
      {e.requestId && (
        <div className="mono text-[10px] text-ink-tertiary mt-1.5">
          request_id={e.requestId}
        </div>
      )}
    </div>
  );
}

function EmptyState({
  title,
  description,
  ctaLabel,
  onCta,
}: {
  title: string;
  description: string;
  ctaLabel?: string;
  onCta?: () => void;
}) {
  return (
    <div className="px-4 py-10 text-center">
      <div className="text-[13px] text-ink-secondary mb-1">{title}</div>
      <div className="text-[11.5px] text-ink-tertiary mb-3">{description}</div>
      {ctaLabel && onCta && (
        <button
          type="button"
          onClick={onCta}
          className="h-7 px-3 mono text-[11.5px] border border-accent/60 text-accent hover:bg-accent/10"
        >
          {ctaLabel}
        </button>
      )}
    </div>
  );
}
