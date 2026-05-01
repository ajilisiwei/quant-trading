"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2, Eye, GripVertical } from "lucide-react";
import {
  DndContext,
  closestCenter,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
  type DragEndEvent,
} from "@dnd-kit/core";
import {
  SortableContext,
  arrayMove,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatAmount } from "@/lib/format";
import type {
  CachedStock,
  DailyData,
  ListResult,
  WatchlistItem,
} from "@/lib/types";
import { PageHeader } from "@/components/domain/PageHeader";
import { Frame } from "@/components/domain/Frame";
import { Tabs } from "@/components/domain/Tabs";
import {
  ErrorBanner,
  SectionSkeleton,
  EmptyState,
} from "@/components/domain/States";
import { CandleChart } from "@/components/domain/CandleChart";
import { Select } from "@/components/domain/Select";

type TabId = "watchlist" | "cached" | "detail";

export default function MarketPage() {
  const [tab, setTab] = useState<TabId>("watchlist");
  const [activeCode, setActiveCode] = useState<string | null>(null);

  const watchlist = useQuery({
    queryKey: ["market", "watchlist"],
    queryFn: () => api<ListResult<WatchlistItem>>("/api/market/watchlist"),
  });

  const cached = useQuery({
    queryKey: ["market", "cached"],
    queryFn: () => api<ListResult<CachedStock>>("/api/market/stocks/cached"),
  });

  return (
    <div>
      <PageHeader
        title="Market"
        badges={
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            CACHE
          </span>
        }
        meta={
          <span>
            watchlist {watchlist.data?.total ?? 0} 只 · 已缓存 {cached.data?.total ?? 0} 只
          </span>
        }
      />

      <div className="mb-4">
        <Tabs
          active={tab}
          onChange={(id) => setTab(id as TabId)}
          tabs={[
            { id: "watchlist", label: "Watchlist", badge: watchlist.data?.total ?? 0 },
            { id: "cached", label: "已缓存", badge: cached.data?.total ?? 0 },
            { id: "detail", label: "K 线详情" },
          ]}
        />
      </div>

      {tab === "watchlist" && <WatchlistTab onView={(c) => { setActiveCode(c); setTab("detail"); }} />}
      {tab === "cached" && <CachedTab onView={(c) => { setActiveCode(c); setTab("detail"); }} />}
      {tab === "detail" && <DetailTab code={activeCode} />}
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
function WatchlistTab({ onView }: { onView: (code: string) => void }) {
  const queryClient = useQueryClient();
  const list = useQuery({
    queryKey: ["market", "watchlist"],
    queryFn: () => api<ListResult<WatchlistItem>>("/api/market/watchlist"),
  });

  const [code, setCode] = useState("");
  const [name, setName] = useState("");

  const add = useMutation({
    mutationFn: (body: { code: string; name: string; market: string }) =>
      api("/api/market/watchlist", { method: "POST", body }),
    onSuccess: () => {
      setCode("");
      setName("");
      queryClient.invalidateQueries({ queryKey: ["market"] });
    },
  });

  const remove = useMutation({
    mutationFn: (c: string) =>
      api(`/api/market/watchlist/${c}`, { method: "DELETE" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["market"] }),
  });

  const reorder = useMutation({
    mutationFn: (codes: string[]) =>
      api("/api/market/watchlist/order", {
        method: "PUT",
        body: { codes },
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["market"] }),
  });

  // 本地排序态（先乐观更新 UI，再 PUT 落盘）
  const [localOrder, setLocalOrder] = useState<WatchlistItem[]>([]);
  useEffect(() => {
    if (list.data) setLocalOrder(list.data.items);
  }, [list.data]);

  const sensors = useSensors(
    useSensor(PointerSensor, {
      activationConstraint: { distance: 5 },
    }),
    useSensor(KeyboardSensor, {
      coordinateGetter: sortableKeyboardCoordinates,
    }),
  );

  const handleDragEnd = (event: DragEndEvent) => {
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const oldIdx = localOrder.findIndex((w) => keyOf(w) === active.id);
    const newIdx = localOrder.findIndex((w) => keyOf(w) === over.id);
    if (oldIdx < 0 || newIdx < 0) return;
    const next = arrayMove(localOrder, oldIdx, newIdx);
    setLocalOrder(next);
    reorder.mutate(next.map((w) => w.code));
  };

  return (
    <Frame title="watchlist" meta="config.yaml · portfolio.watchlist">
      {list.isLoading && <SectionSkeleton height={200} />}
      {list.error && <ErrorBanner error={list.error} />}
      {list.data && (
        <div className="px-3 pb-4">
          {localOrder.length === 0 ? (
            <EmptyState
              title="Watchlist 为空"
              description="下方添加股票后会出现在 daily_signal_scan 的扫描范围"
            />
          ) : (
            <DndContext
              sensors={sensors}
              collisionDetection={closestCenter}
              onDragEnd={handleDragEnd}
            >
              <SortableContext
                items={localOrder.map(keyOf)}
                strategy={verticalListSortingStrategy}
              >
                <div className="overflow-y-auto border border-line-subtle max-h-[calc(100vh-420px)] min-h-[300px]">
                  <div className="sticky top-0 z-[1] bg-surface grid grid-cols-[24px_80px_1fr_80px_auto] items-center text-[10.5px] label-caps py-2 pl-2 pr-3 border-b border-line-subtle">
                    <span></span>
                    <span>code</span>
                    <span>名称</span>
                    <span>market</span>
                    <span className="text-right">操作</span>
                  </div>
                  {localOrder.map((w) => (
                    <SortableWatchRow
                      key={keyOf(w)}
                      id={keyOf(w)}
                      item={w}
                      onView={onView}
                      onRemove={() => remove.mutate(w.code)}
                      removing={remove.isPending}
                    />
                  ))}
                </div>
              </SortableContext>
            </DndContext>
          )}

          <div className="mt-4 pt-4 border-t border-line-subtle flex items-center gap-2">
            <input
              type="text"
              value={code}
              onChange={(e) => setCode(e.target.value)}
              placeholder="代码 (如 600519)"
              className="h-8 px-2.5 mono text-[12px] bg-base border border-line-subtle text-ink-primary placeholder:text-ink-muted focus:outline-none focus:border-accent w-40"
            />
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="名称 (如 贵州茅台)"
              className="h-8 px-2.5 text-[12px] bg-base border border-line-subtle text-ink-primary placeholder:text-ink-muted focus:outline-none focus:border-accent flex-1"
            />
            <button
              type="button"
              onClick={() => code.trim() && add.mutate({ code: code.trim(), name: name.trim(), market: "ASHARE" })}
              disabled={!code.trim() || add.isPending}
              className="h-8 px-3 bg-accent hover:bg-accent-hover text-base text-[12px] font-medium disabled:opacity-50 disabled:cursor-not-allowed flex items-center gap-1.5"
            >
              <Plus className="w-3.5 h-3.5" strokeWidth={2} />
              添加
            </button>
          </div>

          {add.error && (
            <div className="mt-2">
              <ErrorBanner error={add.error} />
            </div>
          )}
        </div>
      )}
    </Frame>
  );
}

function keyOf(w: WatchlistItem): string {
  return `${w.market}:${w.code}`;
}

function SortableWatchRow({
  id,
  item,
  onView,
  onRemove,
  removing,
}: {
  id: string;
  item: WatchlistItem;
  onView: (code: string) => void;
  onRemove: () => void;
  removing: boolean;
}) {
  const {
    attributes,
    listeners,
    setNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({ id });

  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
  };

  return (
    <div
      ref={setNodeRef}
      style={style}
      className={cn(
        "grid grid-cols-[24px_80px_1fr_80px_auto] items-center h-9 pl-2 pr-3 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30",
        isDragging && "bg-elevated/60 opacity-90 relative z-10",
      )}
    >
      <button
        type="button"
        aria-label="拖动重排"
        {...attributes}
        {...listeners}
        className="flex items-center justify-center text-ink-muted hover:text-ink-primary cursor-grab active:cursor-grabbing"
      >
        <GripVertical className="w-3.5 h-3.5" strokeWidth={1.5} />
      </button>
      <span className="mono text-ink-primary">{item.code}</span>
      <span className="truncate">{item.name || "—"}</span>
      <span className="mono text-[10px] text-ink-tertiary">{item.market}</span>
      <div className="text-right inline-flex items-center gap-2 justify-end">
        <button
          type="button"
          onClick={() => onView(item.code)}
          className="text-ink-tertiary hover:text-accent"
          aria-label={`查看 ${item.code} K 线`}
        >
          <Eye className="w-3.5 h-3.5" strokeWidth={1.5} />
        </button>
        <button
          type="button"
          onClick={onRemove}
          disabled={removing}
          className="text-ink-tertiary hover:text-down disabled:opacity-50"
          aria-label={`移除 ${item.code}`}
        >
          <Trash2 className="w-3.5 h-3.5" strokeWidth={1.5} />
        </button>
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
function CachedTab({ onView }: { onView: (code: string) => void }) {
  const list = useQuery({
    queryKey: ["market", "cached"],
    queryFn: () => api<ListResult<CachedStock>>("/api/market/stocks/cached"),
  });

  return (
    <Frame title="cached_stocks" meta="data/daily/*.parquet">
      {list.isLoading && <SectionSkeleton height={200} />}
      {list.error && <ErrorBanner error={list.error} />}
      {list.data && (
        <div className="px-3 pb-4">
          {list.data.items.length === 0 && (
            <EmptyState
              title="无本地缓存"
              description="先用 examples/demo_data 下载日线数据"
            />
          )}
          {list.data.items.length > 0 && (
            <div className="overflow-x-auto overflow-y-auto border border-line-subtle max-h-[calc(100vh-420px)] min-h-[300px]">
              <table className="w-full text-[12px] min-w-[680px]">
                <thead className="sticky top-0 z-[1] bg-surface">
                  <tr className="border-b border-line-subtle bg-base/40">
                    <th className="label-caps text-left py-2 pl-3 font-medium">code</th>
                    <th className="label-caps text-left py-2 font-medium">名称</th>
                    <th className="label-caps text-right py-2 font-medium">行数</th>
                    <th className="label-caps text-right py-2 font-medium">最新收盘</th>
                    <th className="label-caps text-left py-2 pl-4 font-medium">最新日期</th>
                    <th className="label-caps text-right py-2 font-medium">大小</th>
                    <th className="label-caps text-right py-2 pr-3 font-medium">操作</th>
                  </tr>
                </thead>
                <tbody>
                  {list.data.items.map((c) => (
                    <tr
                      key={c.code}
                      className="h-9 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30"
                    >
                      <td className="mono text-ink-primary pl-3">{c.code}</td>
                      <td className="truncate max-w-[140px]">
                        {c.name || <span className="text-ink-tertiary">—</span>}
                      </td>
                      <td className="mono text-right">{c.rows.toLocaleString()}</td>
                      <td className="mono text-right">
                        {formatAmount(c.last_close, "RMB")}
                      </td>
                      <td className="mono text-ink-secondary pl-4">
                        {c.last_date}
                      </td>
                      <td className="mono text-right text-ink-tertiary">
                        {(c.size_bytes / 1024).toFixed(1)} KB
                      </td>
                      <td className="text-right pr-3">
                        <button
                          type="button"
                          onClick={() => onView(c.code)}
                          className="text-ink-tertiary hover:text-accent"
                          aria-label={`查看 ${c.code} K 线`}
                        >
                          <Eye className="w-3.5 h-3.5" strokeWidth={1.5} />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </Frame>
  );
}

// ─────────────────────────────────────────────────────────── //
function DetailTab({ code }: { code: string | null }) {
  if (!code) {
    return (
      <Frame title="kline_detail" meta="选择一只股票">
        <EmptyState
          title="未选择股票"
          description="去 Watchlist 或已缓存 Tab，点行右侧的 👁 图标"
        />
      </Frame>
    );
  }

  return <DetailContent code={code} />;
}

const PAGE_SIZE_OPTIONS = [20, 50, 100] as const;
type PageSize = (typeof PAGE_SIZE_OPTIONS)[number];

function DetailContent({ code }: { code: string }) {
  // 1) 图表数据：尾部 120 根，asc，绘 K 线
  const chartData = useQuery({
    queryKey: ["market", "daily", code, "chart"],
    queryFn: () =>
      api<DailyData>(`/api/market/stocks/${code}/daily?limit=120&order=asc`),
  });

  // 2) 表格数据：单独分页 query（desc，最新在前）
  const [pageSize, setPageSize] = useState<PageSize>(20);
  const [pageIndex, setPageIndex] = useState(0); // 0-based
  // code 切换时把分页重置
  useEffect(() => {
    setPageIndex(0);
  }, [code]);

  const tableData = useQuery({
    queryKey: ["market", "daily", code, "page", pageIndex, pageSize],
    queryFn: () =>
      api<DailyData>(
        `/api/market/stocks/${code}/daily?limit=${pageSize}&offset=${pageIndex * pageSize}&order=desc`,
      ),
    placeholderData: (prev) => prev, // 翻页时保留旧数据避免闪烁
  });

  const total = tableData.data?.meta.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const fullFirst = tableData.data?.meta.full_first_date ?? "";
  const fullLast = tableData.data?.meta.full_last_date ?? "";

  return (
    <Frame title="kline_detail" meta={code}>
      {chartData.isLoading && <SectionSkeleton height={300} />}
      {chartData.error && <ErrorBanner error={chartData.error} />}
      {chartData.data && (
        <div className="px-3 pb-4">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-px bg-line-subtle border border-line-subtle mb-4">
            <Stat
              label="区间"
              value={`${fullFirst || chartData.data.meta.first_date} ~ ${fullLast || chartData.data.meta.last_date}`}
            />
            <Stat label="样本数" value={String(total || chartData.data.meta.row_count)} />
            <Stat
              label="最新收盘"
              value={formatAmount(chartData.data.rows.at(-1)?.close ?? 0, "RMB")}
            />
            <Stat
              label="最近涨跌"
              value={`${chartData.data.rows.at(-1)?.change_pct?.toFixed(2)}%`}
            />
          </div>

          {/* SVG K 线 */}
          <div className="border border-line-subtle bg-base mb-4">
            <CandleChart rows={chartData.data.rows} tail={90} height={320} />
          </div>

          {/* 分页表 */}
          {tableData.isLoading && !tableData.data && (
            <SectionSkeleton height={200} />
          )}
          {tableData.error && <ErrorBanner error={tableData.error} />}
          {tableData.data && (
            <>
              {/* viewport-tracked 高度：表格 + pagination 整体高度跟随窗口；
                  offset 760 = 表上方 ~616 + 下方 pagination 88 + 底部 ~56 margin
                  （TickerTape + TopBar 已移出 main scroll，main 自身高度 = 100vh-76）。
                  min-h-[300px] 兜底；表内 sticky thead，行多时内部滚动。 */}
              <div className="overflow-x-auto overflow-y-auto border border-line-subtle max-h-[calc(100vh-760px)] min-h-[300px]">
                <table className="w-full text-[11px] min-w-[640px]">
                  <thead className="sticky top-0 z-[1] bg-surface">
                    <tr className="border-b border-line-subtle bg-base/40">
                      <th className="label-caps text-left py-2 pl-3 font-medium">date</th>
                      <th className="label-caps text-right py-2 font-medium">open</th>
                      <th className="label-caps text-right py-2 font-medium">high</th>
                      <th className="label-caps text-right py-2 font-medium">low</th>
                      <th className="label-caps text-right py-2 font-medium">close</th>
                      <th className="label-caps text-right py-2 font-medium">vol</th>
                      <th className="label-caps text-right py-2 pr-3 font-medium">chg%</th>
                    </tr>
                  </thead>
                  <tbody>
                    {tableData.data.rows.map((r) => (
                      <tr
                        key={r.date}
                        className="h-7 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30"
                      >
                        <td className="mono text-ink-secondary pl-3">{r.date}</td>
                        <td className="mono text-right">{r.open.toFixed(2)}</td>
                        <td className="mono text-right">{r.high.toFixed(2)}</td>
                        <td className="mono text-right">{r.low.toFixed(2)}</td>
                        <td className="mono text-right">{r.close.toFixed(2)}</td>
                        <td className="mono text-right text-ink-tertiary">
                          {(r.volume / 10000).toFixed(0)}万
                        </td>
                        <td
                          className={cn(
                            "mono text-right pr-3",
                            r.change_pct > 0 && "text-up",
                            r.change_pct < 0 && "text-down",
                            r.change_pct === 0 && "text-ink-tertiary",
                          )}
                        >
                          {r.change_pct > 0 ? "+" : ""}
                          {r.change_pct.toFixed(2)}%
                        </td>
                      </tr>
                    ))}
                    {tableData.data.rows.length === 0 && (
                      <tr>
                        <td
                          colSpan={7}
                          className="text-center py-4 text-ink-tertiary text-[11.5px]"
                        >
                          无数据
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
              <Pagination
                pageIndex={pageIndex}
                pageSize={pageSize}
                total={total}
                totalPages={totalPages}
                isFetching={tableData.isFetching}
                onPageChange={setPageIndex}
                onPageSizeChange={(s) => {
                  setPageSize(s);
                  setPageIndex(0);
                }}
              />
            </>
          )}
        </div>
      )}
    </Frame>
  );
}

function Pagination({
  pageIndex,
  pageSize,
  total,
  totalPages,
  isFetching,
  onPageChange,
  onPageSizeChange,
}: {
  pageIndex: number;
  pageSize: PageSize;
  total: number;
  totalPages: number;
  isFetching: boolean;
  onPageChange: (i: number) => void;
  onPageSizeChange: (s: PageSize) => void;
}) {
  const from = total === 0 ? 0 : pageIndex * pageSize + 1;
  const to = Math.min(total, (pageIndex + 1) * pageSize);
  const canPrev = pageIndex > 0;
  const canNext = pageIndex < totalPages - 1;

  return (
    <div className="mt-3 pt-3 border-t border-line-subtle flex items-center justify-between mono text-[11px] flex-wrap gap-2">
      <div className="flex items-center gap-3 text-ink-tertiary">
        <span>
          {from}–{to} / {total.toLocaleString()}
        </span>
        {isFetching && (
          <span className="text-accent pulse-soft">syncing…</span>
        )}
      </div>
      <div className="flex items-center gap-2">
        <label className="flex items-center gap-1.5 text-ink-tertiary">
          每页
          <Select
            size="sm"
            value={pageSize}
            onChange={(e) =>
              onPageSizeChange(Number(e.target.value) as PageSize)
            }
          >
            {PAGE_SIZE_OPTIONS.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </Select>
        </label>
        <div className="flex border border-line-subtle">
          <button
            type="button"
            onClick={() => onPageChange(0)}
            disabled={!canPrev}
            className={cn(
              "h-6 px-2 border-r border-line-subtle",
              canPrev
                ? "text-ink-secondary hover:bg-elevated/40"
                : "text-ink-muted cursor-not-allowed",
            )}
            aria-label="第一页"
          >
            «
          </button>
          <button
            type="button"
            onClick={() => onPageChange(pageIndex - 1)}
            disabled={!canPrev}
            className={cn(
              "h-6 px-2 border-r border-line-subtle",
              canPrev
                ? "text-ink-secondary hover:bg-elevated/40"
                : "text-ink-muted cursor-not-allowed",
            )}
            aria-label="上一页"
          >
            ‹
          </button>
          <span className="h-6 px-2.5 inline-flex items-center text-ink-primary border-r border-line-subtle">
            {pageIndex + 1} / {totalPages}
          </span>
          <button
            type="button"
            onClick={() => onPageChange(pageIndex + 1)}
            disabled={!canNext}
            className={cn(
              "h-6 px-2 border-r border-line-subtle",
              canNext
                ? "text-ink-secondary hover:bg-elevated/40"
                : "text-ink-muted cursor-not-allowed",
            )}
            aria-label="下一页"
          >
            ›
          </button>
          <button
            type="button"
            onClick={() => onPageChange(totalPages - 1)}
            disabled={!canNext}
            className={cn(
              "h-6 px-2",
              canNext
                ? "text-ink-secondary hover:bg-elevated/40"
                : "text-ink-muted cursor-not-allowed",
            )}
            aria-label="最后一页"
          >
            »
          </button>
        </div>
      </div>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="bg-base px-3 py-2.5">
      <div className="label-caps mb-1">{label}</div>
      <div className="mono text-[12px] num-tight truncate">{value}</div>
    </div>
  );
}
