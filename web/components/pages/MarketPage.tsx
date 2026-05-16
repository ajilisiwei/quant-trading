"use client";

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2, Eye, GripVertical, Search } from "lucide-react";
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
  ChartGranularity,
  DailyData,
  DailyKLine,
  IntradayData,
  IntradayPeriod,
  ListResult,
  WatchlistItem,
} from "@/lib/types";
import { PageHeader } from "@/components/domain/PageHeader";
import { Frame } from "@/components/domain/Frame";
import { Tabs } from "@/components/domain/Tabs";
import { TabPanel } from "@/components/ui/TabPanel";
import {
  ErrorBanner,
  SectionSkeleton,
  EmptyState,
} from "@/components/domain/States";
import { CandleChart } from "@/components/domain/CandleChart";
import MarketBriefPage from "@/components/pages/MarketBriefPage";
import { StockLink } from "@/components/domain/StockLink";
import { useConfirm } from "@/components/ui/ConfirmProvider";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/domain/Select";
import {
  ResizableTable,
  type ResizableColumn,
} from "@/components/ui/ResizableTable";
import {
  Pagination,
  type PageSize,
} from "@/components/domain/Pagination";

type TabId = "brief" | "watchlist" | "cached" | "detail";

const _TAB_IDS: readonly TabId[] = ["brief", "watchlist", "cached", "detail"];

