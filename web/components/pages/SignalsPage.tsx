"use client";

import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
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
  IntradayScanResult,
  IntradaySignalRow,
  ListResult,
  ScanResult,
  ScanRunSummary,
  SignalHistoryRow,
} from "@/lib/types";
import { PageHeader } from "@/components/domain/PageHeader";
import { Frame } from "@/components/domain/Frame";
import { Tabs } from "@/components/domain/Tabs";
import { TabPanel } from "@/components/ui/TabPanel";
import { Button } from "@/components/ui/Button";
import {
  ResizableTable,
  type ResizableColumn,
} from "@/components/ui/ResizableTable";
import { KPI, KPIStrip } from "@/components/domain/KPI";
import { SignalGrid } from "@/components/domain/SignalCard";
import {
  EmptyState,
  ErrorBanner,
  SectionSkeleton,
} from "@/components/domain/States";
import { StockLink } from "@/components/domain/StockLink";
import { SubscriptionsTab } from "@/components/domain/SubscriptionsTab";

type TabId = "today" | "pending" | "history" | "intraday" | "subscriptions";

interface ScanProgressState {
  current: number;
  total: number;
  phase: string;
  current_code?: string;
  current_name?: string;
}

interface ClockState {
  mode: "wall" | "virtual";
  today: string;
  is_virtual: boolean;
}

interface DataHealthItem {
  code: string;
  name?: string;
  last_date: string | null;
  stale: boolean;
  days_behind: number | null;
}

interface DataHealthResp {
  items: DataHealthItem[];
  total: number;
}

function _diffDays(a: string, b: string): number {
  const da = new Date(a);
  const db = new Date(b);
  return Math.round((da.getTime() - db.getTime()) / 86_400_000);
}

const VALID_TABS: readonly TabId[] = [
  "today",
  "pending",
  "history",
  "intraday",
  "subscriptions",
] as const;

