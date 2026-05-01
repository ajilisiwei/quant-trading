"use client";

import { useQuery } from "@tanstack/react-query";
import { api, ApiError } from "@/lib/api";
import {
  formatAmount,
  formatPercent,
  formatChangeArrow,
  changeColor,
  formatQuantity,
  formatTimestamp,
} from "@/lib/format";
import { cn } from "@/lib/cn";
import type {
  AccountSummary,
  ListResult,
  PositionItem,
  TradeItem,
} from "@/lib/types";

export default function AccountPage() {
  const account = useQuery({
    queryKey: ["account"],
    queryFn: () => api<AccountSummary>("/api/account"),
  });

  const positions = useQuery({
    queryKey: ["account", "positions"],
    queryFn: () => api<ListResult<PositionItem>>("/api/account/positions"),
  });

  const trades = useQuery({
    queryKey: ["account", "trades"],
    queryFn: () =>
      api<ListResult<TradeItem>>("/api/account/trades?limit=20"),
  });

  return (
    <div>
      {/* PageHeader */}
      <header className="border-b border-line-subtle pb-3 mb-5">
        <div className="flex items-center gap-2 mb-1">
          <h1 className="text-[18px] font-medium tracking-tight">PAPER 账户</h1>
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            SQLite
          </span>
        </div>
        <p className="text-[11.5px] mono text-ink-tertiary">
          GET /api/account · /positions · /trades · 端到端验证页
        </p>
      </header>

      {/* Account Summary */}
      <section className="mb-5">
        <SectionHeader title="账户综合" loading={account.isFetching} />
        {account.isLoading && <SkeletonRow height={120} />}
        {account.error && <ErrorBanner error={account.error} />}
        {account.data && <AccountSummaryCard data={account.data} />}
      </section>

      {/* Positions */}
      <section className="mb-5">
        <SectionHeader
          title="持仓"
          count={positions.data?.total}
          loading={positions.isFetching}
        />
        {positions.isLoading && <SkeletonRow height={80} />}
        {positions.error && <ErrorBanner error={positions.error} />}
        {positions.data && (
          <PositionsTable items={positions.data.items} />
        )}
      </section>

      {/* Recent Trades */}
      <section className="mb-5">
        <SectionHeader
          title="近期成交"
          count={trades.data?.total}
          loading={trades.isFetching}
        />
        {trades.isLoading && <SkeletonRow height={80} />}
        {trades.error && <ErrorBanner error={trades.error} />}
        {trades.data && <TradesTable items={trades.data.items} />}
      </section>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// Components
// ─────────────────────────────────────────────────────────── //
function SectionHeader({
  title,
  count,
  loading,
}: {
  title: string;
  count?: number;
  loading?: boolean;
}) {
  return (
    <div className="flex items-center gap-2 mb-2">
      <span className="label-caps">{title}</span>
      {count !== undefined && (
        <span className="mono text-[10px] text-ink-tertiary">
          {count} rows
        </span>
      )}
      {loading && (
        <span className="mono text-[10px] text-accent pulse-soft">
          syncing…
        </span>
      )}
    </div>
  );
}

function SkeletonRow({ height }: { height: number }) {
  return (
    <div
      className="bg-surface border border-line-subtle animate-pulse"
      style={{ height }}
    />
  );
}

function ErrorBanner({ error }: { error: unknown }) {
  const e = error as ApiError;
  return (
    <div className="bg-down/5 border border-down/30 px-4 py-3">
      <div className="text-[12px] mono text-down mb-1">
        ⚠ {e.code ?? "ERROR"}
      </div>
      <div className="text-[12px] text-ink-secondary">{e.message ?? String(error)}</div>
      {e.requestId && (
        <div className="mono text-[10px] text-ink-tertiary mt-1.5">
          request_id={e.requestId}
        </div>
      )}
    </div>
  );
}

function AccountSummaryCard({ data }: { data: AccountSummary }) {
  const pnlColor = changeColor(data.daily_pnl_pct);
  const pnlArrow = formatChangeArrow(data.daily_pnl_pct);
  return (
    <div className="bg-surface border border-line-subtle">
      <div className="grid grid-cols-4">
        <Cell label="净值">
          <div className="mono num-tight text-[28px] leading-none">
            {formatAmount(data.portfolio_value, data.currency)}
          </div>
          <div className={cn("mt-2 text-[11.5px] mono", pnlColor)}>
            {pnlArrow}{" "}
            {formatPercent(data.daily_pnl_pct, { sign: false })} ·{" "}
            {formatAmount(data.daily_pnl, data.currency, { sign: true })}
          </div>
        </Cell>
        <Cell label="现金" border>
          <div className="mono num-tight text-[20px] leading-none">
            {formatAmount(data.cash, data.currency)}
          </div>
          <div className="mt-2 text-[10.5px] mono text-ink-tertiary">
            占比{" "}
            {((data.cash / data.portfolio_value) * 100).toFixed(2)}%
          </div>
        </Cell>
        <Cell label="持仓市值" border>
          <div className="mono num-tight text-[20px] leading-none">
            {formatAmount(data.positions_value, data.currency)}
          </div>
          <div className="mt-2 text-[10.5px] mono text-ink-tertiary">
            {data.positions_count} 个仓位
          </div>
        </Cell>
        <Cell label="初始资金" border>
          <div className="mono num-tight text-[20px] leading-none">
            {formatAmount(data.initial_cash, data.currency)}
          </div>
          <div className="mt-2 text-[10.5px] mono text-ink-tertiary">
            {data.type.toUpperCase()} · {data.currency}
          </div>
        </Cell>
      </div>
    </div>
  );
}

function Cell({
  label,
  children,
  border,
}: {
  label: string;
  children: React.ReactNode;
  border?: boolean;
}) {
  return (
    <div
      className={cn("px-5 py-4", border && "border-l border-line-subtle")}
    >
      <div className="label-caps mb-2">{label}</div>
      {children}
    </div>
  );
}

function PositionsTable({ items }: { items: PositionItem[] }) {
  if (items.length === 0) {
    return (
      <div className="bg-surface border border-line-subtle p-8 text-center">
        <div className="text-[12px] text-ink-tertiary">PAPER 账户当前空仓</div>
      </div>
    );
  }
  return (
    <table className="w-full text-[12px] bg-surface border border-line-subtle">
      <thead>
        <tr className="border-b border-line-subtle bg-base/40">
          <th className="label-caps text-left py-2 pl-4 font-medium">code</th>
          <th className="label-caps text-left py-2 font-medium">name</th>
          <th className="label-caps text-right py-2 font-medium">qty</th>
          <th className="label-caps text-right py-2 font-medium">cost</th>
          <th className="label-caps text-right py-2 font-medium">mkt val</th>
          <th className="label-caps text-left py-2 font-medium">market</th>
          <th className="label-caps text-left py-2 pr-4 font-medium">ccy</th>
        </tr>
      </thead>
      <tbody>
        {items.map((p) => (
          <tr
            key={`${p.market}:${p.code}`}
            className="h-9 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30"
          >
            <td className="mono text-ink-secondary pl-4">{p.code}</td>
            <td>{p.name}</td>
            <td className="mono text-right">
              {formatQuantity(p.qty, p.market)}
            </td>
            <td className="mono text-right text-ink-secondary">
              {p.cost.toFixed(2)}
            </td>
            <td className="mono text-right">
              {formatAmount(p.market_value, p.currency)}
            </td>
            <td className="mono text-[10px] text-ink-tertiary">{p.market}</td>
            <td className="mono text-[10px] text-ink-tertiary pr-4">
              {p.currency}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function TradesTable({ items }: { items: TradeItem[] }) {
  if (items.length === 0) {
    return (
      <div className="bg-surface border border-line-subtle p-8 text-center">
        <div className="text-[12px] text-ink-tertiary">无成交记录</div>
      </div>
    );
  }
  return (
    <table className="w-full text-[12px] bg-surface border border-line-subtle">
      <thead>
        <tr className="border-b border-line-subtle bg-base/40">
          <th className="label-caps text-left py-2 pl-4 font-medium">#</th>
          <th className="label-caps text-left py-2 font-medium">时间</th>
          <th className="label-caps text-left py-2 font-medium">side</th>
          <th className="label-caps text-left py-2 font-medium">code</th>
          <th className="label-caps text-right py-2 font-medium">price</th>
          <th className="label-caps text-right py-2 font-medium">qty</th>
          <th className="label-caps text-right py-2 font-medium">cash Δ</th>
          <th className="label-caps text-left py-2 pr-4 font-medium">note</th>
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
              <span className="text-ink-tertiary">{t.code}</span>
              <span className="ml-1.5">{t.name}</span>
            </td>
            <td className="mono text-right">{t.price.toFixed(2)}</td>
            <td className="mono text-right">
              {formatQuantity(t.qty, t.market)}
            </td>
            <td
              className={cn(
                "mono text-right",
                t.cash_delta >= 0 ? "text-up" : "text-down",
              )}
            >
              {formatAmount(t.cash_delta, t.currency, { sign: true })}
            </td>
            <td className="mono text-[10px] text-ink-tertiary pr-4 truncate max-w-[180px]">
              {t.note || "—"}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
