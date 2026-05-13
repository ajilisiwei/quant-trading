"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type {
  ListResult,
  StockAnalysisHistoryItem,
  StockOperation,
  StockSentimentLabel,
} from "@/lib/types";
import { Frame } from "@/components/domain/Frame";
import {
  Pagination,
  type PageSize,
} from "@/components/domain/Pagination";
import {
  ErrorBanner,
  EmptyState,
  SectionSkeleton,
} from "@/components/domain/States";
import { useConfirm } from "@/components/ui/ConfirmProvider";

/**
 * AI 个股分析历史列表（左侧 sidebar）.
 *
 * 与「AI 问股」会话列表样式一致：
 * - ``Frame`` 包裹 + ``Pagination`` 贴底
 * - 列表区域 ``overflow-y-auto`` + ``max-h-[calc(100vh-...)]`` 自适应
 * - 当前选中项左侧 2px accent 竖条 + accent 极浅底色
 * - hover 显示删除按钮
 */
interface Props {
  activeId: number | null;
  onSelect: (item: StockAnalysisHistoryItem) => void;
}

const PAGE_SIZE_OPTIONS = [20, 50] as const;

export function AnalysisHistoryList({ activeId, onSelect }: Props) {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const [page, setPage] = useState(0);
  const [size, setSize] = useState<PageSize>(20);

  const q = useQuery({
    queryKey: ["llm", "analyze-history", page, size],
    queryFn: () =>
      api<ListResult<StockAnalysisHistoryItem>>(
        `/api/llm/chat/analyze/history?limit=${size}&offset=${page * size}`,
      ),
    refetchInterval: 30_000,
  });

  const del = useMutation({
    mutationFn: (id: number) =>
      api(`/api/llm/chat/analyze/history/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["llm", "analyze-history"] });
    },
  });

  const items = q.data?.items ?? [];
  const total = q.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / size));

  return (
    <Frame title="历史分析" meta={total ? `${total} 条` : undefined}>
      <div className="px-2 pb-2 flex flex-col gap-2">
        {q.isLoading && <SectionSkeleton height={120} />}
        {q.error && <ErrorBanner error={q.error as Error} />}
        {!q.isLoading && items.length === 0 && (
          <EmptyState
            title="暂无历史分析"
            description="先在右侧搜索一只股票，分析结果会自动落库"
          />
        )}
        <ul className="flex-1 space-y-px overflow-y-auto max-h-[calc(100vh-340px)] min-h-[300px]">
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
                  <span className="mono text-[11.5px] text-ink-primary tabular-nums">
                    {item.code}
                  </span>
                  <span className="text-[11.5px] text-ink-secondary truncate flex-1">
                    {item.name || "—"}
                  </span>
                </div>
                <div className="flex items-center gap-1.5 flex-wrap">
                  {item.sentiment_score != null && (
                    <span
                      className={cn(
                        "mono text-[10px] tabular-nums",
                        sentimentTone(item.sentiment_score),
                      )}
                    >
                      {item.sentiment_score}
                      {item.sentiment_label ? `·${item.sentiment_label}` : ""}
                    </span>
                  )}
                  {item.operation && (
                    <span
                      className={cn(
                        "mono text-[9.5px] px-1 h-3.5 inline-flex items-center border tracking-wider",
                        operationTone(item.operation),
                      )}
                    >
                      {item.operation}
                    </span>
                  )}
                  <span className="mono text-[9.5px] text-ink-muted ml-auto">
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
                    title: "删除分析记录",
                    description: `「${item.code}${
                      item.name ? " · " + item.name : ""
                    }」于 ${formatCreated(item.created_at)} 的分析记录将被永久删除。`,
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
        <div className="px-2 pb-2 mt-auto">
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

function sentimentTone(score: number): string {
  if (score >= 60) return "text-up";
  if (score >= 40) return "text-warn";
  return "text-down";
}

function operationTone(op: StockOperation): string {
  if (op === "买入" || op === "加仓")
    return "border-up/40 text-up";
  if (op === "持有" || op === "观望")
    return "border-line-subtle text-ink-secondary";
  return "border-down/40 text-down";
}

// 类型保护占位（避免未使用警告）
export type _SentimentLabelKept = StockSentimentLabel;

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