export default function SignalsPage() {
  const searchParams = useSearchParams();
  const initialTab = (() => {
    const t = searchParams?.get("tab") as TabId | null;
    return t && VALID_TABS.includes(t) ? t : "today";
  })();
  const [tab, setTab] = useState<TabId>(initialTab);
  const queryClient = useQueryClient();

  // URL ?tab=xxx 变化时同步内部 tab（来自通知中心 / 直链等）
  useEffect(() => {
    const t = searchParams?.get("tab") as TabId | null;
    if (t && VALID_TABS.includes(t) && t !== tab) {
      setTab(t);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  const today = useQuery({
    queryKey: ["signals", "today"],
    queryFn: () => api<ScanResult>("/api/signals/today"),
  });

  // Sprint 16 — 盘中信号（10s 自动刷新；只在盘中 tab 激活时频繁刷）
  const intraday = useQuery({
    queryKey: ["signals", "intraday", "today"],
    queryFn: () => api<IntradayScanResult>("/api/signals/intraday/today"),
    refetchInterval: tab === "intraday" ? 10_000 : 60_000,
    staleTime: 5_000,
  });

  // 虚拟时钟 / 数据缓存最后日期 —— 用于扫描页 banner 提示数据滞后
  const clockState = useQuery({
    queryKey: ["system", "clock"],
    queryFn: () => api<ClockState>("/api/system/clock"),
    refetchInterval: 30_000,
    staleTime: 10_000,
  });
  const dataHealth = useQuery({
    queryKey: ["data", "health"],
    queryFn: () => api<DataHealthResp>("/api/data/health"),
    refetchInterval: 60_000,
    staleTime: 30_000,
  });

  // 计算"缓存最后一根 K 线日期"
  const latestBar = (dataHealth.data?.items ?? [])
    .map((it) => it.last_date)
    .filter((d): d is string => !!d)
    .sort()
    .pop() ?? null;
  const virtualToday = clockState.data?.is_virtual
    ? clockState.data.today
    : null;
  const lagDays =
    virtualToday && latestBar ? _diffDays(virtualToday, latestBar) : 0;
  const dataLagWarning = virtualToday && latestBar && lagDays > 0;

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
            <Button
              variant="primary"
              leftIcon={<Play strokeWidth={2} fill="currentColor" />}
              onClick={startScan}
              disabled={isScanning}
            >
              {isScanning ? "扫描中…" : "立即扫描"}
            </Button>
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

      {/* 虚拟时钟 + 数据滞后 提示 */}
      {dataLagWarning && (
        <div className="mt-3 px-3 py-2 bg-warn/10 border border-warn/40 mono text-[11px] text-warn leading-relaxed">
          <span className="font-medium">⚠ 数据滞后：</span>
          缓存最后一根 K 线 <span className="text-ink-primary">{latestBar}</span>，
          距虚拟今天 <span className="text-ink-primary">{virtualToday}</span>{" "}
          滞后 <span className="text-ink-primary">{lagDays}</span> 天。
          扫描结果会基于 <span className="text-ink-primary">{latestBar}</span>{" "}
          那根 bar 触发，信号 date 字段也是这一天 —— 这是正常行为（节假日 /
          休市无新 K 线）。要看其它日期的信号，把虚拟时钟切到该日期即可。
        </div>
      )}

      {/* KPI Strip */}
      {today.data && (
        <KPIStrip cols={5}>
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
            label="盘中信号"
            value={
              <span className="text-accent">{intraday.data?.total ?? 0}</span>
            }
            hint={
              intraday.data?.scan_at
                ? `最近 ${formatRelativeTime(intraday.data.scan_at)}`
                : "未运行"
            }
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
            {
              id: "intraday",
              label: "盘中",
              badge: intraday.data?.total ?? 0,
            },
            { id: "subscriptions", label: "订阅配置" },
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

      <TabPanel active={tab === "intraday"}>
        <IntradayTab
          data={intraday.data}
          isLoading={intraday.isLoading}
          error={intraday.error}
        />
      </TabPanel>

      <TabPanel active={tab === "subscriptions"}>
        <SubscriptionsTab />
      </TabPanel>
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
            {(
              [
                { id: "all", label: "全部" },
                { id: "passed", label: "已放行" },
                { id: "blocked", label: "已拦截" },
              ] as { id: HistoryFilter; label: string }[]
            ).map((f) => (
              <button
                key={f.id}
                type="button"
                onClick={() => setFilter(f.id)}
                className={cn(
                  "h-6 px-2 text-[11px] border",
                  filter === f.id
                    ? "border-accent text-accent bg-accent/[0.08]"
                    : "border-line-subtle text-ink-tertiary hover:text-ink-secondary hover:border-line",
                )}
              >
                {f.label}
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
type DecideMutation = ReturnType<typeof useMutation<
  SignalHistoryRow,
  Error,
  { id: number; decision: "approve" | "reject"; note?: string }
>>;

function pendingCols(decide: DecideMutation): ResizableColumn<SignalHistoryRow>[] {
  return [
    {
      key: "run_at",
      header: "扫描时间",
      width: 150,
      cell: (r) => (
        <span className="mono text-ink-tertiary">
          {r.run_at.replace("T", " ")}
        </span>
      ),
    },
    {
      key: "code",
      header: "代码",
      width: 90,
      cell: (r) => (
        <StockLink
          code={r.code}
          highlightDate={r.run_at?.slice(0, 10)}
          highlightLabel={r.type}
        />
      ),
    },
    {
      key: "name",
      header: "名称",
      width: 130,
      cell: (r) =>
        r.name ? (
          <StockLink
            code={r.code}
            name={r.name}
            show="name"
            highlightDate={r.run_at?.slice(0, 10)}
            highlightLabel={r.type}
          />
        ) : (
          <span className="text-ink-tertiary">—</span>
        ),
    },
    {
      key: "price",
      header: "价格",
      width: 90,
      align: "right",
      cell: (r) => (
        <span className="mono">
          {r.price == null ? "—" : r.price.toFixed(2)}
        </span>
      ),
    },
    {
      key: "sltp",
      header: "SL/TP",
      width: 110,
      align: "right",
      cell: (r) =>
        r.stop_loss != null || r.take_profit != null ? (
          <span className="mono text-[10.5px] whitespace-nowrap">
            <span className="text-down">
              {r.stop_loss != null ? r.stop_loss.toFixed(2) : "—"}
            </span>
            <span className="text-ink-tertiary mx-0.5">/</span>
            <span className="text-up">
              {r.take_profit != null ? r.take_profit.toFixed(2) : "—"}
            </span>
          </span>
        ) : (
          <span className="text-ink-muted">—</span>
        ),
    },
    {
      key: "strategy",
      header: "策略",
      width: 130,
      cell: (r) => (
        <span className="mono text-ink-tertiary truncate">
          {r.strategy ?? "—"}
        </span>
      ),
    },
    {
      key: "reason",
      header: "理由",
      width: 180,
      cell: (r) => (
        <span className="text-ink-secondary truncate">
          {r.reason ?? "—"}
        </span>
      ),
    },
    {
      key: "actions",
      header: "操作",
      width: 130,
      align: "right",
      cell: (r) => (
        <div className="inline-flex items-center gap-1 justify-end whitespace-nowrap">
          <button
            type="button"
            onClick={() => decide.mutate({ id: r.id, decision: "approve" })}
            disabled={decide.isPending}
            className="h-6 px-2 text-[11px] border border-up/40 text-up hover:bg-up/10 disabled:opacity-50"
          >
            放行
          </button>
          <button
            type="button"
            onClick={() => decide.mutate({ id: r.id, decision: "reject" })}
            disabled={decide.isPending}
            className="h-6 px-2 text-[11px] border border-down/40 text-down hover:bg-down/10 disabled:opacity-50"
          >
            拦截
          </button>
        </div>
      ),
    },
  ];
}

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
          description="放行的 BUY 信号会在这里等待人工放行 / 拦截"
        />
      )}
      {list.data && list.data.items.length > 0 && (
        <>
        <div className="overflow-y-auto border-t border-line-subtle max-h-[calc(100vh-480px)] min-h-[300px]">
          <ResizableTable
            storageKey="signals.pending"
            columns={pendingCols(decide)}
            rows={list.data.items}
            rowKey={(r) => r.id}
          />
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
  const cols: ResizableColumn<SignalHistoryRow>[] = [
    {
      key: "run_at",
      header: "扫描时间",
      width: 150,
      cell: (r) => (
        <span className="mono text-ink-tertiary">
          {r.run_at.replace("T", " ")}
        </span>
      ),
    },
    {
      key: "type",
      header: "方向",
      width: 90,
      cell: (r) => (
        <span
          className={cn(
            "mono text-[10px] px-1.5 h-4 inline-flex items-center tracking-wider",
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
      ),
    },
    {
      key: "code",
      header: "代码",
      width: 90,
      cell: (r) => (
        <StockLink
          code={r.code}
          highlightDate={r.run_at?.slice(0, 10)}
          highlightLabel={r.type}
        />
      ),
    },
    {
      key: "name",
      header: "名称",
      width: 130,
      cell: (r) =>
        r.name ? (
          <StockLink
            code={r.code}
            name={r.name}
            show="name"
            highlightDate={r.run_at?.slice(0, 10)}
            highlightLabel={r.type}
          />
        ) : (
          <span className="text-ink-tertiary">—</span>
        ),
    },
    {
      key: "price",
      header: "价格",
      width: 90,
      align: "right",
      cell: (r) => (
        <span className="mono">
          {r.price == null ? "—" : formatAmount(r.price, "RMB")}
        </span>
      ),
    },
    {
      key: "sltp",
      header: "SL/TP",
      width: 110,
      align: "right",
      cell: (r) =>
        r.stop_loss != null || r.take_profit != null ? (
          <span className="mono text-[10.5px] whitespace-nowrap">
            <span className="text-down">
              {r.stop_loss != null ? r.stop_loss.toFixed(2) : "—"}
            </span>
            <span className="text-ink-tertiary mx-0.5">/</span>
            <span className="text-up">
              {r.take_profit != null ? r.take_profit.toFixed(2) : "—"}
            </span>
          </span>
        ) : (
          <span className="text-ink-muted">—</span>
        ),
    },
    {
      key: "strategy",
      header: "策略",
      width: 130,
      cell: (r) => (
        <span className="mono text-ink-tertiary truncate">
          {r.strategy ?? "—"}
        </span>
      ),
    },
    {
      key: "reason",
      header: "理由",
      width: 220,
      cell: (r) => (
        <span className="text-ink-secondary truncate">
          {r.blocked
            ? `${r.risk_rule ?? "RISK"} · ${r.risk_reason ?? ""}`
            : (r.reason ?? "—")}
        </span>
      ),
    },
  ];
  return (
    <div className="overflow-y-auto border-t border-line-subtle max-h-[calc(100vh-420px)] min-h-[300px]">
      <ResizableTable
        storageKey="signals.history"
        columns={cols}
        rows={rows}
        rowKey={(r) => r.id}
        rowHeightPx={28}
        rowClassName={(r) => (r.blocked ? "hatch" : undefined)}
      />
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// Sprint 16 — 盘中信号 tab
// ─────────────────────────────────────────────────────────── //
function intradayCols(): ResizableColumn<IntradaySignalRow>[] {
  return [
    {
      key: "run_at",
      header: "扫描时间",
      width: 150,
      cell: (r) => (
        <span className="mono text-ink-tertiary">
          {r.run_at?.replace("T", " ") ?? "—"}
        </span>
      ),
    },
    {
      key: "granularity",
      header: "粒度",
      width: 70,
      cell: (r) => (
        <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-accent tracking-wider">
          {r.granularity ?? "—"}
        </span>
      ),
    },
    {
      key: "type",
      header: "方向",
      width: 90,
      cell: (r) => (
        <span
          className={cn(
            "mono text-[10px] px-1.5 h-4 inline-flex items-center tracking-wider",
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
      ),
    },
    {
      key: "code",
      header: "代码",
      width: 90,
      cell: (r) => (
        <StockLink
          code={r.code}
          highlightDate={r.run_at?.slice(0, 10)}
          highlightLabel={r.type}
        />
      ),
    },
    {
      key: "name",
      header: "名称",
      width: 130,
      cell: (r) =>
        r.name ? (
          <StockLink
            code={r.code}
            name={r.name}
            show="name"
            highlightDate={r.run_at?.slice(0, 10)}
            highlightLabel={r.type}
          />
        ) : (
          <span className="text-ink-tertiary">—</span>
        ),
    },
    {
      key: "price",
      header: "价格",
      width: 90,
      align: "right",
      cell: (r) => (
        <span className="mono">
          {r.price == null ? "—" : formatAmount(r.price, "RMB")}
        </span>
      ),
    },
    {
      key: "sltp",
      header: "SL/TP",
      width: 110,
      align: "right",
      cell: (r) =>
        r.stop_loss != null || r.take_profit != null ? (
          <span className="mono text-[10.5px] whitespace-nowrap">
            <span className="text-down">
              {r.stop_loss != null ? r.stop_loss.toFixed(2) : "—"}
            </span>
            <span className="text-ink-tertiary mx-0.5">/</span>
            <span className="text-up">
              {r.take_profit != null ? r.take_profit.toFixed(2) : "—"}
            </span>
          </span>
        ) : (
          <span className="text-ink-muted">—</span>
        ),
    },
    {
      key: "strategy",
      header: "策略",
      width: 130,
      cell: (r) => (
        <span className="mono text-ink-tertiary truncate">
          {r.strategy ?? "—"}
        </span>
      ),
    },
    {
      key: "reason",
      header: "理由",
      width: 220,
      cell: (r) => (
        <span className="text-ink-secondary truncate">
          {r.blocked
            ? `${r.risk_rule ?? "RISK"} · ${r.risk_reason ?? ""}`
            : (r.reason ?? "—")}
        </span>
      ),
    },
  ];
}

type ReadStatusFilter = "all" | "unread" | "read" | "decided";

function _signalReadState(
  r: IntradaySignalRow,
): "unread" | "read" | "decided" {
  if (r.decision) return "decided";
  if (r.read_at) return "read";
  return "unread";
}

function IntradayTab({
  data,
  isLoading,
  error,
}: {
  data: IntradayScanResult | undefined;
  isLoading: boolean;
  error: unknown;
}) {
  const queryClient = useQueryClient();
  const [statusFilter, setStatusFilter] = useState<ReadStatusFilter>("all");
  const [selected, setSelected] = useState<Set<number>>(new Set());

  // 切换 tab / 数据变化时重置选择
  useEffect(() => {
    setSelected(new Set());
  }, [data?.scan_at]);

  const visibleRows = (data?.items ?? []).filter((r) => {
    if (statusFilter === "all") return true;
    return _signalReadState(r) === statusFilter;
  });

  const counts = (data?.items ?? []).reduce(
    (acc, r) => {
      acc[_signalReadState(r)] += 1;
      return acc;
    },
    { unread: 0, read: 0, decided: 0 } as Record<
      "unread" | "read" | "decided",
      number
    >,
  );

  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: ["signals"] });

  // 单条已读 —— 点击行触发
  const markRead = useMutation({
    mutationFn: (id: number) =>
      api(`/api/signals/${id}/read`, { method: "POST" }),
    onSuccess: invalidate,
  });

  // 批量已读
  const batchRead = useMutation({
    mutationFn: (ids: number[]) =>
      api<{ updated: number; requested: number }>(
        "/api/signals/batch/read",
        { method: "POST", body: { ids } },
      ),
    onSuccess: () => {
      setSelected(new Set());
      invalidate();
    },
  });

  // 批量撤销已读
  const batchUnread = useMutation({
    mutationFn: (ids: number[]) =>
      api<{ updated: number; requested: number }>(
        "/api/signals/batch/unread",
        { method: "POST", body: { ids } },
      ),
    onSuccess: () => {
      setSelected(new Set());
      invalidate();
    },
  });

  const toggleRow = (id: number) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };
  const toggleAll = () => {
    setSelected((prev) => {
      const visibleIds = visibleRows.map((r) => r.id);
      const allChecked = visibleIds.every((id) => prev.has(id));
      if (allChecked) return new Set();
      return new Set(visibleIds);
    });
  };

  const handleRowClick = (row: IntradaySignalRow) => {
    if (!row.read_at) {
      markRead.mutate(row.id);
    }
  };

  return (
    <Frame
      title="盘中信号"
      meta={
        data
          ? `${data.total} 条 · 未读 ${counts.unread} · ${
              data.scan_at ? formatRelativeTime(data.scan_at) : "—"
            }`
          : "10s 自动刷新"
      }
    >
      {isLoading && <SectionSkeleton height={200} />}
      {error ? <ErrorBanner error={error} /> : null}
      {data && data.items.length === 0 && (
        <EmptyState
          title="无盘中信号"
          description="盘中扫描尚未产生信号；可在后端调 /api/signals/scan-intraday 触发"
        />
      )}
      {data && data.items.length > 0 && (
        <>
          {/* 工具栏：状态筛选 + 批量操作 */}
          <div className="px-3 py-2 border-t border-line-subtle flex items-center gap-3 mono text-[11px] text-ink-secondary">
            <div className="flex items-center gap-1">
              {(
                [
                  { id: "all", label: "全部", n: data.items.length },
                  { id: "unread", label: "未读", n: counts.unread },
                  { id: "read", label: "已读", n: counts.read },
                  { id: "decided", label: "已决策", n: counts.decided },
                ] as { id: ReadStatusFilter; label: string; n: number }[]
              ).map((f) => (
                <button
                  key={f.id}
                  type="button"
                  onClick={() => setStatusFilter(f.id)}
                  className={cn(
                    "px-2 h-6 inline-flex items-center gap-1 border",
                    statusFilter === f.id
                      ? "border-accent text-ink-primary bg-accent/10"
                      : "border-line-subtle hover:border-line",
                  )}
                >
                  {f.label}
                  <span className="text-ink-tertiary">[{f.n}]</span>
                </button>
              ))}
            </div>
            <div className="flex-1" />
            {selected.size > 0 && (
              <>
                <span className="text-ink-tertiary">
                  已选 {selected.size} 条
                </span>
                <button
                  type="button"
                  disabled={batchRead.isPending}
                  onClick={() => batchRead.mutate(Array.from(selected))}
                  className="px-2 h-6 border border-line-subtle hover:border-line disabled:opacity-50"
                >
                  {batchRead.isPending ? "处理中…" : "标已读"}
                </button>
                <button
                  type="button"
                  disabled={batchUnread.isPending}
                  onClick={() => batchUnread.mutate(Array.from(selected))}
                  className="px-2 h-6 border border-line-subtle hover:border-line disabled:opacity-50"
                >
                  {batchUnread.isPending ? "处理中…" : "撤销已读"}
                </button>
                <button
                  type="button"
                  onClick={() => setSelected(new Set())}
                  className="px-2 h-6 hover:text-ink-primary"
                >
                  清空选择
                </button>
              </>
            )}
          </div>

          <div className="overflow-y-auto border-t border-line-subtle max-h-[calc(100vh-480px)] min-h-[260px]">
            <ResizableTable
              storageKey="signals.intraday.v2"
              columns={intradayColsWithSelection({
                selected,
                onToggle: toggleRow,
                onToggleAll: toggleAll,
                visibleIds: visibleRows.map((r) => r.id),
              })}
              rows={visibleRows}
              rowKey={(r) => r.id}
              rowHeightPx={28}
              onRowClick={handleRowClick}
              rowClassName={(r) => {
                const state = _signalReadState(r);
                return cn(
                  r.blocked && "hatch",
                  state === "unread" && "font-medium",
                  state === "decided" && "opacity-50",
                );
              }}
            />
          </div>
        </>
      )}
    </Frame>
  );
}

function intradayColsWithSelection(opts: {
  selected: Set<number>;
  onToggle: (id: number) => void;
  onToggleAll: () => void;
  visibleIds: number[];
}): ResizableColumn<IntradaySignalRow>[] {
  const { selected, onToggle, onToggleAll, visibleIds } = opts;
  const allChecked =
    visibleIds.length > 0 && visibleIds.every((id) => selected.has(id));
  const someChecked = visibleIds.some((id) => selected.has(id));

  const checkboxCol: ResizableColumn<IntradaySignalRow> = {
    key: "_select",
    header: (
      <input
        type="checkbox"
        aria-label="全选当前可见行"
        checked={allChecked}
        ref={(el) => {
          if (el) el.indeterminate = !allChecked && someChecked;
        }}
        onChange={onToggleAll}
        onClick={(e) => e.stopPropagation()}
        className="cursor-pointer"
      />
    ),
    width: 32,
    align: "center",
    cell: (r) => (
      <input
        type="checkbox"
        aria-label={`选择信号 ${r.code}`}
        checked={selected.has(r.id)}
        onChange={() => onToggle(r.id)}
        onClick={(e) => e.stopPropagation()}
        className="cursor-pointer"
      />
    ),
  };

  const stateBadgeCol: ResizableColumn<IntradaySignalRow> = {
    key: "_state",
    header: "",
    width: 16,
    align: "center",
    cell: (r) => {
      const state = _signalReadState(r);
      if (state === "unread") {
        return (
          <span
            title="未读"
            className="inline-block w-1.5 h-1.5 rounded-full bg-accent"
          />
        );
      }
      if (state === "decided") {
        return (
          <span
            title={
              r.decision === "approve" ? "已采纳" : "已拒绝"
            }
            className={cn(
              "inline-block w-1.5 h-1.5 rounded-full",
              r.decision === "approve" ? "bg-up" : "bg-down",
            )}
          />
        );
      }
      return null; // 已读未决策：无 badge
    },
  };

  return [checkboxCol, stateBadgeCol, ...intradayCols()];
}
