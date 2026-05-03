"use client";

import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Wand2, Rocket, Trash2, History, GitBranch } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type {
  ListResult,
  NLStrategy,
  NLStrategyDryRun,
  NLStrategyReplay,
} from "@/lib/types";
import { PageHeader } from "@/components/domain/PageHeader";
import { Frame } from "@/components/domain/Frame";
import { ErrorBanner, EmptyState, SectionSkeleton } from "@/components/domain/States";
import { Markdown } from "@/components/ui/Markdown";
import { useConfirm } from "@/components/ui/ConfirmProvider";
import { Button } from "@/components/ui/Button";

/**
 * 「AI 策略」三栏页面：左 列表 / 中 编辑器 / 右 版本树.
 *
 * 流程：
 * 1. 左侧列表：每个 name 取最新版（promoted 用 ✓ 标识）
 * 2. 中栏：自然语言输入 → POST /build；选中现有策略可继续 /iterate
 * 3. 右栏：当前 name 的版本树 + 该版本的 replay 历史
 */
export default function StrategiesPage() {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const [activeId, setActiveId] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  const draftRef = useRef<HTMLTextAreaElement | null>(null);
  // 仅首次加载时自动选中第一个策略；用户主动点"新建策略"清空后不再自动跳回
  const initialAutoSelectDone = useRef(false);

  const list = useQuery({
    queryKey: ["llm", "strategies"],
    queryFn: () => api<ListResult<NLStrategy>>("/api/llm/strategy"),
  });

  useEffect(() => {
    if (
      !initialAutoSelectDone.current &&
      activeId == null &&
      list.data?.items.length
    ) {
      setActiveId(list.data.items[0].id);
      initialAutoSelectDone.current = true;
    }
  }, [list.data, activeId]);

  const detail = useQuery({
    queryKey: ["llm", "strategy", activeId],
    queryFn: () => api<NLStrategy>(`/api/llm/strategy/${activeId}`),
    enabled: activeId != null,
  });

  const versions = useQuery({
    queryKey: ["llm", "strategy", activeId, "versions"],
    queryFn: () =>
      api<ListResult<NLStrategy>>(`/api/llm/strategy/${activeId}/versions`),
    enabled: activeId != null,
  });

  const replays = useQuery({
    queryKey: ["llm", "strategy", activeId, "replays"],
    queryFn: () =>
      api<ListResult<NLStrategyReplay>>(`/api/llm/strategy/${activeId}/replays`),
    enabled: activeId != null,
  });

  const buildMut = useMutation({
    mutationFn: (description: string) =>
      api<NLStrategy>("/api/llm/strategy/build", {
        method: "POST",
        body: { description },
      }),
    onSuccess: (data) => {
      setActiveId(data.id);
      setDraft("");
      qc.invalidateQueries({ queryKey: ["llm", "strategies"] });
    },
  });

  const iterateMut = useMutation({
    mutationFn: (vars: { parent_id: number; instruction: string }) =>
      api<NLStrategy>(`/api/llm/strategy/iterate/${vars.parent_id}`, {
        method: "POST",
        body: { instruction: vars.instruction },
      }),
    onSuccess: (data) => {
      setActiveId(data.id);
      setDraft("");
      qc.invalidateQueries({ queryKey: ["llm", "strategies"] });
      qc.invalidateQueries({ queryKey: ["llm", "strategy"] });
    },
  });

  const promoteMut = useMutation({
    mutationFn: (id: number) =>
      api(`/api/llm/strategy/${id}/promote`, { method: "POST", body: {} }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["llm"] });
    },
  });

  const archiveMut = useMutation({
    mutationFn: (id: number) =>
      api(`/api/llm/strategy/${id}`, { method: "DELETE" }),
    onSuccess: (_d, id) => {
      qc.invalidateQueries({ queryKey: ["llm", "strategies"] });
      if (activeId === id) setActiveId(null);
    },
  });

  const submit = () => {
    if (!draft.trim() || buildMut.isPending || iterateMut.isPending) return;
    if (activeId == null) {
      buildMut.mutate(draft);
    } else {
      iterateMut.mutate({ parent_id: activeId, instruction: draft });
    }
  };

  return (
    <div>
      <PageHeader
        title="AI 策略"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            DSL · NO-CODE
          </span>
        }
        meta={
          <span>
            AI 生成策略 → 严格 DSL → 编译为 backtrader 子类（无 exec/eval）
          </span>
        }
        actions={
          <Button
            variant="ghost"
            leftIcon={<Plus strokeWidth={1.5} />}
            onClick={() => {
              setActiveId(null);
              setDraft("");
              initialAutoSelectDone.current = true;
              requestAnimationFrame(() => {
                draftRef.current?.focus();
                draftRef.current?.scrollIntoView({
                  behavior: "smooth",
                  block: "center",
                });
              });
            }}
          >
            新建策略
          </Button>
        }
      />

      <div className="grid grid-cols-1 lg:grid-cols-[260px_minmax(0,1fr)_320px] gap-4">
        {/* 左：列表 */}
        <StrategyList
          items={list.data?.items ?? []}
          loading={list.isLoading}
          activeId={activeId}
          onSelect={(id) => {
            setActiveId(id);
            setDraft("");
          }}
          onArchive={async (id, name) => {
            const ok = await confirm({
              title: "归档策略",
              description: `策略「${name}」将从默认列表隐藏。已 promote 的版本会同时撤销注册（不再用于回测 / 信号扫描）。`,
              confirmLabel: "归档",
              tone: "danger",
            });
            if (ok) archiveMut.mutate(id);
          }}
        />

        {/* 中：编辑器 + 详情 */}
        <div className="flex flex-col gap-4 min-w-0">
          <Frame
            title={activeId ? "迭代修改" : "新建策略"}
            meta={activeId ? `parent=${activeId}` : ""}
          >
            <div className="px-3 pb-3 flex flex-col gap-3">
              <textarea
                ref={draftRef}
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                rows={5}
                placeholder={
                  activeId
                    ? "用自然语言描述本次想改什么 · 例如「把 RSI 阈值改成 25」「加一个 ATR 止损」"
                    : "用自然语言描述策略 · 例如「RSI 跌破 30 买入，涨过 70 或持仓 10 天卖出，止损 5%」"
                }
                className="w-full resize-y px-3 py-2 mono text-[12.5px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent placeholder:text-ink-muted"
              />
              {/* Sprint 13 智能模板：基于 dry-run warnings 一键填充 */}
              {activeId &&
                detail.data?.dry_run?.warnings &&
                detail.data.dry_run.warnings.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setDraft(_buildIterationTemplate(detail.data!))}
                    className="self-start mono text-[10.5px] text-accent hover:text-accent-hover"
                  >
                    ↺ 用 dry-run 反馈填充输入框
                  </button>
                )}
              <div className="flex items-center justify-between">
                <span className="mono text-[10.5px] text-ink-muted">
                  {draft.length} 字 · ⌘+Enter 提交
                </span>
                <Button
                  variant="primary"
                  leftIcon={<Wand2 strokeWidth={2} />}
                  onClick={submit}
                  disabled={
                    !draft.trim() || buildMut.isPending || iterateMut.isPending
                  }
                >
                  {buildMut.isPending || iterateMut.isPending
                    ? "推理中…"
                    : activeId
                    ? "迭代生成"
                    : "生成 DSL"}
                </Button>
              </div>
              {(buildMut.error || iterateMut.error) && (
                <ErrorBanner
                  error={
                    (buildMut.error as Error | null) ||
                    (iterateMut.error as Error | null) ||
                    new Error("LLM 失败")
                  }
                />
              )}
            </div>
          </Frame>

          {detail.isLoading && activeId !== null && <SectionSkeleton height={200} />}
          {detail.data && (
            <StrategyDetail
              strategy={detail.data}
              onPromote={() => promoteMut.mutate(detail.data!.id)}
              promoting={promoteMut.isPending}
            />
          )}
          {!activeId && !buildMut.isPending && (
            <Frame title="提示" meta="">
              <EmptyState
                title="尚未选中策略"
                description="左侧选择已有策略，或在上方输入框写一段自然语言描述生成新策略"
              />
            </Frame>
          )}
        </div>

        {/* 右：版本树 + replay */}
        <div className="flex flex-col gap-4 min-w-0">
          <VersionTree
            versions={versions.data?.items ?? []}
            activeId={activeId}
            onPick={setActiveId}
          />
          <ReplayList items={replays.data?.items ?? []} />
        </div>
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
function StrategyList({
  items,
  loading,
  activeId,
  onSelect,
  onArchive,
}: {
  items: NLStrategy[];
  loading: boolean;
  activeId: number | null;
  onSelect: (id: number) => void;
  onArchive: (id: number, name: string) => void;
}) {
  return (
    <Frame title="我的策略" meta={`${items.length}`}>
      <div className="px-2 pb-3">
        {loading && <SectionSkeleton height={120} />}
        {!loading && items.length === 0 && (
          <div className="text-[11.5px] text-ink-tertiary py-4 text-center">
            暂无策略
          </div>
        )}
        <ul className="space-y-px overflow-y-auto max-h-[calc(100vh-340px)] min-h-[260px]">
          {items.map((s) => (
            <li
              key={s.id}
              className={cn(
                "group flex items-center gap-2 px-2.5 py-2 border-l-2 cursor-pointer",
                s.id === activeId
                  ? "bg-accent/[0.06] border-l-accent"
                  : "border-l-transparent hover:bg-elevated",
              )}
              onClick={() => onSelect(s.id)}
            >
              <div className="flex-1 min-w-0">
                <div className="text-[12.5px] text-ink-primary truncate">
                  {s.name}
                </div>
                <div className="mono text-[10px] text-ink-tertiary flex items-center gap-1.5">
                  <span>v{s.version}</span>
                  {s.promoted && <span className="text-up">✓ promoted</span>}
                </div>
              </div>
              <button
                type="button"
                aria-label="归档"
                onClick={(e) => {
                  e.stopPropagation();
                  onArchive(s.id, s.name);
                }}
                className="opacity-0 group-hover:opacity-100 text-ink-tertiary hover:text-down"
              >
                <Trash2 className="w-3 h-3" strokeWidth={1.5} />
              </button>
            </li>
          ))}
        </ul>
      </div>
    </Frame>
  );
}