export default function MarketPage() {
  const searchParams = useSearchParams();
  const initialCode = searchParams?.get("code") ?? null;
  const initialTab = (searchParams?.get("tab") as TabId | null) ?? null;

  const [tab, setTab] = useState<TabId>(
    initialTab && (_TAB_IDS as readonly string[]).includes(initialTab)
      ? (initialTab as TabId)
      : initialCode
        ? "detail"
        : "brief",
  );
  const [activeCode, setActiveCode] = useState<string | null>(initialCode);
  const queryClient = useQueryClient();

  // URL 变化时同步内部状态（点击其它页 StockLink 时不会卸载页面）
  useEffect(() => {
    const c = searchParams?.get("code");
    const t = searchParams?.get("tab") as TabId | null;
    if (c && c !== activeCode) setActiveCode(c);
    if (t && (_TAB_IDS as readonly string[]).includes(t) && t !== tab) {
      setTab(t as TabId);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  const watchlist = useQuery({
    queryKey: ["market", "watchlist"],
    queryFn: () => api<ListResult<WatchlistItem>>("/api/market/watchlist"),
  });

  const cached = useQuery({
    queryKey: ["market", "cached"],
    queryFn: () => api<ListResult<CachedStock>>("/api/market/stocks/cached"),
  });

  const dataHealth = useQuery({
    queryKey: ["data", "health"],
    queryFn: () =>
      api<{
        items: Array<{ code: string; stale: boolean; days_behind: number | null }>;
        total: number;
        missing: number;
        stale: number;
        fresh: number;
        adjust: string;
      }>("/api/data/health"),
    staleTime: 60_000,
  });

  const refresh = useMutation({
    mutationFn: () =>
      api<{
        refreshed: unknown[];
        skipped: unknown[];
        failed: unknown[];
      }>("/api/data/refresh", {
        method: "POST",
        body: { only_if_stale: true, lookback_days: 365 },
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["data", "health"] });
      queryClient.invalidateQueries({ queryKey: ["market"] });
    },
  });

  const stale = dataHealth.data?.stale ?? 0;
  const missing = dataHealth.data?.missing ?? 0;
  const needsRefresh = stale + missing > 0;

  return (
    <div>
      <PageHeader
        title="行情"
        badges={
          <>
            <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
              CACHE · {dataHealth.data?.adjust?.toUpperCase() ?? "QFQ"}
            </span>
            {needsRefresh && (
              <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-down/10 border border-down/40 text-down tracking-wider ml-1">
                需要补全 {stale + missing}
              </span>
            )}
          </>
        }
        meta={
          <span>
            自选 {watchlist.data?.total ?? 0} 只 · 已缓存{" "}
            {cached.data?.total ?? 0} 只
          </span>
        }
        actions={
          <button
            type="button"
            onClick={() => refresh.mutate()}
            disabled={refresh.isPending}
            className="h-7 px-3 mono text-[11.5px] bg-elevated hover:bg-elevated/70 border border-line-subtle text-ink-secondary disabled:opacity-50"
          >
            {refresh.isPending ? "刷新中…" : "数据补全"}
          </button>
        }
      />

      <div className="mb-4">
        <Tabs
          active={tab}
          onChange={(id) => setTab(id as TabId)}
          tabs={[
            { id: "brief", label: "市场速览" },
            { id: "watchlist", label: "自选", badge: watchlist.data?.total ?? 0 },
            { id: "cached", label: "已缓存", badge: cached.data?.total ?? 0 },
            { id: "detail", label: "K 线详情" },
          ]}
        />
      </div>

      <TabPanel active={tab === "watchlist"}>
        <WatchlistTab onView={(c) => { setActiveCode(c); setTab("detail"); }} />
      </TabPanel>
      <TabPanel active={tab === "cached"}>
        <CachedTab onView={(c) => { setActiveCode(c); setTab("detail"); }} />
      </TabPanel>
      <TabPanel active={tab === "detail"}>
        <DetailTab code={activeCode} />
      </TabPanel>
      <TabPanel active={tab === "brief"}>
        <MarketBriefPage />
      </TabPanel>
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

  // 分页 + 筛选状态
  const [page, setPage] = useState(0);
  const [pageSize, setPageSize] = useState<PageSize>(20);
  const [search, setSearch] = useState("");
  const [filterMarket, setFilterMarket] = useState("");
  const [showAdd, setShowAdd] = useState(false);

  const add = useMutation({
    mutationFn: (body: { code: string; name: string; market: string }) =>
      api("/api/market/watchlist", { method: "POST", body }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["market"] });
      setShowAdd(false);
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

  // 筛选
  const marketOptions = useMemo(() => {
    const set = new Set<string>();
    for (const w of localOrder) set.add(w.market || "ASHARE");
    return Array.from(set).sort();
  }, [localOrder]);

  const filteredItems = useMemo(() => {
    const q = search.trim().toLowerCase();
    return localOrder.filter((w) => {
      if (filterMarket && (w.market || "") !== filterMarket) return false;
      if (q) {
        const matched =
          w.code.toLowerCase().includes(q) ||
          (w.name || "").toLowerCase().includes(q);
        if (!matched) return false;
      }
      return true;
    });
  }, [localOrder, search, filterMarket]);

  const hasFilter = !!search || !!filterMarket;

  // 筛选改变时回到第 0 页
  useEffect(() => {
    setPage(0);
  }, [search, filterMarket]);

  // 分页越界保护
  const total = filteredItems.length;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const safePage = Math.min(page, totalPages - 1);
  const start = safePage * pageSize;
  const pageItems = filteredItems.slice(start, start + pageSize);
  const dragEnabled = !hasFilter;

  const meta = hasFilter
    ? `匹配 ${filteredItems.length} / ${localOrder.length} 只`
    : "data/watchlist.db · portfolio.watchlist";

  return (
    <Frame title="自选列表" meta={meta}>
      {list.isLoading && <SectionSkeleton height={200} />}
      {list.error && <ErrorBanner error={list.error} />}
      {list.data && (
        <div className="px-3 pb-4 space-y-3">
          {/* 顶部筛选 + 添加按钮 */}
          <div className="flex items-center gap-2 flex-wrap">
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

            {marketOptions.length > 1 && (
              <Select
                size="sm"
                value={filterMarket}
                onChange={(v) => setFilterMarket(String(v))}
                options={[
                  { value: "", label: "全部市场" },
                  ...marketOptions.map((m) => ({ value: m, label: m })),
                ]}
                wrapperClassName="w-[140px]"
              />
            )}

            {hasFilter && (
              <button
                type="button"
                onClick={() => {
                  setSearch("");
                  setFilterMarket("");
                }}
                className="h-7 px-2 mono text-[10.5px] text-ink-tertiary hover:text-ink-secondary border border-line-subtle hover:border-line"
              >
                清除筛选
              </button>
            )}

            <div className="ml-auto">
              <Button
                variant="ghost"
                leftIcon={<Plus strokeWidth={1.5} />}
                onClick={() => setShowAdd(true)}
              >
                添加自选
              </Button>
            </div>
          </div>

          {localOrder.length === 0 && (
            <EmptyState
              title="自选列表为空"
              description="点 [添加自选] 加入股票后会出现在 daily_signal_scan 的扫描范围"
            />
          )}

          {localOrder.length > 0 && filteredItems.length === 0 && (
            <EmptyState
              title="无匹配自选"
              description="尝试清除筛选条件或调整搜索关键字"
            />
          )}

          {filteredItems.length > 0 && (
            <>
              <DndContext
                sensors={sensors}
                collisionDetection={closestCenter}
                onDragEnd={handleDragEnd}
              >
                <SortableContext
                  items={pageItems.map(keyOf)}
                  strategy={verticalListSortingStrategy}
                >
                  <div className="overflow-y-auto border-t border-line-subtle max-h-[calc(100vh-440px)] min-h-[300px]">
                    <ResizableTable
                      storageKey="market.watchlist"
                      columns={watchlistCols(
                        onView,
                        (code) => remove.mutate(code),
                        remove.isPending,
                      )}
                      rows={pageItems}
                      rowKey={(w) => keyOf(w)}
                      renderRow={({ rowKey: rk, cells, defaultRowProps }) => (
                        <SortableWatchRow
                          key={rk}
                          id={String(rk)}
                          cells={cells}
                          defaultRowProps={defaultRowProps}
                          dragEnabled={dragEnabled}
                        />
                      )}
                    />
                  </div>
                </SortableContext>
              </DndContext>
              <Pagination
                pageIndex={safePage}
                pageSize={pageSize}
                total={total}
                totalPages={totalPages}
                onPageChange={setPage}
                onPageSizeChange={(s) => {
                  setPageSize(s);
                  setPage(0);
                }}
                className="mt-2"
              />
            </>
          )}

          {add.error && <ErrorBanner error={add.error} />}
        </div>
      )}

      {showAdd && (
        <WatchlistAddDialog
          onClose={() => setShowAdd(false)}
          onSubmit={(picked) => add.mutate({ ...picked, market: "ASHARE" })}
          submitting={add.isPending}
          disabledCodes={new Set(localOrder.map((w) => w.code))}
        />
      )}
    </Frame>
  );
}

function keyOf(w: WatchlistItem): string {
  return `${w.market}:${w.code}`;
}

/**
 * 配合 ``ResizableTable.renderRow`` 使用的可拖动重排行.
 *
 * - 列宽 + 单元格内容已由父 ``ResizableTable`` 通过 ``cells`` 注入；
 *   这里只负责挂 ``useSortable`` ref 与 drag listeners (放在第一列的拖动手柄上).
 * - dnd-kit 的拖动手柄通过 ``WatchlistDragHandle`` 单元格读取上下文方式
 *   会过度复杂；改为：cells[0] 已渲染为 ``GripVertical``，这里把 listeners
 *   直接挂到 ``<tr>`` 上 + ``cursor-grab``，避免穿透行列重组.
 */
function SortableWatchRow({
  id,
  cells,
  defaultRowProps,
  dragEnabled = true,
}: {
  id: string;
  cells: ReactNode[];
  defaultRowProps: { className: string; style: React.CSSProperties };
  dragEnabled?: boolean;
}) {
  const {
    attributes,
    listeners,
    setNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({ id, disabled: !dragEnabled });

  const style: React.CSSProperties = {
    ...defaultRowProps.style,
    transform: CSS.Transform.toString(transform),
    transition,
  };

  return (
    <tr
      ref={setNodeRef}
      style={style}
      className={cn(
        defaultRowProps.className,
        isDragging && "bg-elevated/60 opacity-90 relative z-10",
      )}
    >
      {/* 第 1 个 cell 是拖动手柄列，给它挂上 sortable listeners.
          剩余 cells 原样透传 */}
      {cells.map((cell, i) => {
        if (i !== 0) return cell;
        // 把第一列 td 复制一份，注入 listeners + drag style
        // （cell 已经是 <td>，clone 后追加 props）
        return (
          <DragHandleCell
            key={i}
            cellNode={cell}
            attributes={attributes}
            listeners={listeners}
            dragEnabled={dragEnabled}
          />
        );
      })}
    </tr>
  );
}

/** 把 ResizableTable 渲染好的第一个 <td>（grip 图标）注入 dnd 监听 */
function DragHandleCell({
  cellNode,
  attributes,
  listeners,
  dragEnabled,
}: {
  cellNode: ReactNode;
  attributes: ReturnType<typeof useSortable>["attributes"];
  listeners: ReturnType<typeof useSortable>["listeners"];
  dragEnabled: boolean;
}) {
  return (
    <td
      {...(dragEnabled ? attributes : {})}
      {...(dragEnabled ? listeners : {})}
      title={dragEnabled ? "拖动重排" : "搜索/筛选生效中 — 清除后可拖动重排"}
      aria-label={dragEnabled ? "拖动重排" : "筛选时不支持拖动"}
      className={cn(
        "pl-3 text-ink-muted",
        dragEnabled
          ? "hover:text-ink-primary cursor-grab active:cursor-grabbing"
          : "opacity-30 cursor-not-allowed",
      )}
    >
      {/* 取出原 <td> 的内容（grip icon）放进来 */}
      {(cellNode as React.ReactElement<{ children?: ReactNode }>)?.props?.children ?? cellNode}
    </td>
  );
}

/**
 * 自选列表的 ResizableColumn 定义（与"已缓存"列表样式对齐）.
 */
function watchlistCols(
  onView: (code: string) => void,
  onRemove: (code: string) => void,
  removing: boolean,
): ResizableColumn<WatchlistItem>[] {
  return [
    {
      key: "drag",
      header: "",
      width: 32,
      minWidth: 28,
      headerClassName: "p-0",
      cell: () => (
        <GripVertical className="w-3.5 h-3.5" strokeWidth={1.5} />
      ),
    },
    {
      key: "code",
      header: "代码",
      width: 100,
      cell: (w) => <StockLink code={w.code} />,
    },
    {
      key: "name",
      header: "名称",
      width: 160,
      cell: (w) =>
        w.name ? (
          <StockLink code={w.code} name={w.name} show="name" />
        ) : (
          <span className="text-ink-tertiary">—</span>
        ),
    },
    {
      key: "sector",
      header: "板块",
      width: 140,
      cell: (w) =>
        w.sector ? (
          <span className="text-ink-secondary truncate inline-block max-w-full">
            {w.sector}
          </span>
        ) : (
          <span className="text-ink-tertiary">—</span>
        ),
    },
    {
      key: "market",
      header: "市场",
      width: 100,
      cell: (w) => (
        <span className="mono text-[10.5px] text-ink-tertiary">{w.market}</span>
      ),
    },
    {
      key: "actions",
      header: "操作",
      width: 90,
      align: "right",
      cell: (w) => (
        <div className="inline-flex items-center gap-2 justify-end">
          <button
            type="button"
            onClick={() => onView(w.code)}
            className="text-ink-tertiary hover:text-accent"
            aria-label={`查看 ${w.code} K 线`}
          >
            <Eye className="w-3.5 h-3.5" strokeWidth={1.5} />
          </button>
          <button
            type="button"
            onClick={() => onRemove(w.code)}
            disabled={removing}
            className="text-ink-tertiary hover:text-down disabled:opacity-50"
            aria-label={`移除 ${w.code}`}
          >
            <Trash2 className="w-3.5 h-3.5" strokeWidth={1.5} />
          </button>
        </div>
      ),
    },
  ];
}

// ─────────────────────────────────────────────────────────── //
// 自选添加：模态对话框 + 单输入框自动补全（代码 / 名称两通）
// ─────────────────────────────────────────────────────────── //
interface StockSuggestion {
  code: string;
  name: string;
}

function WatchlistAddDialog({
  onClose,
  onSubmit,
  submitting,
  disabledCodes,
}: {
  onClose: () => void;
  onSubmit: (picked: { code: string; name: string }) => void;
  submitting: boolean;
  disabledCodes: Set<string>;
}) {
  const [query, setQuery] = useState("");
  const [picked, setPicked] = useState<StockSuggestion | null>(null);
  const [open, setOpen] = useState(false);
  const [highlight, setHighlight] = useState(0);
  const wrapRef = useRef<HTMLDivElement | null>(null);

  // 输入 debounce
  const debouncedQ = useDebounced(query, 200);

  const search = useQuery({
    queryKey: ["market", "stocks", "search", debouncedQ],
    queryFn: () =>
      api<ListResult<StockSuggestion>>(
        `/api/market/stocks/search?q=${encodeURIComponent(debouncedQ)}&limit=12`,
      ),
    enabled: open && debouncedQ.trim().length >= 1,
    staleTime: 60_000,
  });

  const suggestions = search.data?.items ?? [];

  // 点外部 / Esc 关闭
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const choose = (s: StockSuggestion) => {
    setPicked(s);
    setQuery(`${s.code}  ${s.name}`);
    setOpen(false);
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (!open || suggestions.length === 0) {
      if (e.key === "Enter") {
        e.preventDefault();
        void doSubmit();
      }
      return;
    }
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setHighlight((h) => Math.min(suggestions.length - 1, h + 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setHighlight((h) => Math.max(0, h - 1));
    } else if (e.key === "Enter") {
      e.preventDefault();
      const s = suggestions[highlight];
      if (s) choose(s);
    }
  };

  const doSubmit = async () => {
    if (submitting) return;
    let target = picked;
    // 用户输入了 6 位纯数字但没选 suggestion → 用 lookup 补全 name
    if (!target) {
      const raw = query.trim();
      if (/^\d{6}$/.test(raw)) {
        try {
          const r = await api<StockSuggestion>(
            `/api/market/stocks/lookup?code=${raw}`,
          );
          target = { code: r.code, name: r.name || "" };
        } catch {
          target = { code: raw, name: "" };
        }
      }
    }
    if (!target || !target.code) return;
    if (disabledCodes.has(target.code)) {
      // 已存在 — 不重复添加
      return;
    }
    onSubmit({ code: target.code, name: target.name });
    setQuery("");
    setPicked(null);
    setOpen(false);
  };

  const showDropdown = open && debouncedQ.trim().length >= 1;
  const alreadyAdded =
    !!picked && disabledCodes.has(picked.code);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-base/80 backdrop-blur"
      role="dialog"
      aria-modal="true"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={wrapRef}
        className="w-[480px] bg-surface border border-line-subtle"
      >
        <header className="flex items-center justify-between px-4 py-3 border-b border-line-subtle">
          <h2 className="text-[14px] font-medium tracking-tight">
            添加自选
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

        <div className="p-4 space-y-2">
          <label className="block">
            <span className="label-caps">代码 / 名称</span>
            <div className="relative mt-1">
              <input
                type="text"
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  setPicked(null);
                  setOpen(true);
                  setHighlight(0);
                }}
                onFocus={() => setOpen(true)}
                onKeyDown={onKeyDown}
                placeholder="输入代码或名称（如 600519 / 贵州茅台）"
                autoFocus
                className="w-full h-8 px-2.5 text-[12px] mono bg-base border border-line-subtle text-ink-primary placeholder:text-ink-tertiary focus:outline-none focus:border-accent"
                autoComplete="off"
              />
              {showDropdown && (
                <div className="absolute z-30 left-0 right-0 top-full mt-1 max-h-[260px] overflow-y-auto bg-elevated border border-line-subtle shadow-[0_6px_20px_rgba(0,0,0,0.45)]">
                  {search.isLoading && (
                    <div className="px-3 py-2 text-[11px] text-ink-tertiary">
                      搜索中…
                    </div>
                  )}
                  {!search.isLoading && suggestions.length === 0 && (
                    <div className="px-3 py-2 text-[11px] text-ink-tertiary">
                      未找到匹配，可直接键入 6 位代码后回车
                    </div>
                  )}
                  {suggestions.map((s, i) => {
                    const already = disabledCodes.has(s.code);
                    return (
                      <button
                        type="button"
                        key={s.code}
                        onMouseEnter={() => setHighlight(i)}
                        onClick={() => !already && choose(s)}
                        disabled={already}
                        className={cn(
                          "w-full text-left px-3 h-8 flex items-center gap-3 text-[12px]",
                          i === highlight && !already && "bg-base",
                          already && "opacity-50 cursor-not-allowed",
                        )}
                      >
                        <span className="mono text-ink-primary w-[64px]">
                          {s.code}
                        </span>
                        <span className="text-ink-secondary truncate flex-1">
                          {s.name || "—"}
                        </span>
                        {already && (
                          <span className="mono text-[9.5px] text-ink-tertiary">
                            已添加
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          </label>
          {alreadyAdded && (
            <p className="mono text-[10.5px] text-warn">
              该标的已在自选列表中
            </p>
          )}
          <p className="mono text-[10px] text-ink-tertiary">
            支持 ↑↓ 选择 / 回车确认；输入 6 位纯数字代码后回车也可直接添加
          </p>
        </div>

        <footer className="flex items-center justify-end gap-2 px-4 py-3 border-t border-line-subtle bg-base/40">
          <Button variant="ghost" onClick={onClose}>
            取消
          </Button>
          <Button
            variant="primary"
            onClick={doSubmit}
            disabled={
              submitting ||
              alreadyAdded ||
              (!picked && !/^\d{6}/.test(query.trim()))
            }
          >
            {submitting ? "添加中…" : "添加"}
          </Button>
        </footer>
      </div>
    </div>
  );
}

function useDebounced<T>(value: T, delay = 200): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), delay);
    return () => clearTimeout(t);
  }, [value, delay]);
  return v;
}

// ─────────────────────────────────────────────────────────── //
function CachedTab({ onView }: { onView: (code: string) => void }) {
  const queryClient = useQueryClient();
  const confirm = useConfirm();
  const [page, setPage] = useState(0);
  const [size, setSize] = useState<PageSize>(20);
  const list = useQuery({
    queryKey: ["market", "cached", page, size],
    queryFn: () =>
      api<ListResult<CachedStock>>(
        `/api/market/stocks/cached?limit=${size}&offset=${page * size}`,
      ),
    placeholderData: (prev) => prev,
  });

  const remove = useMutation({
    mutationFn: (code: string) =>
      api(`/api/market/stocks/cached/${code}`, { method: "DELETE" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["market", "cached"] });
      queryClient.invalidateQueries({ queryKey: ["data", "health"] });
    },
  });

  const askDelete = async (c: CachedStock) => {
    const ok = await confirm({
      title: "删除本地缓存",
      description: `将删除 data/daily/${c.code}.parquet${
        c.name ? `（${c.name}）` : ""
      }，下次需要数据时通过"数据补全"重新拉取即可。`,
      confirmLabel: "删除",
      tone: "danger",
    });
    if (ok) remove.mutate(c.code);
  };

  return (
    <Frame title="已缓存" meta="data/daily/*.parquet">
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
            <div className="overflow-y-auto border border-line-subtle max-h-[calc(100vh-420px)] min-h-[300px]">
              <ResizableTable
                storageKey="market.cached"
                columns={cachedCols(onView, askDelete, remove.isPending)}
                rows={list.data.items}
                rowKey={(c) => c.code}
              />
            </div>
          )}
          {list.data.items.length > 0 && (
            <Pagination
              pageIndex={page}
              pageSize={size}
              total={list.data.total}
              totalPages={Math.max(1, Math.ceil(list.data.total / size))}
              isFetching={list.isFetching}
              onPageChange={setPage}
              onPageSizeChange={(s) => {
                setSize(s);
                setPage(0);
              }}
            />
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
      <Frame title="K 线详情" meta="选择一只股票">
        <EmptyState
          title="未选择股票"
          description="去 自选 或 已缓存 Tab，点行右侧的 👁 图标"
        />
      </Frame>
    );
  }

  return <DetailContent code={code} />;
}

// Sprint 16 — 粒度切换 chip
const GRANULARITIES: { id: ChartGranularity; label: string }[] = [
  { id: "daily", label: "日" },
  { id: "5min", label: "5分" },
  { id: "15min", label: "15分" },
  { id: "30min", label: "30分" },
  { id: "60min", label: "60分" },
];

const INTRADAY_DAYS: Record<IntradayPeriod, number> = {
  "5min": 10,
  "15min": 15,
  "30min": 20,
  "60min": 30,
};

const GRANULARITY_STORAGE_KEY = "market.detail.granularity";

function DetailContent({ code }: { code: string }) {
  // URL 里的 ``?highlight=YYYY-MM-DD`` —— 用于在 K 线上画一根 marker
  // （从信号 / 成交流水点 StockLink 跳过来时使用）
  const searchParamsForHL = useSearchParams();
  const highlightDate = searchParamsForHL?.get("highlight") ?? null;
  const highlightLabel = searchParamsForHL?.get("hl_label") ?? undefined;

  // 查股票名，方便 K 线详情 Frame 顶部直观显示『茅台(600519)』
  // 走 stock_names 24h 缓存，零额外网络开销
  const lookup = useQuery({
    queryKey: ["market", "lookup", code],
    queryFn: () => api<StockSuggestion>(`/api/market/stocks/lookup?code=${code}`),
    enabled: !!code,
    staleTime: 24 * 60 * 60 * 1000,
  });
  const stockName = lookup.data?.name ?? "";

  // 粒度切换：localStorage 持久化（不入 URL，避免污染深链）
  const [granularity, setGranularityState] = useState<ChartGranularity>("daily");
  useEffect(() => {
    try {
      const v = window.localStorage.getItem(GRANULARITY_STORAGE_KEY);
      if (v && GRANULARITIES.some((g) => g.id === v)) {
        setGranularityState(v as ChartGranularity);
      }
    } catch {
      // SSR / 无 storage 环境
    }
  }, []);
  const setGranularity = (g: ChartGranularity) => {
    setGranularityState(g);
    try {
      window.localStorage.setItem(GRANULARITY_STORAGE_KEY, g);
    } catch {
      // ignore
    }
  };
  const isIntraday = granularity !== "daily";

  // 1) 图表数据：默认 120 根；highlight 在更早时段时扩展窗口让 marker 落在图里
  const chartLimit = useMemo(() => {
    if (!highlightDate) return 120;
    const today = new Date();
    const hl = new Date(highlightDate);
    const days = Math.floor((today.getTime() - hl.getTime()) / 86400_000);
    if (days < 100) return 120;
    return Math.min(720, days + 30);
  }, [highlightDate]);

  const chartData = useQuery({
    queryKey: ["market", "daily", code, "chart", chartLimit],
    queryFn: () =>
      api<DailyData>(`/api/market/stocks/${code}/daily?limit=${chartLimit}&order=asc`),
    enabled: !isIntraday,
  });

  // 分钟 K：仅在 isIntraday 时拉
  const intradayPeriod = isIntraday ? (granularity as IntradayPeriod) : null;
  const intradayDays = intradayPeriod ? INTRADAY_DAYS[intradayPeriod] : 10;
  const intradayData = useQuery({
    queryKey: ["market", "intraday", code, intradayPeriod, intradayDays],
    queryFn: () =>
      api<IntradayData>(
        `/api/market/stocks/${code}/intraday?period=${intradayPeriod}&days=${intradayDays}`,
      ),
    enabled: isIntraday && !!intradayPeriod,
  });

  // 把 IntradayBar 适配成 DailyKLine 的形状（CandleChart 类型只接 DailyKLine[]，
  // 但实际只读 date/open/high/low/close/volume/change_pct —— 字段同名兼容）
  const intradayRows: DailyKLine[] = useMemo(() => {
    if (!intradayData.data) return [];
    return intradayData.data.items.map((b) => ({
      date: b.date,
      open: b.open,
      high: b.high,
      low: b.low,
      close: b.close,
      volume: b.volume,
      amount: b.amount,
      change_pct: b.change_pct,
    }));
  }, [intradayData.data]);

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

  // 渲染粒度切换 chip
  const granularityChips = (
    <div className="flex items-center gap-1.5">
      {GRANULARITIES.map((g) => (
        <button
          key={g.id}
          type="button"
          onClick={() => setGranularity(g.id)}
          className={cn(
            "h-6 px-2 text-[11px] border",
            granularity === g.id
              ? "border-accent text-accent bg-accent/[0.08]"
              : "border-line-subtle text-ink-tertiary hover:text-ink-secondary hover:border-line",
          )}
        >
          {g.label}
        </button>
      ))}
    </div>
  );

  return (
    <Frame title="K 线详情" meta={stockName ? `${stockName} · ${code}` : code}>
      <div className="px-3 pt-2 pb-2 flex items-center justify-between border-b border-line-subtle">
        {granularityChips}
        <span className="mono text-[10.5px] text-ink-tertiary">
          {isIntraday
            ? `分钟 K · 最近 ${intradayDays} 天`
            : "日线 · 复权"}
        </span>
      </div>

      {/* —— 日线模式 —— */}
      {!isIntraday && chartData.isLoading && <SectionSkeleton height={300} />}
      {!isIntraday && chartData.error && (
        <ErrorBanner error={chartData.error} />
      )}
      {!isIntraday && chartData.data && (
        <div className="px-3 pb-4 pt-3">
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
            <CandleChart
              rows={chartData.data.rows}
              tail={90}
              height={320}
              highlightDate={highlightDate}
              highlightLabel={highlightLabel}
              xAxisFormat="date"
            />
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
                      <th className="label-caps text-left py-2 pl-3 font-medium">日期</th>
                      <th className="label-caps text-right py-2 font-medium">开盘</th>
                      <th className="label-caps text-right py-2 font-medium">最高</th>
                      <th className="label-caps text-right py-2 font-medium">最低</th>
                      <th className="label-caps text-right py-2 font-medium">收盘</th>
                      <th className="label-caps text-right py-2 font-medium">成交量</th>
                      <th className="label-caps text-right py-2 pr-3 font-medium">涨跌%</th>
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

      {/* —— 分钟 K 模式 —— */}
      {isIntraday && intradayData.isLoading && <SectionSkeleton height={300} />}
      {isIntraday && intradayData.error && (
        <ErrorBanner error={intradayData.error} />
      )}
      {isIntraday && intradayData.data && (
        <div className="px-3 pb-4 pt-3">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-px bg-line-subtle border border-line-subtle mb-4">
            <Stat label="粒度" value={intradayData.data.period} />
            <Stat label="样本数" value={String(intradayData.data.total)} />
            <Stat
              label="最新收盘"
              value={formatAmount(
                intradayRows.at(-1)?.close ?? 0,
                "RMB",
              )}
            />
            <Stat
              label="最近涨跌"
              value={`${(intradayRows.at(-1)?.change_pct ?? 0).toFixed(2)}%`}
            />
          </div>
          <div className="border border-line-subtle bg-base mb-4">
            {intradayRows.length === 0 ? (
              <EmptyState
                title="无分钟 K 数据"
                description="可在后端调 /api/data/refresh-intraday 拉取"
              />
            ) : (
              <CandleChart
                rows={intradayRows}
                tail={Math.min(intradayRows.length, 240)}
                height={320}
                xAxisFormat="datetime"
              />
            )}
          </div>
        </div>
      )}
    </Frame>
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

// 已缓存表 columns 工厂 —— 避免 inline 大块 JSX
function cachedCols(
  onView: (code: string) => void,
  askDelete: (c: CachedStock) => void,
  removing: boolean,
): ResizableColumn<CachedStock>[] {
  return [
    {
      key: "code",
      header: "代码",
      width: 100,
      cell: (c) => <StockLink code={c.code} />,
    },
    {
      key: "name",
      header: "名称",
      width: 140,
      cell: (c) =>
        c.name ? (
          <StockLink code={c.code} name={c.name} show="name" />
        ) : (
          <span className="text-ink-tertiary">—</span>
        ),
    },
    {
      key: "sector",
      header: "板块",
      width: 120,
      cell: (c) =>
        c.sector ? (
          <span className="text-ink-secondary truncate inline-block max-w-[110px]">
            {c.sector}
          </span>
        ) : (
          <span className="text-ink-tertiary">—</span>
        ),
    },
    {
      key: "rows",
      header: "行数",
      width: 90,
      align: "right",
      cell: (c) => <span className="mono">{c.rows.toLocaleString()}</span>,
    },
    {
      key: "last_close",
      header: "最新收盘",
      width: 110,
      align: "right",
      cell: (c) => (
        <span className="mono">{formatAmount(c.last_close, "RMB")}</span>
      ),
    },
    {
      key: "last_date",
      header: "最新日期",
      width: 110,
      cell: (c) => (
        <span className="mono text-ink-secondary">{c.last_date}</span>
      ),
    },
    {
      key: "size",
      header: "大小",
      width: 90,
      align: "right",
      cell: (c) => (
        <span className="mono text-ink-tertiary">
          {(c.size_bytes / 1024).toFixed(1)} KB
        </span>
      ),
    },
    {
      key: "actions",
      header: "操作",
      width: 90,
      align: "right",
      cell: (c) => (
        <div className="inline-flex items-center gap-2 justify-end">
          <button
            type="button"
            onClick={() => onView(c.code)}
            className="text-ink-tertiary hover:text-accent"
            aria-label={`查看 ${c.code} K 线`}
          >
            <Eye className="w-3.5 h-3.5" strokeWidth={1.5} />
          </button>
          <button
            type="button"
            onClick={() => askDelete(c)}
            disabled={removing}
            className="text-ink-tertiary hover:text-down disabled:opacity-50"
            aria-label={`删除 ${c.code} 本地缓存`}
          >
            <Trash2 className="w-3.5 h-3.5" strokeWidth={1.5} />
          </button>
        </div>
      ),
    },
  ];
}
