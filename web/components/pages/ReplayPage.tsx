"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Play, Trash2 } from "lucide-react";
import { api, subscribeSSE, type ServerEvent } from "@/lib/api";
import { PageHeader } from "@/components/domain/PageHeader";
import { Tabs } from "@/components/domain/Tabs";
import { TabPanel } from "@/components/ui/TabPanel";
import { Frame } from "@/components/domain/Frame";
import { IntradayReplayTab } from "@/components/domain/IntradayReplayTab";
import { Button } from "@/components/ui/Button";
import { FormActions } from "@/components/ui/FormActions";
import { Select } from "@/components/domain/Select";
import { Pagination } from "@/components/domain/Pagination";
import { usePagination } from "@/lib/usePagination";
import {
  ResizableTable,
  type ResizableColumn,
} from "@/components/ui/ResizableTable";
import {
  EmptyState,
  ErrorBanner,
  SectionSkeleton,
} from "@/components/domain/States";
import type { ListResult, Strategy, WatchlistItem } from "@/lib/types";
import { cn } from "@/lib/cn";

// ─────────────────────────────────────────────────────────── //
// 实盘演练 — 专注信号触发链路验证（不再做 P&L 回测，那个去【策略评测】）
// 三档：
//   - 日级信号演练 (EOD × N 日 — 验证 daily_signal_scan 链路)
//   - 盘中演练     (5min × 1 日 — 验证 intraday_signal_scan 链路)
//   - 休市日联调   (EOD × 1 日 — 周末 / 节假日彩排)
// ─────────────────────────────────────────────────────────── //
type ReplayTabId = "daily-signal" | "intraday" | "live-day";

