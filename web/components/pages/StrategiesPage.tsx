"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Wand2, Rocket, Trash2, History, GitBranch } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type {
  ListResult,
  NLStrategy,
  NLStrategyDryRun,
  NLStrategyReplay,
  Strategy,
} from "@/lib/types";
import { PageHeader } from "@/components/domain/PageHeader";
import { Frame } from "@/components/domain/Frame";
import { ErrorBanner, EmptyState, SectionSkeleton } from "@/components/domain/States";
import { Markdown } from "@/components/ui/Markdown";
import { useConfirm } from "@/components/ui/ConfirmProvider";
import { Button } from "@/components/ui/Button";
import { FormActions } from "@/components/ui/FormActions";

type ActiveSel =
  | { kind: "ai"; id: number }
  | { kind: "static"; id: string }
  | null;

/**
 * 「交易策略」三栏页面：左 列表（内置 + AI）/ 中 编辑器或只读详情 / 右 版本树.
 *
 * 流程：
 * 1. 左侧列表：内置 5 条 (kind=static, 只读) + AI 策略每 name 最新版 (kind=ai)
 * 2. 中栏：选中 AI 策略 → 编辑器 + DSL 详情；选中内置 → 只读说明 + 默认参数
 * 3. 右栏：仅 AI 策略时显示版本树 + replay 历史；内置时折叠
 */
