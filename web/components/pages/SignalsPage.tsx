"use client";

import { useEffect, useRef, useState } from "react";
import {
  Pagination,
  type PageSize,
} from "@/components/domain/Pagination";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Play, X } from "lucide-react";
import { api, subscribeSSE } from "@/lib/api";
import { formatAmount, formatRelativeTime } from "@/lib/format";
import { cn } from "@/lib/cn";
import type {
  ListResult,
  ScanResult,
  ScanRunSummary,
  SignalHistoryRow,
} from "@/lib/types";
import { PageHeader } from "@/components/domain/PageHeader";
import { Frame } from "@/components/domain/Frame";
import { Tabs } from "@/components/domain/Tabs";
import { TabPanel } from "@/components/ui/TabPanel";
import { KPI, KPIStrip } from "@/components/domain/KPI";
import { SignalGrid } from "@/components/domain/SignalCard";
import {
  EmptyState,
  ErrorBanner,
  SectionSkeleton,
} from "@/components/domain/States";
import { StockLink } from "@/components/domain/StockLink";

type TabId = "today" | "pending" | "history";

interface ScanProgressState {
  current: number;
  total: number;
  phase: string;
  current_code?: string;
  current_name?: string;
}

export default function SignalsPage() {
  const [tab, setTab] = useState<TabId>("today");
  const queryClient = useQueryClient();

  const today = useQuery({
    queryKey: ["signals", "today"],
    queryFn: () => api<ScanResult>("/api/signals/today"),
  });

  // 异步扫描状态
  const [progress, setProgress] = useState<ScanProgressState | null>(null);
  const [scanError, setScanError] = useState<string | null>(null);
  const closeRef = useRef<(() => void) | null>(null);

  // 卸载时关闭 SSE，避免泄漏
  useEffect(() => () => closeRef.current?.(), []);

  const isScanning = progress !== null;

  const startScan = async () => {
    if (isScanning) return;
    setScanError(null);
    try {
      const { task_id } = await api<{ task_id: string }>(
        "/api/signals/scan/async",
        { method: "POST", body: {} },
      );
      setProgress({ current: 0, total: 0, phase: "starting" });
      closeRef.current?.();
      closeRef.current = subscribeSSE(`/api/signals/scan/${task_id}/events`, {
        onEvent: (ev) => {
          if (ev.type === "progress") {
            setProgress(ev.data as unknown as ScanProgressState);
          } else if (ev.type === "done") {
            setProgress(null);
            queryClient.invalidateQueries({ queryKey: ["signals"] });
          } else if (ev.type === "error") {
            setProgress(null);
            setScanError(String(ev.data?.error ?? "扫描失败"));
          }
        },
        onClose: () => {
          // 已被 done/error 事件清理过，这里兜底
          closeRef.current = null;
        },
      });
    } catch (e) {
      setScanError(e instanceof Error ? e.message : String(e));
    }
  };

  const cancelScan = () => {
    closeRef.current?.();
    closeRef.current = null;
    setProgress(null);
  };

  return (
    <div>
      <PageHeader
        title="信号"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            SCAN
          </span>
        }
        meta={
          <span>
            {today.data?.scan_at
              ? `上次扫描 ${formatRelativeTime(today.data.scan_at)} (${today.data.duration_ms}ms)`
              : "尚未运行扫描"}
          </span>
        }
        actions={
          <div className="flex items-center gap-2">
            {isScanning && (
              <button
                type="button"
                onClick={cancelScan}
                className="h-8 px-2.5 border border-line-subtle hover:border-line text-[11.5px] text-ink-secondary flex items-center gap-1.5"
                aria-label="断开 SSE"
              >
                <X className="w-3.5 h-3.5" strokeWidth={1.5} />
                断开
              </button>
            )}
            <button
              type="button"
              onClick={startScan}
              disabled={isScanning}
              className="h-8 px-3.5 bg-accent hover:bg-accent-hover text-base text-[12.5px] font-medium flex items-center gap-1.5 disabled:opacity-60"
            >
              <Play className="w-3.5 h-3.5" strokeWidth={2} fill="currentColor" />
              {isScanning ? "扫描中…" : "立即扫描"}
            </button>
          </div>
        }
      />

      {/* 进度条（异步扫描期间显示） */}
      {progress && <ScanProgressBar progress={progress} />}
      {scanError && (
        <div className="mt-3 px-3 py-2 bg-down/5 border border-down/30 mono text-[11.5px] text-down">
          ⚠ 扫描失败：{scanError}
        </div>
      )}

      {/* KPI Strip */}
      {today.data && (
        <KPIStrip cols={4}>
          <KPI
            label="今日信号"
            value={String(
              today.data.total ??
                (today.data.passed ?? 0) + (today.data.blocked ?? 0),
            )}
            hint={`耗时 ${today.data.duration_ms}ms`}
          />
          <KPI
            label="放行"
            value={<span className="text-up">{today.data.passed}</span>}
            hint={`已写入 broker 流水`}
          />
          <KPI
            label="拦截"
            value={<span className="text-down">{today.data.blocked}</span>}
            hint="风控规则命中"
          />
          <KPI
            label="上次扫描"
            value={
              today.data.scan_at
                ? formatRelativeTime(today.data.scan_at)
                : "—"
            }
            hint={
              today.data.scan_at
                ? today.data.scan_at.split("T")[1]?.slice(0, 8)
                : "运行 [立即扫描]"
            }
          />
        </KPIStrip>
      )}

      <div className="my-4">
        <Tabs
          active={tab}
          onChange={(id) => setTab(id as TabId)}
          tabs={[
            {
              id: "today",
              label: "今日",
              badge:
                today.data?.total ??
                (today.data?.passed ?? 0) + (today.data?.blocked ?? 0),
            },
            { id: "pending", label: "待审核" },
            { id: "history", label: "历史" },
          ]}
        />
      </div>

      <TabPanel active={tab === "pending"}><PendingTab /></TabPanel>

      <TabPanel active={tab === "today"}>
        <div className="space-y-4">
          <Frame
            title="放行信号"
            meta={`${today.data?.passed ?? 0} 条 · 已成交`}
          >
            {today.isLoading && <SectionSkeleton height={120} />}
            {today.error && <ErrorBanner error={today.error} />}
            {today.data && today.data.items.length === 0 && (
              <EmptyState
                title="无放行信号"
                description={
                  today.data.scan_at
                    ? "上次扫描未触发任何放行信号"
                    : "运行 [立即扫描]"
                }
              />
            )}
            {today.data && today.data.items.length > 0 && (
              <SignalGrid
                items={today.data.items}
                className="overflow-y-auto max-h-[calc(50vh-220px)] min-h-[200px]"
              />
            )}
          </Frame>

          <Frame
            title="拦截信号"
            meta={`${today.data?.blocked ?? 0} 条 · 风控拦截`}
          >
            {today.data && today.data.blocked_items.length === 0 && (
              <EmptyState
                title="无拦截"
                description="风控规则未拦截任何信号"
              />
            )}
            {today.data && today.data.blocked_items.length > 0 && (
              <SignalGrid
                items={today.data.blocked_items}
                blocked
                className="overflow-y-auto max-h-[calc(50vh-220px)] min-h-[200px]"
              />
            )}
          </Frame>
        </div>
      </TabPanel>

      <TabPanel active={tab === "history"}><HistoryTab /></TabPanel>
    </div>
  );
}

