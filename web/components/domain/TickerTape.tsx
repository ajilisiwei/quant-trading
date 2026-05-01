"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { IndexQuote, ListResult, TickerItem } from "@/lib/types";
import { cn } from "@/lib/cn";

/**
 * 顶部滚动报价条 — watchlist 每只股票最近收盘 + 当日涨跌幅。
 *
 * 视觉与原型一致：
 * - 左：WATCHLIST 标签
 * - 中：watchlist tape-track 滚动
 * - 右：大盘指数固定区（SH / SZ / CSI300，AKShare 实时；失败则不显示）
 * watchlist 与 indexes 都为空时整条 bar 不渲染。
 */
export function TickerTape() {
  const ticker = useQuery({
    queryKey: ["market", "ticker"],
    queryFn: () => api<ListResult<TickerItem>>("/api/market/ticker"),
    refetchInterval: 30_000,
    staleTime: 25_000,
  });

  const indexes = useQuery({
    queryKey: ["market", "indexes"],
    queryFn: () =>
      api<{ items: IndexQuote[]; cached?: boolean; note?: string }>(
        "/api/market/indexes",
      ),
    refetchInterval: 60_000,
    staleTime: 55_000,
  });

  const items = ticker.data?.items ?? [];
  const indexItems = indexes.data?.items ?? [];
  if (items.length === 0 && indexItems.length === 0) return null;

  // 复制一份做无缝循环
  const looped = [...items, ...items];

  return (
    <div className="h-7 border-b border-line-subtle bg-surface flex items-center overflow-hidden relative">
      <div className="px-3 mono text-[10px] text-ink-tertiary border-r border-line-subtle flex-shrink-0 h-full flex items-center gap-2 bg-base/60">
        <span
          className="status-dot pulse-soft"
          style={{ width: 5, height: 5 }}
        />
        <span className="hidden sm:inline">WATCHLIST</span>
        <span className="sm:hidden">WL</span>
      </div>
      <div className="flex-1 overflow-hidden">
        {items.length > 0 ? (
          <div className="tape-track gap-8 mono text-[11px] py-1 px-4 whitespace-nowrap">
            {looped.map((it, i) => (
              <TickerEntry key={`${it.code}-${i}`} item={it} />
            ))}
          </div>
        ) : (
          <div className="px-4 mono text-[10.5px] text-ink-tertiary py-1.5">
            watchlist 为空
          </div>
        )}
      </div>
      {indexItems.length > 0 && (
        <div className="hidden md:flex px-3 mono text-[10.5px] text-ink-tertiary border-l border-line-subtle h-full items-center gap-3 bg-base/60 flex-shrink-0">
          {indexItems.map((idx) => (
            <IndexEntry key={idx.code} idx={idx} />
          ))}
        </div>
      )}
    </div>
  );
}

function TickerEntry({ item }: { item: TickerItem }) {
  const pct = item.change_pct;
  const close = item.last_close;
  const arrow =
    pct === null ? "—" : pct > 0 ? "▲" : pct < 0 ? "▼" : "±";
  const tone =
    pct === null
      ? "text-ink-tertiary"
      : pct > 0
        ? "text-up"
        : pct < 0
          ? "text-down"
          : "text-ink-tertiary";
  return (
    <span className="flex items-center gap-1.5">
      <span className="text-ink-tertiary">{item.code}</span>
      {item.name && <span className="text-ink-secondary">{item.name}</span>}
      <span className="text-ink-primary">
        {close === null ? "—" : close.toFixed(2)}
      </span>
      <span className={cn("inline-flex items-center gap-0.5", tone)}>
        {arrow}
        {pct === null ? "" : `${Math.abs(pct).toFixed(2)}%`}
      </span>
    </span>
  );
}

function IndexEntry({ idx }: { idx: IndexQuote }) {
  const pct = idx.change_pct;
  const tone =
    pct === null
      ? "text-ink-tertiary"
      : pct > 0
        ? "text-up"
        : pct < 0
          ? "text-down"
          : "text-ink-tertiary";
  return (
    <span className="flex items-center gap-1.5">
      <span className="text-ink-secondary">{idx.label}</span>
      <span className={cn(tone)}>
        {pct === null
          ? "—"
          : `${pct > 0 ? "+" : pct < 0 ? "" : "±"}${pct.toFixed(2)}%`}
      </span>
    </span>
  );
}
