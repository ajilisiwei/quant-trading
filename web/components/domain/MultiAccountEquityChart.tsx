"use client";

import { useQueries } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type {
  AccountSnapshotsResponse,
  AccountSpec,
} from "@/lib/types";
import { MultiEquityChart, type EquitySeries } from "./MultiEquityChart";
import { EmptyState, SectionSkeleton } from "./States";
import { ExportCsvButton } from "@/components/ui/ExportCsvButton";
import type { CsvRow } from "@/lib/csv";

// 统一颜色映射（与 dashboard / replay 协调）
const STRATEGY_COLORS: Record<string, string> = {
  sma_cross: "#3B82F6", // blue
  macd: "#F59E0B", // amber
  mean_reversion: "#A855F7", // purple
  manual: "#0EA5E9", // sky 浅蓝（主题色）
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

  // 把多 series 合并成 wide-format CSV（date, acct1, acct2, ...）
  const csvRows: CsvRow[] = _seriesToWideRows(series);
  const today = new Date().toISOString().slice(0, 10);

  return (
    <div className="flex flex-col gap-2">
      <div className="flex justify-end">
        <ExportCsvButton
          rows={csvRows}
          filename={`multi_account_equity_${today}`}
          label="导出净值 CSV"
        />
      </div>
      <MultiEquityChart series={series} height={height} legendStateKey="dashboard" />
    </div>
  );
}


/**
 * 把 N 条 series 合并成宽表：每行一个 date，每条 series 一列.
 *
 * 用 union 的所有 dates 作为索引；某 series 在某 date 没数据则空字符串.
 */
function _seriesToWideRows(series: EquitySeries[]): CsvRow[] {
  const allDates = new Set<string>();
  const byName: Record<string, Map<string, number>> = {};
  for (const s of series) {
    byName[s.name] = new Map();
    for (const p of s.points) {
      allDates.add(p.date);
      byName[s.name].set(p.date, p.value);
    }
  }
  const sortedDates = Array.from(allDates).sort();
  const rows: CsvRow[] = [];
  for (const d of sortedDates) {
    const row: CsvRow = { date: d };
    for (const s of series) {
      const v = byName[s.name].get(d);
      row[s.name] = v != null ? v.toFixed(2) : "";
    }
    rows.push(row);
  }
  return rows;
}
