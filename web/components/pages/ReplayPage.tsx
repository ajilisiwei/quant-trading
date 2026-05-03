"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Play, Square, Plus, Trash2, RefreshCw, Clock } from "lucide-react";
import { api, ApiError, subscribeSSE, type ServerEvent } from "@/lib/api";
import { cn } from "@/lib/cn";
import {
  changeColor,
  formatPercent,
  formatRelativeTime,
} from "@/lib/format";
import type {
  ListResult,
  ReplayConfig,
  ReplayHistoryItem,
  ReplayPerAccountMetrics,
  ReplayProgress,
  ReplayReport,
  ReplayStartResponse,
  Strategy,
} from "@/lib/types";
import { PageHeader } from "@/components/domain/PageHeader";
import { Frame } from "@/components/domain/Frame";
import {
  MultiEquityChart,
  type EquitySeries,
} from "@/components/domain/MultiEquityChart";
import {
  colorForStrategy,
  isBenchmarkStrategy,
} from "@/components/domain/MultiAccountEquityChart";
import { Select } from "@/components/domain/Select";
import {
  EmptyState,
  ErrorBanner,
  SectionSkeleton,
} from "@/components/domain/States";
import { Pagination, type PageSize } from "@/components/domain/Pagination";
import { ExportCsvButton } from "@/components/ui/ExportCsvButton";

// ─────────────────────────────────────────────────────────── //
// 默认账户预设
// ─────────────────────────────────────────────────────────── //
interface DraftAccount {
  name: string;
  initial_cash: number;
  strategy_id: string;
  description: string;
}

const DEFAULT_ACCOUNTS: DraftAccount[] = [
  { name: "保守", initial_cash: 100_000, strategy_id: "sma_cross", description: "" },
  { name: "进攻", initial_cash: 100_000, strategy_id: "macd", description: "" },
  { name: "HS300", initial_cash: 100_000, strategy_id: "benchmark", description: "" },
  { name: "手动", initial_cash: 100_000, strategy_id: "manual", description: "" },
];

const DEFAULT_END = todayISO();
const DEFAULT_START = isoDaysAgo(180);

function todayISO(): string {
  const d = new Date();
  return d.toISOString().slice(0, 10);
}

function isoDaysAgo(n: number): string {
  const d = new Date();
  d.setDate(d.getDate() - n);
  return d.toISOString().slice(0, 10);
}

