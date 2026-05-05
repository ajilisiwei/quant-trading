"use client";

/**
 * 盘中回放（时间机器）— Sprint 17.
 *
 * 数据流:
 *  - GET  /api/market/watchlist     → 自选列表（添加对话框选 code）
 *  - GET  /api/strategies           → 策略列表（添加对话框选 strategy_id；只用 AI/DSL）
 *  - POST /api/replay/intraday      → 启动回放，返回 task_id
 *  - SSE  /api/replay/intraday/{task_id}/events → 实时 bar 事件
 *  - GET  /api/replay/intraday/{task_id}/report → 终态报告
 *
 * 回放与生产隔离：
 *  - 临时账户 / 临时 SignalStore / 临时 SubscriptionStore
 *  - 强制飞书沙盒（不发真飞书）
 *  - 全局单任务锁，避免 VirtualClock 争用
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Play, Plus, Trash2 } from "lucide-react";
import { api, subscribeSSE, type ServerEvent } from "@/lib/api";
import { cn } from "@/lib/cn";
import type {
  ListResult,
  Strategy,
  WatchlistItem,
} from "@/lib/types";
import { Frame } from "@/components/domain/Frame";
import { Button } from "@/components/ui/Button";
import { FormActions } from "@/components/ui/FormActions";
import { Select } from "@/components/domain/Select";
import {
  EmptyState,
  ErrorBanner,
  SectionSkeleton,
} from "@/components/domain/States";

type Speed = "instant" | "60x" | "10x" | "realtime";

const SPEED_OPTIONS: { value: Speed; label: string; hint: string }[] = [
  { value: "instant", label: "极速", hint: "尽快跑完" },
  { value: "60x", label: "60×", hint: "5min bar / 5s" },
  { value: "10x", label: "10×", hint: "5min bar / 30s" },
  { value: "realtime", label: "实时", hint: "5min bar / 5min" },
];

interface SubPair {
  code: string;
  strategy_id: string;
}

interface BarEventData {
  bar_time: string;
  bars_loaded?: number;
  triggered_passed: number;
  triggered_blocked?: number;
  signals?: Array<{
    code: string;
    name?: string | null;
    side: string;
    price: number;
    strategy: string;
    reason?: string;
    blocked?: boolean;
  }>;
  index?: number;
  total?: number;
}

interface FinalReport {
  total_bars: number;
  total_passed: number;
  total_blocked: number;
  total_failed: number;
  sandbox_messages: number;
  elapsed_seconds: number;
}

export function IntradayReplayTab() {
  const watchlist = useQuery({
    queryKey: ["market", "watchlist"],
    queryFn: () => api<ListResult<WatchlistItem>>("/api/market/watchlist"),
  });
  const strategies = useQuery({
    queryKey: ["strategies"],
    queryFn: () => api<{ items: Strategy[]; total: number }>("/api/strategies"),
  });

  const [date, setDate] = useState(() => {
    const d = new Date();
    d.setDate(d.getDate() - 1);
    return d.toISOString().slice(0, 10);
  });
  const [speed, setSpeed] = useState<Speed>("instant");
  const [subscriptions, setSubscriptions] = useState<SubPair[]>([]);
  const [push, setPush] = useState(true);
  const [showAdd, setShowAdd] = useState(false);

  const [taskId, setTaskId] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [bars, setBars] = useState<BarEventData[]>([]);
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [report, setReport] = useState<FinalReport | null>(null);
  const [streamError, setStreamError] = useState<string | null>(null);
  const closeRef = useRef<(() => void) | null>(null);

  const startMut = useMutation({
    mutationFn: (body: object) =>
      api<{ task_id: string }>("/api/replay/intraday", {
        method: "POST",
        body,
      }),
    onSuccess: (data) => {
      setTaskId(data.task_id);
    },
  });

  // 订阅 SSE
  useEffect(() => {
    if (!taskId) return;
    setRunning(true);
    setBars([]);
    setProgress(null);
    setReport(null);
    setStreamError(null);

    const close = subscribeSSE(
      `/api/replay/intraday/${taskId}/events`,
      {
        onEvent: (ev: ServerEvent) => {
          const t = ev.type;
          const d = (ev.data ?? {}) as Record<string, unknown>;
          if (t === "bar") {
            const data = d as unknown as BarEventData;
            setBars((prev) => [...prev, data]);
            if (data.index && data.total) {
              setProgress({ done: data.index, total: data.total });
            }
          } else if (t === "done") {
            const summary = (d.summary as FinalReport | undefined) ?? null;
            if (summary) setReport(summary);
            setRunning(false);
          } else if (t === "error") {
            setStreamError(String(d.error ?? "回放失败"));
            setRunning(false);
          }
        },
        onClose: () => {
          setRunning(false);
        },
      },
    );
    closeRef.current = close;
    return () => {
      close();
      closeRef.current = null;
    };
  }, [taskId]);

  const codes = watchlist.data?.items ?? [];
  const wlNameByCode = useMemo(() => {
    const m: Record<string, string> = {};
    for (const w of codes) m[w.code] = w.name || "";
    return m;
  }, [codes]);
  const stratNameById = useMemo(() => {
    const m: Record<string, string> = {};
    for (const s of strategies.data?.items ?? []) m[s.id] = s.name;
    return m;
  }, [strategies.data]);

  // 仅展示 AI/DSL 策略（盘中回放只评估 DSL）
  const aiStrategies = (strategies.data?.items ?? []).filter((s) =>
    s.id.startsWith("dsl_"),
  );

  const formInvalid = !date || subscriptions.length === 0;
  const handleStart = () => {
    if (formInvalid) return;
    startMut.mutate({
      target_date: date,
      granularity: "5min",
      speed,
      subscriptions,
      push,
    });
  };
  const handleReset = () => {
    closeRef.current?.();
    setTaskId(null);
    setRunning(false);
    setBars([]);
    setProgress(null);
    setReport(null);
    setStreamError(null);
    startMut.reset();
  };

  const triggeredBars = bars.filter((b) => b.triggered_passed > 0);

  return (
    <div className="space-y-4">
      <Frame
        title="时间机器配置"
        meta="POST /api/replay/intraday · sandbox-only"
      >
        <div className="px-4 pb-4 pt-2 space-y-4">
          {/* 日期 / 速度 / 推送 */}
          <div className="grid grid-cols-1 md:grid-cols-12 gap-3">
            <Field className="md:col-span-3" label="回放日期">
              <input
                type="date"
                value={date}
                onChange={(e) => setDate(e.target.value)}
                className="w-full h-7 px-2 mono text-[12px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
              />
            </Field>
            <Field className="md:col-span-3" label="回放速度">
              <Select
                size="sm"
                value={speed}
                onChange={(v) => setSpeed(v as Speed)}
                options={SPEED_OPTIONS.map((o) => ({
                  value: o.value,
                  label: `${o.label} · ${o.hint}`,
                }))}
                wrapperClassName="w-full"
              />
            </Field>
            <Field className="md:col-span-2" label="飞书">
              <div className="flex items-center h-7 mono text-[11px]">
                <label className="inline-flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={push}
                    onChange={(e) => setPush(e.target.checked)}
                    className="w-3 h-3"
                  />
                  <span className="text-ink-secondary">沙盒推送</span>
                </label>
              </div>
            </Field>
            <Field
              className="md:col-span-4"
              label={`订阅 (${subscriptions.length})`}
            >
              <div className="flex items-center h-7 gap-1.5">
                <Button
                  variant="ghost"
                  leftIcon={<Plus strokeWidth={1.5} />}
                  onClick={() => setShowAdd(true)}
                >
                  添加订阅
                </Button>
              </div>
            </Field>
          </div>

          {/* 订阅列表（紧凑） */}
          {subscriptions.length > 0 && (
            <div className="border border-line-subtle">
              <table className="w-full text-[12px] mono">
                <thead className="bg-surface">
                  <tr className="border-b border-line-subtle">
                    <Th className="text-left w-[200px]">标的</Th>
                    <Th className="text-left">策略</Th>
                    <Th className="text-right pr-3 w-[60px]">操作</Th>
                  </tr>
                </thead>
                <tbody>
                  {subscriptions.map((s, i) => (
                    <tr
                      key={`${s.code}-${s.strategy_id}-${i}`}
                      className="border-b border-line-subtle last:border-b-0 hover:bg-elevated/40"
                    >
                      <td className="py-1.5 px-3">
                        <span className="text-ink-primary">
                          {wlNameByCode[s.code] || s.code}
                        </span>
                        <span className="text-ink-muted ml-1.5">{s.code}</span>
                      </td>
                      <td className="py-1.5 px-3 text-ink-secondary">
                        {stratNameById[s.strategy_id] || s.strategy_id}
                      </td>
                      <td className="py-1.5 px-3 text-right">
                        <button
                          type="button"
                          onClick={() =>
                            setSubscriptions((prev) =>
                              prev.filter((_, idx) => idx !== i),
                            )
                          }
                          className="text-ink-tertiary hover:text-down"
                          aria-label="移除"
                        >
                          <Trash2 size={14} strokeWidth={1.5} />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {startMut.error && <ErrorBanner error={startMut.error} />}

          <FormActions align="between">
            <div className="text-[10.5px] mono text-ink-tertiary">
              {formInvalid
                ? "选日期 + 至少一条订阅"
                : `${subscriptions.length} 订阅 · ${date} · ${speed}`}
            </div>
            <div className="flex items-center gap-2">
              {(report || streamError) && !running && (
                <Button variant="ghost" onClick={handleReset}>
                  重置
                </Button>
              )}
              <Button
                variant="primary"
                leftIcon={<Play strokeWidth={2} fill="currentColor" />}
                onClick={handleStart}
                disabled={running || formInvalid || startMut.isPending}
              >
                {startMut.isPending
                  ? "提交中…"
                  : running
                  ? "回放中…"
                  : "开始回放"}
              </Button>
            </div>
          </FormActions>
        </div>
      </Frame>

      {/* 进度 + 报告 */}
      {(running || progress || report) && (
        <Frame
          title="进度"
          meta={taskId ? taskId.slice(0, 8) : ""}
        >
          <div className="px-4 pb-4 pt-2 space-y-3">
            {progress && (
              <div>
                <div className="flex items-center justify-between mono text-[10.5px] text-ink-tertiary mb-1">
                  <span>
                    {progress.done} / {progress.total} bar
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

            {report && (
              <div className="grid grid-cols-2 md:grid-cols-5 gap-2 mono text-[11.5px]">
                <Stat label="总 bar" value={report.total_bars} />
                <Stat
                  label="放行"
                  value={report.total_passed}
                  color="text-up"
                />
                <Stat
                  label="拦截"
                  value={report.total_blocked}
                  color="text-down"
                />
                <Stat
                  label="沙盒推送"
                  value={report.sandbox_messages}
                />
                <Stat
                  label="耗时"
                  value={`${report.elapsed_seconds.toFixed(2)}s`}
                />
              </div>
            )}
          </div>
        </Frame>
      )}

      {/* 命中信号事件流 */}
      {(running || triggeredBars.length > 0) && (
        <Frame
          title="命中信号"
          meta={`${triggeredBars.length} 根 bar 触发`}
        >
          <div className="px-2 pb-3 pt-1">
            {triggeredBars.length === 0 && running && (
              <div className="text-[11px] text-ink-tertiary py-3 px-3">
                等待信号…
              </div>
            )}
            {triggeredBars.length === 0 && !running && bars.length > 0 && (
              <EmptyState
                title="无命中信号"
                description="本日订阅的策略 × 标的均未触发"
              />
            )}
            {triggeredBars.length > 0 && (
              <ul className="overflow-y-auto max-h-[calc(100vh-440px)] min-h-[160px] divide-y divide-line-subtle">
                {triggeredBars
                  .slice()
                  .reverse()
                  .map((b, i) => (
                    <li
                      key={`${b.bar_time}-${i}`}
                      className="px-3 py-2 hover:bg-elevated/40"
                    >
                      <div className="flex items-center gap-3 mono text-[11.5px]">
                        <span className="text-accent">💥</span>
                        <span className="text-ink-tertiary w-[140px]">
                          {b.bar_time.replace("T", " ").slice(5)}
                        </span>
                        <span className="text-ink-secondary">
                          {b.triggered_passed} 信号
                        </span>
                      </div>
                      {b.signals && b.signals.length > 0 && (
                        <ul className="mt-1.5 ml-7 space-y-0.5">
                          {b.signals.map((s, j) => (
                            <li
                              key={j}
                              className="mono text-[11px] text-ink-secondary"
                            >
                              <span
                                className={cn(
                                  "px-1.5 h-4 inline-flex items-center mr-2 text-[10px]",
                                  s.side === "BUY"
                                    ? "bg-up/15 text-up"
                                    : "bg-down/15 text-down",
                                )}
                              >
                                {s.side}
                              </span>
                              <span className="text-ink-primary">
                                {s.code}
                              </span>
                              <span className="text-ink-muted ml-1.5">
                                @ {s.price.toFixed(2)}
                              </span>
                              <span className="text-ink-tertiary ml-1.5">
                                · {s.strategy}
                              </span>
                              {s.reason && (
                                <span className="text-ink-tertiary ml-2 truncate">
                                  · {s.reason}
                                </span>
                              )}
                            </li>
                          ))}
                        </ul>
                      )}
                    </li>
                  ))}
              </ul>
            )}
          </div>
        </Frame>
      )}

      {showAdd && (
        <AddSubDialog
          watchlist={codes}
          strategies={aiStrategies}
          onClose={() => setShowAdd(false)}
          onAdd={(pair) => {
            setSubscriptions((prev) => {
              if (
                prev.some(
                  (p) =>
                    p.code === pair.code && p.strategy_id === pair.strategy_id,
                )
              )
                return prev;
              return [...prev, pair];
            });
            setShowAdd(false);
          }}
        />
      )}
    </div>
  );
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

function Th({
  children,
  className,
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <th
      className={cn(
        "label-caps py-2 px-3 font-medium text-[10.5px]",
        className,
      )}
    >
      {children}
    </th>
  );
}

// ─────────────────────────────────────────────────────────── //
// 添加订阅对话框
// ─────────────────────────────────────────────────────────── //
function AddSubDialog({
  watchlist,
  strategies,
  onClose,
  onAdd,
}: {
  watchlist: WatchlistItem[];
  strategies: Strategy[];
  onClose: () => void;
  onAdd: (pair: SubPair) => void;
}) {
  const [code, setCode] = useState(watchlist[0]?.code ?? "");
  const [strategyId, setStrategyId] = useState(strategies[0]?.id ?? "");
  const valid = code && strategyId;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-base/80 backdrop-blur"
      role="dialog"
      aria-modal="true"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-[460px] bg-surface border border-line-subtle">
        <header className="flex items-center justify-between px-4 py-3 border-b border-line-subtle">
          <h2 className="text-[14px] font-medium tracking-tight">
            添加回放订阅
          </h2>
          <button
            type="button"
            onClick={onClose}
            className="text-ink-tertiary hover:text-ink-primary mono text-[14px]"
            aria-label="关闭"
          >
            ✕
          </button>
        </header>
        <div className="p-4 space-y-3">
          <Field label="标的（自选列表）">
            {watchlist.length === 0 ? (
              <div className="mono text-[11px] text-down">
                自选列表为空
              </div>
            ) : (
              <Select
                value={code}
                onChange={(v) => setCode(String(v))}
                options={watchlist.map((w) => ({
                  value: w.code,
                  label: w.name ? `${w.name}(${w.code})` : w.code,
                }))}
                wrapperClassName="w-full"
              />
            )}
          </Field>
          <Field label="策略 (AI/DSL only)">
            {strategies.length === 0 ? (
              <div className="mono text-[11px] text-down">
                暂无 promoted AI 策略
              </div>
            ) : (
              <Select
                value={strategyId}
                onChange={(v) => setStrategyId(String(v))}
                options={strategies.map((s) => ({
                  value: s.id,
                  label: s.name,
                }))}
                wrapperClassName="w-full"
              />
            )}
          </Field>
          <p className="mono text-[10px] text-ink-tertiary">
            盘中回放只评估 AI/DSL 策略；静态策略仅 EOD 扫描。
          </p>
        </div>
        <footer className="flex items-center justify-end gap-2 px-4 py-3 border-t border-line-subtle bg-base/40">
          <Button variant="ghost" onClick={onClose}>
            取消
          </Button>
          <Button
            variant="primary"
            disabled={!valid}
            onClick={() => onAdd({ code, strategy_id: strategyId })}
          >
            添加
          </Button>
        </footer>
      </div>
    </div>
  );
}
