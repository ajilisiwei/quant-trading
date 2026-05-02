"use client";

import { useQuery } from "@tanstack/react-query";
import { api, ApiError } from "@/lib/api";
import {
  formatAmount,
  formatRelativeTime,
} from "@/lib/format";
import type {
  DashboardSummary,
  ListResult,
  PositionItem,
  ScanResult,
  SnapshotItem,
} from "@/lib/types";
import { KPI, KPIStrip } from "@/components/domain/KPI";
import { MetricBadge } from "@/components/domain/MetricBadge";
import { EquityChart } from "@/components/domain/EquityChart";
import { StatusGrid } from "@/components/domain/StatusGrid";
import { Frame } from "@/components/domain/Frame";
import {
  MiniBar,
  MiniStackedBar,
  Sparkline,
} from "@/components/domain/Sparkline";
import { StockLink } from "@/components/domain/StockLink";

export default function DashboardPage() {
  const summary = useQuery({
    queryKey: ["dashboard", "summary"],
    queryFn: () => api<DashboardSummary>("/api/dashboard/summary"),
    refetchInterval: 30_000,
  });

  const snapshots = useQuery({
    queryKey: ["account", "snapshots", 60],
    queryFn: () =>
      api<ListResult<SnapshotItem>>("/api/account/snapshots?limit=60"),
  });

  const positions = useQuery({
    queryKey: ["account", "positions"],
    queryFn: () => api<ListResult<PositionItem>>("/api/account/positions"),
  });

  const todaySig = useQuery({
    queryKey: ["signals", "today"],
    queryFn: () => api<ScanResult>("/api/signals/today"),
    refetchInterval: 60_000,
  });
  const todaySignalsForKpi = todaySig.data
    ? { passed: todaySig.data.passed, blocked: todaySig.data.blocked }
    : undefined;

  return (
    <div className="space-y-5">
      {/* PageHeader */}
      <header className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-2 border-b border-line-subtle pb-3">
        <div>
          <div className="flex items-center gap-2.5 mb-1">
            <h1 className="text-[18px] font-medium tracking-tight">控制台</h1>
            <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
              PAPER
            </span>
            {summary.isFetching && (
              <span className="mono text-[10px] text-accent pulse-soft">
                syncing…
              </span>
            )}
          </div>
          <div className="flex items-center gap-2 mono text-[10.5px] text-ink-tertiary">
            <span>
              {summary.data?.last_snapshot
                ? `最新快照 ${summary.data.last_snapshot}`
                : "尚无快照"}
            </span>
            {summary.data && (
              <>
                <span className="w-1 h-1 rounded-full bg-ink-muted" />
                <span>更新 {formatRelativeTime(summary.data.ts)}</span>
              </>
            )}
          </div>
        </div>
      </header>

      {/* KPI Strip */}
      {summary.isLoading && <KPISkeleton />}
      {summary.error && <ErrorBanner error={summary.error} />}
      {summary.data && (
        <DashboardKPIs
          data={summary.data}
          snaps={snapshots.data?.items ?? []}
          todaySignals={todaySignalsForKpi}
        />
      )}

      {/* Equity + Right column */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        <div className="lg:col-span-8 min-w-0">
          <Frame title="equity_curve" meta="snapshots · 60d">
            <div className="px-3 pb-4">
              {snapshots.isLoading && (
                <div className="h-[240px] bg-elevated/30 animate-pulse" />
              )}
              {snapshots.error && <ErrorBanner error={snapshots.error} />}
              {snapshots.data && (
                <EquityChart
                  data={snapshots.data.items}
                  currency={summary.data?.account.currency ?? "RMB"}
                  baseline={summary.data?.account.initial_cash}
                />
              )}
            </div>
          </Frame>
        </div>

        <div className="lg:col-span-4 space-y-4 min-w-0">
          <Frame title="system_health" meta="poll 30s">
            <div className="pb-0">
              {summary.data && (
                <StatusGrid
                  cells={[
                    {
                      label: "DATA",
                      status: summary.data.system_health.data.status,
                      meta:
                        summary.data.system_health.data.last_update ??
                        "no snapshot",
                    },
                    {
                      label: "BROKER",
                      status: summary.data.system_health.broker.status,
                      meta: `${summary.data.system_health.broker.db_size_kb} KB · ${summary.data.system_health.broker.trades_count}t`,
                    },
                    {
                      label: "FEISHU",
                      status: summary.data.system_health.feishu.status,
                      meta: summary.data.system_health.feishu.configured
                        ? "configured"
                        : "未配置",
                    },
                    {
                      label: "TASKS",
                      status: summary.data.system_health.tasks.status,
                      meta: summary.data.system_health.tasks.last_run ?? "—",
                    },
                  ]}
                />
              )}
            </div>
          </Frame>

          {summary.data && (
            <Frame title="account" meta={summary.data.account.currency}>
              <dl className="px-4 pb-3 divide-y divide-line-subtle">
                <Row
                  label="账户类型"
                  value={summary.data.account.type.toUpperCase()}
                />
                <Row
                  label="初始资金"
                  value={formatAmount(
                    summary.data.account.initial_cash,
                    summary.data.account.currency,
                  )}
                />
                <Row
                  label="总成交"
                  value={String(summary.data.trades_count)}
                />
                <Row
                  label="快照数"
                  value={String(summary.data.snapshots_count)}
                />
              </dl>
            </Frame>
          )}
        </div>
      </div>

      {/* Positions Mini Table */}
      <Frame title="positions" meta={`${positions.data?.total ?? 0} rows`}>
        <div className="pb-0">
          {positions.isLoading && (
            <div className="h-20 bg-elevated/30 animate-pulse mx-3 mb-3" />
          )}
          {positions.error && <ErrorBanner error={positions.error} />}
          {positions.data && positions.data.items.length === 0 && (
            <div className="px-4 py-6 text-center text-[12px] text-ink-tertiary">
              PAPER 账户当前空仓
              {summary.data &&
                ` · ${formatAmount(summary.data.account.cash, summary.data.account.currency)} 现金`}
            </div>
          )}
          {positions.data && positions.data.items.length > 0 && (
            <PositionsMiniTable items={positions.data.items} />
          )}
        </div>
      </Frame>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
function DashboardKPIs({
  data,
  snaps,
  todaySignals,
}: {
  data: DashboardSummary;
  snaps: SnapshotItem[];
  todaySignals?: { passed: number; blocked: number };
}) {
  const a = data.account;

  // 取最近 30 个快照
  const tail30 = snaps.slice(-30);
  const portfolioSeries = tail30.map((s) => s.portfolio_value);
  const cashSeries = tail30.map((s) => s.cash);
  const positionsSeries = tail30.map((s) => s.positions_value);
  // 日 P&L = 相邻快照差值
  const pnlSeries: number[] = [];
  for (let i = 1; i < tail30.length; i++) {
    pnlSeries.push(tail30[i].portfolio_value - tail30[i - 1].portfolio_value);
  }

  const totalSig = (todaySignals?.passed ?? 0) + (todaySignals?.blocked ?? 0);
  const upRatio = totalSig > 0 ? (todaySignals!.passed / totalSig) : 0.5;

  return (
    <KPIStrip cols={5}>
      <KPI
        label="净值"
        size="md"
        badge="LIVE"
        value={<DimDecimal value={a.portfolio_value} currency={a.currency} />}
        hint={
          <span className="flex items-center gap-2">
            <MetricBadge value={a.daily_pnl_pct} />
            <span className="text-ink-muted">·</span>
            <span>{formatAmount(a.daily_pnl, a.currency, { sign: true })}</span>
          </span>
        }
        chart={
          portfolioSeries.length >= 2 ? (
            <Sparkline
              values={portfolioSeries}
              height={28}
              baseline={a.initial_cash}
            />
          ) : undefined
        }
      />
      <KPI
        label="日 P&L"
        value={
          <span
            className={
              a.daily_pnl > 0
                ? "text-up"
                : a.daily_pnl < 0
                  ? "text-down"
                  : "text-ink-secondary"
            }
          >
            {formatAmount(a.daily_pnl, a.currency, { sign: true })}
          </span>
        }
        hint={`${pnlSeries.length} 日 · MTD`}
        chart={
          pnlSeries.length > 0 ? (
            <MiniBar values={pnlSeries.slice(-12)} height={26} barWidth={6} />
          ) : undefined
        }
      />
      <KPI
        label="现金"
        value={<DimDecimal value={a.cash} currency={a.currency} />}
        hint={`占比 ${((a.cash / a.portfolio_value) * 100).toFixed(2)}%`}
        chart={
          cashSeries.length >= 2 ? (
            <Sparkline values={cashSeries} height={24} tone="flat" />
          ) : undefined
        }
      />
      <KPI
        label="持仓市值"
        value={<DimDecimal value={a.positions_value} currency={a.currency} />}
        hint={`${a.positions_count} 个仓位`}
        chart={
          positionsSeries.length >= 2 ? (
            <Sparkline values={positionsSeries} height={24} />
          ) : undefined
        }
      />
      <KPI
        label="今日信号"
        value={
          totalSig > 0 ? (
            <span className="flex items-baseline gap-1.5">
              <span>{totalSig}</span>
              <span className="text-up text-[12px]">+{todaySignals!.passed}</span>
              <span className="text-down text-[12px]">-{todaySignals!.blocked}</span>
            </span>
          ) : (
            <span className="text-ink-tertiary">—</span>
          )
        }
        hint={
          totalSig > 0
            ? `放行 ${Math.round(upRatio * 100)}% · 拦截 ${Math.round((1 - upRatio) * 100)}%`
            : "尚未扫描"
        }
        chart={
          totalSig > 0 ? <MiniStackedBar upRatio={upRatio} /> : undefined
        }
      />
    </KPIStrip>
  );
}

/** 让小数部分弱化显示，避免主数字过于碎片化 */
function DimDecimal({ value, currency }: { value: number; currency: string }) {
  const formatted = formatAmount(value, currency);
  const dotIdx = formatted.lastIndexOf(".");
  if (dotIdx < 0) return <span>{formatted}</span>;
  return (
    <span>
      {formatted.slice(0, dotIdx)}
      <span className="text-ink-tertiary">{formatted.slice(dotIdx)}</span>
    </span>
  );
}

function KPISkeleton() {
  return (
    <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-px bg-line-subtle border border-line-subtle">
      {Array.from({ length: 5 }).map((_, i) => (
        <div key={i} className="bg-base h-[110px] animate-pulse" />
      ))}
    </div>
  );
}

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex justify-between items-center py-2 text-[11.5px]">
      <dt className="text-ink-tertiary">{label}</dt>
      <dd className="mono text-ink-primary">{value}</dd>
    </div>
  );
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

function PositionsMiniTable({ items }: { items: PositionItem[] }) {
  return (
    <div className="overflow-x-auto overflow-y-auto border-t border-line-subtle max-h-[calc(100vh-720px)] min-h-[260px]">
    <table className="w-full text-[12px] min-w-[640px]">
      <thead className="sticky top-0 z-[1] bg-surface">
        <tr className="border-b border-line-subtle bg-base/40">
          <th className="label-caps text-left py-2 pl-4 font-medium">code</th>
          <th className="label-caps text-left py-2 font-medium">name</th>
          <th className="label-caps text-right py-2 font-medium">qty</th>
          <th className="label-caps text-right py-2 font-medium">cost</th>
          <th className="label-caps text-right py-2 font-medium">mkt val</th>
          <th className="label-caps text-left py-2 pl-4 font-medium">market</th>
          <th className="label-caps text-left py-2 pr-4 font-medium">ccy</th>
        </tr>
      </thead>
      <tbody>
        {items.map((p) => (
          <tr
            key={`${p.market}:${p.code}`}
            className="h-9 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30"
          >
            <td className="mono text-ink-secondary pl-4">
              <StockLink code={p.code} />
            </td>
            <td>
              <StockLink code={p.code} name={p.name} show="name" />
            </td>
            <td className="mono text-right">{p.qty}</td>
            <td className="mono text-right text-ink-secondary">
              {p.cost.toFixed(2)}
            </td>
            <td className="mono text-right">
              {formatAmount(p.market_value, p.currency)}
            </td>
            <td className="mono text-[10px] text-ink-tertiary pl-4">
              {p.market}
            </td>
            <td className="mono text-[10px] text-ink-tertiary pr-4">
              {p.currency}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
    </div>
  );
}
