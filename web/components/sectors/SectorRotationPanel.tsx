"use client";

import { useState } from "react";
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
        `/api/market/sectors/rotation?kind=${kind}&window=${window}&baseline_days_ago=${baseline}&top=15`,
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
            <Column
              title="资金新进（rank 上升）"
              tone="up"
              icon={<ArrowUpRight className="w-3.5 h-3.5" strokeWidth={1.8} />}
              items={q.data.rising}
            />
            <Column
              title="资金撤离（rank 下降）"
              tone="down"
              icon={<ArrowDownRight className="w-3.5 h-3.5" strokeWidth={1.8} />}
              items={q.data.falling}
            />
          </div>
        )}
      </div>
    </div>
  );
}

function Column({
  title,
  tone,
  icon,
  items,
}: {
  title: string;
  tone: "up" | "down";
  icon: React.ReactNode;
  items: SectorRotationItem[];
}) {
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
      </div>
      <ul className="divide-y divide-line-subtle">
        {items.length === 0 && (
          <li className="px-3 py-3 mono text-[11px] text-ink-tertiary">
            无数据
          </li>
        )}
        {items.map((it) => {
          const delta = it.rank_delta;
          return (
            <li
              key={it.name}
              className="px-2.5 py-1.5 flex items-center gap-2"
            >
              <span
                className={cn(
                  "mono text-[10.5px] tabular-nums w-12 text-right",
                  tone === "up" ? "text-up" : "text-down",
                )}
              >
                {delta > 0 ? `+${delta}` : delta}
              </span>
              <span className="text-[12px] text-ink-primary flex-1 truncate">
                {it.name}
              </span>
              <span className="mono text-[10.5px] text-ink-tertiary tabular-nums">
                #{it.rank_prev} → #{it.rank_now}
              </span>
              {it.net_inflow_yi != null && (
                <span
                  className={cn(
                    "mono text-[10.5px] tabular-nums w-16 text-right",
                    it.net_inflow_yi > 0 ? "text-up" : "text-down",
                  )}
                >
                  {it.net_inflow_yi > 0 ? "+" : ""}
                  {it.net_inflow_yi.toFixed(1)}亿
                </span>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function windowLabel(w: SectorWindow): string {
  return w === "today" ? "今日" : w === "5d" ? "5 日" : "10 日";
}
