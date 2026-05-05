"use client";

/**
 * 信号订阅 Tab — 列表 + 条件搜索 + 右上添加按钮 (Sprint 17).
 *
 * 立即扫描走页面顶部的 PageHeader [立即扫描] 按钮 (EOD 路径)；
 * 由于 scanner 内部已 ``resolve_scan_targets`` 走订阅模式，
 * 启用的订阅会自动被纳入扫描范围.
 *
 * 数据流:
 *  - GET /api/signals/subscriptions          → 当前订阅列表
 *  - GET /api/market/watchlist               → 自选列表（添加对话框）
 *  - GET /api/strategies                     → 策略列表（添加对话框）
 *  - POST /api/signals/subscriptions         → 新增
 *  - PUT /api/signals/subscriptions/{id}     → 启用/禁用
 *  - DELETE /api/signals/subscriptions/{id}  → 删除
 *
 * 策略 → kind 默认推导:
 *  - 静态策略 (sma_cross / mean_reversion / macd / donchian / rsi_reversal) → "eod"
 *  - DSL 策略 (id 以 "dsl_" 开头) → "intraday"
 *  用户在添加对话框可手动改 kind.
 */

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Search, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type {
  ListResult,
  SignalSubscription,
  Strategy,
  SubscriptionKind,
  SubscriptionListResult,
  WatchlistItem,
} from "@/lib/types";
import { Frame } from "@/components/domain/Frame";
import { Button } from "@/components/ui/Button";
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

const STATIC_STRATEGY_IDS = new Set([
  "sma_cross",
  "mean_reversion",
  "macd",
  "donchian",
  "rsi_reversal",
]);

const KIND_LABELS: Record<SubscriptionKind, string> = {
  eod: "EOD（每日收盘）",
  intraday: "盘中（5min）",
  both: "全部",
};

function defaultKindFor(strategyId: string): SubscriptionKind {
  if (strategyId.startsWith("dsl_")) return "intraday";
  return "eod";
}

