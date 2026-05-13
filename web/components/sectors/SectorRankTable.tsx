"use client";

import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  ChevronDown,
  RefreshCcw,
  Search,
  X,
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
import { SortableTh, useSortable } from "@/components/market-brief/sortable";
import {
  Pagination,
  type PageSize,
} from "@/components/domain/Pagination";
import { StockLink } from "@/components/domain/StockLink";
import { SectorHistoryChart } from "./SectorHistoryChart";

interface Props {
  kind: SectorKind;
  window: SectorWindow;
  top?: number;
}

type SortKey =
  | "rank_orig"
  | "name"
  | "change_pct"
  | "flow"
  | "main_inflow_pct"
  | "leader";

/**
 * 板块资金流榜单表（统一列表规范：useSortable + SortableTh）.
 *
 * - 列：# / 板块 / 涨跌% / 净流入(亿)|成交额(亿) / 主力% / 主流入股|领涨股
 *   所有列点击表头切换三态排序（desc → asc → 原始顺序，null 沉底）
 * - 行可点击展开 SectorHistoryChart（取该板块 snapshot 历史）
 * - 顶部：来源标签 / as_of / 刷新；降级时显示 warn 提示条
 */
// 数据小（最多 ~86 行），一次拉全在客户端排序 + 分页，切页无网络开销
const FETCH_TOP = 100;

