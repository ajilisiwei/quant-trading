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
  AccountSpec,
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
import { Tabs } from "@/components/domain/Tabs";
import { TabPanel } from "@/components/ui/TabPanel";
import { IntradayReplayTab } from "@/components/domain/IntradayReplayTab";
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
import { StockLink } from "@/components/domain/StockLink";
import {
  EmptyState,
  ErrorBanner,
  SectionSkeleton,
} from "@/components/domain/States";
import { Pagination, type PageSize } from "@/components/domain/Pagination";
import { ExportCsvButton } from "@/components/ui/ExportCsvButton";
import { Button } from "@/components/ui/Button";
import { FormActions } from "@/components/ui/FormActions";
import { useConfirm } from "@/components/ui/ConfirmProvider";
import {
  ResizableTable,
  type ResizableColumn,
} from "@/components/ui/ResizableTable";

// ─────────────────────────────────────────────────────────── //
// 默认账户预设
// ─────────────────────────────────────────────────────────── //
interface DraftAccount {
  name: string;
  initial_cash: number;
  strategy_id: string;
  description: string;
}

// 默认账户列表为空 —— 用户每次通过「从账户管理导入」或「+ 添加账户」自行配置.
// 之前 4 个默认账户（保守/进攻/HS300/手动）已废弃，避免每次回放都跑一堆无关账户.
const DEFAULT_ACCOUNTS: DraftAccount[] = [];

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
type ReplayTabId = "daily" | "intraday" | "live-day";