export function SubscriptionsTab() {
  const queryClient = useQueryClient();

  const list = useQuery({
    queryKey: ["signals", "subscriptions", "list"],
    queryFn: () =>
      api<SubscriptionListResult>("/api/signals/subscriptions"),
  });

  const watchlist = useQuery({
    queryKey: ["market", "watchlist"],
    queryFn: () => api<ListResult<WatchlistItem>>("/api/market/watchlist"),
  });

  const strategies = useQuery({
    queryKey: ["strategies"],
    queryFn: () => api<{ items: Strategy[]; total: number }>("/api/strategies"),
  });

  const [showAdd, setShowAdd] = useState(false);

  const invalidate = () =>
    queryClient.invalidateQueries({
      queryKey: ["signals", "subscriptions"],
    });

  const upsert = useMutation({
    mutationFn: (body: {
      code: string;
      strategy_id: string;
      kind: SubscriptionKind;
    }) =>
      api<SignalSubscription>("/api/signals/subscriptions", {
        method: "POST",
        body: { ...body, enabled: true },
      }),
    onSuccess: () => {
      invalidate();
      setShowAdd(false);
    },
  });

  const toggle = useMutation({
    mutationFn: ({ id, enabled }: { id: number; enabled: boolean }) =>
      api<SignalSubscription>(`/api/signals/subscriptions/${id}`, {
        method: "PUT",
        body: { enabled },
      }),
    onSuccess: () => invalidate(),
  });

  const remove = useMutation({
    mutationFn: (id: number) =>
      api<{ deleted: boolean }>(`/api/signals/subscriptions/${id}`, {
        method: "DELETE",
      }),
    onSuccess: () => invalidate(),
  });

  const items = list.data?.items ?? [];
  const enabledCount = items.filter((s) => s.enabled).length;

  // 条件搜索
  const [search, setSearch] = useState("");
  const [filterStrategy, setFilterStrategy] = useState<string>("");
  const [filterKind, setFilterKind] = useState<string>("");
  const [filterStatus, setFilterStatus] = useState<string>("");

  const wlNameByCode = useMemo(() => {
    const map: Record<string, string> = {};
    for (const w of watchlist.data?.items ?? []) {
      map[w.code] = w.name || "";
    }
    return map;
  }, [watchlist.data]);
  const stratNameById = useMemo(() => {
    const map: Record<string, string> = {};
    for (const s of strategies.data?.items ?? []) {
      map[s.id] = s.name;
    }
    return map;
  }, [strategies.data]);

  const applicableByStrategy = useMemo(() => {
    const map: Record<string, string[] | null> = {};
    for (const s of strategies.data?.items ?? []) {
      map[s.id] = s.applicable_codes ?? null;
    }
    return map;
  }, [strategies.data]);

  const filteredItems = useMemo(() => {
    const q = search.trim().toLowerCase();
    return items.filter((s) => {
      if (q) {
        const name = wlNameByCode[s.code] ?? "";
        const matched =
          s.code.toLowerCase().includes(q) || name.toLowerCase().includes(q);
        if (!matched) return false;
      }
      if (filterStrategy && s.strategy_id !== filterStrategy) return false;
      if (filterKind && s.kind !== filterKind) return false;
      if (filterStatus === "enabled" && !s.enabled) return false;
      if (filterStatus === "disabled" && s.enabled) return false;
      return true;
    });
  }, [items, search, filterStrategy, filterKind, filterStatus, wlNameByCode]);

  const filterFingerprint = `${search}|${filterStrategy}|${filterKind}|${filterStatus}`;
  const pager = usePagination(filteredItems, {
    defaultPageSize: 20,
    resetKey: filterFingerprint,
  });

  const hasFilter =
    !!search || !!filterStrategy || !!filterKind || !!filterStatus;

  const meta =
    list.data?.mode === "subscription"
      ? hasFilter
        ? `匹配 ${filteredItems.length} / ${items.length} 条 · 启用 ${enabledCount}`
        : `${items.length} 条订阅 · 启用 ${enabledCount} · 严格订阅模式`
      : "订阅表为空 · fallback 全量自选 × 全策略";

  return (
    <div className="space-y-3">
      <Frame title="订阅配置" meta={meta}>
        <div className="px-4 pb-4 space-y-3">
          <div className="flex items-center gap-2 flex-wrap">
            {/* 搜索框 */}
            <div className="relative">
              <Search
                size={12}
                strokeWidth={1.8}
                className="absolute left-2 top-1/2 -translate-y-1/2 text-ink-tertiary pointer-events-none"
              />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="搜索代码 / 名称"
                className="w-[200px] h-7 pl-7 pr-2 mono text-[11.5px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent placeholder:text-ink-tertiary"
              />
            </div>

            {/* 策略筛选 */}
            <Select
              size="sm"
              value={filterStrategy}
              onChange={(v) => setFilterStrategy(String(v))}
              options={[
                { value: "", label: "全部策略" },
                ...(strategies.data?.items ?? []).map((s) => ({
                  value: s.id,
                  label: s.name,
                })),
              ]}
              wrapperClassName="w-[200px]"
            />

            {/* 类型筛选 */}
            <Select
              size="sm"
              value={filterKind}
              onChange={(v) => setFilterKind(String(v))}
              options={[
                { value: "", label: "全部类型" },
                { value: "eod", label: "EOD" },
                { value: "intraday", label: "盘中" },
                { value: "both", label: "全部 (eod+盘中)" },
              ]}
              wrapperClassName="w-[150px]"
            />

            {/* 状态筛选 */}
            <Select
              size="sm"
              value={filterStatus}
              onChange={(v) => setFilterStatus(String(v))}
              options={[
                { value: "", label: "全部状态" },
                { value: "enabled", label: "已启用" },
                { value: "disabled", label: "已禁用" },
              ]}
              wrapperClassName="w-[120px]"
            />

            {hasFilter && (
              <button
                type="button"
                onClick={() => {
                  setSearch("");
                  setFilterStrategy("");
                  setFilterKind("");
                  setFilterStatus("");
                }}
                className="h-7 px-2 mono text-[10.5px] text-ink-tertiary hover:text-ink-secondary border border-line-subtle hover:border-line"
              >
                清除筛选
              </button>
            )}

            {/* 右侧添加按钮（与「新建策略」风格统一） */}
            <div className="ml-auto">
              <Button
                variant="ghost"
                leftIcon={<Plus strokeWidth={1.5} />}
                onClick={() => setShowAdd(true)}
              >
                添加订阅
              </Button>
            </div>
          </div>

          {list.isLoading && <SectionSkeleton height={160} />}
          {list.error && <ErrorBanner error={list.error} />}

          {list.data && items.length === 0 && (
            <EmptyState
              title="暂无订阅"
              description="点 [添加订阅] 给某只标的绑定一个策略；订阅表为空时扫描走 fallback 全量模式"
            />
          )}

          {list.data && items.length > 0 && filteredItems.length === 0 && (
            <EmptyState
              title="无匹配订阅"
              description="尝试清除筛选条件或调整搜索关键字"
            />
          )}

          {list.data && filteredItems.length > 0 && (
            <>
              <div className="overflow-y-auto border-t border-line-subtle max-h-[calc(100vh-440px)] min-h-[300px]">
                <SubscriptionTable
                  rows={pager.sliced}
                  wlNameByCode={wlNameByCode}
                  stratNameById={stratNameById}
                  applicableByStrategy={applicableByStrategy}
                  onToggle={(id, enabled) => toggle.mutate({ id, enabled })}
                  onRemove={(id) => remove.mutate(id)}
                  togglePending={toggle.isPending}
                  removePending={remove.isPending}
                />
              </div>
              <Pagination
                pageIndex={pager.pageIndex}
                pageSize={pager.pageSize}
                total={filteredItems.length}
                totalPages={pager.totalPages}
                onPageChange={pager.setPageIndex}
                onPageSizeChange={pager.setPageSize}
                className="mt-2"
              />
            </>
          )}

          {(toggle.error || remove.error || upsert.error) && (
            <ErrorBanner
              error={toggle.error || remove.error || upsert.error}
            />
          )}
        </div>
      </Frame>

      {showAdd && (
        <AddSubscriptionDialog
          watchlist={watchlist.data?.items ?? []}
          strategies={strategies.data?.items ?? []}
          onClose={() => setShowAdd(false)}
          onSubmit={(body) => upsert.mutate(body)}
          submitting={upsert.isPending}
        />
      )}
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 订阅列表表格 (ResizableTable)
// ─────────────────────────────────────────────────────────── //
interface SubscriptionTableProps {
  rows: SignalSubscription[];
  wlNameByCode: Record<string, string>;
  stratNameById: Record<string, string>;
  applicableByStrategy: Record<string, string[] | null>;
  onToggle: (id: number, enabled: boolean) => void;
  onRemove: (id: number) => void;
  togglePending: boolean;
  removePending: boolean;
}

function SubscriptionTable({
  rows,
  wlNameByCode,
  stratNameById,
  applicableByStrategy,
  onToggle,
  onRemove,
  togglePending,
  removePending,
}: SubscriptionTableProps) {
  const isOutOfScope = (r: SignalSubscription): boolean => {
    const list = applicableByStrategy[r.strategy_id];
    return Array.isArray(list) && list.length > 0 && !list.includes(r.code);
  };

  const cols: ResizableColumn<SignalSubscription>[] = [
    {
      key: "code",
      header: "标的",
      width: 220,
      cell: (r) => {
        const name = wlNameByCode[r.code] || "";
        const oos = isOutOfScope(r);
        return (
          <span className="inline-flex items-center gap-1.5">
            {oos && (
              <span
                className="mono text-[10px] text-warn"
                title={`策略仅声明适用于 ${(applicableByStrategy[r.strategy_id] ?? []).join(" / ")}`}
              >
                ⚠
              </span>
            )}
            <span className="text-ink-primary">{name || r.code}</span>
            {name && (
              <span className="text-ink-muted ml-1.5 mono text-[11px]">
                {r.code}
              </span>
            )}
          </span>
        );
      },
    },
    {
      key: "strategy",
      header: "策略",
      width: 220,
      cell: (r) => {
        const isDsl = r.strategy_id.startsWith("dsl_");
        const stratName = stratNameById[r.strategy_id] || r.strategy_id;
        return (
          <span className="inline-flex items-center gap-1.5 truncate">
            <span
              className={cn(
                "mono text-[10px] tracking-wider px-1.5 h-4 inline-flex items-center flex-shrink-0",
                isDsl
                  ? "bg-accent/15 text-accent"
                  : "bg-line-subtle text-ink-tertiary",
              )}
            >
              {isDsl ? "AI" : "STATIC"}
            </span>
            <span className="text-ink-secondary truncate">{stratName}</span>
          </span>
        );
      },
    },
    {
      key: "kind",
      header: "扫描类型",
      width: 130,
      cell: (r) => (
        <span className="text-ink-tertiary mono text-[11px]">
          {KIND_LABELS[r.kind]}
        </span>
      ),
    },
    {
      key: "enabled",
      header: "状态",
      width: 80,
      align: "center",
      cell: (r) => (
        <button
          type="button"
          onClick={() => onToggle(r.id, !r.enabled)}
          disabled={togglePending}
          className={cn(
            "h-3.5 w-7 inline-flex items-center transition-colors relative align-middle",
            r.enabled ? "bg-accent" : "bg-line-subtle",
            togglePending && "opacity-50 cursor-wait",
          )}
          title={r.enabled ? "点击禁用" : "点击启用"}
          aria-label={r.enabled ? "已启用" : "已禁用"}
        >
          <span
            className={cn(
              "absolute top-0.5 h-2.5 w-2.5 bg-base transition-all",
              r.enabled ? "left-[14px]" : "left-0.5",
            )}
          />
        </button>
      ),
    },
    {
      key: "updated_at",
      header: "更新时间",
      width: 160,
      cell: (r) => (
        <span className="mono text-[10.5px] text-ink-tertiary">
          {r.updated_at.replace("T", " ")}
        </span>
      ),
    },
    {
      key: "ops",
      header: "操作",
      width: 80,
      align: "right",
      cell: (r) => (
        <button
          type="button"
          onClick={() => onRemove(r.id)}
          disabled={removePending}
          className="text-ink-tertiary hover:text-down inline-flex items-center"
          aria-label="删除"
          title="删除订阅"
        >
          <Trash2 size={14} strokeWidth={1.5} />
        </button>
      ),
    },
  ];

  return (
    <ResizableTable
      storageKey="signals.subscriptions"
      columns={cols}
      rows={rows}
      rowKey={(r) => r.id}
      rowHeightPx={36}
      rowClassName={(r) => (r.enabled ? undefined : "opacity-60")}
    />
  );
}

// ─────────────────────────────────────────────────────────── //
// 添加订阅对话框
// ─────────────────────────────────────────────────────────── //
interface AddDialogProps {
  watchlist: WatchlistItem[];
  strategies: Strategy[];
  onClose: () => void;
  onSubmit: (body: {
    code: string;
    strategy_id: string;
    kind: SubscriptionKind;
  }) => void;
  submitting: boolean;
}

function AddSubscriptionDialog({
  watchlist,
  strategies,
  onClose,
  onSubmit,
  submitting,
}: AddDialogProps) {
  const [code, setCode] = useState(watchlist[0]?.code ?? "");
  const [strategyId, setStrategyId] = useState(strategies[0]?.id ?? "");
  const [kind, setKind] = useState<SubscriptionKind>(() =>
    defaultKindFor(strategies[0]?.id ?? ""),
  );

  const onStrategyChange = (sid: string) => {
    setStrategyId(sid);
    // 切换策略时同步推导默认 kind
    setKind(defaultKindFor(sid));
  };

  const valid = code && strategyId;
  const isDsl = strategyId.startsWith("dsl_");

  // 适用标的白名单警告：选中的策略声明了 applicable_codes，但 code 不在内
  const selectedStrategy = strategies.find((s) => s.id === strategyId);
  const applicableCodes = selectedStrategy?.applicable_codes ?? null;
  const codeOutOfScope =
    !!code &&
    Array.isArray(applicableCodes) &&
    applicableCodes.length > 0 &&
    !applicableCodes.includes(code);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-base/80 backdrop-blur"
      role="dialog"
      aria-modal="true"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-[480px] bg-surface border border-line-subtle">
        <header className="flex items-center justify-between px-4 py-3 border-b border-line-subtle">
          <h2 className="text-[14px] font-medium tracking-tight">
            添加扫描订阅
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
                自选列表为空，请先去【行情】页添加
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

          <Field label="策略">
            {strategies.length === 0 ? (
              <div className="mono text-[11px] text-down">
                暂无可用策略
              </div>
            ) : (
              <Select
                value={strategyId}
                onChange={(v) => onStrategyChange(String(v))}
                options={strategies.map((s) => ({
                  value: s.id,
                  label: s.name,
                }))}
                wrapperClassName="w-full"
              />
            )}
          </Field>

          <Field label="扫描类型">
            <Select
              value={kind}
              onChange={(v) => setKind(v as SubscriptionKind)}
              options={[
                { value: "eod", label: KIND_LABELS.eod },
                { value: "intraday", label: KIND_LABELS.intraday },
                { value: "both", label: KIND_LABELS.both },
              ]}
              wrapperClassName="w-full"
            />
            <p className="mono text-[10px] text-ink-tertiary mt-1.5">
              {isDsl
                ? "AI/DSL 策略仅在【盘中】扫描中评估；选择 EOD 不会有效"
                : "静态策略仅在【EOD】扫描中评估；选择盘中不会有效"}
            </p>
          </Field>

          {codeOutOfScope && (
            <div
              className="mono text-[11px] px-3 py-2 border border-warn/40 bg-warn/10 text-warn"
              data-testid="applicable-codes-warning"
            >
              ⚠ 该策略声明仅适用于{" "}
              <span className="text-ink-primary">
                {applicableCodes!.join(" / ")}
              </span>
              ；当前选中{" "}
              <span className="text-ink-primary">{code}</span>{" "}
              不在白名单内，结果可能不准确。仍可强制订阅，但请确认这是有意为之。
            </div>
          )}
        </div>

        <footer className="flex items-center justify-end gap-2 px-4 py-3 border-t border-line-subtle bg-base/40">
          <Button size="sm" variant="ghost" onClick={onClose}>
            取消
          </Button>
          <Button
            size="sm"
            variant="primary"
            disabled={!valid || submitting}
            onClick={() =>
              onSubmit({
                code,
                strategy_id: strategyId,
                kind,
              })
            }
          >
            {submitting ? "添加中…" : "添加"}
          </Button>
        </footer>
      </div>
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
    <label className="block">
      <span className="label-caps">{label}</span>
      <div className="mt-1">{children}</div>
    </label>
  );
}
