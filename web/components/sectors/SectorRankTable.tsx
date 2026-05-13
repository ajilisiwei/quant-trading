"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  ChevronDown,
  RefreshCcw,
} from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type {
  SectorFlowItem,
  SectorFlowResponse,
  SectorKind,
  SectorWindow,
} from "@/lib/types";
import {
  ErrorBanner,
  EmptyState,
  SectionSkeleton,
} from "@/components/domain/States";
import { SectorHistoryChart } from "./SectorHistoryChart";

interface Props {
  kind: SectorKind;
  window: SectorWindow;
  top?: number;
}

/**
 * 板块资金流榜单表（按 ``net_inflow_yi`` 倒序）.
 *
 * - 列：rank · 名称 · 涨跌% · 主力净流入(亿) · 主力净流入% · 主流入股
 * - 点击行 → 内嵌展开 SectorHistoryChart（取该板块 snapshot 历史）
 * - 顶部带刷新按钮 + as_of 时间
 */
export function SectorRankTable({ kind, window, top = 30 }: Props) {
  const q = useQuery({
    queryKey: ["sectors", "hot", kind, window, top],
    queryFn: () =>
      api<SectorFlowResponse>(
        `/api/market/sectors/hot?kind=${kind}&window=${window}&top=${top}`,
      ),
    refetchInterval: 60_000,
    staleTime: 30_000,
  });
  const [expanded, setExpanded] = useState<string | null>(null);

  return (
    <div className="border border-line-subtle bg-base">
      <div className="px-3 py-2 border-b border-line-subtle flex items-center justify-between flex-wrap gap-2">
        <div className="flex items-center gap-2">
          <span className="mono text-[11.5px] text-ink-secondary tracking-wider">
            {kind === "industry" ? "行业板块" : "概念板块"} · {windowLabel(window)}
          </span>
          {q.data && (
            <span className="mono text-[10.5px] text-ink-tertiary">
              · {q.data.total_count} 条 · {sourceLabel(q.data.source)} ·
              as_of {q.data.as_of}
            </span>
          )}
        </div>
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

      {/* 降级提示条：东财不可用时显示 */}
      {q.data?.degraded && (
        <div className="px-3 py-2 border-b border-warn/30 bg-warn/[0.06] flex items-start gap-2">
          <AlertTriangle
            className="w-3.5 h-3.5 text-warn mt-0.5 flex-shrink-0"
            strokeWidth={1.8}
          />
          <div className="mono text-[11px] text-warn leading-relaxed">
            {window === "today" ? (
              <>
                降级数据源（新浪）· 当前显示「<span className="font-medium">成交额</span>
                」代替主力净流入；按涨跌幅排序。{q.data?.error ? `· ${q.data.error}` : ""}
              </>
            ) : (
              <>
                新浪源不支持 {windowLabel(window)} 窗口，等东财恢复后切回。
                {q.data?.error ? ` · ${q.data.error}` : ""}
              </>
            )}
          </div>
        </div>
      )}

      <div className="p-2">
        {q.isLoading && <SectionSkeleton height={160} />}
        {q.error && <ErrorBanner error={q.error as Error} />}
        {q.data?.error && (
          <div className="mono text-[11px] text-down px-2 py-2">
            数据源错误：{q.data.error}
          </div>
        )}
        {q.data && q.data.items.length === 0 && !q.data.error && (
          <EmptyState
            title="暂无数据"
            description="可能是 AKShare 端点返回空"
          />
        )}
        {q.data && q.data.items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full mono text-[11.5px] border-collapse">
              <thead>
                <tr className="text-ink-tertiary">
                  <th className="text-right font-normal py-1.5 px-2 border-b border-line-subtle w-10">
                    #
                  </th>
                  <th className="text-left font-normal py-1.5 px-2 border-b border-line-subtle">
                    板块
                  </th>
                  <th className="text-right font-normal py-1.5 px-2 border-b border-line-subtle">
                    涨跌%
                  </th>
                  <th className="text-right font-normal py-1.5 px-2 border-b border-line-subtle">
                    {q.data.degraded ? "成交额(亿)" : "净流入(亿)"}
                  </th>
                  <th className="text-right font-normal py-1.5 px-2 border-b border-line-subtle">
                    主力%
                  </th>
                  <th className="text-left font-normal py-1.5 px-2 border-b border-line-subtle">
                    {q.data.degraded ? "领涨股" : "主流入股"}
                  </th>
                  <th className="w-6 border-b border-line-subtle" />
                </tr>
              </thead>
              <tbody>
                {q.data.items.map((it, i) => {
                  const isOpen = expanded === it.name;
                  return (
                    <SectorRow
                      key={it.name}
                      rank={i + 1}
                      item={it}
                      isOpen={isOpen}
                      onToggle={() =>
                        setExpanded(isOpen ? null : it.name)
                      }
                      kind={kind}
                      window={window}
                      degraded={q.data!.degraded}
                    />
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

function SectorRow({
  rank,
  item,
  isOpen,
  onToggle,
  kind,
  window,
  degraded,
}: {
  rank: number;
  item: SectorFlowItem;
  isOpen: boolean;
  onToggle: () => void;
  kind: SectorKind;
  window: SectorWindow;
  degraded: boolean;
}) {
  const chg = item.change_pct;
  // 降级模式：用 turnover_yi（永远 >=0，无方向意义），非降级用 net_inflow_yi
  const flowVal = degraded ? item.turnover_yi : item.net_inflow_yi;
  const mainPct = item.main_inflow_pct;
  return (
    <>
      <tr
        className={cn(
          "cursor-pointer",
          isOpen
            ? "bg-accent/[0.06]"
            : "hover:bg-elevated/60",
        )}
        onClick={onToggle}
      >
        <td className="text-right py-1.5 px-2 text-ink-tertiary tabular-nums border-b border-line-subtle/60">
          {rank}
        </td>
        <td className="py-1.5 px-2 text-ink-primary border-b border-line-subtle/60">
          {item.name}
        </td>
        <td className={cn("text-right py-1.5 px-2 tabular-nums border-b border-line-subtle/60", toneByPct(chg))}>
          {chg != null ? (
            <span className="inline-flex items-center gap-0.5 justify-end">
              {chg > 0 ? (
                <ArrowUp className="w-3 h-3" strokeWidth={2} />
              ) : chg < 0 ? (
                <ArrowDown className="w-3 h-3" strokeWidth={2} />
              ) : null}
              {chg.toFixed(2)}
            </span>
          ) : "—"}
        </td>
        <td
          className={cn(
            "text-right py-1.5 px-2 tabular-nums border-b border-line-subtle/60",
            // 成交额一律非负，不需要红绿色
            degraded ? "text-ink-secondary" : toneByVal(flowVal),
          )}
        >
          {flowVal != null
            ? `${!degraded && flowVal > 0 ? "+" : ""}${flowVal.toFixed(2)}`
            : "—"}
        </td>
        <td className={cn("text-right py-1.5 px-2 tabular-nums border-b border-line-subtle/60", toneByVal(mainPct))}>
          {mainPct != null
            ? `${mainPct > 0 ? "+" : ""}${mainPct.toFixed(2)}%`
            : <span className="text-ink-muted">—</span>}
        </td>
        <td className="py-1.5 px-2 text-ink-secondary text-[11px] border-b border-line-subtle/60 truncate max-w-[140px]">
          {item.leader_inflow_stock || "—"}
        </td>
        <td className="py-1.5 px-1 text-ink-tertiary border-b border-line-subtle/60">
          <ChevronDown
            className={cn(
              "w-3.5 h-3.5 transition-transform",
              isOpen && "rotate-180",
            )}
            strokeWidth={1.6}
          />
        </td>
      </tr>
      {isOpen && (
        <tr>
          <td colSpan={7} className="bg-elevated/30 border-b border-line-subtle">
            <div className="p-3">
              <SectorHistoryChart
                name={item.name}
                kind={kind}
                window={window}
              />
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

function toneByPct(v: number | null | undefined): string {
  if (v == null) return "text-ink-tertiary";
  if (v > 0) return "text-up";
  if (v < 0) return "text-down";
  return "text-ink-secondary";
}
function toneByVal(v: number | null | undefined): string {
  return toneByPct(v);
}

function windowLabel(w: SectorWindow): string {
  return w === "today" ? "今日" : w === "5d" ? "5 日" : "10 日";
}

function sourceLabel(s: string): string {
  if (s === "east_money") return "东财";
  if (s === "sina") return "新浪";
  return s;
}
