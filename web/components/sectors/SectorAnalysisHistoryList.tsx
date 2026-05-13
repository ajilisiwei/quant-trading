"use client";

import { useState } from "react";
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

/** 主线分析历史列表 —— 沿用 AnalysisHistoryList 的样式规范. */
export function SectorAnalysisHistoryList({ activeId, onSelect }: Props) {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const [page, setPage] = useState(0);
  const [size, setSize] = useState<PageSize>(20);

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

  const items = q.data?.items ?? [];
  const total = q.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / size));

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
        <ul className="space-y-px overflow-y-auto max-h-[calc(100vh-360px)] min-h-[260px]">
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
              <div className="flex-1 min-w-0 px-2.5 py-1.5">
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
            compact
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
