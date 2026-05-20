"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Plus,
  RotateCcw,
  Archive,
  Trash2,
  Briefcase,
  Save,
  X as XIcon,
} from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import {
  formatAmount,
  formatPercent,
  formatTimestamp,
  changeColor,
  formatChangeArrow,
} from "@/lib/format";
import type {
  AccountSpec,
  AccountDetail,
  ListResult,
  PositionItem,
  SnapshotItem,
  Strategy,
} from "@/lib/types";
import { PageHeader } from "@/components/domain/PageHeader";
import { Frame } from "@/components/domain/Frame";
import { Select } from "@/components/domain/Select";
import { StockLink } from "@/components/domain/StockLink";
import { EquityChart } from "@/components/domain/EquityChart";
import {
  ErrorBanner,
  SectionSkeleton,
  EmptyState,
} from "@/components/domain/States";
import { useConfirm } from "@/components/ui/ConfirmProvider";
import { Button } from "@/components/ui/Button";

// ─────────────────────────────────────────────────────────── //
// 顶层页面：左 240 / 中 flex / 右 320
// ─────────────────────────────────────────────────────────── //
export default function AccountsPage() {
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [createOpen, setCreateOpen] = useState(false);

  const list = useQuery({
    queryKey: ["accounts", "list"],
    queryFn: () =>
      api<ListResult<AccountSpec>>("/api/accounts?include_archived=false"),
  });

  // 自动选中第一个账户
  useEffect(() => {
    if (selectedId == null && list.data?.items.length) {
      setSelectedId(list.data.items[0].id);
    }
  }, [list.data, selectedId]);

  const total = list.data?.total ?? 0;

  return (
    <div>
      <PageHeader
        title="账户管理"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            MULTI · SQLITE
          </span>
        }
        meta={<span>{total} 个活跃账户 · 物理隔离的 PaperBroker 实例</span>}
        actions={
          <Button
            variant="primary"
            leftIcon={<Plus strokeWidth={2} />}
            onClick={() => setCreateOpen(true)}
          >
            新建账户
          </Button>
        }
      />

      <div className="grid grid-cols-1 lg:grid-cols-[240px_minmax(0,1fr)_320px] gap-4">
        {/* 左：账户列表 */}
        <AccountList
          items={list.data?.items ?? []}
          loading={list.isLoading}
          error={list.error}
          selectedId={selectedId}
          onSelect={setSelectedId}
          onCreate={() => setCreateOpen(true)}
        />

        {/* 中：选中详情 */}
        {selectedId != null ? (
          <AccountDetailPanel id={selectedId} />
        ) : (
          <Frame title="账户详情" meta="未选中">
            <EmptyState
              title="尚无账户被选中"
              description="从左侧列表选一个账户，或点击右上角 [新建账户]"
            />
          </Frame>
        )}

        {/* 右：操作 + 元信息 */}
        {selectedId != null && (
          <AccountActionsPanel
            id={selectedId}
            onDeleted={() => {
              setSelectedId(null);
            }}
          />
        )}
      </div>

      {/* 新建对话框 */}
      <CreateAccountDialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={(id) => {
          setSelectedId(id);
          setCreateOpen(false);
        }}
      />
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 左侧账户列表
// ─────────────────────────────────────────────────────────── //
function AccountList({
  items,
  loading,
  error,
  selectedId,
  onSelect,
  onCreate,
}: {
  items: AccountSpec[];
  loading: boolean;
  error: unknown;
  selectedId: number | null;
  onSelect: (id: number) => void;
  onCreate: () => void;
}) {
  return (
    <Frame title="账户列表" meta={`${items.length}`}>
      <div className="px-2 pb-3 overflow-y-auto max-h-[calc(100vh-260px)] min-h-[400px]">
        {loading && <SectionSkeleton height={200} />}
        {error ? <ErrorBanner error={error} /> : null}
        {!loading && !error && items.length === 0 && (
          <EmptyState
            title="尚无账户"
            description="点击下方按钮创建第一个账户"
            action={{ label: "新建账户", onClick: onCreate }}
          />
        )}
        {items.length > 0 && (
          <ul className="space-y-px">
            {items.map((a) => (
              <li key={a.id}>
                <AccountListRow
                  spec={a}
                  active={a.id === selectedId}
                  onSelect={() => onSelect(a.id)}
                />
              </li>
            ))}
          </ul>
        )}
      </div>
    </Frame>
  );
}

function AccountListRow({
  spec,
  active,
  onSelect,
}: {
  spec: AccountSpec;
  active: boolean;
  onSelect: () => void;
}) {
  // 行内拉摘要（轻量），用 detail endpoint 但只读 snapshot
  // refetchInterval 60s 保证持仓现价 / 净值 / 盈亏随后端 daily / intraday 价格刷新
  const detail = useQuery({
    queryKey: ["accounts", "detail", spec.id],
    queryFn: () => api<AccountDetail>(`/api/accounts/${spec.id}`),
    staleTime: 30_000,
    refetchInterval: 60_000,
    refetchIntervalInBackground: false,
  });
  const snap = detail.data?.snapshot;
  const pnlPct = snap?.daily_pnl_pct ?? 0;
  const totalReturn = detail.data?.metrics.total_return_pct ?? 0;

  return (
    <button
      type="button"
      onClick={onSelect}
      className={cn(
        "w-full text-left px-2.5 py-2 border-l-2 border-transparent transition-colors",
        active
          ? "bg-accent/[0.06] border-l-accent"
          : "hover:bg-elevated",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <span
          className={cn(
            "text-[12.5px] truncate",
            active ? "text-ink-primary" : "text-ink-secondary",
          )}
        >
          {spec.name}
        </span>
        <span className="mono text-[9.5px] text-ink-tertiary tracking-wider">
          #{spec.id}
        </span>
      </div>
      <div className="mt-1 flex items-center justify-between gap-2">
        <span className="mono text-[11px] num-tight text-ink-primary">
          {snap
            ? formatAmount(snap.portfolio_value, "RMB")
            : formatAmount(spec.initial_cash, "RMB")}
        </span>
        <span
          className={cn(
            "mono text-[10.5px]",
            changeColor(pnlPct),
          )}
        >
          {snap ? formatPercent(pnlPct, { sign: false }) : "—"}
        </span>
      </div>
      <div className="mt-0.5 flex items-center justify-between gap-2 mono text-[9.5px] text-ink-tertiary">
        <span>{spec.strategy_id || "—"}</span>
        <span className={changeColor(totalReturn)}>
          累计 {snap ? formatPercent(totalReturn, { sign: false }) : "—"}
        </span>
      </div>
    </button>
  );
}

// ─────────────────────────────────────────────────────────── //
// 中间详情面板
// ─────────────────────────────────────────────────────────── //
function AccountDetailPanel({ id }: { id: number }) {
  // 主面板：持仓现价 / 净值 / 盈亏 — 用户最关注的实时数据，30s 自动刷新
  const detail = useQuery({
    queryKey: ["accounts", "detail", id],
    queryFn: () => api<AccountDetail>(`/api/accounts/${id}`),
    refetchInterval: 30_000,
    refetchIntervalInBackground: false,
  });

  // 净值曲线：每账户独立读历史快照，按 date 升序
  // include_live=true 让后端在尾巴追加今日实时净值点（live=true 标识），
  // 否则 EOD cron 没跑前曲线会缺当天数据.
  // 刷新 60s（实时点跟主面板 detail 同步）
  const snapshotsQ = useQuery({
    queryKey: ["accounts", "snapshots", id],
    queryFn: () =>
      api<{ items: SnapshotItem[]; total: number }>(
        `/api/accounts/${id}/snapshots?limit=365&include_live=true`,
      ),
    staleTime: 30_000,
    refetchInterval: 60_000,
    refetchIntervalInBackground: false,
  });

  if (detail.isLoading) {
    return (
      <Frame title="账户详情" meta="加载中">
        <SectionSkeleton height={400} />
      </Frame>
    );
  }
  if (detail.error) {
    return (
      <Frame title="账户详情" meta="错误">
        <ErrorBanner error={detail.error} />
      </Frame>
    );
  }
  if (!detail.data) return null;

  const { spec, snapshot, positions, metrics } = detail.data;

  return (
    <div className="space-y-4">
      <Frame title="净值" meta={`#${spec.id}`}>
        <div className="px-4 pb-4 grid grid-cols-2 md:grid-cols-4 gap-4">
          <KpiCell
            label="净值"
            value={formatAmount(snapshot.portfolio_value, "RMB")}
            sub={`初始 ${formatAmount(spec.initial_cash, "RMB")}`}
          />
          <KpiCell
            label="现金"
            value={formatAmount(snapshot.cash, "RMB")}
            sub={
              snapshot.portfolio_value > 0
                ? `${(
                    (snapshot.cash / snapshot.portfolio_value) *
                    100
                  ).toFixed(2)}% 占比`
                : "—"
            }
          />
          <KpiCell
            label="当日盈亏"
            value={
              <span className={changeColor(snapshot.daily_pnl_pct)}>
                {formatChangeArrow(snapshot.daily_pnl_pct)}{" "}
                {formatPercent(snapshot.daily_pnl_pct, { sign: false })}
              </span>
            }
            sub={`${snapshot.positions_count} 个仓位`}
          />
          <KpiCell
            label="累计收益"
            value={
              <span className={changeColor(metrics.total_return_pct)}>
                {formatPercent(metrics.total_return_pct, { sign: false })}
              </span>
            }
            sub={
              <span className={changeColor(metrics.max_drawdown_pct)}>
                最大回撤 {formatPercent(metrics.max_drawdown_pct, { sign: false })}
              </span>
            }
          />
        </div>
      </Frame>

      <Frame
        title="净值曲线"
        meta={
          snapshotsQ.data && snapshotsQ.data.items.length > 0
            ? `${snapshotsQ.data.items.length} 日`
            : "暂无数据"
        }
      >
        <div className="px-4 pb-4">
          {snapshotsQ.isLoading ? (
            <SectionSkeleton height={220} />
          ) : snapshotsQ.data && snapshotsQ.data.items.length > 0 ? (
            <EquityChart
              data={snapshotsQ.data.items.map((s) => ({
                date: s.date,
                portfolio_value: s.portfolio_value,
                cash: s.cash,
                positions_value: s.positions_value,
              }))}
              currency="RMB"
              baseline={spec.initial_cash}
              height={220}
              defaultRange="1M"
            />
          ) : (
            <div className="h-[220px] flex items-center justify-center bg-elevated/20 border border-dashed border-line-subtle text-[11.5px] text-ink-tertiary">
              尚无快照数据 · 等 EOD pipeline (17:00) 跑完产生第一条
            </div>
          )}
        </div>
      </Frame>

      <Frame
        title="持仓"
        meta={`${positions.length} ${positions.length === 1 ? "position" : "positions"}`}
      >
        {positions.length === 0 ? (
          <EmptyState
            title="当前空仓"
            description={
              snapshot.cash > 0
                ? `现金 ${formatAmount(snapshot.cash, "RMB")} · 等下次扫描触发买入`
                : "等下次扫描触发买入"
            }
          />
        ) : (
          <PositionsTable
            items={positions}
            totalValue={snapshot.portfolio_value}
          />
        )}
      </Frame>
    </div>
  );
}

function KpiCell({
  label,
  value,
  sub,
}: {
  label: string;
  value: React.ReactNode;
  sub?: React.ReactNode;
}) {
  return (
    <div>
      <div className="label-caps mb-1.5">{label}</div>
      <div className="mono num-tight text-[18px] leading-none">{value}</div>
      {sub && (
        <div className="mt-1.5 mono text-[10.5px] text-ink-tertiary">
          {sub}
        </div>
      )}
    </div>
  );
}

function PositionsTable({
  items,
  totalValue,
}: {
  items: PositionItem[];
  totalValue: number;
}) {
  return (
    <div className="overflow-x-auto overflow-y-auto border-t border-line-subtle max-h-[calc(100vh-680px)] min-h-[260px]">
      <table className="w-full text-[12px] min-w-[640px]">
        <thead className="sticky top-0 z-[1] bg-surface">
          <tr className="border-b border-line-subtle">
            <Th>代码</Th>
            <Th>名称</Th>
            <Th right>数量</Th>
            <Th right>成本</Th>
            <Th right>现价</Th>
            <Th right>市值</Th>
            <Th right>盈亏</Th>
            <Th>占比</Th>
          </tr>
        </thead>
        <tbody>
          {items.map((p) => {
            const pnl = p.market_value - p.qty * p.cost;
            const weight =
              totalValue > 0 ? (p.market_value / totalValue) * 100 : 0;
            return (
              <tr
                key={`${p.market}:${p.code}`}
                className="h-9 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30"
              >
                <td className="mono pl-4">
                  <StockLink code={p.code} />
                </td>
                <td>
                  <StockLink code={p.code} name={p.name} show="name" />
                  <span className="ml-1.5 mono text-[10px] text-ink-muted">
                    {p.market}
                  </span>
                </td>
                <td className="mono text-right">{p.qty}</td>
                <td className="mono text-right text-ink-secondary">
                  {p.cost.toFixed(2)}
                </td>
                <td
                  className={cn(
                    "mono text-right",
                    p.last_price != null && p.last_price > p.cost && "text-up",
                    p.last_price != null && p.last_price < p.cost && "text-down",
                    (p.last_price == null || p.last_price === p.cost) && "text-ink-secondary",
                  )}
                >
                  {p.last_price != null ? p.last_price.toFixed(2) : "—"}
                </td>
                <td className="mono text-right">
                  {formatAmount(p.market_value, p.currency)}
                </td>
                <td
                  className={cn(
                    "mono text-right",
                    pnl > 0 && "text-up",
                    pnl < 0 && "text-down",
                    pnl === 0 && "text-ink-tertiary",
                  )}
                >
                  {formatAmount(pnl, p.currency, { sign: true })}
                </td>
                <td className="pl-3 pr-4">
                  <div className="flex items-center gap-2">
                    <div className="flex-1 h-1.5 bg-line-subtle max-w-[100px] overflow-hidden">
                      <div
                        className="h-full bg-accent"
                        style={{
                          width: `${Math.max(weight, 0.5)}%`,
                          minWidth: 2,
                        }}
                      />
                    </div>
                    <span className="mono text-[10.5px] text-ink-secondary w-10 text-right">
                      {weight.toFixed(1)}%
                    </span>
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Th({
  children,
  right,
}: {
  children: React.ReactNode;
  right?: boolean;
}) {
  return (
    <th
      className={cn(
        "label-caps py-2 font-medium",
        right ? "text-right pr-3" : "text-left pl-4",
      )}
    >
      {children}
    </th>
  );
}

// ─────────────────────────────────────────────────────────── //
// 右侧操作面板
// ─────────────────────────────────────────────────────────── //
function AccountActionsPanel({
  id,
  onDeleted,
}: {
  id: number;
  onDeleted: () => void;
}) {
  const queryClient = useQueryClient();
  const confirm = useConfirm();
  const detail = useQuery({
    queryKey: ["accounts", "detail", id],
    queryFn: () => api<AccountDetail>(`/api/accounts/${id}`),
  });
  const strategies = useQuery({
    queryKey: ["strategies"],
    queryFn: () => api<ListResult<Strategy>>("/api/strategies"),
    staleTime: 5 * 60 * 1000,
  });

  const [name, setName] = useState("");
  const [strategyId, setStrategyId] = useState("");
  const [description, setDescription] = useState("");

  useEffect(() => {
    if (!detail.data) return;
    setName(detail.data.spec.name);
    setStrategyId(detail.data.spec.strategy_id);
    setDescription(detail.data.spec.description);
  }, [detail.data]);

  const patch = useMutation({
    mutationFn: (body: {
      name?: string;
      strategy_id?: string;
      description?: string;
    }) =>
      api<AccountSpec>(`/api/accounts/${id}`, { method: "PATCH", body }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["accounts"] });
    },
  });

  const reset = useMutation({
    mutationFn: () =>
      api<AccountSpec>(`/api/accounts/${id}/reset`, { method: "POST" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["accounts"] });
    },
  });

  const archive = useMutation({
    mutationFn: () =>
      api<AccountSpec>(`/api/accounts/${id}/archive`, { method: "POST" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["accounts"] });
    },
  });

  const remove = useMutation({
    mutationFn: () =>
      api(`/api/accounts/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["accounts"] });
      onDeleted();
    },
  });

  if (detail.isLoading) {
    return (
      <Frame title="操作" meta="加载中">
        <SectionSkeleton height={300} />
      </Frame>
    );
  }
  if (detail.error || !detail.data) {
    return (
      <Frame title="操作" meta="错误">
        <ErrorBanner error={detail.error} />
      </Frame>
    );
  }

  const spec = detail.data.spec;
  const dirty =
    name !== spec.name ||
    strategyId !== spec.strategy_id ||
    description !== spec.description;

  const handleReset = async () => {
    const ok = await confirm({
      title: `重置账户「${spec.name}」`,
      description: `这将清空全部持仓与流水，把现金重置为初始 ${formatAmount(spec.initial_cash, "RMB")}。\n该操作不可恢复。`,
      confirmLabel: "重置",
      tone: "danger",
    });
    if (ok) reset.mutate();
  };

  const handleArchive = async () => {
    const ok = await confirm({
      title: `归档账户「${spec.name}」`,
      description: "归档后默认列表不再显示，但持仓与流水仍保留。",
      confirmLabel: "归档",
    });
    if (ok) archive.mutate();
  };

  const handleDelete = async () => {
    const ok = await confirm({
      title: `彻底删除账户「${spec.name}」`,
      description: "持仓 / 流水 / 配置全部丢失，不可恢复。",
      confirmLabel: "永久删除",
      tone: "danger",
    });
    if (ok) remove.mutate();
  };

  return (
    <div className="space-y-4">
      <Frame title="元数据" meta={`#${spec.id}`}>
        <div className="px-3 pb-3 space-y-2.5">
          <Field label="名称">
            <TextInput value={name} onChange={setName} placeholder="账户名称" />
          </Field>
          <Field label="策略">
            {strategies.isLoading ? (
              <div className="h-7 bg-elevated/30 animate-pulse" />
            ) : (
              <Select
                value={strategyId}
                onChange={(v) => setStrategyId(String(v))}
                options={(() => {
                  const opts = (strategies.data?.items ?? []).map((s) => ({
                    value: s.id,
                    label: `${s.id} · ${s.name}`,
                  }));
                  // 兼容老账户的非标准策略 id（manual / benchmark / 已删除策略）
                  if (
                    strategyId &&
                    !opts.some((o) => o.value === strategyId)
                  ) {
                    opts.unshift({
                      value: strategyId,
                      label: `${strategyId} (历史值)`,
                    });
                  }
                  // 兜底常用值
                  for (const extra of ["manual", "benchmark"]) {
                    if (!opts.some((o) => o.value === extra)) {
                      opts.push({ value: extra, label: extra });
                    }
                  }
                  return opts;
                })()}
                wrapperClassName="w-full"
                size="sm"
              />
            )}
          </Field>
          <Field label="描述">
            <textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={3}
              className="w-full px-2.5 py-1.5 text-[12px] bg-base border border-line-subtle text-ink-primary placeholder:text-ink-tertiary focus:outline-none focus:border-accent resize-none"
              placeholder="账户用途 / 备注"
            />
          </Field>
          <button
            type="button"
            disabled={!dirty || patch.isPending}
            onClick={() =>
              patch.mutate({
                name,
                strategy_id: strategyId,
                description,
              })
            }
            className={cn(
              "w-full h-8 mono text-[12px] font-medium flex items-center justify-center gap-1.5",
              dirty
                ? "bg-accent hover:bg-accent-hover text-base"
                : "bg-elevated text-ink-tertiary cursor-not-allowed",
            )}
          >
            <Save className="w-3.5 h-3.5" strokeWidth={1.5} />
            {patch.isPending ? "保存中…" : "保存"}
          </button>
          {patch.error && <ErrorBanner error={patch.error} />}
        </div>
      </Frame>

      <Frame title="危险操作" meta="操作不可恢复">
        <div className="px-3 pb-3 space-y-2">
          <ActionButton
            icon={<RotateCcw className="w-3.5 h-3.5" strokeWidth={1.5} />}
            label={reset.isPending ? "重置中…" : "重置到初始资金"}
            onClick={handleReset}
            disabled={reset.isPending}
            tone="warn"
          />
          <ActionButton
            icon={<Archive className="w-3.5 h-3.5" strokeWidth={1.5} />}
            label={
              spec.archived
                ? "已归档"
                : archive.isPending
                  ? "归档中…"
                  : "归档此账户"
            }
            onClick={handleArchive}
            disabled={spec.archived || archive.isPending}
            tone="muted"
          />
          <ActionButton
            icon={<Trash2 className="w-3.5 h-3.5" strokeWidth={1.5} />}
            label={remove.isPending ? "删除中…" : "彻底删除"}
            onClick={handleDelete}
            disabled={remove.isPending}
            tone="danger"
          />
          {(reset.error || archive.error || remove.error) && (
            <ErrorBanner
              error={reset.error || archive.error || remove.error}
            />
          )}
        </div>
      </Frame>

      <Frame title="信息" meta="元数据">
        <div className="px-3 pb-3 space-y-1.5 text-[11px] mono">
          <InfoRow k="ID" v={`#${spec.id}`} />
          <InfoRow k="初始资金" v={formatAmount(spec.initial_cash, "RMB")} />
          <InfoRow
            k="手续费率"
            v={formatPercent(spec.commission * 100, {
              sign: false,
              precision: 4,
            })}
          />
          <InfoRow k="是否归档" v={spec.archived ? "是" : "否"} />
          <InfoRow k="创建时间" v={formatTimestamp(spec.created_at)} />
          <InfoRow k="更新时间" v={formatTimestamp(spec.updated_at)} />
        </div>
      </Frame>
    </div>
  );
}

function ActionButton({
  icon,
  label,
  onClick,
  disabled,
  tone,
}: {
  icon: React.ReactNode;
  label: string;
  onClick: () => void;
  disabled?: boolean;
  tone: "warn" | "danger" | "muted";
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={cn(
        "w-full h-8 px-3 border text-[12px] flex items-center gap-2 transition-colors",
        tone === "warn" &&
          "border-warn/40 text-warn hover:bg-warn/10",
        tone === "danger" &&
          "border-danger/40 text-danger hover:bg-danger/10",
        tone === "muted" &&
          "border-line-subtle text-ink-secondary hover:bg-elevated",
        disabled && "opacity-50 cursor-not-allowed",
      )}
    >
      {icon}
      <span>{label}</span>
    </button>
  );
}

function InfoRow({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-2">
      <span className="text-ink-tertiary">{k}</span>
      <span className="text-ink-secondary truncate">{v}</span>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 创建账户 Dialog
// ─────────────────────────────────────────────────────────── //
function CreateAccountDialog({
  open,
  onClose,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  onCreated: (id: number) => void;
}) {
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [initialCash, setInitialCash] = useState("500000");
  const [strategyId, setStrategyId] = useState("");
  const [description, setDescription] = useState("");

  const strategies = useQuery({
    queryKey: ["strategies"],
    queryFn: () => api<ListResult<Strategy>>("/api/strategies"),
    staleTime: 5 * 60 * 1000,
    enabled: open,
  });

  const reset = () => {
    setName("");
    setInitialCash("500000");
    setStrategyId("");
    setDescription("");
  };

  useEffect(() => {
    if (!open) reset();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [open, onClose]);

  const create = useMutation({
    mutationFn: (body: {
      name: string;
      initial_cash: number;
      strategy_id: string;
      description: string;
    }) =>
      api<AccountSpec>("/api/accounts", { method: "POST", body }),
    onSuccess: (spec) => {
      queryClient.invalidateQueries({ queryKey: ["accounts"] });
      onCreated(spec.id);
    },
  });

  if (!open) return null;

  const cashN = parseFloat(initialCash);
  const valid =
    name.trim().length > 0 && Number.isFinite(cashN) && cashN >= 0;

  const handleSubmit = () => {
    if (!valid) return;
    create.mutate({
      name: name.trim(),
      initial_cash: cashN,
      strategy_id: strategyId.trim(),
      description: description.trim(),
    });
  };

  const error = create.error as ApiError | null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-base/80 backdrop-blur"
      role="dialog"
      aria-modal="true"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-[440px] bg-surface border border-line-subtle">
        <header className="flex items-center justify-between px-4 py-3 border-b border-line-subtle">
          <div className="flex items-center gap-2">
            <Briefcase className="w-4 h-4 text-accent" strokeWidth={1.5} />
            <h2 className="text-[14px] font-medium tracking-tight">
              新建账户
            </h2>
            <span className="mono text-[10px] text-ink-tertiary tracking-wider">
              MULTI · PAPER
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-ink-tertiary hover:text-ink-primary"
            aria-label="关闭"
          >
            <XIcon className="w-4 h-4" strokeWidth={1.5} />
          </button>
        </header>

        <div className="p-4 space-y-3">
          <Field label="名称">
            <TextInput
              value={name}
              onChange={setName}
              placeholder="保守组合 / 进攻组合 ..."
              autoFocus
            />
          </Field>

          <Field label="初始资金 (RMB)">
            <TextInput
              value={initialCash}
              onChange={setInitialCash}
              placeholder="500000"
              type="number"
              mono
            />
          </Field>

          <Field label="策略（可选）">
            <Select
              value={strategyId}
              onChange={(v) => setStrategyId(String(v))}
              options={(() => {
                const opts: { value: string; label: string }[] = [
                  { value: "", label: "—— 不指定（手动账户）——" },
                ];
                for (const s of strategies.data?.items ?? []) {
                  opts.push({
                    value: s.id,
                    label: `${s.id} · ${s.name}`,
                  });
                }
                for (const extra of ["manual", "benchmark"]) {
                  if (!opts.some((o) => o.value === extra)) {
                    opts.push({ value: extra, label: extra });
                  }
                }
                return opts;
              })()}
              wrapperClassName="w-full"
              size="sm"
            />
          </Field>

          <Field label="描述（可选）">
            <textarea
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={2}
              className="w-full px-2.5 py-1.5 text-[12px] bg-base border border-line-subtle text-ink-primary placeholder:text-ink-tertiary focus:outline-none focus:border-accent resize-none"
              placeholder="账户用途备注"
            />
          </Field>

          {error && (
            <div className="bg-down/10 border border-down/40 px-3 py-2 mono text-[11px]">
              <div className="text-down mb-0.5">⚠ {error.code}</div>
              <div className="text-ink-secondary">{error.message}</div>
              <div className="text-ink-tertiary text-[10px] mt-1">
                request_id={error.requestId}
              </div>
            </div>
          )}
        </div>

        <footer className="flex items-center justify-end gap-2 px-4 py-3 border-t border-line-subtle">
          <button
            type="button"
            onClick={onClose}
            className="h-8 px-3 border border-line-subtle hover:border-line bg-surface text-[12px] text-ink-secondary"
          >
            取消
          </button>
          <button
            type="button"
            disabled={!valid || create.isPending}
            onClick={handleSubmit}
            className={cn(
              "h-8 px-4 mono text-[12px] font-medium flex items-center gap-1.5",
              !valid || create.isPending
                ? "bg-elevated text-ink-tertiary cursor-not-allowed"
                : "bg-accent hover:bg-accent-hover text-base",
            )}
          >
            <Plus className="w-3.5 h-3.5" strokeWidth={2} />
            {create.isPending ? "创建中…" : "创建"}
          </button>
        </footer>
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 通用小组件
// ─────────────────────────────────────────────────────────── //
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

function TextInput({
  value,
  onChange,
  placeholder,
  type = "text",
  autoFocus,
  mono,
}: {
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  type?: string;
  autoFocus?: boolean;
  mono?: boolean;
}) {
  return (
    <input
      type={type}
      value={value}
      onChange={(e) => onChange(e.target.value)}
      placeholder={placeholder}
      autoFocus={autoFocus}
      className={cn(
        "w-full h-8 px-2.5 text-[12px] bg-base border border-line-subtle text-ink-primary placeholder:text-ink-tertiary focus:outline-none focus:border-accent",
        mono && "mono",
      )}
    />
  );
}