export default function ReplayPage() {
  const [tab, setTab] = useState<ReplayTabId>("daily-signal");

  return (
    <div className="space-y-5">
      <PageHeader
        title="实盘演练"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            REPLAY · 真链路
          </span>
        }
        meta={
          <span>
            目标：<span className="text-ink-secondary">验证信号触发链路</span>。
            <span className="text-ink-tertiary"> 真账户 / 真风控 / 真撮合 / 飞书强制沙盒 / 写 signals.db。</span>
            <span className="mx-2 text-ink-muted">|</span>
            要做策略 P&amp;L 回测请去
            <span className="text-accent"> 策略评测</span>
          </span>
        }
      />

      <Tabs
        active={tab}
        onChange={(id) => setTab(id as ReplayTabId)}
        tabs={[
          { id: "daily-signal", label: "日级信号演练" },
          { id: "intraday", label: "盘中演练" },
          { id: "live-day", label: "休市日联调" },
        ]}
      />

      <TabPanel active={tab === "daily-signal"}>
        <DailySignalReplayTab />
      </TabPanel>

      <TabPanel active={tab === "intraday"}>
        <div className="mb-3 px-3 py-2 mono text-[11px] text-ink-tertiary border-l-2 border-line-subtle bg-elevated/30">
          单日 × 5min bar × N 个 (code, strategy) 订阅。VirtualClock 加速回放，触发
          intraday_signal_scan 完整链路（落 signals.db + 飞书沙盒）。
        </div>
        <IntradayReplayTab />
      </TabPanel>

      <TabPanel active={tab === "live-day"}>
        <LiveDayTab />
      </TabPanel>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 日级信号演练 — POST /api/replay/daily-signal + SSE
// ─────────────────────────────────────────────────────────── //
interface DailySignal {
  date: string;
  type: string;
  code: string;
  name: string;
  price: number | null;
  strategy: string;
  reason: string;
  blocked: boolean;
  risk_rule?: string | null;
  risk_reason?: string | null;
}

interface DailySignalSummary {
  total_days: number;
  days_with_signals: number;
  total_passed: number;
  total_blocked: number;
  sandbox_messages: number;
  elapsed_seconds: number;
}

const STATIC_STRATEGY_IDS = ["sma_cross", "mean_reversion", "macd", "donchian", "rsi_reversal"];

function DailySignalReplayTab() {
  const watchlist = useQuery({
    queryKey: ["market", "watchlist"],
    queryFn: () => api<ListResult<WatchlistItem>>("/api/market/watchlist"),
  });
  const strategies = useQuery({
    queryKey: ["strategies"],
    queryFn: () => api<{ items: Strategy[]; total: number }>("/api/strategies"),
  });

  const [targetCode, setTargetCode] = useState("");
  const [strategyId, setStrategyId] = useState("sma_cross");
  const [startDate, setStartDate] = useState(() => {
    const d = new Date();
    d.setDate(d.getDate() - 60);
    return d.toISOString().slice(0, 10);
  });
  const [endDate, setEndDate] = useState(() =>
    new Date().toISOString().slice(0, 10),
  );
  const [push, setPush] = useState(true);
  const [taskId, setTaskId] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [signals, setSignals] = useState<DailySignal[]>([]);
  const [summary, setSummary] = useState<DailySignalSummary | null>(null);
  const [streamError, setStreamError] = useState<string | null>(null);
  const closeRef = useRef<(() => void) | null>(null);

  const codes = watchlist.data?.items ?? [];
  // 默认选第一只自选股
  useEffect(() => {
    if (!targetCode && codes[0]) setTargetCode(codes[0].code);
  }, [codes, targetCode]);

  const wlNameByCode = useMemo(() => {
    const m: Record<string, string> = {};
    for (const w of codes) m[w.code] = w.name || "";
    return m;
  }, [codes]);

  // EOD 演练只评估静态策略（DSL 在 EOD 不评估，由盘中演练覆盖）
  const staticStrategies = (strategies.data?.items ?? []).filter(
    (s) => STATIC_STRATEGY_IDS.includes(s.id),
  );

  const start = useMutation({
    mutationFn: (body: object) =>
      api<{ task_id: string }>("/api/replay/daily-signal", {
        method: "POST",
        body,
      }),
    onSuccess: (d) => setTaskId(d.task_id),
  });

  // SSE
  useEffect(() => {
    if (!taskId) return;
    setRunning(true);
    setSignals([]);
    setProgress(null);
    setSummary(null);
    setStreamError(null);
    const close = subscribeSSE(`/api/replay/daily-signal/${taskId}/events`, {
      onEvent: (ev: ServerEvent) => {
        const t = ev.type;
        const d = (ev.data ?? {}) as Record<string, unknown>;
        if (t === "day") {
          if (d.index && d.total) {
            setProgress({ done: Number(d.index), total: Number(d.total) });
          }
          const sigs = d.signals as DailySignal[] | undefined;
          if (sigs && sigs.length > 0) {
            setSignals((prev) => [...sigs, ...prev]);
          }
        } else if (t === "done") {
          const s = d.summary as DailySignalSummary | undefined;
          if (s) setSummary(s);
          setRunning(false);
        } else if (t === "error") {
          setStreamError(String(d.error ?? "演练失败"));
          setRunning(false);
        }
      },
      onClose: () => setRunning(false),
    });
    closeRef.current = close;
    return () => {
      close();
      closeRef.current = null;
    };
  }, [taskId]);

  const valid =
    /^\d{6}$/.test(targetCode.trim()) &&
    !!strategyId &&
    startDate <= endDate;

  const handleStart = () => {
    if (!valid) return;
    start.mutate({
      target_code: targetCode.trim(),
      strategy_ids: [strategyId],
      start_date: startDate,
      end_date: endDate,
      push,
      skip_weekends: true,
    });
  };

  const handleReset = () => {
    closeRef.current?.();
    setTaskId(null);
    setRunning(false);
    setProgress(null);
    setSignals([]);
    setSummary(null);
    setStreamError(null);
    start.reset();
  };

  const pager = usePagination(signals, {
    defaultPageSize: 20,
    resetKey: signals.length,
  });

  return (
    <div className="space-y-4">
      <div className="px-3 py-2 mono text-[11px] text-ink-tertiary border-l-2 border-line-subtle bg-elevated/30">
        EOD × N 日 — 在历史 N 天数据上循环跑 daily_signal_scan，看每日产生的
        BUY/SELL 信号 + 风控放行/拦截 + 飞书沙盒推送对账。和盘中演练对称的日线版本.
      </div>

      <Frame
        title="日级信号演练配置"
        meta="POST /api/replay/daily-signal · sandbox-only"
      >
        <div className="px-4 pb-4 pt-2 space-y-3">
          <div className="grid grid-cols-1 md:grid-cols-12 gap-3">
            <Field className="md:col-span-3" label="标的（自选列表）">
              {codes.length === 0 ? (
                <div className="mono text-[11px] text-down">自选列表为空</div>
              ) : (
                <Select
                  size="sm"
                  value={targetCode}
                  onChange={(v) => setTargetCode(String(v))}
                  options={codes.map((w) => ({
                    value: w.code,
                    label: w.name ? `${w.name}(${w.code})` : w.code,
                  }))}
                  wrapperClassName="w-full"
                />
              )}
            </Field>

            <Field className="md:col-span-3" label="策略（仅静态）">
              <Select
                size="sm"
                value={strategyId}
                onChange={(v) => setStrategyId(String(v))}
                options={staticStrategies.map((s) => ({
                  value: s.id,
                  label: s.name,
                }))}
                wrapperClassName="w-full"
              />
            </Field>

            <Field className="md:col-span-2" label="起始">
              <input
                type="date"
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
                className="w-full h-7 px-2 mono text-[11.5px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
              />
            </Field>
            <Field className="md:col-span-2" label="结束">
              <input
                type="date"
                value={endDate}
                onChange={(e) => setEndDate(e.target.value)}
                className="w-full h-7 px-2 mono text-[11.5px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
              />
            </Field>
            <Field className="md:col-span-2" label="飞书">
              <label className="inline-flex items-center h-7 gap-1.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={push}
                  onChange={(e) => setPush(e.target.checked)}
                  className="w-3 h-3"
                />
                <span className="mono text-[11px] text-ink-secondary">
                  沙盒推送
                </span>
              </label>
            </Field>
          </div>

          {start.error && <ErrorBanner error={start.error} />}

          <FormActions align="between">
            <div className="text-[10.5px] mono text-ink-tertiary">
              {valid
                ? `${targetCode} · ${strategyId} · ${startDate} → ${endDate}`
                : "选标的 / 策略 / 日期段"}
            </div>
            <div className="flex items-center gap-2">
              {(summary || streamError) && !running && (
                <Button variant="ghost" onClick={handleReset}>
                  重置
                </Button>
              )}
              <Button
                variant="primary"
                leftIcon={<Play strokeWidth={2} fill="currentColor" />}
                onClick={handleStart}
                disabled={running || !valid || start.isPending}
              >
                {start.isPending
                  ? "提交中…"
                  : running
                    ? "演练中…"
                    : "开始演练"}
              </Button>
            </div>
          </FormActions>
        </div>
      </Frame>

      {(running || progress || summary || streamError) && (
        <Frame
          title="进度"
          meta={taskId ? taskId.slice(0, 8) : ""}
        >
          <div className="px-4 pb-4 pt-2 space-y-3">
            {progress && (
              <div>
                <div className="flex items-center justify-between mono text-[10.5px] text-ink-tertiary mb-1">
                  <span>
                    {progress.done} / {progress.total} 个交易日
                  </span>
                  <span>
                    {((progress.done / progress.total) * 100).toFixed(0)}%
                  </span>
                </div>
                <div className="h-1.5 bg-line-subtle">
                  <div
                    className="h-full bg-accent transition-all"
                    style={{
                      width: `${(progress.done / progress.total) * 100}%`,
                    }}
                  />
                </div>
              </div>
            )}
            {streamError && <ErrorBanner error={new Error(streamError)} />}
            {summary && (
              <div className="grid grid-cols-2 md:grid-cols-5 gap-2 mono text-[11.5px]">
                <Stat label="总交易日" value={summary.total_days} />
                <Stat
                  label="放行"
                  value={summary.total_passed}
                  color="text-up"
                />
                <Stat
                  label="拦截"
                  value={summary.total_blocked}
                  color="text-down"
                />
                <Stat label="沙盒推送" value={summary.sandbox_messages} />
                <Stat
                  label="耗时"
                  value={`${summary.elapsed_seconds.toFixed(2)}s`}
                />
              </div>
            )}
          </div>
        </Frame>
      )}

      {(running || signals.length > 0) && (
        <Frame
          title="命中信号"
          meta={`${signals.length} 条`}
        >
          <div className="px-3 pb-3 pt-1">
            {signals.length === 0 && running && (
              <div className="text-[11px] text-ink-tertiary py-3">
                等待信号…
              </div>
            )}
            {signals.length === 0 && !running && summary && (
              <EmptyState
                title="无命中信号"
                description="本时段所选标的 × 策略未触发任何信号"
              />
            )}
            {signals.length > 0 && (
              <>
                <div className="overflow-y-auto border-t border-line-subtle max-h-[calc(100vh-440px)] min-h-[300px]">
                  <ResizableTable
                    storageKey="replay.daily-signal.signals"
                    columns={dailySignalCols(wlNameByCode)}
                    rows={pager.sliced}
                    rowKey={(r, i) => `${r.date}-${r.code}-${r.strategy}-${i}`}
                    rowHeightPx={32}
                  />
                </div>
                <Pagination
                  pageIndex={pager.pageIndex}
                  pageSize={pager.pageSize}
                  total={signals.length}
                  totalPages={pager.totalPages}
                  onPageChange={pager.setPageIndex}
                  onPageSizeChange={pager.setPageSize}
                  className="mt-2"
                />
              </>
            )}
          </div>
        </Frame>
      )}
    </div>
  );
}

function dailySignalCols(
  wlNameByCode: Record<string, string>,
): ResizableColumn<DailySignal>[] {
  return [
    {
      key: "date",
      header: "日期",
      width: 110,
      cell: (r) => (
        <span className="mono text-ink-tertiary">📅 {r.date}</span>
      ),
    },
    {
      key: "type",
      header: "方向",
      width: 80,
      cell: (r) => (
        <span
          className={cn(
            "mono text-[10px] px-1.5 h-4 inline-flex items-center tracking-wider",
            r.blocked
              ? "border border-down/40 text-down bg-base"
              : r.type === "BUY"
                ? "bg-up/15 text-up"
                : "bg-down/15 text-down",
          )}
        >
          {r.blocked ? `BLK·${r.type}` : r.type}
        </span>
      ),
    },
    {
      key: "code",
      header: "标的",
      width: 180,
      cell: (r) => (
        <span>
          <span className="text-ink-primary">
            {r.name || wlNameByCode[r.code] || r.code}
          </span>
          {(r.name || wlNameByCode[r.code]) && (
            <span className="text-ink-muted ml-1.5 mono text-[11px]">
              {r.code}
            </span>
          )}
        </span>
      ),
    },
    {
      key: "price",
      header: "价格",
      width: 90,
      align: "right",
      cell: (r) => (
        <span className="mono">
          {r.price != null ? `¥${r.price.toFixed(2)}` : "—"}
        </span>
      ),
    },
    {
      key: "strategy",
      header: "策略",
      width: 130,
      cell: (r) => (
        <span className="mono text-[10.5px] text-ink-tertiary truncate">
          {r.strategy}
        </span>
      ),
    },
    {
      key: "reason",
      header: "理由",
      width: 280,
      cell: (r) => (
        <span className="text-ink-secondary truncate">
          {r.blocked
            ? `${r.risk_rule ?? "RISK"} · ${r.risk_reason ?? ""}`
            : r.reason || "—"}
        </span>
      ),
    },
  ];
}

function Field({
  label,
  children,
  className,
}: {
  label: string;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <label className={cn("block", className)}>
      <span className="label-caps">{label}</span>
      <div className="mt-1">{children}</div>
    </label>
  );
}

// ─────────────────────────────────────────────────────────── //
// 休市日联调
// ─────────────────────────────────────────────────────────── //
interface LiveDayResult {
  target_date: string;
  use_real_accounts?: boolean;
  eod?: {
    total_signals?: number;
    signals_passed?: number;
    signals_blocked?: number;
    accounts_processed?: number[] | string[];
    duration_ms?: number;
  };
  match?: {
    duration_ms?: number;
    [key: string]: unknown;
  } | null;
  sandbox?: {
    enabled?: boolean;
    captured_count?: number;
    messages?: unknown[];
  };
}

function LiveDayTab() {
  const [targetDate, setTargetDate] = useState(() => {
    const d = new Date();
    d.setDate(d.getDate() - 1);
    return d.toISOString().slice(0, 10);
  });
  const [useRealAccounts, setUseRealAccounts] = useState(false);
  const [forceSandbox, setForceSandbox] = useState(true);
  const [result, setResult] = useState<LiveDayResult | null>(null);

  const run = useMutation({
    mutationFn: (body: object) =>
      api<LiveDayResult>("/api/replay/live-day", { method: "POST", body }),
    onSuccess: (data) => setResult(data),
  });

  const submit = () => {
    setResult(null);
    run.mutate({
      target_date: targetDate,
      use_real_accounts: useRealAccounts,
      force_sandbox_feishu: forceSandbox,
    });
  };

  return (
    <div className="space-y-4">
      <div className="px-3 py-2 mono text-[11px] text-ink-tertiary border-l-2 border-line-subtle bg-elevated/30">
        把虚拟时钟设到 target_date，跑一次完整的 EOD pipeline + 撮合。
        默认临时账户克隆，只看流程不落库；勾选「真账户」会写真实 ``data/accounts.db``（生产联调用）。
      </div>

      <Frame title="联调配置" meta="POST /api/replay/live-day">
        <div className="px-4 pb-4 pt-2 space-y-3">
          <div className="grid grid-cols-1 md:grid-cols-12 gap-3">
            <div className="md:col-span-3">
              <span className="label-caps">目标日期</span>
              <div className="mt-1">
                <input
                  type="date"
                  value={targetDate}
                  onChange={(e) => setTargetDate(e.target.value)}
                  className="w-full h-7 px-2 mono text-[12px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
                />
              </div>
            </div>
            <div className="md:col-span-9 flex items-end gap-4 flex-wrap text-[11.5px]">
              <Toggle
                checked={useRealAccounts}
                onChange={setUseRealAccounts}
                label="真账户（会落库 data/accounts.db）"
              />
              <Toggle
                checked={forceSandbox}
                onChange={setForceSandbox}
                label="强制飞书沙盒"
              />
            </div>
          </div>

          {useRealAccounts && (
            <div className="px-3 py-2 mono text-[11px] text-warn border border-warn/40 bg-warn/10">
              ⚠ 真账户模式：信号会真写入 data/accounts.db / pending.db，与生产 EOD
              同等效果。仅在「休市日联调」目的下使用。
            </div>
          )}

          {run.error && <ErrorBanner error={run.error} />}

          <FormActions align="between">
            <div className="text-[10.5px] mono text-ink-tertiary">
              {targetDate} ·{" "}
              {useRealAccounts ? "真账户" : "临时账户"} ·{" "}
              {forceSandbox ? "沙盒推送" : "真飞书"}
            </div>
            <Button
              variant="primary"
              leftIcon={<Play strokeWidth={2} fill="currentColor" />}
              onClick={submit}
              disabled={run.isPending}
            >
              {run.isPending ? "运行中…" : "开始联调"}
            </Button>
          </FormActions>
        </div>
      </Frame>

      {result && (
        <Frame title="联调结果" meta={result.target_date}>
          <div className="px-4 pb-4 pt-2 space-y-3">
            <div className="grid grid-cols-2 md:grid-cols-4 gap-2 mono text-[11.5px]">
              <Stat
                label="EOD 信号"
                value={`${result.eod?.signals_passed ?? 0} 放 / ${result.eod?.signals_blocked ?? 0} 拦`}
              />
              <Stat
                label="处理账户"
                value={result.eod?.accounts_processed?.length ?? 0}
              />
              <Stat
                label="EOD 耗时"
                value={
                  result.eod?.duration_ms != null
                    ? `${result.eod.duration_ms} ms`
                    : "—"
                }
              />
              <Stat
                label="沙盒新增"
                value={result.sandbox?.captured_count ?? 0}
                color="text-accent"
              />
            </div>
            <details className="mono text-[11px]">
              <summary className="cursor-pointer text-ink-tertiary hover:text-ink-secondary">
                展开完整 JSON
              </summary>
              <pre className="mt-2 px-3 py-2 bg-base border border-line-subtle text-[10.5px] overflow-x-auto max-h-[280px]">
                {JSON.stringify(result, null, 2)}
              </pre>
            </details>
          </div>
        </Frame>
      )}
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// helpers
// ─────────────────────────────────────────────────────────── //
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
    <label className="inline-flex items-center gap-1.5 cursor-pointer">
      <input
        type="checkbox"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        className="w-3 h-3"
      />
      <span className="mono text-ink-secondary">{label}</span>
    </label>
  );
}

function Stat({
  label,
  value,
  color,
}: {
  label: string;
  value: number | string;
  color?: string;
}) {
  return (
    <div className="px-2.5 py-2 border border-line-subtle">
      <div className="text-[9.5px] tracking-wider text-ink-muted uppercase">
        {label}
      </div>
      <div className={cn("text-[14px] mt-0.5", color || "text-ink-primary")}>
        {value}
      </div>
    </div>
  );
}