// ─────────────────────────────────────────────────────────── //
// 主页
// ─────────────────────────────────────────────────────────── //
export default function ReplayPage() {
  const qc = useQueryClient();
  const [startDate, setStartDate] = useState(DEFAULT_START);
  const [endDate, setEndDate] = useState(DEFAULT_END);
  const [accounts, setAccounts] = useState<DraftAccount[]>(DEFAULT_ACCOUNTS);
  const [watchlistMode, setWatchlistMode] = useState<"current" | "custom">(
    "current",
  );
  const [customWatchlist, setCustomWatchlist] = useState("");
  const [pushToFeishu, setPushToFeishu] = useState(false);
  const [useTempDir, setUseTempDir] = useState(true);

  const [taskId, setTaskId] = useState<string | null>(null);
  const [progress, setProgress] = useState<ReplayProgress | null>(null);
  const [totalDays, setTotalDays] = useState<number | null>(null);
  const [report, setReport] = useState<ReplayReport | null>(null);
  const [streamError, setStreamError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);

  const closeRef = useRef<(() => void) | null>(null);

  // 策略列表 —— 用于 strategy_id 下拉
  const strategies = useQuery({
    queryKey: ["replay", "strategies"],
    queryFn: () => api<ListResult<Strategy>>("/api/strategies"),
    staleTime: 5 * 60 * 1000,
  });

  const [historyPage, setHistoryPage] = useState(0);
  const [historySize, setHistorySize] = useState<PageSize>(20);
  const history = useQuery({
    queryKey: ["replay", "history", historyPage, historySize],
    queryFn: () =>
      api<ListResult<ReplayHistoryItem>>(
        `/api/replay/history/list?limit=${historySize}&offset=${historyPage * historySize}`,
      ),
    refetchInterval: running ? false : 30_000,
    placeholderData: (prev) => prev,
  });

  const startMutation = useMutation<
    ReplayStartResponse,
    ApiError,
    ReplayConfig
  >({
    mutationFn: (cfg) =>
      api<ReplayStartResponse>("/api/replay/start", {
        method: "POST",
        body: cfg,
      }),
    onSuccess: (resp) => {
      setTaskId(resp.task_id);
      setTotalDays(resp.total_days);
      setProgress(null);
      setReport(null);
      setStreamError(null);
      setRunning(true);
    },
  });

  const cancelMutation = useMutation<unknown, ApiError, string>({
    mutationFn: (id) =>
      api(`/api/replay/${id}`, { method: "DELETE" }),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ["replay", "history"] });
    },
  });

  // SSE 订阅
  useEffect(() => {
    if (!taskId || !running) return;
    setStreamError(null);
    const close = subscribeSSE(`/api/replay/${taskId}/events`, {
      onEvent: (ev: ServerEvent) => {
        if (ev.type === "progress") {
          setProgress(ev.data as unknown as ReplayProgress);
        } else if (ev.type === "done") {
          // 拉完整 report
          fetchReport(taskId).then((r) => {
            if (r) setReport(r);
            setRunning(false);
            qc.invalidateQueries({ queryKey: ["replay", "history"] });
          });
        } else if (ev.type === "error") {
          const msg =
            (ev.data?.message as string | undefined) ?? "回放任务失败";
          setStreamError(msg);
          setRunning(false);
        }
      },
      onClose: () => {
        // SSE 关闭：保险拉一次状态，避免 done 事件丢失
        if (running) {
          fetchReport(taskId).then((r) => {
            if (r) {
              setReport(r);
              setRunning(false);
            }
          });
        }
      },
    });
    closeRef.current = close;
    return () => {
      close();
      closeRef.current = null;
    };
  }, [taskId, running, qc]);

  const handleStart = () => {
    const cfg: ReplayConfig = {
      start_date: startDate,
      end_date: endDate,
      accounts: accounts.map((a) => ({
        name: a.name,
        initial_cash: a.initial_cash,
        strategy_id: a.strategy_id,
        description: a.description,
      })),
      watchlist:
        watchlistMode === "custom"
          ? parseWatchlist(customWatchlist)
          : null,
      push_to_feishu: pushToFeishu,
      use_temporary_dir: useTempDir,
      skip_weekends: true,
    };
    startMutation.mutate(cfg);
  };

  const handleCancel = () => {
    if (!taskId) return;
    closeRef.current?.();
    cancelMutation.mutate(taskId);
    setRunning(false);
  };

  const handleClear = () => {
    setTaskId(null);
    setProgress(null);
    setReport(null);
    setTotalDays(null);
    setStreamError(null);
    setRunning(false);
    closeRef.current?.();
  };

  const formInvalid =
    accounts.length === 0 ||
    accounts.some((a) => !a.name.trim() || !a.strategy_id.trim() || a.initial_cash <= 0) ||
    startDate > endDate;

  return (
    <div className="space-y-5">
      <PageHeader
        title="历史回放"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            REPLAY · SSE
          </span>
        }
        meta={<span>多账户 + 多策略并行回放，支持中断与中途观测</span>}
      />

      {/* 配置区 */}
      <Frame title="配置" meta="POST /api/replay/start">
        <div className="px-4 pb-4 pt-2 space-y-4">
          <DateRangeRow
            startDate={startDate}
            endDate={endDate}
            onChange={(s, e) => {
              setStartDate(s);
              setEndDate(e);
            }}
          />

          <AccountsEditor
            accounts={accounts}
            onChange={setAccounts}
            strategies={strategies.data?.items ?? []}
          />

          <WatchlistRow
            mode={watchlistMode}
            onModeChange={setWatchlistMode}
            customValue={customWatchlist}
            onCustomChange={setCustomWatchlist}
          />

          <div className="flex items-center gap-5 text-[11.5px] flex-wrap">
            <Toggle
              checked={pushToFeishu}
              onChange={setPushToFeishu}
              label="推送到飞书"
            />
            <Toggle
              checked={useTempDir}
              onChange={setUseTempDir}
              label="使用临时目录"
            />
          </div>

          {startMutation.error && <ErrorBanner error={startMutation.error} />}

          <div className="flex items-center justify-between border-t border-line-subtle pt-3">
            <div className="text-[10.5px] mono text-ink-tertiary">
              {formInvalid
                ? "请补全账户与日期"
                : `${accounts.length} 个账户 · ${startDate} → ${endDate}`}
            </div>
            <div className="flex items-center gap-2">
              {(report || streamError) && !running && (
                <button
                  type="button"
                  onClick={handleClear}
                  className="h-8 px-3 text-[11.5px] border border-line-subtle text-ink-secondary hover:border-line-strong hover:text-ink-primary flex items-center gap-1.5"
                >
                  <RefreshCw className="w-3 h-3" strokeWidth={1.75} />
                  重置
                </button>
              )}
              <button
                type="button"
                onClick={handleStart}
                disabled={running || formInvalid || startMutation.isPending}
                className={cn(
                  "h-8 px-4 text-[12px] font-medium flex items-center gap-1.5 transition-colors",
                  running || formInvalid || startMutation.isPending
                    ? "bg-elevated text-ink-tertiary cursor-not-allowed"
                    : "bg-accent hover:bg-accent-hover text-base",
                )}
              >
                <Play className="w-3.5 h-3.5" strokeWidth={2} />
                {startMutation.isPending ? "提交中…" : "开始回放"}
              </button>
            </div>
          </div>
        </div>
      </Frame>

      {/* 进度区 */}
      {(running || progress) && (
        <Frame title="进度" meta={taskId ? taskId.slice(0, 8) : ""}>
          <div className="px-4 pb-4 pt-2">
            <ProgressPanel
              progress={progress}
              totalDays={totalDays}
              onCancel={handleCancel}
              cancelling={cancelMutation.isPending}
              running={running}
            />
            {streamError && (
              <div className="mt-3">
                <ErrorBanner
                  error={
                    new ApiError({
                      code: "REPLAY_ERROR",
                      message: streamError,
                      requestId: taskId ?? "n/a",
                      status: 500,
                    })
                  }
                />
              </div>
            )}
          </div>
        </Frame>
      )}

      {/* 结果区 */}
      {report && (
        <Frame title="结果" meta={`${report.elapsed_seconds.toFixed(2)}s`}>
          <div className="px-4 pb-4 pt-2 space-y-4">
            <ReplayEquityChart report={report} />
            <MetricsTable
              metrics={report.metrics ?? {}}
              accountsFinal={report.accounts_final ?? {}}
            />
            {report.artifacts_path && (
              <div className="text-[10.5px] mono text-ink-tertiary border-t border-line-subtle pt-2">
                artifacts: {report.artifacts_path}
              </div>
            )}
          </div>
        </Frame>
      )}

      {/* 历史区 */}
      <Frame title="历史" meta={`${history.data?.total ?? 0} 条`}>
        <div className="pb-0">
          {history.isLoading && <SectionSkeleton height={120} />}
          {history.error && <ErrorBanner error={history.error} />}
          {history.data && history.data.items.length === 0 && (
            <EmptyState
              title="尚无历史回放"
              description="跑过一次 replay 后这里会列出最近 20 条"
            />
          )}
          {history.data && history.data.items.length > 0 && (
            <>
              <HistoryList
                items={history.data.items}
                onLoad={(it) => {
                  if (it.config?.start_date) setStartDate(it.config.start_date);
                  if (it.config?.end_date) setEndDate(it.config.end_date);
                  if (it.config?.accounts && it.config.accounts.length > 0) {
                    setAccounts(
                      it.config.accounts.map((a) => ({
                        name: a.name,
                        initial_cash: a.initial_cash,
                        strategy_id: a.strategy_id,
                        description: a.description ?? "",
                      })),
                    );
                  }
                }}
              />
              <Pagination
                pageIndex={historyPage}
                pageSize={historySize}
                total={history.data.total}
                totalPages={Math.max(
                  1,
                  Math.ceil(history.data.total / historySize),
                )}
                isFetching={history.isFetching}
                onPageChange={setHistoryPage}
                onPageSizeChange={(s) => {
                  setHistorySize(s);
                  setHistoryPage(0);
                }}
              />
            </>
          )}
        </div>
      </Frame>
    </div>
  );
}

