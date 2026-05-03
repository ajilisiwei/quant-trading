"use client";

import { useState } from "react";
import Link from "next/link";
import { useQueries, useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronRight } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import {
  changeColor,
  formatAmount,
  formatPercent,
  formatRelativeTime,
} from "@/lib/format";
import type {
  AccountDetail,
  AccountSpec,
  EODResult,
  ListResult,
  SignalHistoryRow,
} from "@/lib/types";
import { Frame } from "@/components/domain/Frame";
import { MultiAccountEquityChart } from "@/components/domain/MultiAccountEquityChart";
import { StockLink } from "@/components/domain/StockLink";
import { ResizableSplit } from "@/components/ui/ResizableSplit";
import {
  EmptyState,
  ErrorBanner,
  SectionSkeleton,
} from "@/components/domain/States";
import { cn } from "@/lib/cn";

// ─────────────────────────────────────────────────────────── //
// 策略 → 颜色映射（与 design tokens 协调）
// ─────────────────────────────────────────────────────────── //
const STRATEGY_COLORS: Record<string, string> = {
  sma_cross: "#3B82F6",       // 蓝
  macd: "#F59E0B",            // 橙
  mean_reversion: "#A855F7",  // 紫
  manual: "#10B981",          // 绿
  benchmark: "#9CA3AF",       // 灰（HS300 / 基准）
  hs300: "#9CA3AF",
};

const FALLBACK_COLOR = "#6B7280";

function colorForAccount(spec: AccountSpec): string {
  // 优先按 strategy_id 取色；benchmark 名称兜底
  const sid = (spec.strategy_id || "").toLowerCase();
  if (STRATEGY_COLORS[sid]) return STRATEGY_COLORS[sid];
  const lname = (spec.name || "").toLowerCase();
  if (lname.includes("hs300") || lname.includes("基准") || lname.includes("benchmark")) {
    return STRATEGY_COLORS.benchmark;
  }
  return FALLBACK_COLOR;
}

function isBenchmark(spec: AccountSpec): boolean {
  const sid = (spec.strategy_id || "").toLowerCase();
  if (sid === "benchmark" || sid === "hs300") return true;
  const lname = (spec.name || "").toLowerCase();
  return lname.includes("hs300") || lname.includes("基准");
}

// ─────────────────────────────────────────────────────────── //