export default function ReplayPage() {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const [tab, setTab] = useState<ReplayTabId>("daily");
  const [startDate, setStartDate] = useState(DEFAULT_START);
  const [endDate, setEndDate] = useState(DEFAULT_END);
  const [accounts, setAccounts] = useState<DraftAccount[]>(DEFAULT_ACCOUNTS);
  // Sprint 16 单股回放：targetCode 是唯一回放标的（6 位代码）
  // 之前的 watchlistMode + customWatchlist 多选模式已废弃
  const [targetCode, setTargetCode] = useState("");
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
  const configRef = useRef<HTMLDivElement | null>(null);
  const [loadFlash, setLoadFlash] = useState<string | null>(null);
  useEffect(() => {
    if (!loadFlash) return;
    const t = setTimeout(() => setLoadFlash(null), 2500);
    return () => clearTimeout(t);
  }, [loadFlash]);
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
      // 始终单股 = [targetCode]
      watchlist: [targetCode.trim()],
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
    !/^\d{6}$/.test(targetCode.trim()) ||
    startDate > endDate;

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
            目标：<span className="text-ink-secondary">验证生产链路</span>。
            <span className="text-ink-tertiary"> 真账户 / 真风控 / 真撮合 / 飞书强制沙盒 / 写 signals.db。</span>
            <span className="mx-2 text-ink-muted">|</span>
            要快速比策略请去
            <span className="text-accent"> 策略评测</span>
          </span>
        }
      />

      <Tabs
        active={tab}
        onChange={(id) => setTab(id as ReplayTabId)}
        tabs={[
          { id: "daily", label: "日级演练" },
          { id: "intraday", label: "盘中演练" },
          { id: "live-day", label: "休市日联调" },
        ]}
      />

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

      <TabPanel active={tab === "daily"}>
      <div className="space-y-5">
      <div className="px-3 py-2 mono text-[11px] text-ink-tertiary border-l-2 border-line-subtle bg-elevated/30">
        多账户 + 多策略并行，按日推进 EOD pipeline，写入临时 SQLite 账户、风控真跑、飞书强制沙盒。
        看历史 N 天里多个策略账户的真实净值曲线。
      </div>

      {/* 配置区 */}
      <div ref={configRef}>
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

          <TargetStockPicker
            value={targetCode}
            onChange={setTargetCode}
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

          <ApplicableCodesNotice
            targetCode={targetCode}
            accounts={accounts}
            strategies={strategies.data?.items ?? []}
          />

          {startMutation.error && <ErrorBanner error={startMutation.error} />}

          <FormActions align="between">
            <div className="text-[10.5px] mono text-ink-tertiary">
              {formInvalid
                ? "请补全账户、标的与日期"
                : `${accounts.length} 个账户 · 标的 ${targetCode.trim()} · ${startDate} → ${endDate}`}
            </div>
            <div className="flex items-center gap-2">
              {(report || streamError) && !running && (
                <Button
                  variant="ghost"
                  leftIcon={<RefreshCw strokeWidth={1.75} />}
                  onClick={handleClear}
                >
                  重置
                </Button>
              )}
              <Button
                variant="primary"
                leftIcon={<Play strokeWidth={2} fill="currentColor" />}
                onClick={handleStart}
                disabled={running || formInvalid || startMutation.isPending}
              >
                {startMutation.isPending ? "提交中…" : "开始回放"}
              </Button>
            </div>
          </FormActions>
          {loadFlash && (
            <div className="mt-2 px-3 py-1.5 bg-accent/10 border border-accent/40 text-accent text-[11px] flex items-center gap-2">
              <RefreshCw className="w-3 h-3" strokeWidth={2} />
              {loadFlash}
            </div>
          )}
        </div>
      </Frame>
      </div>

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
                  const accountsCount = it.config?.accounts?.length ?? 0;
                  setLoadFlash(
                    `已载入 ${it.config?.start_date ?? ""} → ${
                      it.config?.end_date ?? ""
                    } · ${accountsCount} 账户，可调整后点「开始回放」`,
                  );
                  // 滚到配置区，让用户看到状态变化
                  requestAnimationFrame(() => {
                    configRef.current?.scrollIntoView({
                      behavior: "smooth",
                      block: "start",
                    });
                  });
                }}
                onDelete={async (taskId) => {
                  const ok = await confirm({
                    title: "删除回放历史",
                    description: `将删除 data/replay_history/${taskId}.json。该操作不可恢复，但不影响其它账户 / 数据。`,
                    confirmLabel: "删除",
                    tone: "danger",
                  });
                  if (!ok) return;
                  try {
                    await api(`/api/replay/${taskId}`, { method: "DELETE" });
                    qc.invalidateQueries({ queryKey: ["replay", "history"] });
                  } catch (e) {
                    console.error("删除回放历史失败", e);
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
      </TabPanel>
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
        <div className="flex items-center gap-2">
          <ImportFromAccountsButton
            existingNames={new Set(accounts.map((a) => a.name))}
            onPick={(picked) => onChange([...accounts, ...picked])}
          />
          <button
            type="button"
            onClick={add}
            className="h-6 px-2 text-[11px] border border-accent/60 text-accent hover:bg-accent/10 flex items-center gap-1"
          >
            <Plus className="w-3 h-3" strokeWidth={2} />
            添加账户
          </button>
        </div>
      </div>
      <div className="border border-line-subtle">
        {/* sm+ 表头（手机端隐藏，下方用堆叠卡片） */}
        <div className="hidden sm:grid grid-cols-[24px_minmax(160px,1fr)_140px_minmax(220px,2fr)_28px] gap-px bg-line-subtle text-[10px]">
          <CellHead>#</CellHead>
          <CellHead>账户名</CellHead>
          <CellHead>初始资金</CellHead>
          <CellHead>策略</CellHead>
          <CellHead>·</CellHead>
        </div>
        <div className="divide-y divide-line-subtle">
          {accounts.map((a, i) => (
            <div
              key={i}
              className={cn(
                // sm+ 横向 grid 同上
                "sm:grid sm:grid-cols-[24px_minmax(160px,1fr)_140px_minmax(220px,2fr)_28px] sm:items-center",
                // 手机端：卡片式垂直堆叠
                "flex flex-col gap-2 px-3 py-3 sm:gap-0 sm:px-0 sm:py-0",
              )}
            >
              {/* 序号 + 删除：手机上同行；sm+ 各自占格 */}
              <div className="flex items-center justify-between sm:contents">
                <div className="px-2 mono text-[10.5px] text-ink-tertiary">
                  #{i + 1}
                </div>
                <button
                  type="button"
                  onClick={() => remove(i)}
                  aria-label="删除"
                  className="h-8 flex items-center justify-center text-ink-tertiary hover:text-down sm:order-last"
                >
                  <Trash2 className="w-3 h-3" strokeWidth={1.5} />
                </button>
              </div>
              <FieldOnMobile label="账户名">
                <input
                  type="text"
                  value={a.name}
                  onChange={(e) => update(i, { name: e.target.value })}
                  className="w-full h-8 px-2 bg-base text-[12px] mono text-ink-primary focus:outline-none focus:bg-elevated border border-line-subtle sm:border-0 focus:border-accent sm:focus:border-0"
                />
              </FieldOnMobile>
              <FieldOnMobile label="初始资金">
                <input
                  type="number"
                  value={a.initial_cash}
                  min={0}
                  step={1000}
                  onChange={(e) =>
                    update(i, { initial_cash: Number(e.target.value) || 0 })
                  }
                  className="w-full h-8 px-2 bg-base text-[12px] mono text-ink-primary focus:outline-none focus:bg-elevated border border-line-subtle sm:border-0 focus:border-accent sm:focus:border-0"
                />
              </FieldOnMobile>
              <FieldOnMobile label="策略">
                <Select
                  value={a.strategy_id}
                  onChange={(v) => update(i, { strategy_id: v })}
                  options={options}
                  size="sm"
                  wrapperClassName="w-full"
                  className="h-8"
                />
              </FieldOnMobile>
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

/**
 * 手机端给字段加 label 头；sm+ 隐藏 label（用 sm: 修饰符），让外层 grid 直接控制对齐.
 */
function FieldOnMobile({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex items-center gap-2 sm:contents">
      <span className="label-caps text-ink-tertiary w-16 flex-shrink-0 sm:hidden">
        {label}
      </span>
      <div className="flex-1 min-w-0 sm:contents">{children}</div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 「从账户管理导入」—— 复用真实账户的 name+strategy_id+initial_cash
// 真实账户不动，仅作为本次回放的临时克隆
// ─────────────────────────────────────────────────────────── //
function ImportFromAccountsButton({
  existingNames,
  onPick,
}: {
  existingNames: Set<string>;
  onPick: (picked: DraftAccount[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const wrapRef = useRef<HTMLDivElement | null>(null);

  const list = useQuery({
    queryKey: ["accounts", "for-replay-import"],
    queryFn: () =>
      api<ListResult<AccountSpec>>("/api/accounts?include_archived=false"),
    enabled: open,
    staleTime: 30_000,
  });

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);

  const toggle = (id: number) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const submit = () => {
    const items = (list.data?.items ?? []).filter((a) => selected.has(a.id));
    const picked: DraftAccount[] = items.map((a) => {
      let name = a.name;
      let n = 2;
      while (existingNames.has(name)) {
        name = `${a.name} (${n})`;
        n += 1;
      }
      return {
        name,
        initial_cash: a.initial_cash,
        strategy_id: a.strategy_id,
        description: a.description ?? "",
      };
    });
    if (picked.length > 0) onPick(picked);
    setSelected(new Set());
    setOpen(false);
  };

  return (
    <div ref={wrapRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="h-6 px-2 text-[11px] border border-line-subtle hover:border-line text-ink-secondary hover:text-ink-primary flex items-center gap-1"
        title="从「账户管理」导入：克隆 name + strategy_id + initial_cash 作为临时回放账户"
      >
        从账户管理导入 ▾
      </button>
      {open && (
        <div className="absolute right-0 top-full mt-1 z-50 w-[320px] bg-elevated border border-line shadow-[0_8px_24px_rgba(0,0,0,0.5)]">
          <div className="px-3 py-2 border-b border-line-subtle text-[10.5px] text-ink-tertiary leading-relaxed">
            勾选后导入；真实账户不会被修改 · 名称重复自动加序号
          </div>
          <div className="max-h-[260px] overflow-y-auto">
            {list.isLoading && (
              <div className="px-3 py-3 text-[11px] text-ink-tertiary">
                加载中…
              </div>
            )}
            {list.data && list.data.items.length === 0 && (
              <div className="px-3 py-3 text-[11px] text-ink-tertiary">
                尚无账户，先去「账户」页创建
              </div>
            )}
            {list.data?.items.map((a) => (
              <label
                key={a.id}
                className="flex items-center gap-2 px-3 h-9 cursor-pointer hover:bg-base"
              >
                <input
                  type="checkbox"
                  checked={selected.has(a.id)}
                  onChange={() => toggle(a.id)}
                />
                <span className="flex-1 truncate text-[11.5px]">
                  {a.name}{" "}
                  <span className="text-ink-tertiary">· {a.strategy_id}</span>
                </span>
                <span className="mono text-[10px] text-ink-tertiary">
                  {(a.initial_cash / 10000).toFixed(0)} 万
                </span>
              </label>
            ))}
          </div>
          <div className="px-3 py-2 border-t border-line-subtle flex items-center justify-between">
            <span className="text-[10.5px] text-ink-tertiary">
              已选 {selected.size}
            </span>
            <Button
              variant="primary"
              size="sm"
              onClick={submit}
              disabled={selected.size === 0}
            >
              导入
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

/**
 * 单股回放：从 watchlist 选 1 只 或 手填 1 个 6 位代码.
 *
 * Sprint 16 简化：每次回放只针对单只股票（多账户 × 同一标的，对比策略表现）。
 * 之前的"watchlist 全量"+"自定义多 codes"模式已废弃。
 */
function TargetStockPicker({
  value,
  onChange,
}: {
  value: string;
  onChange: (code: string) => void;
}) {
  const watchlist = useQuery({
    queryKey: ["market", "watchlist"],
    queryFn: () =>
      api<ListResult<{ code: string; name: string; market: string }>>(
        "/api/market/watchlist",
      ),
    staleTime: 60_000,
  });

  const codeValid = /^\d{6}$/.test(value.trim());
  const wlItems = watchlist.data?.items ?? [];
  const inWatchlist = wlItems.some((it) => it.code === value.trim());
  const matchedName =
    wlItems.find((it) => it.code === value.trim())?.name ?? "";

  return (
    <div>
      <div className="label-caps mb-1.5">回放标的（单只股票）</div>
      <div className="flex items-start gap-2 flex-wrap">
        {/* 从 watchlist 选 */}
        <Select
          value={inWatchlist ? value.trim() : ""}
          onChange={(v) => onChange(String(v))}
          options={[
            { value: "", label: "—— 从自选列表选 ——" },
            ...wlItems.map((it) => ({
              value: it.code,
              label: `${it.code} · ${it.name || it.code}`,
            })),
          ]}
          wrapperClassName="w-[260px]"
        />
        <span className="text-[10.5px] text-ink-tertiary self-center">或</span>
        {/* 手输 6 位代码 */}
        <input
          type="text"
          value={value}
          onChange={(e) =>
            onChange(e.target.value.replace(/[^\d]/g, "").slice(0, 6))
          }
          placeholder="手输 6 位代码（如 600519）"
          maxLength={6}
          className="w-[180px] h-7 px-2 mono text-[11.5px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent placeholder:text-ink-muted"
        />
        {value && !codeValid && (
          <span className="self-center text-[10.5px] text-down">
            必须 6 位数字
          </span>
        )}
        {codeValid && (
          <span className="self-center mono text-[10.5px] text-ink-tertiary">
            → 标的: <span className="text-ink-primary">{value.trim()}</span>
            {matchedName && (
              <span className="text-ink-secondary"> · {matchedName}</span>
            )}
            {!inWatchlist && (
              <span className="ml-1 text-warn">(不在自选列表)</span>
            )}
          </span>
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
      <div className="border border-line-subtle">
        <ResizableTable
          storageKey="replay.metrics"
          columns={[
            {
              key: "name",
              header: "账户",
              width: 140,
              cell: (r) => <span className="text-ink-primary">{r.name}</span>,
            },
            {
              key: "strategy",
              header: "策略",
              width: 140,
              cell: (r) => (
                <span className="mono text-[10.5px] text-ink-tertiary">
                  {r.strategy}
                </span>
              ),
            },
            {
              key: "total_return",
              header: "总收益%",
              width: 100,
              align: "right",
              cell: (r) => (
                <span
                  className={cn("mono", changeColor(r.total_return_pct))}
                >
                  {formatPercent(r.total_return_pct)}
                </span>
              ),
            },
            {
              key: "annual_return",
              header: "年化%",
              width: 100,
              align: "right",
              cell: (r) => (
                <span
                  className={cn("mono", changeColor(r.annual_return_pct))}
                >
                  {formatPercent(r.annual_return_pct)}
                </span>
              ),
            },
            {
              key: "max_dd",
              header: "最大回撤",
              width: 100,
              align: "right",
              cell: (r) => (
                <span className="mono text-down">
                  {formatPercent(r.max_drawdown_pct, { sign: false })}
                </span>
              ),
            },
            {
              key: "sharpe",
              header: "Sharpe",
              width: 80,
              align: "right",
              cell: (r) => (
                <span className="mono">
                  {Number.isFinite(r.sharpe_ratio)
                    ? r.sharpe_ratio.toFixed(2)
                    : "—"}
                </span>
              ),
            },
          ]}
          rows={rows}
          rowKey={(r) => r.aid}
        />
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
  onDelete,
}: {
  items: ReplayHistoryItem[];
  onLoad: (it: ReplayHistoryItem) => void;
  onDelete: (taskId: string) => void;
}) {
  // 用 watchlist 反查股票名称（同 key React Query 自动 dedupe）
  const watchlist = useQuery({
    queryKey: ["market", "watchlist"],
    queryFn: () =>
      api<ListResult<{ code: string; name: string; market: string }>>(
        "/api/market/watchlist",
      ),
    staleTime: 60_000,
  });
  const nameByCode = (watchlist.data?.items ?? []).reduce<
    Record<string, string>
  >((acc, it) => {
    if (it.code) acc[it.code] = it.name || "";
    return acc;
  }, {});

  const cols: ResizableColumn<ReplayHistoryItem>[] = [
    {
      key: "range",
      header: "区间",
      width: 220,
      cell: (it) => {
        const cfg = it.config ?? {};
        return (
          <span className="mono text-ink-primary">
            {cfg.start_date ?? "—"}{" "}
            <span className="text-ink-muted">→</span> {cfg.end_date ?? "—"}
          </span>
        );
      },
    },
    {
      key: "target",
      header: "标的",
      width: 180,
      cell: (it) => {
        const wl = it.config?.watchlist ?? [];
        if (!wl.length) {
          return <span className="text-ink-muted">全自选列表</span>;
        }
        // Sprint 16 单股回放后基本就 1 只；老历史可能多只
        if (wl.length === 1) {
          const code = String(wl[0]);
          const name = nameByCode[code] ?? "";
          return (
            <StockLink code={code} name={name}>
              <span className="text-ink-primary">
                {name ? `${name}(${code})` : code}
              </span>
            </StockLink>
          );
        }
        return (
          <span className="mono text-ink-secondary truncate" title={wl.join(", ")}>
            {wl.length} 只
          </span>
        );
      },
    },
    {
      key: "account_names",
      header: "账户名",
      width: 200,
      cell: (it) => {
        const accs = it.config?.accounts ?? [];
        if (!accs.length) return <span className="text-ink-muted">—</span>;
        const names = accs.map((a) => a.name).filter(Boolean);
        const display = names.slice(0, 3).join(" / ");
        const tooltip = names.join(", ");
        return (
          <span className="text-ink-secondary truncate" title={tooltip}>
            {display}
            {names.length > 3 && (
              <span className="text-ink-muted"> +{names.length - 3}</span>
            )}
          </span>
        );
      },
    },
    {
      key: "accounts_count",
      header: "账户数",
      width: 70,
      align: "right",
      cell: (it) => (
        <span className="mono text-ink-tertiary">
          {it.config?.accounts?.length ?? 0}
        </span>
      ),
    },
    {
      key: "elapsed",
      header: "耗时",
      width: 70,
      align: "right",
      cell: (it) => (
        <span className="mono text-ink-tertiary">
          {it.elapsed_seconds != null
            ? `${it.elapsed_seconds.toFixed(1)}s`
            : "—"}
        </span>
      ),
    },
    {
      key: "summary",
      header: "账户收益",
      width: 320,
      cell: (it) => {
        const entries = Object.entries(it.metrics ?? {});
        if (entries.length === 0) return <span className="text-ink-muted">—</span>;
        return (
          <div className="flex items-center gap-3 flex-wrap mono text-[10.5px]">
            {entries.slice(0, 4).map(([aid, m]) => (
              <span key={aid} className="text-ink-tertiary">
                {it.accounts_final?.[aid]?.name ?? `#${aid}`}{" "}
                <span className={changeColor(m.total_return_pct)}>
                  {formatPercent(m.total_return_pct)}
                </span>
              </span>
            ))}
            {entries.length > 4 && (
              <span className="text-ink-muted">+{entries.length - 4}</span>
            )}
          </div>
        );
      },
    },
    {
      key: "mtime",
      header: "创建",
      width: 110,
      align: "right",
      cell: (it) => (
        <span className="mono text-[10.5px] text-ink-muted">
          {it.mtime
            ? formatRelativeTime(new Date(it.mtime * 1000).toISOString())
            : "—"}
        </span>
      ),
    },
    {
      key: "actions",
      header: "操作",
      width: 130,
      align: "right",
      cell: (it) => (
        <div className="inline-flex items-center gap-2 justify-end">
          <button
            type="button"
            onClick={() => onLoad(it)}
            className="text-ink-tertiary hover:text-accent"
            aria-label="载入此回放配置到顶部表单"
            title="载入配置"
          >
            <RefreshCw className="w-3 h-3" strokeWidth={1.75} />
          </button>
          {it.task_id && (
            <button
              type="button"
              onClick={() => onDelete(it.task_id as string)}
              className="text-ink-tertiary hover:text-down"
              aria-label={`删除 ${it.task_id}`}
              title="删除该历史记录"
            >
              <Trash2 className="w-3 h-3" strokeWidth={1.75} />
            </button>
          )}
        </div>
      ),
    },
  ];

  return (
    <div className="border-t border-line-subtle max-h-[calc(100vh-540px)] min-h-[260px] overflow-y-auto">
      <ResizableTable
        storageKey="replay.history"
        columns={cols}
        rows={items}
        rowKey={(it, i) => it.task_id ?? `row-${i}`}
        className="min-w-[820px]"
      />
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 休市日联调 (live-day) — 把虚拟时钟设到 target_date 跑一次完整 EOD pipeline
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

// ─────────────────────────────────────────────────────────── //
// 适用标的软约束警告 (Sprint 17) — 选了不在 strategy.applicable_codes 内的 code 时提示
// ─────────────────────────────────────────────────────────── //
function ApplicableCodesNotice({
  targetCode,
  accounts,
  strategies,
}: {
  targetCode: string;
  accounts: DraftAccount[];
  strategies: Strategy[];
}) {
  const code = targetCode.trim();
  if (!code || !/^\d{6}$/.test(code)) return null;
  const stratById = new Map(strategies.map((s) => [s.id, s]));
  const violations: { account: string; strategy: string; allowed: string[] }[] = [];
  for (const a of accounts) {
    const s = stratById.get(a.strategy_id);
    const allowed = s?.applicable_codes;
    if (
      Array.isArray(allowed) &&
      allowed.length > 0 &&
      !allowed.includes(code)
    ) {
      violations.push({
        account: a.name || "(未命名)",
        strategy: s?.name ?? a.strategy_id,
        allowed,
      });
    }
  }
  if (violations.length === 0) return null;
  return (
    <div
      className="mono text-[11px] px-3 py-2 border border-warn/40 bg-warn/10 text-warn space-y-1"
      data-testid="applicable-codes-notice"
    >
      <div className="font-medium">
        ⚠ 适用标的不匹配（软约束 · 仍可演练，结果可能不准确）
      </div>
      {violations.map((v, i) => (
        <div key={i} className="text-[10.5px] text-ink-secondary">
          账户 <span className="text-ink-primary">{v.account}</span> 的策略{" "}
          <span className="text-ink-primary">{v.strategy}</span> 仅声明适用于{" "}
          <span className="text-ink-primary">{v.allowed.join(" / ")}</span>，
          当前回放标的 <span className="text-ink-primary">{code}</span>{" "}
          不在白名单内
        </div>
      ))}
    </div>
  );
}
