"use client";

/**
 * 板块资金 ➜ 资金流 sub-tab 主面板。
 *
 * 6-8 个 Frame，2 列网格：
 *   行业涨幅 / 行业跌幅 / 概念涨幅 / 北向资金 /
 *   板块主力净流入 / 板块主力净流出 / 个股主力净流入 / 个股主力净流出
 *
 * 数据源：复用 `/api/market-brief/today`（与市场速览同一份 snapshot）。
 * 通过 react-query 的同 queryKey 共享缓存，二次进入无额外开销。
 */

import { useQuery } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { api, type ApiError } from "@/lib/api";
import { Frame } from "@/components/domain/Frame";
import { ErrorBanner, SectionSkeleton } from "@/components/domain/States";
import type { MarketBriefSnapshot } from "@/lib/types";
import {
  BoardTable,
  NorthFlowCard,
  SectorFlowTable,
  StockFlowTable,
} from "@/components/sectors/FlowTables";

export function SectorFlowDashboard() {
  const { data, isLoading, error, refetch, isFetching } =
    useQuery({
      // 与 MarketBriefPage 同 key，享受缓存；变体后缀避免误伤其它分支
      queryKey: ["market-brief", "today"],
      queryFn: () =>
        api<MarketBriefSnapshot>("/api/market-brief/today"),
      refetchInterval: 5 * 60_000,
      retry: 1,
    });

  if (isLoading && !data) {
    return (
      <div className="space-y-4">
        <SectionSkeleton height={200} />
        <SectionSkeleton height={200} />
      </div>
    );
  }

  if (error && !data) {
    return <ErrorBanner error={error as ApiError} />;
  }

  if (!data) {
    return null;
  }

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <span className="mono text-[10.5px] text-ink-tertiary tracking-wider">
          数据源 · /api/market-brief/today · {data.date} · 自动 5 分钟刷新
        </span>
        <button
          type="button"
          onClick={() => refetch()}
          disabled={isFetching}
          className="h-7 px-2.5 mono text-[11px] inline-flex items-center gap-1.5 border border-line-subtle text-ink-secondary hover:border-accent hover:text-accent disabled:opacity-60"
          title="重新拉取 snapshot"
        >
          <RefreshCw
            className={isFetching ? "w-3 h-3 animate-spin" : "w-3 h-3"}
            strokeWidth={1.8}
          />
          {isFetching ? "刷新中…" : "刷新"}
        </button>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
        <Frame title="行业涨幅榜 Top 10">
          <BoardTable items={data.industry_top_gain} kind="gain" />
        </Frame>
        <Frame title="行业跌幅榜 Top 10">
          <BoardTable items={data.industry_top_loss} kind="loss" />
        </Frame>
        <Frame title="概念涨幅榜 Top 10">
          <BoardTable items={data.concept_top_gain} kind="gain" />
        </Frame>
        <Frame title="北向资金">
          <NorthFlowCard data={data} />
        </Frame>
        <Frame title="板块主力净流入 Top 10">
          <SectorFlowTable items={data.sector_money_flow_top} kind="in" />
        </Frame>
        <Frame title="板块主力净流出 Top 10">
          <SectorFlowTable items={data.sector_money_flow_bottom} kind="out" />
        </Frame>
        <Frame title="个股主力净流入 Top 10">
          <StockFlowTable items={data.main_money_flow_top} />
        </Frame>
        <Frame title="个股主力净流出 Top 10">
          <StockFlowTable items={data.main_money_flow_bottom} />
        </Frame>
      </div>
    </div>
  );
}