export default function DashboardPage() {
  const accounts = useQuery({
    queryKey: ["dashboard", "accounts"],
    queryFn: () =>
      api<ListResult<AccountSpec>>("/api/accounts?include_archived=false"),
    refetchInterval: 60_000,
  });

  const accountIds = (accounts.data?.items ?? []).map((a) => a.id);

  const detailQueries = useQueries({
    queries: accountIds.map((id) => ({
      queryKey: ["dashboard", "account-detail", id],
      queryFn: () => api<AccountDetail>(`/api/accounts/${id}`),
      refetchInterval: 30_000,
      staleTime: 15_000,
    })),
  });

  const details = detailQueries
    .map((q) => q.data)
    .filter((d): d is AccountDetail => d != null);

  const pendingSignals = useQuery({
    queryKey: ["dashboard", "pending-signals"],
    queryFn: () =>
      api<ListResult<SignalHistoryRow>>(
        "/api/signals/pending?type=BUY&limit=200",
      ),
    refetchInterval: 60_000,
  });

  const eodLast = useQuery<EODResult, ApiError>({
    queryKey: ["dashboard", "eod-last"],
    queryFn: () => api<EODResult>("/api/eod/last"),
    retry: false,
    refetchInterval: 120_000,
  });

  const detailsLoading = detailQueries.some((q) => q.isLoading);
  const anyDetailError = detailQueries.find((q) => q.error)?.error;

  return (
    <div className="space-y-5">
      {/* PageHeader */}
      <header className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-2 border-b border-line-subtle pb-3">
        <div>
          <div className="flex items-center gap-2.5 mb-1">
            <h1 className="text-[18px] font-medium tracking-tight">控制台</h1>
            <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
              MULTI · PAPER
            </span>
            {(accounts.isFetching || detailQueries.some((q) => q.isFetching)) && (
              <span className="mono text-[10px] text-accent pulse-soft">
                同步中…
              </span>
            )}
          </div>
          <div className="flex items-center gap-2 mono text-[10.5px] text-ink-tertiary">
            <span>{details.length} 个账户实时联动</span>
            {accounts.dataUpdatedAt > 0 && (
              <>
                <span className="w-1 h-1 rounded-full bg-ink-muted" />
                <span>
                  更新{" "}
                  {formatRelativeTime(new Date(accounts.dataUpdatedAt).toISOString())}
                </span>
              </>
            )}
          </div>
        </div>
      </header>

      {/* 顶部：账户 KPI 卡 */}
      {accounts.isLoading && <KPISkeleton />}
      {accounts.error && <ErrorBanner error={accounts.error} />}
      {anyDetailError && <ErrorBanner error={anyDetailError} />}
      {!accounts.isLoading && details.length === 0 && !accounts.error && (
        <EmptyState
          title="尚无活跃账户"
          description="先到「账户管理」创建账户，控制台会自动展示其净值与持仓"
        />
      )}
      {details.length > 0 && (
        <AccountKPIGrid details={details} loading={detailsLoading} />
      )}

      {/* 中部：净值曲线叠加 */}
      <Frame title="多账户净值" meta="叠加 · 归一化">
        <div className="px-4 pb-4 pt-2 max-h-[480px] overflow-y-auto">
          {accounts.data && accounts.data.items.length > 0 ? (
            <MultiAccountEquityChart
              accounts={accounts.data.items}
              normalized
              limit={365}
            />
          ) : (
            <EmptyState
              title="尚无活跃账户"
              description="先到「账户管理」创建账户，控制台会自动展示其净值曲线"
            />
          )}
        </div>
      </Frame>

      {/* 底部：左 pending、右 EOD（lg+ 可拖动调整宽度，双击 handle 重置） */}
      <ResizableSplit storageKey="dashboard.split.bottom" defaultRatio={50}>
        <Frame
          title="待审核信号"
          meta={`${pendingSignals.data?.total ?? 0} 待审`}
        >
          <div className="pb-0 max-h-[420px] overflow-y-auto">
            {pendingSignals.isLoading && <SectionSkeleton height={120} />}
            {pendingSignals.error && <ErrorBanner error={pendingSignals.error} />}
            {pendingSignals.data && pendingSignals.data.items.length === 0 && (
              <EmptyState
                title="暂无待撮合信号"
                description="今日 BUY 信号都已被审核或拦截"
              />
            )}
            {pendingSignals.data && pendingSignals.data.items.length > 0 && (
              <PendingSignalsTable items={pendingSignals.data.items} />
            )}
          </div>
        </Frame>

        <Frame
          title="最近 EOD"
          meta={
            eodLast.data?.target_date
              ? `${eodLast.data.target_date}`
              : "no log"
          }
        >
          <div className="pb-0 max-h-[420px] overflow-y-auto">
            {eodLast.isLoading && <SectionSkeleton height={120} />}
            {eodLast.error && (
              <EmptyState
                title="尚无 EOD 历史日志"
                description="POST /api/eod/run 跑过一次后这里会显示最近一次摘要"
              />
            )}
            {eodLast.data && <EODSummary data={eodLast.data} />}
          </div>
        </Frame>
      </ResizableSplit>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
function AccountKPIGrid({
  details,
  loading,
}: {
  details: AccountDetail[];
  loading: boolean;
}) {
  const cols = Math.min(details.length, 4);
  return (
    <div
      className={cn(
        "grid gap-px bg-line-subtle border border-line-subtle",
        "grid-cols-1 sm:grid-cols-2",
        cols >= 3 && "lg:grid-cols-3",
        cols >= 4 && "xl:grid-cols-4",
        loading && "opacity-60 pointer-events-none",
      )}
    >
      {details.map((d) => (
        <AccountKPICard key={d.spec.id} detail={d} />
      ))}
    </div>
  );
}

function AccountKPICard({ detail }: { detail: AccountDetail }) {
  const { spec, snapshot, metrics } = detail;
  const color = colorForAccount(spec);
  const cashRatio =
    snapshot.portfolio_value > 0
      ? (snapshot.cash / snapshot.portfolio_value) * 100
      : 0;
  const positionsRatio = Math.max(0, 100 - cashRatio);
  const dailyPnlAmount =
    (snapshot.portfolio_value * snapshot.daily_pnl_pct) / 100;

  return (
    <Link
      href={`/accounts?account_id=${spec.id}`}
      className="px-4 py-4 bg-base flex flex-col gap-3 min-w-0 overflow-hidden hover:bg-elevated/40 transition-colors group"
    >
      {/* 顶部：name + strategy badge */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span
            aria-hidden="true"
            className="w-2 h-2 flex-shrink-0"
            style={{ background: color }}
          />
          <span className="text-[12.5px] font-medium truncate text-ink-primary">
            {spec.name}
          </span>
        </div>
        <span className="mono text-[9.5px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider whitespace-nowrap">
          {spec.strategy_id}
        </span>
      </div>

      {/* 净值 + 累计收益 */}
      <div>
        <div className="mono num-tight text-[20px] sm:text-[22px] leading-none whitespace-nowrap">
          <DimDecimal value={snapshot.portfolio_value} />
        </div>
        <div className="flex items-center gap-2 mt-1.5 text-[11px] mono">
          <span className={cn(changeColor(metrics.total_return_pct))}>
            {formatPercent(metrics.total_return_pct)}
          </span>
          <span className="text-ink-muted">·</span>
          <span className="text-ink-tertiary">累计收益</span>
        </div>
      </div>

      {/* 当日 P&L */}
      <div className="flex items-center justify-between text-[11px] mono">
        <span className="text-ink-tertiary">日盈亏</span>
        <span className={cn(changeColor(dailyPnlAmount))}>
          {formatAmount(dailyPnlAmount, "RMB", { sign: true })}{" "}
          <span className="text-ink-muted">·</span>{" "}
          {formatPercent(snapshot.daily_pnl_pct)}
        </span>
      </div>

      {/* cash ratio mini bar */}
      <div className="space-y-1">
        <div className="flex items-center justify-between text-[10.5px] mono text-ink-tertiary">
          <span>{snapshot.positions_count} 个仓位</span>
          <span>现金 {cashRatio.toFixed(1)}%</span>
        </div>
        <div className="h-1.5 bg-elevated border border-line-subtle relative overflow-hidden">
          <div
            className="absolute inset-y-0 left-0"
            style={{
              width: `${Math.min(positionsRatio, 100)}%`,
              background: color,
              opacity: 0.7,
            }}
          />
        </div>
      </div>

      <div className="text-[10px] mono text-ink-muted group-hover:text-accent transition-colors">
        查看详情 →
      </div>
    </Link>
  );
}

function DimDecimal({ value, currency = "RMB" }: { value: number; currency?: string }) {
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
    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-px bg-line-subtle border border-line-subtle">
      {Array.from({ length: 4 }).map((_, i) => (
        <div key={i} className="bg-base h-[170px] animate-pulse" />
      ))}
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
const PENDING_PAGE_SIZE = 5;

function PendingSignalsTable({ items }: { items: SignalHistoryRow[] }) {
  const [page, setPage] = useState(1);
  const totalPages = Math.max(1, Math.ceil(items.length / PENDING_PAGE_SIZE));
  // 列表更新（如新增 / 刷新）后页码越界 → 钳制
  const safePage = Math.min(page, totalPages);
  const startIdx = (safePage - 1) * PENDING_PAGE_SIZE;
  const pageItems = items.slice(startIdx, startIdx + PENDING_PAGE_SIZE);

  return (
    <div className="border-t border-line-subtle">
      <div className="overflow-x-auto">
        <table className="w-full text-[12px] min-w-[560px]">
          <thead className="bg-base/40">
            <tr className="border-b border-line-subtle">
              <th className="label-caps text-left py-2 pl-4 font-medium">code</th>
              <th className="label-caps text-left py-2 font-medium">name</th>
              <th className="label-caps text-left py-2 font-medium">strategy</th>
              <th className="label-caps text-left py-2 font-medium">side</th>
              <th className="label-caps text-right py-2 pr-4 font-medium">price</th>
            </tr>
          </thead>
          <tbody>
            {pageItems.map((s) => (
              <tr
                key={s.id}
                className="h-9 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30"
              >
                <td className="mono text-ink-secondary pl-4">
                  <StockLink code={s.code} />
                </td>
                <td>
                  <StockLink code={s.code} name={s.name ?? ""} show="name" />
                </td>
                <td className="mono text-[10.5px] text-ink-tertiary">
                  {s.strategy ?? "—"}
                </td>
                <td>
                  <span
                    className={cn(
                      "mono text-[10.5px] px-1.5 h-4 inline-flex items-center border tracking-wider",
                      s.type === "BUY"
                        ? "bg-up/10 border-up/40 text-up"
                        : s.type === "SELL"
                          ? "bg-down/10 border-down/40 text-down"
                          : "bg-elevated border-line-subtle text-ink-secondary",
                    )}
                  >
                    {s.type}
                  </span>
                </td>
                <td className="mono text-right pr-4">
                  {s.price != null ? s.price.toFixed(2) : "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {totalPages > 1 && (
        <div className="flex items-center justify-between gap-2 px-4 h-8 border-t border-line-subtle text-[10.5px] mono text-ink-tertiary">
          <span>
            {startIdx + 1}–{Math.min(startIdx + PENDING_PAGE_SIZE, items.length)} /{" "}
            <span className="text-ink-secondary">{items.length}</span>
          </span>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={safePage <= 1}
              className="px-2 h-5 border border-line-subtle hover:bg-elevated/40 disabled:opacity-40 disabled:hover:bg-transparent"
            >
              ←
            </button>
            <span className="px-1.5 text-ink-secondary">
              {safePage} / {totalPages}
            </span>
            <button
              type="button"
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              disabled={safePage >= totalPages}
              className="px-2 h-5 border border-line-subtle hover:bg-elevated/40 disabled:opacity-40 disabled:hover:bg-transparent"
            >
              →
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
function EODSummary({ data }: { data: EODResult }) {
  const [open, setOpen] = useState(false);
  const breakdown = data.accounts_breakdown ?? {};
  const breakdownEntries = Object.entries(breakdown);

  return (
    <div className="px-4 pb-4 space-y-3">
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        <Stat label="信号合计" value={data.signals_total} />
        <Stat
          label="放行"
          value={data.signals_passed}
          tone={data.signals_passed > 0 ? "up" : undefined}
        />
        <Stat
          label="拦截"
          value={data.signals_blocked}
          tone={data.signals_blocked > 0 ? "down" : undefined}
        />
        <Stat label="已入队" value={data.pending_enqueued} />
      </div>
      <div className="flex items-center justify-between text-[10.5px] mono text-ink-tertiary border-t border-line-subtle pt-2">
        <span>
          push:{" "}
          <span className={data.push_success ? "text-up" : "text-ink-secondary"}>
            {data.push_success ? "ok" : "off"}
          </span>
        </span>
        <span>{data.elapsed_seconds.toFixed(2)}s</span>
        <span>{data.accounts_processed.length} 账户</span>
      </div>

      {breakdownEntries.length > 0 && (
        <div className="border border-line-subtle">
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            className="w-full px-3 h-7 flex items-center gap-1.5 text-left text-[11px] mono text-ink-secondary hover:bg-elevated/40"
          >
            {open ? (
              <ChevronDown className="w-3 h-3" strokeWidth={1.75} />
            ) : (
              <ChevronRight className="w-3 h-3" strokeWidth={1.75} />
            )}
            accounts_breakdown ({breakdownEntries.length})
          </button>
          {open && (
            <div className="border-t border-line-subtle px-3 py-2 max-h-[180px] overflow-y-auto">
              {breakdownEntries.map(([aid, br]) => (
                <BreakdownRow key={aid} accountId={aid} br={br} />
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function Stat({
  label,
  value,
  tone,
}: {
  label: string;
  value: number;
  tone?: "up" | "down";
}) {
  return (
    <div>
      <div className="label-caps mb-0.5">{label}</div>
      <div
        className={cn(
          "mono num-tight text-[18px] leading-none",
          tone === "up" && "text-up",
          tone === "down" && "text-down",
          !tone && "text-ink-primary",
        )}
      >
        {value}
      </div>
    </div>
  );
}

function BreakdownRow({
  accountId,
  br,
}: {
  accountId: string;
  br: Record<string, unknown>;
}) {
  const passed = Number(br.signals_passed ?? 0);
  const blocked = Number(br.signals_blocked ?? 0);
  const enqueued = Number(br.pending_enqueued ?? 0);
  return (
    <div className="flex items-center justify-between gap-3 py-1 text-[11px] mono">
      <span className="text-ink-tertiary">acct #{accountId}</span>
      <span className="flex items-center gap-3 text-ink-secondary">
        <span>
          通过 <span className="text-ink-primary">{passed}</span>
        </span>
        <span>
          拦截 <span className="text-ink-primary">{blocked}</span>
        </span>
        <span>
          入队 <span className="text-ink-primary">{enqueued}</span>
        </span>
      </span>
    </div>
  );
}