function ScanProgressBar({ progress }: { progress: ScanProgressState }) {
  const pct =
    progress.total > 0
      ? Math.min(100, Math.round((progress.current / progress.total) * 100))
      : 0;
  return (
    <div className="mt-3 border border-line-subtle bg-surface px-3 py-2.5">
      <div className="flex items-center justify-between mono text-[11px] mb-1.5">
        <span className="text-ink-secondary">
          <span className="text-accent">●</span>{" "}
          {progress.phase === "scanning"
            ? `扫描中 · ${progress.current_code ?? ""}${progress.current_name ? ` ${progress.current_name}` : ""}`
            : progress.phase === "filtering"
              ? "风控过滤中…"
              : progress.phase === "init"
                ? "初始化…"
                : progress.phase}
        </span>
        <span className="text-ink-tertiary">
          {progress.current} / {progress.total} · {pct}%
        </span>
      </div>
      <div className="h-1.5 bg-line-subtle">
        <div
          className="h-full bg-accent transition-all duration-200 ease-out"
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

type HistoryFilter = "all" | "passed" | "blocked";

function HistoryTab() {
  const [filter, setFilter] = useState<HistoryFilter>("all");
  const [page, setPage] = useState(0);
  const [size, setSize] = useState<PageSize>(20);
  const blockedParam =
    filter === "passed" ? false : filter === "blocked" ? true : undefined;

  // filter 变化时回第 0 页
  useEffect(() => {
    setPage(0);
  }, [filter]);

  const list = useQuery({
    queryKey: ["signals", "history", filter, page, size],
    queryFn: () => {
      const qs = new URLSearchParams({
        limit: String(size),
        offset: String(page * size),
      });
      if (blockedParam !== undefined) qs.set("blocked", String(blockedParam));
      return api<ListResult<SignalHistoryRow>>(
        `/api/signals/history?${qs.toString()}`,
      );
    },
    placeholderData: (prev) => prev,
  });

  const runs = useQuery({
    queryKey: ["signals", "runs"],
    queryFn: () => api<ListResult<ScanRunSummary>>("/api/signals/runs?limit=20"),
  });

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      <div className="lg:col-span-8 min-w-0">
        <Frame
          title="信号历史"
          meta={`${list.data?.total ?? 0} 条`}
        >
          <div className="px-3 pb-2 flex items-center gap-1.5 border-b border-line-subtle">
            {(["all", "passed", "blocked"] as HistoryFilter[]).map((f) => (
              <button
                key={f}
                type="button"
                onClick={() => setFilter(f)}
                className={cn(
                  "h-6 px-2 text-[11px] mono tracking-wider uppercase border",
                  filter === f
                    ? "border-accent text-accent bg-accent/[0.08]"
                    : "border-line-subtle text-ink-tertiary hover:text-ink-secondary hover:border-line",
                )}
              >
                {f}
              </button>
            ))}
            <span className="ml-auto mono text-[10.5px] text-ink-tertiary">
              SQLite · data/signals.db
            </span>
          </div>
          {list.isLoading && <SectionSkeleton height={160} />}
          {list.error && <ErrorBanner error={list.error} />}
          {list.data && list.data.items.length === 0 && (
            <EmptyState
              title="无历史信号"
              description="尚未运行过扫描；点 [立即扫描] 触发一次"
            />
          )}
          {list.data && list.data.items.length > 0 && (
            <>
              <HistoryTable rows={list.data.items} />
              <div className="px-3">
                <Pagination
                  pageIndex={page}
                  pageSize={size}
                  total={list.data.total}
                  totalPages={Math.max(1, Math.ceil(list.data.total / size))}
                  isFetching={list.isFetching}
                  onPageChange={setPage}
                  onPageSizeChange={(s) => {
                    setSize(s);
                    setPage(0);
                  }}
                />
              </div>
            </>
          )}
        </Frame>
      </div>

      <div className="lg:col-span-4 min-w-0">
        <Frame title="最近扫描" meta={`${runs.data?.items.length ?? 0} 次`}>
          {runs.isLoading && <SectionSkeleton height={120} />}
          {runs.error && <ErrorBanner error={runs.error} />}
          {runs.data && runs.data.items.length === 0 && (
            <EmptyState title="尚无扫描历史" />
          )}
          {runs.data && runs.data.items.length > 0 && (
            <ul className="px-3 pb-3 divide-y divide-line-subtle overflow-y-auto max-h-[calc(100vh-340px)] min-h-[260px]">
              {runs.data.items.map((r) => (
                <li
                  key={r.run_id}
                  className="py-2 flex items-center justify-between text-[11.5px]"
                >
                  <span className="mono text-ink-tertiary">
                    {r.run_at.replace("T", " ")}
                  </span>
                  <span className="flex items-center gap-1.5">
                    <span className="mono text-up">{r.passed}</span>
                    <span className="text-ink-muted">/</span>
                    <span className="mono text-down">{r.blocked}</span>
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Frame>
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// Pending review (P1-12)
// ─────────────────────────────────────────────────────────── //
function PendingTab() {
  const queryClient = useQueryClient();
  const [page, setPage] = useState(0);
  const [size, setSize] = useState<PageSize>(20);
  const list = useQuery({
    queryKey: ["signals", "pending", page, size],
    queryFn: () =>
      api<{ items: SignalHistoryRow[]; total: number }>(
        `/api/signals/pending?limit=${size}&offset=${page * size}&type=BUY`,
      ),
    refetchInterval: 30_000,
    placeholderData: (prev) => prev,
  });

  const decide = useMutation({
    mutationFn: (body: {
      id: number;
      decision: "approve" | "reject";
      note?: string;
    }) =>
      api<SignalHistoryRow>(`/api/signals/${body.id}/decide`, {
        method: "POST",
        body: { decision: body.decision, note: body.note ?? "" },
      }),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ["signals", "pending"] }),
  });

  return (
    <Frame
      title="待审核"
      meta={`${list.data?.total ?? 0} 条 · 待人工确认`}
    >
      {list.isLoading && <SectionSkeleton height={200} />}
      {list.error && <ErrorBanner error={list.error} />}
      {list.data && list.data.items.length === 0 && (
        <EmptyState
          title="没有待审核的信号"
          description="放行的 BUY 信号会在这里等待人工 approve / reject"
        />
      )}
      {list.data && list.data.items.length > 0 && (
        <>
        <div className="overflow-x-auto overflow-y-auto border-t border-line-subtle max-h-[calc(100vh-480px)] min-h-[300px]">
          <table className="w-full text-[11.5px] min-w-[820px]">
            <thead className="sticky top-0 z-[1] bg-surface">
              <tr className="border-b border-line-subtle bg-base/40">
                <th className="label-caps text-left py-2 pl-3 font-medium">
                  run_at
                </th>
                <th className="label-caps text-left py-2 font-medium">
                  code
                </th>
                <th className="label-caps text-left py-2 font-medium">
                  name
                </th>
                <th className="label-caps text-right py-2 font-medium">
                  price
                </th>
                <th className="label-caps text-right py-2 font-medium">
                  SL/TP
                </th>
                <th className="label-caps text-left py-2 font-medium">
                  strategy
                </th>
                <th className="label-caps text-left py-2 font-medium">
                  reason
                </th>
                <th className="label-caps text-right py-2 pr-3 font-medium">
                  操作
                </th>
              </tr>
            </thead>
            <tbody>
              {list.data.items.map((r) => (
                <tr
                  key={r.id}
                  className="h-9 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30"
                >
                  <td className="mono text-ink-tertiary pl-3">
                    {r.run_at.replace("T", " ")}
                  </td>
                  <td className="mono text-ink-secondary">
                    <StockLink
                      code={r.code}
                      highlightDate={r.run_at?.slice(0, 10)}
                      highlightLabel={r.type}
                    />
                  </td>
                  <td className="truncate max-w-[120px]">
                    {r.name ? (
                      <StockLink
                        code={r.code}
                        name={r.name}
                        show="name"
                        highlightDate={r.run_at?.slice(0, 10)}
                        highlightLabel={r.type}
                      />
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className="mono text-right">
                    {r.price === null || r.price === undefined
                      ? "—"
                      : r.price.toFixed(2)}
                  </td>
                  <td className="mono text-right text-[10.5px] whitespace-nowrap">
                    {r.stop_loss != null || r.take_profit != null ? (
                      <>
                        <span className="text-down">
                          {r.stop_loss != null
                            ? r.stop_loss.toFixed(2)
                            : "—"}
                        </span>
                        <span className="text-ink-tertiary mx-0.5">/</span>
                        <span className="text-up">
                          {r.take_profit != null
                            ? r.take_profit.toFixed(2)
                            : "—"}
                        </span>
                      </>
                    ) : (
                      <span className="text-ink-muted">—</span>
                    )}
                  </td>
                  <td className="mono text-ink-tertiary truncate max-w-[120px]">
                    {r.strategy ?? "—"}
                  </td>
                  <td className="text-ink-secondary truncate max-w-[180px]">
                    {r.reason ?? "—"}
                  </td>
                  <td className="text-right pr-3 whitespace-nowrap">
                    <button
                      type="button"
                      onClick={() =>
                        decide.mutate({ id: r.id, decision: "approve" })
                      }
                      disabled={decide.isPending}
                      className="h-6 px-2 mono text-[10.5px] border border-up/40 text-up hover:bg-up/10 disabled:opacity-50 mr-1"
                    >
                      approve
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        decide.mutate({ id: r.id, decision: "reject" })
                      }
                      disabled={decide.isPending}
                      className="h-6 px-2 mono text-[10.5px] border border-down/40 text-down hover:bg-down/10 disabled:opacity-50"
                    >
                      reject
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="px-3">
          <Pagination
            pageIndex={page}
            pageSize={size}
            total={list.data.total}
            totalPages={Math.max(1, Math.ceil(list.data.total / size))}
            isFetching={list.isFetching}
            onPageChange={setPage}
            onPageSizeChange={(s) => {
              setSize(s);
              setPage(0);
            }}
          />
        </div>
        </>
      )}
    </Frame>
  );
}

function HistoryTable({ rows }: { rows: SignalHistoryRow[] }) {
  return (
    <div className="overflow-x-auto overflow-y-auto border-t border-line-subtle max-h-[calc(100vh-420px)] min-h-[300px]">
      <table className="w-full text-[11.5px] min-w-[880px]">
        <thead className="sticky top-0 z-[1] bg-surface">
          <tr className="border-b border-line-subtle bg-base/40">
            <th className="label-caps text-left py-2 pl-3 font-medium">
              run_at
            </th>
            <th className="label-caps text-left py-2 font-medium">type</th>
            <th className="label-caps text-left py-2 font-medium">code</th>
            <th className="label-caps text-left py-2 font-medium">name</th>
            <th className="label-caps text-right py-2 font-medium">price</th>
            <th className="label-caps text-right py-2 font-medium">SL/TP</th>
            <th className="label-caps text-left py-2 font-medium">strategy</th>
            <th className="label-caps text-left py-2 pr-3 font-medium">
              reason
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr
              key={r.id}
              className={cn(
                "h-7 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30",
                r.blocked && "hatch",
              )}
            >
              <td className="mono text-ink-tertiary pl-3">
                {r.run_at.replace("T", " ")}
              </td>
              <td>
                <span
                  className={cn(
                    "mono text-[10px] font-medium px-1.5 h-4 inline-flex items-center tracking-wider",
                    r.blocked
                      ? "border border-down/40 text-down bg-base"
                      : r.type === "BUY"
                        ? "bg-up/15 text-up"
                        : r.type === "SELL"
                          ? "bg-down/15 text-down"
                          : "bg-elevated text-ink-secondary",
                  )}
                >
                  {r.blocked ? `BLK·${r.type}` : r.type}
                </span>
              </td>
              <td className="mono text-ink-secondary">
                <StockLink
                  code={r.code}
                  highlightDate={r.run_at?.slice(0, 10)}
                  highlightLabel={r.type}
                />
              </td>
              <td className="truncate max-w-[120px]">
                {r.name ? (
                  <StockLink
                    code={r.code}
                    name={r.name}
                    show="name"
                    highlightDate={r.run_at?.slice(0, 10)}
                    highlightLabel={r.type}
                  />
                ) : (
                  "—"
                )}
              </td>
              <td className="mono text-right">
                {r.price === null || r.price === undefined
                  ? "—"
                  : formatAmount(r.price, "RMB")}
              </td>
              <td className="mono text-right text-[10.5px] whitespace-nowrap">
                {r.stop_loss != null || r.take_profit != null ? (
                  <>
                    <span className="text-down">
                      {r.stop_loss != null ? r.stop_loss.toFixed(2) : "—"}
                    </span>
                    <span className="text-ink-tertiary mx-0.5">/</span>
                    <span className="text-up">
                      {r.take_profit != null ? r.take_profit.toFixed(2) : "—"}
                    </span>
                  </>
                ) : (
                  <span className="text-ink-muted">—</span>
                )}
              </td>
              <td className="mono text-ink-tertiary truncate max-w-[120px]">
                {r.strategy ?? "—"}
              </td>
              <td className="text-ink-secondary truncate pr-3">
                {r.blocked
                  ? `${r.risk_rule ?? "RISK"} · ${r.risk_reason ?? ""}`
                  : (r.reason ?? "—")}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

