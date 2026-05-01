"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2, Eye } from "lucide-react";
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

  return (
    <Frame title="watchlist" meta="config.yaml · portfolio.watchlist">
      {list.isLoading && <SectionSkeleton height={200} />}
      {list.error && <ErrorBanner error={list.error} />}
      {list.data && (
        <div className="px-3 pb-4">
          <table className="w-full text-[12px]">
            <thead>
              <tr className="border-b border-line-subtle bg-base/40">
                <th className="label-caps text-left py-2 pl-3 font-medium">code</th>
                <th className="label-caps text-left py-2 font-medium">名称</th>
                <th className="label-caps text-left py-2 font-medium">market</th>
                <th className="label-caps text-right py-2 pr-3 font-medium">操作</th>
              </tr>
            </thead>
            <tbody>
              {list.data.items.length === 0 && (
                <tr>
                  <td colSpan={4}>
                    <EmptyState
                      title="Watchlist 为空"
                      description="下方添加股票后会出现在 daily_signal_scan 的扫描范围"
                    />
                  </td>
                </tr>
              )}
              {list.data.items.map((w) => (
                <tr
                  key={`${w.market}:${w.code}`}
                  className="h-9 border-b border-line-subtle last:border-b-0 hover:bg-elevated/30"
                >
                  <td className="mono text-ink-primary pl-3">{w.code}</td>
                  <td>{w.name || "—"}</td>
                  <td className="mono text-[10px] text-ink-tertiary">
                    {w.market}
                  </td>
                  <td className="text-right pr-3">
                    <div className="inline-flex items-center gap-2">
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
                        onClick={() => remove.mutate(w.code)}
                        disabled={remove.isPending}
                        className="text-ink-tertiary hover:text-down disabled:opacity-50"
                        aria-label={`移除 ${w.code}`}
                      >
                        <Trash2 className="w-3.5 h-3.5" strokeWidth={1.5} />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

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
            <table className="w-full text-[12px]">
              <thead>
                <tr className="border-b border-line-subtle bg-base/40">
                  <th className="label-caps text-left py-2 pl-3 font-medium">code</th>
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
                      >
                        <Eye className="w-3.5 h-3.5" strokeWidth={1.5} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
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

function DetailContent({ code }: { code: string }) {
  const data = useQuery({
    queryKey: ["market", "daily", code],
    queryFn: () =>
      api<DailyData>(`/api/market/stocks/${code}/daily?limit=120`),
  });

  return (
    <Frame title="kline_detail" meta={code}>
      {data.isLoading && <SectionSkeleton height={300} />}
      {data.error && <ErrorBanner error={data.error} />}
      {data.data && (
        <div className="px-3 pb-4">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-px bg-line-subtle border border-line-subtle mb-4">
            <Stat label="区间" value={`${data.data.meta.first_date} ~ ${data.data.meta.last_date}`} />
            <Stat label="样本数" value={String(data.data.meta.row_count)} />
            <Stat
              label="最新收盘"
              value={formatAmount(data.data.rows.at(-1)?.close ?? 0, "RMB")}
            />
            <Stat
              label="最近涨跌"
              value={`${data.data.rows.at(-1)?.change_pct?.toFixed(2)}%`}
            />
          </div>

          {/* SVG K 线 */}
          <div className="border border-line-subtle bg-base mb-4">
            <CandleChart rows={data.data.rows} tail={90} height={320} />
          </div>

          <div className="overflow-x-auto">
          <table className="w-full text-[11px] min-w-[640px]">
            <thead>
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
              {data.data.rows.slice().reverse().slice(0, 60).map((r) => (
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
                    {r.change_pct > 0 ? "+" : ""}{r.change_pct.toFixed(2)}%
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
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