export default function StrategiesPage() {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const [active, setActive] = useState<ActiveSel>(null);
  const [draft, setDraft] = useState("");
  const draftRef = useRef<HTMLTextAreaElement | null>(null);
  // 仅首次加载时自动选中第一个策略；用户主动点"新建策略"清空后不再自动跳回
  const initialAutoSelectDone = useRef(false);

  const activeAiId = active?.kind === "ai" ? active.id : null;
  const activeStaticId = active?.kind === "static" ? active.id : null;

  const list = useQuery({
    queryKey: ["llm", "strategies"],
    queryFn: () => api<ListResult<NLStrategy>>("/api/llm/strategy"),
  });

  // 内置策略来自 /api/strategies (kind=static)
  const registry = useQuery({
    queryKey: ["strategies", "registry"],
    queryFn: () => api<{ items: Strategy[]; total: number }>("/api/strategies"),
  });
  const staticItems = (registry.data?.items ?? []).filter(
    (s) => s.kind === "static",
  );

  useEffect(() => {
    if (
      !initialAutoSelectDone.current &&
      active == null &&
      list.data?.items.length
    ) {
      setActive({ kind: "ai", id: list.data.items[0].id });
      initialAutoSelectDone.current = true;
    } else if (
      !initialAutoSelectDone.current &&
      active == null &&
      list.data &&
      list.data.items.length === 0 &&
      staticItems.length > 0
    ) {
      // 没有 AI 策略时默认选中第一个内置策略
      setActive({ kind: "static", id: staticItems[0].id });
      initialAutoSelectDone.current = true;
    }
  }, [list.data, active, staticItems]);

  const detail = useQuery({
    queryKey: ["llm", "strategy", activeAiId],
    queryFn: () => api<NLStrategy>(`/api/llm/strategy/${activeAiId}`),
    enabled: activeAiId != null,
  });

  const versions = useQuery({
    queryKey: ["llm", "strategy", activeAiId, "versions"],
    queryFn: () =>
      api<ListResult<NLStrategy>>(`/api/llm/strategy/${activeAiId}/versions`),
    enabled: activeAiId != null,
  });

  const replays = useQuery({
    queryKey: ["llm", "strategy", activeAiId, "replays"],
    queryFn: () =>
      api<ListResult<NLStrategyReplay>>(`/api/llm/strategy/${activeAiId}/replays`),
    enabled: activeAiId != null,
  });

  const activeStaticItem = activeStaticId
    ? staticItems.find((s) => s.id === activeStaticId) || null
    : null;

  const buildMut = useMutation({
    mutationFn: (description: string) =>
      api<NLStrategy>("/api/llm/strategy/build", {
        method: "POST",
        body: { description },
      }),
    onSuccess: (data) => {
      setActive({ kind: "ai", id: data.id });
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
      setActive({ kind: "ai", id: data.id });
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
      if (activeAiId === id) setActive(null);
    },
  });

  const submit = () => {
    if (!draft.trim() || buildMut.isPending || iterateMut.isPending) return;
    if (activeAiId == null) {
      buildMut.mutate(draft);
    } else {
      iterateMut.mutate({ parent_id: activeAiId, instruction: draft });
    }
  };

  return (
    <div>
      <PageHeader
        title="交易策略"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            STATIC + AI
          </span>
        }
        meta={
          <span>
            内置 backtrader 策略 + AI 生成 DSL（编译为 backtrader 子类，无 exec/eval）
          </span>
        }
        actions={
          <Button
            variant="ghost"
            leftIcon={<Plus strokeWidth={1.5} />}
            onClick={() => {
              setActive(null);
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
            新建 AI 策略
          </Button>
        }
      />

      <div className="grid grid-cols-1 lg:grid-cols-[260px_minmax(0,1fr)_320px] gap-4">
        {/* 左：列表（内置 + AI） */}
        <StrategyList
          aiItems={list.data?.items ?? []}
          staticItems={staticItems}
          loading={list.isLoading || registry.isLoading}
          active={active}
          onSelect={(sel) => {
            setActive(sel);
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

        {/* 中：编辑器 + 详情 / 内置只读详情 */}
        <div className="flex flex-col gap-4 min-w-0">
          {/* 内置策略：只读详情面板 */}
          {activeStaticItem && (
            <StaticStrategyDetail strategy={activeStaticItem} />
          )}

          {/* AI 策略：编辑器 + 详情 */}
          {!activeStaticItem && (
            <>
              <Frame
                title={activeAiId ? "迭代修改" : "新建 AI 策略"}
                meta={activeAiId ? `parent=${activeAiId}` : ""}
              >
                <div className="px-3 pb-3 flex flex-col gap-3">
                  <textarea
                    ref={draftRef}
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    rows={5}
                    placeholder={
                      activeAiId
                        ? "用自然语言描述本次想改什么 · 例如「把 RSI 阈值改成 25」「加一个 ATR 止损」"
                        : "用自然语言描述策略 · 例如「RSI 跌破 30 买入，涨过 70 或持仓 10 天卖出，止损 5%」"
                    }
                    className="w-full resize-y px-3 py-2 mono text-[12.5px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent placeholder:text-ink-muted"
                  />
                  {/* Sprint 13 智能模板：基于 dry-run warnings 一键填充 */}
                  {activeAiId &&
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
                        : activeAiId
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

              {detail.isLoading && activeAiId !== null && <SectionSkeleton height={200} />}
              {detail.data && (
                <StrategyDetail
                  strategy={detail.data}
                  onPromote={() => promoteMut.mutate(detail.data!.id)}
                  promoting={promoteMut.isPending}
                />
              )}
              {!activeAiId && !buildMut.isPending && (
                <Frame title="提示" meta="">
                  <EmptyState
                    title="尚未选中策略"
                    description="左侧选择已有策略；或在上方输入框写一段自然语言描述生成新 AI 策略"
                  />
                </Frame>
              )}
            </>
          )}
        </div>

        {/* 右：版本树 + replay (仅 AI 策略显示) */}
        <div className="flex flex-col gap-4 min-w-0">
          {activeAiId != null ? (
            <>
              <VersionTree
                versions={versions.data?.items ?? []}
                activeId={activeAiId}
                onPick={(id) => setActive({ kind: "ai", id })}
              />
              <ReplayList items={replays.data?.items ?? []} />
            </>
          ) : (
            <Frame title="说明" meta="">
              <div className="px-3 pb-3 text-[11.5px] text-ink-tertiary leading-relaxed">
                {activeStaticItem ? (
                  <>
                    内置策略由代码定义，无版本历史 / 迭代记录。
                    可在【信号 → 订阅配置】把它绑定到具体标的，进入扫描范围。
                  </>
                ) : (
                  "选中 AI 策略后右侧会显示版本树 + replay 历史。"
                )}
              </div>
            </Frame>
          )}
        </div>
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
function StrategyList({
  aiItems,
  staticItems,
  loading,
  active,
  onSelect,
  onArchive,
}: {
  aiItems: NLStrategy[];
  staticItems: Strategy[];
  loading: boolean;
  active: ActiveSel;
  onSelect: (sel: ActiveSel) => void;
  onArchive: (id: number, name: string) => void;
}) {
  const totalCount = staticItems.length + aiItems.length;
  return (
    <Frame title="策略库" meta={`${staticItems.length} 内置 · ${aiItems.length} AI`}>
      <div className="px-2 pb-3">
        {loading && <SectionSkeleton height={120} />}
        {!loading && totalCount === 0 && (
          <div className="text-[11.5px] text-ink-tertiary py-4 text-center">
            暂无策略
          </div>
        )}

        <div className="overflow-y-auto max-h-[calc(100vh-340px)] min-h-[260px]">
          {/* 内置策略段 */}
          {staticItems.length > 0 && (
            <>
              <div className="px-2 pt-2 pb-1 mono text-[9.5px] tracking-wider uppercase text-ink-muted">
                内置 STATIC
              </div>
              <ul className="space-y-px">
                {staticItems.map((s) => {
                  const isActive =
                    active?.kind === "static" && active.id === s.id;
                  return (
                    <li
                      key={s.id}
                      className={cn(
                        "flex items-center gap-2 px-2.5 py-2 border-l-2 cursor-pointer",
                        isActive
                          ? "bg-accent/[0.06] border-l-accent"
                          : "border-l-transparent hover:bg-elevated",
                      )}
                      onClick={() => onSelect({ kind: "static", id: s.id })}
                    >
                      <div className="flex-1 min-w-0">
                        <div className="text-[12.5px] text-ink-primary truncate">
                          {s.name}
                        </div>
                        <div className="mono text-[10px] text-ink-tertiary flex items-center gap-1.5">
                          <span>{s.id}</span>
                          <span className="text-ink-muted">·</span>
                          <span>EOD</span>
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ul>
            </>
          )}

          {/* AI 策略段 */}
          {aiItems.length > 0 && (
            <>
              <div className="px-2 pt-3 pb-1 mono text-[9.5px] tracking-wider uppercase text-ink-muted">
                AI 生成
              </div>
              <ul className="space-y-px">
                {aiItems.map((s) => {
                  const isActive =
                    active?.kind === "ai" && active.id === s.id;
                  return (
                    <li
                      key={s.id}
                      className={cn(
                        "group flex items-center gap-2 px-2.5 py-2 border-l-2 cursor-pointer",
                        isActive
                          ? "bg-accent/[0.06] border-l-accent"
                          : "border-l-transparent hover:bg-elevated",
                      )}
                      onClick={() => onSelect({ kind: "ai", id: s.id })}
                    >
                      <div className="flex-1 min-w-0">
                        <div className="text-[12.5px] text-ink-primary truncate">
                          {s.name}
                        </div>
                        <div className="mono text-[10px] text-ink-tertiary flex items-center gap-1.5">
                          <span>v{s.version}</span>
                          {s.promoted && (
                            <span className="text-up">✓ promoted</span>
                          )}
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
                  );
                })}
              </ul>
            </>
          )}
        </div>
      </div>
    </Frame>
  );
}

// ─────────────────────────────────────────────────────────── //
function StaticStrategyDetail({ strategy }: { strategy: Strategy }) {
  return (
    <Frame
      title={strategy.name}
      meta={`内置 STATIC · ${strategy.id}`}
    >
      <div className="px-3 pb-3 flex flex-col gap-3">
        <div className="px-3 py-2 bg-base border border-line-subtle">
          <div className="mono text-[10.5px] text-ink-tertiary mb-1">说明</div>
          <div className="text-[12px] text-ink-secondary leading-relaxed">
            {strategy.description}
          </div>
        </div>

        <div>
          <div className="mono text-[10.5px] text-ink-tertiary mb-1.5">
            默认参数（{strategy.params.length}）
          </div>
          <div className="border border-line-subtle">
            <table className="w-full text-[12px]">
              <thead className="bg-surface">
                <tr className="border-b border-line-subtle">
                  <th className="label-caps text-left py-1.5 px-3 font-medium">
                    参数
                  </th>
                  <th className="label-caps text-left py-1.5 px-3 font-medium">
                    标签
                  </th>
                  <th className="label-caps text-right py-1.5 px-3 font-medium">
                    默认值
                  </th>
                  <th className="label-caps text-right py-1.5 pr-3 font-medium">
                    范围
                  </th>
                </tr>
              </thead>
              <tbody>
                {strategy.params.map((p) => (
                  <tr
                    key={p.name}
                    className="border-b border-line-subtle last:border-b-0"
                  >
                    <td className="py-1.5 px-3 mono text-ink-primary">
                      {p.name}
                    </td>
                    <td className="py-1.5 px-3 text-ink-secondary">
                      {p.label || "—"}
                    </td>
                    <td className="py-1.5 px-3 mono text-right text-ink-primary">
                      {String(p.default)}
                    </td>
                    <td className="py-1.5 pr-3 mono text-right text-ink-tertiary">
                      {p.min != null || p.max != null
                        ? `${p.min ?? "−∞"} ~ ${p.max ?? "+∞"}`
                        : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="px-3 py-2 bg-elevated/40 border border-line-subtle text-[11px] text-ink-tertiary leading-relaxed">
          <div className="flex items-center gap-1.5 mb-1">
            <span className="mono text-[9.5px] tracking-wider px-1.5 h-4 inline-flex items-center bg-line-subtle text-ink-secondary">
              EOD
            </span>
            <span className="text-ink-secondary">仅日线扫描</span>
          </div>
          内置策略由代码定义、参数不可改。要应用到信号扫描请去
          【信号 → 订阅配置】，把它绑定到具体标的。
          回测可在【回测】页面用 ``strategy_id={strategy.id}`` 调用。
        </div>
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

        <ApplicableCodesEditor strategy={strategy} />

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

        <FormActions align="between">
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
          {strategy.promoted ? (
            <span
              className="h-6 px-2 inline-flex items-center gap-1 mono text-[10px] text-up bg-up/10 border border-up/40 whitespace-nowrap flex-shrink-0"
              title="已注册到主策略表，可在 /backtest /signals 中调用"
            >
              <Rocket className="w-2.5 h-2.5" strokeWidth={2} />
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
        </FormActions>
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

// ─────────────────────────────────────────────────────────── //
// 适用标的编辑器 (Sprint 17)
// ─────────────────────────────────────────────────────────── //
function ApplicableCodesEditor({ strategy }: { strategy: NLStrategy }) {
  const qc = useQueryClient();
  const [editing, setEditing] = useState(false);
  const initial = useMemo(() => {
    const raw = (strategy.dsl as { applicable_codes?: string[] | null })
      .applicable_codes;
    return Array.isArray(raw) ? raw : [];
  }, [strategy.dsl]);
  const [draft, setDraft] = useState<string[]>(initial);

  // 切策略 → 重置 draft
  useEffect(() => {
    setDraft(initial);
    setEditing(false);
  }, [strategy.id, initial]);

  const watchlist = useQuery({
    queryKey: ["market", "watchlist"],
    queryFn: () =>
      api<{ items: { code: string; name: string }[] }>(
        "/api/market/watchlist",
      ),
    enabled: editing,
  });

  const save = useMutation({
    mutationFn: (codes: string[]) =>
      api<NLStrategy>(
        `/api/llm/strategy/${strategy.id}/applicable-codes`,
        { method: "PUT", body: { codes } },
      ),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["llm"] });
      qc.invalidateQueries({ queryKey: ["strategies"] });
      setEditing(false);
    },
  });

  const wlByCode = useMemo(() => {
    const m: Record<string, string> = {};
    for (const w of watchlist.data?.items ?? []) m[w.code] = w.name || "";
    return m;
  }, [watchlist.data]);

  const [pickValue, setPickValue] = useState("");
  const [manualCode, setManualCode] = useState("");

  const addCode = (code: string) => {
    const c = code.trim();
    if (!/^\d{6}$/.test(c)) return;
    if (draft.includes(c)) return;
    setDraft([...draft, c]);
  };
  const removeCode = (code: string) => {
    setDraft(draft.filter((c) => c !== code));
  };

  const dirty = useMemo(() => {
    const a = [...draft].sort();
    const b = [...initial].sort();
    return a.length !== b.length || a.some((v, i) => v !== b[i]);
  }, [draft, initial]);

  const renderChips = (codes: string[]) =>
    codes.map((c) => (
      <span
        key={c}
        className="inline-flex items-center gap-1 mono text-[11px] px-1.5 h-5 bg-elevated border border-line-subtle text-ink-secondary"
      >
        {c}
        {wlByCode[c] && (
          <span className="text-ink-tertiary">· {wlByCode[c]}</span>
        )}
        {editing && (
          <button
            type="button"
            onClick={() => removeCode(c)}
            className="text-ink-tertiary hover:text-down ml-0.5"
            aria-label={`移除 ${c}`}
          >
            ×
          </button>
        )}
      </span>
    ));

  return (
    <div className="px-3 py-2 bg-base border border-line-subtle">
      <div className="flex items-baseline justify-between mb-1.5">
        <div>
          <span className="mono text-[10.5px] text-ink-tertiary">
            适用标的
          </span>
          <span className="ml-2 mono text-[10px] text-ink-muted">
            软约束 · 仅在订阅其它 code 时给警告（不阻断）
          </span>
        </div>
        {!editing && (
          <button
            type="button"
            onClick={() => setEditing(true)}
            className="mono text-[10.5px] text-accent hover:text-accent-hover"
          >
            编辑 ✎
          </button>
        )}
      </div>

      {!editing && (
        <>
          {initial.length === 0 ? (
            <div className="mono text-[11px] text-ink-tertiary">
              未限制 · 任意自选 code 都可订阅此策略
            </div>
          ) : (
            <div className="flex flex-wrap gap-1.5">{renderChips(initial)}</div>
          )}
        </>
      )}

      {editing && (
        <div className="space-y-2">
          <div className="flex flex-wrap gap-1.5 min-h-[24px]">
            {draft.length === 0 ? (
              <span className="mono text-[10.5px] text-ink-tertiary">
                空 = 无限制
              </span>
            ) : (
              renderChips(draft)
            )}
          </div>

          <div className="flex items-center gap-2 flex-wrap">
            {/* 从自选列表选 */}
            {(watchlist.data?.items?.length ?? 0) > 0 && (
              <select
                value={pickValue}
                onChange={(e) => {
                  const v = e.target.value;
                  if (v) addCode(v);
                  setPickValue("");
                }}
                className="h-7 px-2 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent"
              >
                <option value="">— 从自选列表选 —</option>
                {(watchlist.data?.items ?? [])
                  .filter((w) => !draft.includes(w.code))
                  .map((w) => (
                    <option key={w.code} value={w.code}>
                      {w.code} · {w.name || w.code}
                    </option>
                  ))}
              </select>
            )}

            {/* 手输 6 位代码 */}
            <input
              type="text"
              value={manualCode}
              maxLength={6}
              onChange={(e) =>
                setManualCode(e.target.value.replace(/[^\d]/g, "").slice(0, 6))
              }
              onKeyDown={(e) => {
                if (e.key === "Enter" && /^\d{6}$/.test(manualCode)) {
                  e.preventDefault();
                  addCode(manualCode);
                  setManualCode("");
                }
              }}
              placeholder="手输 6 位代码"
              className="h-7 w-[140px] px-2 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent placeholder:text-ink-muted"
            />
            <button
              type="button"
              onClick={() => {
                if (/^\d{6}$/.test(manualCode)) {
                  addCode(manualCode);
                  setManualCode("");
                }
              }}
              disabled={!/^\d{6}$/.test(manualCode)}
              className="h-7 px-2 mono text-[10.5px] border border-line-subtle hover:border-accent text-ink-secondary hover:text-accent disabled:opacity-50"
            >
              添加
            </button>
          </div>

          {save.error && (
            <ErrorBanner error={save.error as Error} />
          )}

          <div className="flex items-center justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={() => {
                setDraft(initial);
                setEditing(false);
              }}
              className="h-7 px-2.5 mono text-[11px] text-ink-tertiary hover:text-ink-secondary border border-line-subtle hover:border-line"
            >
              取消
            </button>
            <button
              type="button"
              onClick={() => save.mutate(draft)}
              disabled={!dirty || save.isPending}
              className="h-7 px-2.5 mono text-[11px] bg-accent hover:bg-accent-hover text-[#08090A] disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {save.isPending ? "保存中…" : "保存"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