async function fetchReport(taskId: string): Promise<ReplayReport | null> {
  try {
    const data = await api<{ status: string; ready: boolean; report?: ReplayReport }>(
      `/api/replay/${taskId}/report`,
    );
    if (data.ready && data.report) return data.report;
    return null;
  } catch {
    return null;
  }
}

function parseWatchlist(input: string): string[] | null {
  const codes = input
    .split(/[,\s\n]+/)
    .map((s) => s.trim())
    .filter(Boolean);
  return codes.length > 0 ? codes : null;
}

// ─────────────────────────────────────────────────────────── //
// 配置子组件
// ─────────────────────────────────────────────────────────── //
function DateRangeRow({
  startDate,
  endDate,
  onChange,
}: {
  startDate: string;
  endDate: string;
  onChange: (s: string, e: string) => void;
}) {
  return (
    <div className="flex items-center gap-4 flex-wrap">
      <Field label="起始日期">
        <input
          type="date"
          value={startDate}
          onChange={(e) => onChange(e.target.value, endDate)}
          className="h-8 px-2 mono text-[12px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
        />
      </Field>
      <Field label="结束日期">
        <input
          type="date"
          value={endDate}
          onChange={(e) => onChange(startDate, e.target.value)}
          className="h-8 px-2 mono text-[12px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
        />
      </Field>
    </div>
  );
}

