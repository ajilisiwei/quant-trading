"use client";

import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowDownRight, ArrowUpRight, RefreshCcw } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type {
  SectorKind,
  SectorRotationItem,
  SectorRotationResponse,
  SectorWindow,
} from "@/lib/types";
import {
  EmptyState,
  ErrorBanner,
  SectionSkeleton,
} from "@/components/domain/States";
import { SortableTh, useSortable } from "@/components/market-brief/sortable";
import {
  Pagination,
  type PageSize,
} from "@/components/domain/Pagination";

type RotSortKey = "rank_delta" | "name" | "rank_now" | "change_pct" | "net_inflow_yi";
const ROT_PAGE_SIZE_OPTIONS = [10, 20, 50] as const;

interface Props {
  kind: SectorKind;
  window: SectorWindow;
}

/**
 * 板块轮动雷达 —— 比较「最新快照」与 N 天前快照的板块排名差.
 *
 * - rising：rank 下降最多（数字变小 = 排名变好）— 资金新进 / 新主线
 * - falling：rank 上升最多（数字变大 = 排名变差）— 资金撤离
 *
 * 数据完全依赖 ``sector_flow_snapshots`` 历史；至少要有两天数据.
 */
export function SectorRotationPanel({ kind, window }: Props) {
  const [baseline, setBaseline] = useState(5);
  const q = useQuery({
    queryKey: ["sectors", "rotation", kind, window, baseline],
    queryFn: () =>
      api<SectorRotationResponse>(
        `/api/market/sectors/rotation?kind=${kind}&window=${window}&baseline_days_ago=${baseline}&top=30`,
      ),
    staleTime: 60_000,
  });

  return (
    <div className="border border-line-subtle bg-base">
      <div className="px-3 py-2 border-b border-line-subtle flex items-center justify-between flex-wrap gap-2">
        <div className="flex items-center gap-2 flex-wrap">
          <span className="mono text-[11.5px] text-ink-secondary tracking-wider">
            轮动雷达
          </span>
          {q.data?.latest_date && q.data.baseline_date ? (
            <span className="mono text-[10.5px] text-ink-tertiary">
              {q.data.baseline_date} → {q.data.latest_date}
            </span>
          ) : (
            <span className="mono text-[10.5px] text-ink-tertiary">
              {kind === "industry" ? "行业" : "概念"} · {windowLabel(window)}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5">
          <span className="mono text-[10.5px] text-ink-tertiary">基线</span>
          {[3, 5, 10, 20].map((d) => (
            <button
              key={d}
              type="button"
              onClick={() => setBaseline(d)}
              className={cn(
                "h-6 px-2 mono text-[10.5px] border",
                baseline === d
                  ? "border-accent/60 text-accent"
                  : "border-line-subtle text-ink-tertiary hover:text-ink-secondary",
              )}
            >
              {d}天前
            </button>
          ))}
          <button
            type="button"
            onClick={() => q.refetch()}
            disabled={q.isFetching}
            className="h-6 px-2 mono text-[10.5px] border border-line-subtle text-ink-tertiary hover:text-accent inline-flex items-center gap-1 disabled:opacity-50"
          >
            <RefreshCcw
              className={cn("w-3 h-3", q.isFetching && "animate-spin")}
              strokeWidth={1.8}
            />
            刷新
          </button>
        </div>
      </div>

      <div className="p-2">
        {q.isLoading && <SectionSkeleton height={200} />}
        {q.error && <ErrorBanner error={q.error as Error} />}
        {q.data && !q.data.baseline_date && (
          <EmptyState
            title="快照历史不足"
            description={
              "需要至少 2 个不同 snapshot_date：跑 python -m scripts.sector_flow_snapshot "
              + "或等 cron 自动入库"
            }
          />
        )}
        {q.data && q.data.baseline_date && (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <RotationTable
              title="资金新进（rank 上升）"
              tone="up"
              icon={<ArrowUpRight className="w-3.5 h-3.5" strokeWidth={1.8} />}
              items={q.data.rising}
              defaultDir="asc"
            />
            <RotationTable
              title="资金撤离（rank 下降）"
              tone="down"
              icon={<ArrowDownRight className="w-3.5 h-3.5" strokeWidth={1.8} />}
              items={q.data.falling}
              defaultDir="desc"
            />
          </div>
        )}
      </div>
    </div>
  );
}

function RotationTable({
  title,
  tone,
  icon,
  items,
  defaultDir,
}: {
  title: string;
  tone: "up" | "down";
  icon: React.ReactNode;
  items: SectorRotationItem[];
  /** 默认排序方向：rising 表 asc（负值在前）；falling 表 desc（正值在前） */
  defaultDir: "asc" | "desc";
}) {
  const { sorted, sort, toggle } = useSortable<SectorRotationItem, RotSortKey>(
    items,
    {
      rank_delta: (r) => r.rank_delta,
      name: (r) => r.name,
      rank_now: (r) => r.rank_now,
      change_pct: (r) => r.change_pct,
      net_inflow_yi: (r) => r.net_inflow_yi,
    },
    { key: "rank_delta", dir: defaultDir },
  );

  const [page, setPage] = useState(0);
  const [size, setSize] = useState<PageSize>(
    10 as unknown as PageSize, // 10 不在默认 PAGE_SIZE_OPTIONS 里，但传给自定义 pageSizeOptions
  );
  useEffect(() => {
    setPage(0);
  }, [items, sort, size]);

  const total = sorted.length;
  const totalPages = Math.max(1, Math.ceil(total / size));
  const pagedRows = useMemo(
    () => sorted.slice(page * size, (page + 1) * size),
    [sorted, page, size],
  );

  return (
    <div className="border border-line-subtle">
      <div
        className={cn(
          "px-2.5 py-1.5 border-b border-line-subtle flex items-center gap-1.5 mono text-[11px] tracking-wider",
          tone === "up" ? "text-up" : "text-down",
        )}
      >
        {icon}
        {title}
        <span className="text-ink-tertiary ml-auto">{total} 条</span>
      </div>
      {items.length === 0 ? (
        <div className="px-3 py-3 mono text-[11px] text-ink-tertiary">
          无数据
        </div>
      ) : (
        <>
        <div className="overflow-x-auto overflow-y-auto max-h-[calc(100vh-500px)] min-h-[240px]">
          <table className="w-full text-[12px]">
            <thead>
              <tr className="text-ink-tertiary label-caps border-b border-line-subtle">
                <SortableTh
                  sortKey="rank_delta"
                  label="Δ"
                  align="right"
                  state={sort}
                  onToggle={toggle}
                  className="w-12"
                />
                <SortableTh
                  sortKey="name"
                  label="板块"
                  align="left"
                  state={sort}
                  onToggle={toggle}
                />
                <SortableTh
                  sortKey="rank_now"
                  label="排名"
                  align="right"
                  state={sort}
                  onToggle={toggle}
                />
                <SortableTh
                  sortKey="change_pct"
                  label="涨跌"
                  align="right"
                  state={sort}
                  onToggle={toggle}
                />
                <SortableTh
                  sortKey="net_inflow_yi"
                  label="净流入"
                  align="right"
                  state={sort}
                  onToggle={toggle}
                />
              </tr>
            </thead>
            <tbody>
              {pagedRows.map((it) => {
                const delta = it.rank_delta;
                const inflow = it.net_inflow_yi;
                const chg = it.change_pct;
                return (
                  <tr
                    key={it.name}
                    className="border-b border-line-subtle/60 hover:bg-elevated/40"
                  >
                    <td
                      className={cn(
                        "px-3 py-1.5 text-right tabular-nums mono text-[11.5px]",
                        tone === "up" ? "text-up" : "text-down",
                      )}
                    >
                      {delta > 0 ? `+${delta}` : delta}
                    </td>
                    <td className="px-3 py-1.5 text-ink-primary truncate max-w-[160px]">
                      {it.name}
                    </td>
                    <td className="px-3 py-1.5 text-right tabular-nums mono text-[11.5px] text-ink-tertiary">
                      #{it.rank_prev} → #{it.rank_now}
                    </td>
                    <td
                      className={cn(
                        "px-3 py-1.5 text-right tabular-nums mono text-[11.5px]",
                        toneByPct(chg),
                      )}
                    >
                      {chg != null
                        ? `${chg > 0 ? "+" : ""}${chg.toFixed(2)}%`
                        : <span className="text-ink-tertiary">—</span>}
                    </td>
                    <td
                      className={cn(
                        "px-3 py-1.5 text-right tabular-nums mono text-[11.5px]",
                        toneByPct(inflow),
                      )}
                    >
                      {inflow != null
                        ? `${inflow > 0 ? "+" : ""}${inflow.toFixed(1)}亿`
                        : <span className="text-ink-tertiary">—</span>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div className="px-2 py-2 border-t border-line-subtle">
          <Pagination
            pageIndex={page}
            pageSize={size}
            total={total}
            totalPages={totalPages}
            onPageChange={setPage}
            onPageSizeChange={(s) => {
              setSize(s);
              setPage(0);
            }}
            pageSizeOptions={ROT_PAGE_SIZE_OPTIONS}
          />
        </div>
        </>
      )}
    </div>
  );
}

function toneByPct(v: number | null | undefined): string {
  if (v == null) return "text-ink-tertiary";
  if (v > 0) return "text-up";
  if (v < 0) return "text-down";
  return "text-ink-secondary";
}

function windowLabel(w: SectorWindow): string {
  return w === "today" ? "今日" : w === "5d" ? "5 日" : "10 日";
}
