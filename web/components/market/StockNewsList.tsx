"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ExternalLink, FileText, Newspaper, RefreshCcw } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type { StockNewsItem, StockNewsResponse } from "@/lib/types";
import { ErrorBanner, EmptyState, SectionSkeleton } from "@/components/domain/States";

/**
 * 个股资讯 + 公告列表（GET /api/market/stocks/{code}/news）.
 *
 * - 点击条目跳外链（``url`` 有效时）；无 url 的项展示标题/摘要不可跳转.
 * - 顶部支持 7 / 14 / 30 天切换 + 手动刷新.
 */
interface Props {
  code: string;
}

const DAY_OPTIONS = [7, 14, 30] as const;

export function StockNewsList({ code }: Props) {
  const [days, setDays] = useState<number>(14);
  const q = useQuery({
    queryKey: ["market", "stock", code, "news", days],
    queryFn: () =>
      api<StockNewsResponse>(`/api/market/stocks/${code}/news?days=${days}`),
    enabled: /^\d{6}$/.test(code),
    staleTime: 60_000,
  });

  return (
    <div className="border border-line-subtle bg-base">
      <div className="px-3 py-2 border-b border-line-subtle flex items-center justify-between flex-wrap gap-2">
        <div className="flex items-center gap-2">
          <Newspaper className="w-3.5 h-3.5 text-ink-tertiary" strokeWidth={1.8} />
          <span className="mono text-[11.5px] text-ink-secondary tracking-wider">
            资讯 / 公告
          </span>
          {q.data && (
            <span className="mono text-[10.5px] text-ink-tertiary">
              · {q.data.items.length} 条
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5">
          {DAY_OPTIONS.map((d) => (
            <button
              key={d}
              type="button"
              onClick={() => setDays(d)}
              className={cn(
                "h-6 px-2 mono text-[10.5px] border",
                days === d
                  ? "border-accent/60 text-accent"
                  : "border-line-subtle text-ink-tertiary hover:text-ink-secondary",
              )}
            >
              {d}D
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
        {q.isLoading && <SectionSkeleton height={120} />}
        {q.error && <ErrorBanner error={q.error as Error} />}
        {q.data && q.data.items.length === 0 && (
          <EmptyState
            title={`近 ${days} 天暂无资讯 / 公告`}
            description="可切换时间窗口扩大检索范围"
          />
        )}
        <ul className="divide-y divide-line-subtle">
          {q.data?.items.map((item, i) => (
            <NewsRow key={`${item.url ?? "x"}-${i}`} item={item} />
          ))}
        </ul>
      </div>
    </div>
  );
}

function NewsRow({ item }: { item: StockNewsItem }) {
  const isAnnouncement = item.type === "公告";
  const clickable = !!item.url;
  const Icon = isAnnouncement ? FileText : Newspaper;
  const dateText = item.publish_at ? formatDate(item.publish_at) : "—";

  const inner = (
    <div className="flex items-start gap-2.5 py-2 px-1">
      <Icon
        className={cn(
          "w-3.5 h-3.5 mt-0.5 flex-shrink-0",
          isAnnouncement ? "text-accent" : "text-ink-tertiary",
        )}
        strokeWidth={1.8}
      />
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2 mb-0.5">
          <span
            className={cn(
              "mono text-[9.5px] px-1 h-3.5 inline-flex items-center border tracking-wider",
              isAnnouncement
                ? "border-accent/40 text-accent"
                : "border-line-subtle text-ink-tertiary",
            )}
          >
            {item.type}
          </span>
          <span className="mono text-[10.5px] text-ink-tertiary">{dateText}</span>
          <span className="mono text-[10.5px] text-ink-muted truncate">
            {item.source}
          </span>
        </div>
        <div
          className={cn(
            "text-[12.5px] leading-snug",
            clickable
              ? "text-ink-primary group-hover:text-accent"
              : "text-ink-secondary",
          )}
        >
          {item.title}
        </div>
        {item.summary && item.summary !== item.title && (
          <div className="mt-1 text-[11.5px] text-ink-tertiary leading-snug line-clamp-2">
            {item.summary}
          </div>
        )}
      </div>
      {clickable && (
        <ExternalLink
          className="w-3 h-3 text-ink-muted group-hover:text-accent mt-1 flex-shrink-0"
          strokeWidth={1.8}
        />
      )}
    </div>
  );

  if (!clickable) {
    return <li className="block">{inner}</li>;
  }
  return (
    <li>
      <a
        href={item.url ?? "#"}
        target="_blank"
        rel="noopener noreferrer"
        className="group block hover:bg-elevated/40 -mx-1 px-1"
      >
        {inner}
      </a>
    </li>
  );
}

function formatDate(iso: string): string {
  // 后端可能返回 "2026-05-12T09:30:00" 也可能 "2026-05-12 09:30"
  const m = iso.match(/(\d{4}-\d{2}-\d{2})[ T]?(\d{2}:\d{2})?/);
  if (!m) return iso;
  return m[2] ? `${m[1]} ${m[2]}` : m[1];
}