function Field({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <label className="flex flex-col gap-1">
      <span className="label-caps">{label}</span>
      {children}
    </label>
  );
}

function AccountsEditor({
  accounts,
  onChange,
  strategies,
}: {
  accounts: DraftAccount[];
  onChange: (next: DraftAccount[]) => void;
  strategies: Strategy[];
}) {
  const update = (idx: number, patch: Partial<DraftAccount>) => {
    onChange(
      accounts.map((a, i) => (i === idx ? { ...a, ...patch } : a)),
    );
  };
  const remove = (idx: number) => {
    onChange(accounts.filter((_, i) => i !== idx));
  };
  const add = () => {
    onChange([
      ...accounts,
      {
        name: `账户 ${accounts.length + 1}`,
        initial_cash: 100_000,
        strategy_id: strategies[0]?.id ?? "sma_cross",
        description: "",
      },
    ]);
  };

  // 提供 strategy 选项（包含 manual / benchmark fallback）
  const baseOptions = strategies.map((s) => ({
    value: s.id,
    label: `${s.id} · ${s.name}`,
  }));
  const extras = ["manual", "benchmark"].filter(
    (id) => !baseOptions.some((o) => o.value === id),
  );
  const options = [
    ...baseOptions,
    ...extras.map((id) => ({ value: id, label: id })),
  ];

  return (
    <div>
      <div className="flex items-center justify-between mb-1.5">
        <span className="label-caps">账户</span>
        <button
          type="button"
          onClick={add}
          className="h-6 px-2 mono text-[10.5px] border border-accent/60 text-accent hover:bg-accent/10 flex items-center gap-1"
        >
          <Plus className="w-3 h-3" strokeWidth={2} />
          添加账户
        </button>
      </div>
      <div className="border border-line-subtle">
        <div className="grid grid-cols-[24px_1fr_140px_160px_28px] gap-px bg-line-subtle text-[10px] mono">
          <CellHead>#</CellHead>
          <CellHead>name</CellHead>
          <CellHead>initial_cash</CellHead>
          <CellHead>strategy</CellHead>
          <CellHead>·</CellHead>
        </div>
        <div className="divide-y divide-line-subtle">
          {accounts.map((a, i) => (
            <div
              key={i}
              className="grid grid-cols-[24px_1fr_140px_160px_28px] items-center"
            >
              <div className="px-2 mono text-[10.5px] text-ink-tertiary">
                {i + 1}
              </div>
              <input
                type="text"
                value={a.name}
                onChange={(e) => update(i, { name: e.target.value })}
                className="h-8 px-2 bg-base text-[12px] mono text-ink-primary focus:outline-none focus:bg-elevated"
              />
              <input
                type="number"
                value={a.initial_cash}
                min={0}
                step={1000}
                onChange={(e) =>
                  update(i, { initial_cash: Number(e.target.value) || 0 })
                }
                className="h-8 px-2 bg-base text-[12px] mono text-ink-primary focus:outline-none focus:bg-elevated"
              />
              <Select
                value={a.strategy_id}
                onChange={(v) => update(i, { strategy_id: v })}
                options={options}
                size="sm"
                wrapperClassName="w-full"
                className="h-8"
              />
              <button
                type="button"
                onClick={() => remove(i)}
                aria-label="删除"
                className="h-8 flex items-center justify-center text-ink-tertiary hover:text-down"
              >
                <Trash2 className="w-3 h-3" strokeWidth={1.5} />
              </button>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function CellHead({ children }: { children: React.ReactNode }) {
  return (
    <div className="bg-base px-2 py-1.5 label-caps text-ink-tertiary">
      {children}
    </div>
  );
}

function WatchlistRow({
  mode,
  onModeChange,
  customValue,
  onCustomChange,
}: {
  mode: "current" | "custom";
  onModeChange: (m: "current" | "custom") => void;
  customValue: string;
  onCustomChange: (v: string) => void;
}) {
  return (
    <div>
      <div className="label-caps mb-1.5">自选列表</div>
      <div className="flex items-start gap-2">
        <Select
          value={mode}
          onChange={(v) => onModeChange(v as "current" | "custom")}
          options={[
            { value: "current", label: "使用当前 watchlist 快照" },
            { value: "custom", label: "自定义 codes" },
          ]}
          wrapperClassName="w-[220px]"
        />
        {mode === "custom" && (
          <textarea
            value={customValue}
            onChange={(e) => onCustomChange(e.target.value)}
            placeholder="600519, 000001, 600036…（逗号 / 空格 / 换行分隔）"
            className="flex-1 min-h-[64px] px-2 py-1.5 mono text-[11.5px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent resize-y"
          />
        )}
      </div>
    </div>
  );
}

function Toggle({
  checked,
  onChange,
  label,
}: {
  checked: boolean;
  onChange: (v: boolean) => void;
  label: string;
}) {
  return (
    <label className="flex items-center gap-2 cursor-pointer select-none">
      <input
        type="checkbox"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        className="w-3.5 h-3.5 accent-accent"
      />
      <span className="text-[11.5px] text-ink-secondary">{label}</span>
    </label>
  );
}

// ─────────────────────────────────────────────────────────── //
// 进度面板
// ─────────────────────────────────────────────────────────── //
function ProgressPanel({
  progress,
  totalDays,
  onCancel,
  cancelling,
  running,
}: {
  progress: ReplayProgress | null;
  totalDays: number | null;
  onCancel: () => void;
  cancelling: boolean;
  running: boolean;
}) {
  const total = progress?.total_days ?? totalDays ?? 0;
  const done = progress?.days_processed ?? 0;
  const pct = total > 0 ? Math.min(100, (done / total) * 100) : 0;

  return (
    <div className="space-y-2.5">
      <div className="h-2 bg-elevated border border-line-subtle relative overflow-hidden">
        <div
          className="absolute inset-y-0 left-0 bg-accent transition-[width] duration-200"
          style={{ width: `${pct}%` }}
        />
      </div>
      <div className="flex items-center justify-between text-[11px] mono text-ink-tertiary flex-wrap gap-2">
        <span>
          <span className="text-ink-primary">{pct.toFixed(1)}%</span>
          {" · "}
          {done} / {total} 天
          {progress?.current_date && (
            <>
              {" · "}
              <span className="text-ink-secondary">{progress.current_date}</span>
            </>
          )}
        </span>
        <span className="flex items-center gap-3">
          {progress && (
            <>
              <span>
                <Clock className="inline w-3 h-3 mr-1" strokeWidth={1.5} />
                {progress.elapsed_seconds.toFixed(1)}s
              </span>
              <span>
                {progress.last_event ? (
                  <span className="text-ink-secondary">
                    {progress.last_event}
                  </span>
                ) : null}
              </span>
            </>
          )}
          {running && (
            <button
              type="button"
              onClick={onCancel}
              disabled={cancelling}
              className="h-7 px-3 text-[11px] border border-down/40 text-down hover:bg-down/10 flex items-center gap-1.5 disabled:opacity-50"
            >
              <Square className="w-3 h-3" strokeWidth={1.75} />
              {cancelling ? "中断中…" : "中断"}
            </button>
          )}
        </span>
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 净值叠加曲线（来自 report.days[]）
// ─────────────────────────────────────────────────────────── //
function ReplayEquityChart({ report }: { report: ReplayReport }) {
  const series = useMemo<EquitySeries[]>(() => {
    const days = report.days ?? [];
    if (days.length === 0) return [];

    // 收集所有出现过的 account_id（确保即使某天某账户缺快照也兜得住）
    const accountIds = new Set<string>();
    for (const d of days) {
      for (const aid of Object.keys(d.account_snapshots ?? {})) {
        accountIds.add(aid);
      }
    }

    return Array.from(accountIds).map<EquitySeries>((aid) => {
      const finalSpec = report.accounts_final?.[aid as unknown as number];
      const firstSeen = days
        .map((d) => d.account_snapshots?.[aid])
        .find((s): s is NonNullable<typeof s> => s != null);
      const name = finalSpec?.name ?? firstSeen?.name ?? `acct #${aid}`;
      const strategy = finalSpec?.strategy_id ?? "";
      const points = days
        .map((d) => {
          const snap = d.account_snapshots?.[aid];
          if (!snap) return null;
          return { date: d.date, value: snap.portfolio_value };
        })
        .filter((p): p is { date: string; value: number } => p != null);
      return {
        name,
        color: colorForStrategy(strategy),
        dashed: isBenchmarkStrategy(strategy),
        normalized: true,
        points,
      };
    });
  }, [report]);

  if (series.length === 0) {
    return (
      <EmptyState
        title="无日级快照"
        description="report.days[] 为空（可能是单日回放）"
      />
    );
  }

  // 把 N 条 series 转 wide-format CSV：date + 各账户列
  const csvRows = useMemo(() => {
    const allDates = new Set<string>();
    const byName: Record<string, Map<string, number>> = {};
    for (const s of series) {
      byName[s.name] = new Map();
      for (const p of s.points) {
        allDates.add(p.date);
        byName[s.name].set(p.date, p.value);
      }
    }
    const sorted = Array.from(allDates).sort();
    return sorted.map((d) => {
      const row: Record<string, string> = { date: d };
      for (const s of series) {
        const v = byName[s.name].get(d);
        row[s.name] = v != null ? v.toFixed(2) : "";
      }
      return row;
    });
  }, [series]);

  const startDate = csvRows[0]?.date ?? "";
  const endDate = csvRows[csvRows.length - 1]?.date ?? "";

  return (
    <div className="flex flex-col gap-2">
      <div className="flex justify-end">
        <ExportCsvButton
          rows={csvRows}
          filename={`replay_${startDate}_${endDate}_equity`}
        />
      </div>
      <MultiEquityChart series={series} height={260} legendStateKey="replay" />
    </div>
  );
}


// ─────────────────────────────────────────────────────────── //
// Metrics 表
// ─────────────────────────────────────────────────────────── //
function MetricsTable({
  metrics,
  accountsFinal,
}: {
  metrics: Record<string, ReplayPerAccountMetrics>;
  accountsFinal: Record<string, { name?: string; strategy_id?: string }>;
}) {
  const rows = useMemo(() => {
    return Object.entries(metrics).map(([aid, m]) => {
      const af = accountsFinal[aid] ?? {};
      return {
        aid,
        name: af.name ?? `acct #${aid}`,
        strategy: af.strategy_id ?? "—",
        ...m,
      };
    });
  }, [metrics, accountsFinal]);

  if (rows.length === 0) {
    return (
      <EmptyState
        title="无 metrics 数据"
        description="ReplayReport.metrics 为空"
      />
    );
  }

  return (
    <div className="flex flex-col gap-2">
      <div className="flex justify-end">
        <ExportCsvButton
          rows={rows.map((r) => ({
            account_id: r.aid,
            name: r.name,
            strategy: r.strategy,
            total_return_pct: r.total_return_pct?.toFixed(4) ?? "",
            annual_return_pct: r.annual_return_pct?.toFixed(4) ?? "",
            max_drawdown_pct: r.max_drawdown_pct?.toFixed(4) ?? "",
            sharpe_ratio: Number.isFinite(r.sharpe_ratio) ? r.sharpe_ratio.toFixed(4) : "",
          }))}
          filename="replay_metrics_summary"
          columns={["account_id", "name", "strategy", "total_return_pct", "annual_return_pct", "max_drawdown_pct", "sharpe_ratio"]}
        />
      </div>
      <div className="overflow-x-auto border border-line-subtle">
      <table className="w-full text-[12px] min-w-[640px]">
        <thead className="bg-base/40">
          <tr className="border-b border-line-subtle">
            <th className="label-caps text-left py-2 pl-3 font-medium">account</th>
            <th className="label-caps text-left py-2 font-medium">strategy</th>
            <th className="label-caps text-right py-2 font-medium">total %</th>
            <th className="label-caps text-right py-2 font-medium">annual %</th>
            <th className="label-caps text-right py-2 font-medium">max DD</th>
            <th className="label-caps text-right py-2 pr-3 font-medium">sharpe</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr
              key={r.aid}
              className="h-9 border-b border-line-subtle last:border-b-0"
            >
              <td className="pl-3 text-ink-primary">{r.name}</td>
              <td className="mono text-[10.5px] text-ink-tertiary">
                {r.strategy}
              </td>
              <td
                className={cn(
                  "mono text-right",
                  changeColor(r.total_return_pct),
                )}
              >
                {formatPercent(r.total_return_pct)}
              </td>
              <td
                className={cn(
                  "mono text-right",
                  changeColor(r.annual_return_pct),
                )}
              >
                {formatPercent(r.annual_return_pct)}
              </td>
              <td className="mono text-right text-down">
                {formatPercent(r.max_drawdown_pct, { sign: false })}
              </td>
              <td className="mono text-right pr-3">
                {Number.isFinite(r.sharpe_ratio)
                  ? r.sharpe_ratio.toFixed(2)
                  : "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 历史
// ─────────────────────────────────────────────────────────── //
function HistoryList({
  items,
  onLoad,
}: {
  items: ReplayHistoryItem[];
  onLoad: (it: ReplayHistoryItem) => void;
}) {
  return (
    <div className="border-t border-line-subtle divide-y divide-line-subtle overflow-y-auto max-h-[calc(100vh-540px)] min-h-[260px]">
      {items.map((it, i) => {
        const cfg = it.config ?? {};
        const span =
          cfg.start_date && cfg.end_date
            ? `${cfg.start_date} → ${cfg.end_date}`
            : "—";
        const accountsCount = cfg.accounts?.length ?? 0;
        const metricsEntries = Object.entries(it.metrics ?? {});
        const summary = metricsEntries
          .slice(0, 4)
          .map(([aid, m]) => ({
            aid,
            tr: m.total_return_pct,
            name:
              it.accounts_final?.[aid]?.name ?? `#${aid}`,
          }));
        return (
          <div
            key={i}
            className="px-4 py-3 hover:bg-elevated/30 flex items-center justify-between gap-3 flex-wrap"
          >
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2 text-[12px]">
                <span className="text-ink-primary mono">{span}</span>
                <span className="mono text-[10px] text-ink-tertiary">
                  · {accountsCount} 账户 ·{" "}
                  {it.elapsed_seconds != null
                    ? `${it.elapsed_seconds.toFixed(1)}s`
                    : "—"}
                </span>
                {it.mtime && (
                  <span className="mono text-[10px] text-ink-muted">
                    · {formatRelativeTime(new Date(it.mtime * 1000).toISOString())}
                  </span>
                )}
              </div>
              {summary.length > 0 && (
                <div className="flex items-center gap-3 mt-1.5 flex-wrap text-[10.5px] mono">
                  {summary.map((s) => (
                    <span key={s.aid} className="text-ink-tertiary">
                      {s.name}{" "}
                      <span className={changeColor(s.tr)}>
                        {formatPercent(s.tr)}
                      </span>
                    </span>
                  ))}
                </div>
              )}
            </div>
            <button
              type="button"
              onClick={() => onLoad(it)}
              className="h-7 px-3 text-[11px] border border-line-subtle text-ink-secondary hover:border-accent hover:text-accent flex items-center gap-1.5 flex-shrink-0"
            >
              <RefreshCw className="w-3 h-3" strokeWidth={1.75} />
              载入配置
            </button>
          </div>
        );
      })}
    </div>
  );
}