// ─────────────────────────────────────────────────────────── //
function StrategyDetail({
  strategy,
  onPromote,
  promoting,
}: {
  strategy: NLStrategy;
  onPromote: () => void;
  promoting: boolean;
}) {
  const [showJson, setShowJson] = useState(false);
  return (
    <Frame
      title={`${strategy.name} v${strategy.version}`}
      meta={strategy.promoted ? "✓ promoted" : "未注册"}
    >
      <div className="px-3 pb-3 flex flex-col gap-3">
        {strategy.explanation && (
          <div className="px-3 py-2 bg-base border border-line-subtle">
            <div className="mono text-[10.5px] text-ink-tertiary mb-1">
              LLM 解释
            </div>
            <Markdown>{strategy.explanation}</Markdown>
          </div>
        )}
        {Array.isArray(strategy.warnings) && strategy.warnings.length > 0 && (
          <div className="px-3 py-2 bg-warn/10 border border-warn/30 text-[11.5px] text-warn space-y-1">
            {strategy.warnings.map((w, i) => (
              <div key={i}>{w}</div>
            ))}
          </div>
        )}
        {strategy.dry_run && <DryRunPanel dryRun={strategy.dry_run} />}

        <div>
          <button
            type="button"
            onClick={() => setShowJson((v) => !v)}
            className="mono text-[10.5px] text-ink-tertiary hover:text-ink-secondary"
          >
            {showJson ? "收起" : "展开"} DSL JSON ▾
          </button>
          {showJson && (
            <pre className="mt-2 max-h-72 overflow-auto p-3 bg-base border border-line-subtle text-[10.5px] mono leading-relaxed">
              {JSON.stringify(strategy.dsl, null, 2)}
            </pre>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 pt-2 border-t border-line-subtle">
          {strategy.promoted ? (
            <span
              className="h-8 px-2.5 inline-flex items-center gap-1.5 mono text-[11.5px] text-up bg-up/10 border border-up/40 whitespace-nowrap flex-shrink-0"
              title="已注册到主策略表，可在 /backtest /signals 中调用"
            >
              <Rocket className="w-3.5 h-3.5" strokeWidth={2} />
              已注册 ✓
            </span>
          ) : (
            <Button
              variant="primary"
              leftIcon={<Rocket strokeWidth={2} />}
              onClick={onPromote}
              disabled={promoting}
              className="flex-shrink-0"
            >
              {promoting ? "注册中…" : "Promote 注册"}
            </Button>
          )}
          <span className="mono text-[10.5px] text-ink-tertiary min-w-0 break-all">
            {strategy.promoted ? (
              <>
                可在 /backtest /signals 中用{" "}
                <span className="text-ink-secondary">
                  strategy_id={strategy.strategy_id}
                </span>{" "}
                调用
              </>
            ) : (
              <>
                Promote 后即可在 /backtest /signals 中用{" "}
                <span className="text-ink-secondary">
                  strategy_id={strategy.strategy_id}
                </span>{" "}
                调用
              </>
            )}
          </span>
        </div>
      </div>
    </Frame>
  );
}

// ─────────────────────────────────────────────────────────── //
function VersionTree({
  versions,
  activeId,
  onPick,
}: {
  versions: NLStrategy[];
  activeId: number | null;
  onPick: (id: number) => void;
}) {
  return (
    <Frame
      title="版本树"
      meta={versions.length > 0 ? `${versions.length} 版本` : ""}
    >
      <div className="px-2 pb-3">
        {versions.length === 0 && (
          <div className="text-[11.5px] text-ink-tertiary py-4 text-center">
            尚无版本
          </div>
        )}
        <ul className="space-y-px">
          {versions.map((v) => (
            <li
              key={v.id}
              className={cn(
                "px-2.5 py-1.5 border-l-2 cursor-pointer flex items-center gap-2",
                v.id === activeId
                  ? "bg-accent/[0.06] border-l-accent"
                  : "border-l-transparent hover:bg-elevated",
              )}
              onClick={() => onPick(v.id)}
            >
              <GitBranch className="w-3 h-3 text-ink-tertiary" strokeWidth={1.5} />
              <span className="mono text-[11px] text-ink-secondary flex-1">
                v{v.version}
              </span>
              {v.promoted && <span className="mono text-[9.5px] text-up">✓</span>}
              <span className="mono text-[9.5px] text-ink-muted">
                {v.created_at?.slice(5, 10)}
              </span>
            </li>
          ))}
        </ul>
      </div>
    </Frame>
  );
}

// ─────────────────────────────────────────────────────────── //
function ReplayList({ items }: { items: NLStrategyReplay[] }) {
  return (
    <Frame title="回放历史" meta={items.length > 0 ? `${items.length}` : ""}>
      <div className="px-2 pb-3">
        {items.length === 0 && (
          <div className="text-[11.5px] text-ink-tertiary py-4 text-center flex flex-col items-center gap-2">
            <History className="w-4 h-4 opacity-50" strokeWidth={1.5} />
            <span>尚未回放</span>
            <span className="mono text-[10px] text-ink-muted">
              promote 后到 /backtest 跑一次
            </span>
          </div>
        )}
        {items.map((r) => (
          <div
            key={r.id}
            className="px-2.5 py-2 border-l-2 border-l-transparent hover:bg-elevated"
          >
            <div className="mono text-[10.5px] text-ink-secondary">
              {r.start_date} → {r.end_date}
            </div>
            <div className="mt-1 flex items-center gap-3 text-[11px]">
              <span
                className={cn(
                  "mono",
                  (r.annual_return ?? 0) >= 0 ? "text-up" : "text-down",
                )}
              >
                年化{" "}
                {r.annual_return != null
                  ? (r.annual_return * 100).toFixed(2) + "%"
                  : "—"}
              </span>
              <span className="mono text-down">
                MDD{" "}
                {r.max_drawdown != null
                  ? (r.max_drawdown * 100).toFixed(2) + "%"
                  : "—"}
              </span>
              <span className="mono text-ink-tertiary">
                {r.total_trades ?? 0} trades
              </span>
            </div>
          </div>
        ))}
      </div>
    </Frame>
  );
}

// ─────────────────────────────────────────────────────────── //
function DryRunPanel({ dryRun }: { dryRun: NLStrategyDryRun }) {
  const fmtPct = (v: number | null) =>
    v == null ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`;
  const fmtNum = (v: number | null, digits = 2) =>
    v == null ? "—" : v.toFixed(digits);
  return (
    <div className="border border-line-subtle bg-base/40">
      <div className="px-3 py-1.5 border-b border-line-subtle flex items-center justify-between">
        <span className="mono text-[10.5px] text-ink-tertiary uppercase tracking-wider">
          dry-run · {dryRun.sample_code}
          {dryRun.sample_name && ` · ${dryRun.sample_name}`}
        </span>
        <span className="mono text-[10px] text-ink-muted">
          {dryRun.start_date.slice(0, 10)} → {dryRun.end_date.slice(0, 10)} ·{" "}
          {dryRun.trading_days} 天
        </span>
      </div>
      {dryRun.error ? (
        <div className="px-3 py-2 text-[11.5px] text-down">
          {dryRun.error}
        </div>
      ) : (
        <div className="px-3 py-2 grid grid-cols-3 gap-x-3 gap-y-1.5 text-[11.5px] mono">
          <DryRunStat label="交易次数" value={String(dryRun.total_trades)} />
          <DryRunStat
            label="胜率"
            value={
              dryRun.win_rate == null
                ? "—"
                : `${(dryRun.win_rate * 100).toFixed(1)}%`
            }
          />
          <DryRunStat
            label="平均持仓"
            value={
              dryRun.avg_holding_days == null
                ? "—"
                : `${dryRun.avg_holding_days.toFixed(1)} 天`
            }
          />
          <DryRunStat
            label="区间收益"
            value={fmtPct(dryRun.total_return_pct)}
            tone={
              (dryRun.total_return_pct ?? 0) >= 0 ? "up" : "down"
            }
          />
          <DryRunStat
            label="最大回撤"
            value={fmtPct(dryRun.max_drawdown_pct)}
            tone="down"
          />
          <DryRunStat
            label="交易频次"
            value={
              dryRun.trades_per_day == null
                ? "—"
                : `${fmtNum(dryRun.trades_per_day, 2)} / 天`
            }
          />
        </div>
      )}
    </div>
  );
}

function DryRunStat({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone?: "up" | "down";
}) {
  return (
    <div className="flex items-center justify-between gap-2">
      <span className="text-ink-tertiary">{label}</span>
      <span
        className={cn(
          "text-ink-primary",
          tone === "up" && "text-up",
          tone === "down" && "text-down",
        )}
      >
        {value}
      </span>
    </div>
  );
}

/**
 * Sprint 13 智能模板：把 dry-run 暴露的问题打成 LLM 容易理解的迭代指令.
 * 结构 = 「问题 + 期望 + 留白」，让用户只需补充自己的偏好.
 */
function _buildIterationTemplate(strategy: NLStrategy): string {
  const dr = strategy.dry_run;
  if (!dr) return "";
  const lines: string[] = ["发现以下问题，请改善："];
  for (const w of dr.warnings || []) {
    lines.push(`- ${w}`);
  }
  lines.push("");
  lines.push("期望调整：");
  if (
    dr.avg_holding_days != null &&
    dr.avg_holding_days < 2 &&
    dr.total_trades > 0
  ) {
    lines.push(
      "- 把 max_holding 提到 10~30 天，或改用 take_profit / stop_loss 驱动出场",
    );
  }
  if (dr.trades_per_day != null && dr.trades_per_day > 0.5) {
    lines.push("- 收紧入场条件（提高分数阈值 / 加趋势过滤）");
  }
  if (dr.win_rate != null && dr.win_rate < 0.3 && dr.total_trades >= 3) {
    lines.push("- 复核入场条件，加入 trend filter（如 MA 多头排列）");
  }
  if (dr.max_drawdown_pct != null && dr.max_drawdown_pct > 30) {
    lines.push("- 加 stop_loss（建议 0.05~0.10）或缩小单腿仓位");
  }
  lines.push("- <在这里补充你自己的偏好>");
  return lines.join("\n");
}