export function SectorRankTable({ kind, window, top = FETCH_TOP }: Props) {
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
  const [page, setPage] = useState(0);
  const [size, setSize] = useState<PageSize>(20);
  const [search, setSearch] = useState("");

  const degraded = !!q.data?.degraded;
  const rawItems = useMemo(() => {
    const items = q.data?.items ?? [];
    // 后端已按 net_inflow_yi DESC (东财) 或 change_pct DESC (Sina) 排序
    // 这里把原始顺序固化为 rank_orig，作为默认/还原状态
    return items.map((it, i) => ({ ...it, _rank: i + 1 }));
  }, [q.data]);

  // 搜索过滤：板块名 + 领涨股 substring（大小写不敏感）
  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return rawItems;
    return rawItems.filter((it) => {
      const name = it.name?.toLowerCase() ?? "";
      const leader = (it.leader_inflow_stock ?? "").toLowerCase();
      const code = (it.leader_inflow_code ?? "").toLowerCase();
      return name.includes(q) || leader.includes(q) || code.includes(q);
    });
  }, [rawItems, search]);

  // 排序 getters；flow 列在 degraded 模式取 turnover_yi，否则 net_inflow_yi
  const { sorted, sort, toggle } = useSortable<
    (typeof filtered)[number],
    SortKey
  >(
    filtered,
    {
      rank_orig: (r) => r._rank,
      name: (r) => r.name,
      change_pct: (r) => r.change_pct,
      flow: (r) => (degraded ? r.turnover_yi : r.net_inflow_yi),
      main_inflow_pct: (r) => r.main_inflow_pct,
      leader: (r) => r.leader_inflow_stock,
    },
    null, // 默认无排序状态 → 保持后端原顺序
  );

  // 数据集/搜索/排序/页大小变化时把页码 reset 到第一页，避免越界空白
  useEffect(() => {
    setPage(0);
  }, [kind, window, size, sort, search]);

  const total = sorted.length;
  const totalPages = Math.max(1, Math.ceil(total / size));
  const pagedRows = useMemo(
    () => sorted.slice(page * size, (page + 1) * size),
    [sorted, page, size],
  );

  return (
    <div className="border border-line-subtle bg-base">
      <div className="px-3 py-2 border-b border-line-subtle flex items-center justify-between flex-wrap gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span className="mono text-[11.5px] text-ink-secondary tracking-wider whitespace-nowrap">
            {kind === "industry" ? "行业板块" : "概念板块"} · {windowLabel(window)}
          </span>
          {q.data && (
            <span className="mono text-[10.5px] text-ink-tertiary truncate">
              · {q.data.total_count} 条
              {search.trim() && total !== rawItems.length
                ? ` · 命中 ${total}/${rawItems.length}`
                : ""}
              · {sourceLabel(q.data.source)} · as_of {q.data.as_of}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2 flex-shrink-0">
          <SearchInput
            value={search}
            onChange={setSearch}
            placeholder="搜板块 / 领涨股"
          />
          <button
            type="button"
            onClick={() => q.refetch()}
            disabled={q.isFetching}
            className="h-7 px-2 mono text-[10.5px] border border-line-subtle text-ink-tertiary hover:text-accent inline-flex items-center gap-1 disabled:opacity-50"
          >
            <RefreshCcw
              className={cn("w-3 h-3", q.isFetching && "animate-spin")}
              strokeWidth={1.8}
            />
            刷新
          </button>
        </div>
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

      {q.isLoading && (
        <div className="p-2">
          <SectionSkeleton height={160} />
        </div>
      )}
      {q.error && (
        <div className="p-2">
          <ErrorBanner error={q.error as Error} />
        </div>
      )}
      {q.data?.error && !q.data.degraded && (
        <div className="mono text-[11px] text-down px-3 py-2">
          数据源错误：{q.data.error}
        </div>
      )}
      {q.data && rawItems.length === 0 && !q.data.error && (
        <div className="p-2">
          <EmptyState
            title="暂无数据"
            description="可能是 AKShare 端点返回空"
          />
        </div>
      )}

      {/* 滚动容器：表头不固定，整表可滚；max-h 跟随视口（参考 AccountPage 740/540） */}
      {rawItems.length > 0 && (
        <div className="overflow-x-auto overflow-y-auto max-h-[calc(100vh-420px)] min-h-[300px]">
          <table className="w-full text-[12px]">
            <thead>
              <tr className="text-ink-tertiary label-caps border-b border-line-subtle">
                <SortableTh
                  sortKey="rank_orig"
                  label="#"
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
                  sortKey="change_pct"
                  label="涨跌"
                  align="right"
                  state={sort}
                  onToggle={toggle}
                />
                <SortableTh
                  sortKey="flow"
                  label={degraded ? "成交额(亿)" : "净流入(亿)"}
                  align="right"
                  state={sort}
                  onToggle={toggle}
                />
                <SortableTh
                  sortKey="main_inflow_pct"
                  label="主力%"
                  align="right"
                  state={sort}
                  onToggle={toggle}
                />
                <SortableTh
                  sortKey="leader"
                  label={degraded ? "领涨股" : "主流入股"}
                  align="left"
                  state={sort}
                  onToggle={toggle}
                />
                <th className="w-6 px-2" aria-hidden />
              </tr>
            </thead>
            <tbody>
              {pagedRows.map((it) => {
                const isOpen = expanded === it.name;
                return (
                  <SectorRow
                    key={it.name}
                    rank={it._rank}
                    item={it}
                    isOpen={isOpen}
                    onToggle={() =>
                      setExpanded(isOpen ? null : it.name)
                    }
                    kind={kind}
                    window={window}
                    degraded={degraded}
                  />
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {rawItems.length > 0 && (
        <div className="px-3 py-2 border-t border-line-subtle">
          <Pagination
            pageIndex={page}
            pageSize={size}
            total={total}
            totalPages={totalPages}
            isFetching={q.isFetching}
            onPageChange={setPage}
            onPageSizeChange={(s) => {
              setSize(s);
              setPage(0);
            }}
          />
        </div>
      )}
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
  const flowVal = degraded ? item.turnover_yi : item.net_inflow_yi;
  const mainPct = item.main_inflow_pct;
  return (
    <>
      <tr
        className={cn(
          "border-b border-line-subtle/60 cursor-pointer",
          isOpen ? "bg-accent/[0.06]" : "hover:bg-elevated/40",
        )}
        onClick={onToggle}
      >
        <td className="px-3 py-1.5 text-right text-ink-tertiary tabular-nums mono text-[11.5px]">
          {rank}
        </td>
        <td className="px-3 py-1.5 text-ink-primary">{item.name}</td>
        <td
          className={cn(
            "px-3 py-1.5 text-right tabular-nums mono text-[11.5px]",
            toneByPct(chg),
          )}
        >
          {chg != null ? (
            <span className="inline-flex items-center gap-0.5 justify-end">
              {chg > 0 ? (
                <ArrowUp className="w-3 h-3" strokeWidth={2} />
              ) : chg < 0 ? (
                <ArrowDown className="w-3 h-3" strokeWidth={2} />
              ) : null}
              {chg.toFixed(2)}
            </span>
          ) : (
            <span className="text-ink-tertiary">—</span>
          )}
        </td>
        <td
          className={cn(
            "px-3 py-1.5 text-right tabular-nums mono text-[11.5px]",
            // 成交额一律非负，不染色；净流入按正负染色
            degraded ? "text-ink-secondary" : toneByVal(flowVal),
          )}
        >
          {flowVal != null ? (
            `${!degraded && flowVal > 0 ? "+" : ""}${flowVal.toFixed(2)}`
          ) : (
            <span className="text-ink-tertiary">—</span>
          )}
        </td>
        <td
          className={cn(
            "px-3 py-1.5 text-right tabular-nums mono text-[11.5px]",
            toneByVal(mainPct),
          )}
        >
          {mainPct != null ? (
            `${mainPct > 0 ? "+" : ""}${mainPct.toFixed(2)}%`
          ) : (
            <span className="text-ink-tertiary">—</span>
          )}
        </td>
        <td
          className="px-3 py-1.5 text-ink-secondary truncate max-w-[160px]"
          onClick={(e) => {
            // 点击 leader 链接时阻止行 toggle（避免展开/收起干扰）
            e.stopPropagation();
          }}
        >
          {item.leader_inflow_stock ? (
            item.leader_inflow_code ? (
              <StockLink
                code={item.leader_inflow_code}
                name={item.leader_inflow_stock}
                show="name"
                className="text-ink-secondary"
              />
            ) : (
              item.leader_inflow_stock
            )
          ) : (
            <span className="text-ink-tertiary">—</span>
          )}
        </td>
        <td className="px-2 py-1.5 text-ink-tertiary text-right">
          <ChevronDown
            className={cn(
              "inline-block w-3.5 h-3.5 transition-transform",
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

function SearchInput({
  value,
  onChange,
  placeholder,
}: {
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
}) {
  return (
    <div className="relative">
      <Search
        className="w-3 h-3 text-ink-tertiary absolute left-2 top-1/2 -translate-y-1/2 pointer-events-none"
        strokeWidth={1.8}
      />
      <input
        type="text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        className="h-7 w-44 pl-6 pr-6 mono text-[11px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent placeholder:text-ink-tertiary"
      />
      {value && (
        <button
          type="button"
          aria-label="清空"
          onClick={() => onChange("")}
          className="absolute right-1.5 top-1/2 -translate-y-1/2 text-ink-tertiary hover:text-ink-primary"
        >
          <X className="w-3 h-3" strokeWidth={1.8} />
        </button>
      )}
    </div>
  );
}
