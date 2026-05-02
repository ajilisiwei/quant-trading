"use client";

import { useQueries } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type {
  AccountSnapshotsResponse,
  AccountSpec,
} from "@/lib/types";
import { MultiEquityChart, type EquitySeries } from "./MultiEquityChart";
import { EmptyState, SectionSkeleton } from "./States";

// 统一颜色映射（与 dashboard / replay 协调）
const STRATEGY_COLORS: Record<string, string> = {
  sma_cross: "#3B82F6", // blue
  macd: "#F59E0B", // amber
  mean_reversion: "#A855F7", // purple
  manual: "#10B981", // emerald
  benchmark_hs300: "#6B7280", // gray (dashed)
  benchmark: "#6B7280",
  hs300: "#6B7280",
};

const FALLBACK_COLOR = "#EC4899"; // pink

export function colorForStrategy(strategyId: string | undefined | null): string {
  const sid = (strategyId ?? "").toLowerCase();
  return STRATEGY_COLORS[sid] ?? FALLBACK_COLOR;
}

export function isBenchmarkStrategy(strategyId: string | undefined | null): boolean {
  const sid = (strategyId ?? "").toLowerCase();
  return sid.startsWith("benchmark") || sid === "hs300";
}

interface Props {
  accounts: AccountSpec[];
  /** snapshot limit，默认 365 (一年) */
  limit?: number;
  /** 归一化到 100 = 起始净值 */
  normalized?: boolean;
  height?: number;
}

/**
 * 多账户净值叠加曲线 —— 各自独立查 ``/api/accounts/{id}/snapshots`` 后合成 series.
 *
 * - 用 ``useQueries`` 避免 hooks-rule 违规（账户数变化时 hooks 数也变）
 * - benchmark_* / hs300 strategy 自动用虚线灰色
 */
export function MultiAccountEquityChart({
  accounts,
  limit = 365,
  normalized = false,
  height = 280,
}: Props) {
  const queries = useQueries({
    queries: accounts.map((a) => ({
      queryKey: ["account-snapshots", a.id, limit],
      queryFn: () =>
        api<AccountSnapshotsResponse>(
          `/api/accounts/${a.id}/snapshots?limit=${limit}`,
        ),
      staleTime: 60_000,
    })),
  });

  const isLoading = queries.some((q) => q.isLoading);
  const allEmpty = queries.every(
    (q) => !q.data || q.data.items.length === 0,
  );

  if (isLoading) {
    return <SectionSkeleton height={height} />;
  }

  if (allEmpty) {
    return (
      <EmptyState
        title="尚无快照数据"
        description="EOD pipeline 跑过一次后这里会出现曲线"
      />
    );
  }

  const series: EquitySeries[] = [];
  accounts.forEach((acct, i) => {
    const data = queries[i].data;
    if (!data || data.items.length === 0) return;
    series.push({
      name: acct.name,
      color: colorForStrategy(acct.strategy_id),
      dashed: isBenchmarkStrategy(acct.strategy_id),
      normalized,
      points: data.items.map((it) => ({
        date: it.date,
        value: it.portfolio_value,
      })),
    });
  });

  if (series.length === 0) {
    return (
      <EmptyState
        title="尚无快照数据"
        description="EOD pipeline 跑过一次后这里会出现曲线"
      />
    );
  }

  return <MultiEquityChart series={series} height={height} />;
}
