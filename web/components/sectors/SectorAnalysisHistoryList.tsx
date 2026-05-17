"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type {
  ListResult,
  SectorAnalysisHistoryItem,
} from "@/lib/types";
import { Frame } from "@/components/domain/Frame";
import {
  Pagination,
  type PageSize,
} from "@/components/domain/Pagination";
import {
  EmptyState,
  ErrorBanner,
  SectionSkeleton,
} from "@/components/domain/States";
import { useConfirm } from "@/components/ui/ConfirmProvider";

interface Props {
  activeId: number | null;
  onSelect: (item: SectorAnalysisHistoryItem) => void;
}

const PAGE_SIZE_OPTIONS = [20, 50] as const;

/** 主线分析历史列表 —— 沿用 AnalysisHistoryList 的样式规范 + 多选批量删除. */
export function SectorAnalysisHistoryList({ activeId, onSelect }: Props) {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const [page, setPage] = useState(0);
  const [size, setSize] = useState<PageSize>(20);
  const [selected, setSelected] = useState<Set<number>>(new Set());

  const q = useQuery({
    queryKey: ["llm", "sector-analyze-history", page, size],
    queryFn: () =>
      api<ListResult<SectorAnalysisHistoryItem>>(
        `/api/llm/chat/analyze/sectors/history?limit=${size}&offset=${page * size}`,
      ),
    refetchInterval: 30_000,
  });

  const del = useMutation({
    mutationFn: (id: number) =>
      api(`/api/llm/chat/analyze/sectors/history/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["llm", "sector-analyze-history"] });
    },
  });

  const batchDel = useMutation({
    mutationFn: (ids: number[]) =>
      api<{ requested: number; deleted: number }>(
        "/api/llm/chat/analyze/sectors/history/batch-delete",
        { method: "POST", body: JSON.stringify({ ids }) },
      ),
    onSuccess: () => {
      setSelected(new Set());
      qc.invalidateQueries({ queryKey: ["llm", "sector-analyze-history"] });
    },
  });

  const items = q.data?.items ?? [];
  const total = q.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / size));

  const pageIds = useMemo(() => items.map((i) => i.id), [items]);
  const allOnPageSelected =
    pageIds.length > 0 && pageIds.every((id) => selected.has(id));
  const someOnPageSelected =
    !allOnPageSelected && pageIds.some((id) => selected.has(id));

  function toggleOne(id: number) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleAllOnPage() {
    setSelected((prev) => {
      const next = new Set(prev);
      if (allOnPageSelected) {
        pageIds.forEach((id) => next.delete(id));
      } else {
        pageIds.forEach((id) => next.add(id));
      }
      return next;
    });
  }

  async function handleBatchDelete() {
    const ids = Array.from(selected);
    if (ids.length === 0) return;
    const ok = await confirm({
      title: "批量删除主线记录",
      description: `选中的 ${ids.length} 条主线记录将被永久删除，无法恢复。`,
      confirmLabel: "全部删除",
      tone: "danger",
    });
    if (ok) batchDel.mutate(ids);
  }

  return (
    <Frame title="主线历史" meta={total ? `${total} 条` : undefined}>
      <div className="px-2 pb-3 flex flex-col gap-2">
        {q.isLoading && <SectionSkeleton height={120} />}
        {q.error && <ErrorBanner error={q.error as Error} />}
        {!q.isLoading && items.length === 0 && (
          <EmptyState
            title="暂无历史主线"
            description="点击右侧『生成主线分析』，结果会自动入库"
          />
        )}
        {items.length > 0 && (
          <div className="flex items-center justify-between gap-2 px-1.5 py-1 border-b border-line-subtle">
            <label className="flex items-center gap-1.5 text-[11px] text-ink-secondary cursor-pointer select-none">
              <input
                type="checkbox"
                checked={allOnPageSelected}
                ref={(el) => {
                  if (el) el.indeterminate = someOnPageSelected;
                }}
                onChange={toggleAllOnPage}
                className="w-3 h-3 accent-accent cursor-pointer"
              />
              <span>
                {selected.size > 0
                  ? `已选 ${selected.size}`
                  : "全选本页"}
              </span>
            </label>
            <button
              type="button"
              disabled={selected.size === 0 || batchDel.isPending}
              onClick={handleBatchDelete}
              className={cn(
                "mono text-[10.5px] px-2 py-0.5 border tracking-wider",
                selected.size === 0
                  ? "border-line-subtle text-ink-muted cursor-not-allowed"
                  : "border-down/40 text-down hover:bg-down/10 cursor-pointer",
              )}
            >
              批量删除
            </button>
          </div>
        )}
        <ul className="space-y-px overflow-y-auto max-h-[calc(100vh-400px)] min-h-[240px]">
          {items.map((item) => (
            <li
              key={item.id}
              className={cn(
                "group flex items-stretch border-l-2 cursor-pointer",
                item.id === activeId
                  ? "bg-accent/[0.06] border-l-accent"
                  : "border-l-transparent hover:bg-elevated",
              )}
              onClick={() => onSelect(item)}
            >
              <label
                className="flex items-center px-2 cursor-pointer"
                onClick={(e) => e.stopPropagation()}
              >
                <input
                  type="checkbox"
                  checked={selected.has(item.id)}
                  onChange={() => toggleOne(item.id)}
                  className="w-3 h-3 accent-accent cursor-pointer"
                  aria-label={`选择主线 ${item.main_theme || item.id}`}
                />
              </label>
              <div className="flex-1 min-w-0 px-1 py-1.5">
                <div className="flex items-center gap-1.5 mb-0.5">
                  <span className="text-[12px] text-accent font-medium truncate flex-1">
                    {item.main_theme || "（无主线）"}
                  </span>
                </div>
                <div className="flex items-center gap-1.5">
                  <span className="mono text-[10px] text-ink-tertiary">
                    {item.as_of}
                  </span>
                  <span className="mono text-[10px] text-ink-muted ml-auto">
                    {formatCreated(item.created_at)}
                  </span>
                </div>
              </div>
              <button
                type="button"
                aria-label="删除"
                onClick={async (e) => {
                  e.stopPropagation();
                  const ok = await confirm({
                    title: "删除主线记录",
                    description: `主线「${item.main_theme || "—"}」(${formatCreated(item.created_at)}) 将被永久删除。`,
                    confirmLabel: "删除",
                    tone: "danger",
                  });
                  if (ok) del.mutate(item.id);
                }}
                className="opacity-0 group-hover:opacity-100 text-ink-tertiary hover:text-down px-2 flex items-center"
              >
                <Trash2 className="w-3 h-3" strokeWidth={1.5} />
              </button>
            </li>
          ))}
        </ul>
      </div>
      {total > 0 && (
        <div className="px-2 pb-2">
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
            pageSizeOptions={PAGE_SIZE_OPTIONS}
          />
        </div>
      )}
    </Frame>
  );
}

function formatCreated(iso: string): string {
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    const now = new Date();
    const sameDay =
      d.getFullYear() === now.getFullYear() &&
      d.getMonth() === now.getMonth() &&
      d.getDate() === now.getDate();
    const pad = (n: number) => n.toString().padStart(2, "0");
    if (sameDay) return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } catch {
    return iso;
  }
}
