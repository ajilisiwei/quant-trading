"use client";

import { useQuery } from "@tanstack/react-query";
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "@/lib/api";
import type {
  SectorHistoryResponse,
  SectorKind,
  SectorWindow,
} from "@/lib/types";
import {
  EmptyState,
  ErrorBanner,
  SectionSkeleton,
} from "@/components/domain/States";

interface Props {
  name: string;
  kind: SectorKind;
  window: SectorWindow;
  days?: number;
}

/**
 * 单板块快照历史折线 —— 资金净流入(亿) 趋势.
 *
 * 数据源 ``GET /api/market/sectors/{name}/history``，要求快照库有这板块
 * 至少 2 个不同 ``snapshot_date``；没数据时给提示去跑 cron 脚本。
 */
export function SectorHistoryChart({ name, kind, window, days = 30 }: Props) {
  const q = useQuery({
    queryKey: ["sectors", "history", name, kind, window, days],
    queryFn: () =>
      api<SectorHistoryResponse>(
        `/api/market/sectors/${encodeURIComponent(name)}/history?kind=${kind}&window=${window}&days=${days}`,
      ),
    staleTime: 60_000,
  });

  if (q.isLoading) return <SectionSkeleton height={140} />;
  if (q.error) return <ErrorBanner error={q.error as Error} />;
  if (!q.data || q.data.items.length === 0) {
    return (
      <EmptyState
        title={`「${name}」暂无历史快照`}
        description={
          "可手动跑一次： python -m scripts.sector_flow_snapshot；" +
          "或在收盘后等 cron 自动入库"
        }
      />
    );
  }
  if (q.data.items.length === 1) {
    const it = q.data.items[0];
    return (
      <div className="mono text-[11.5px] text-ink-tertiary px-2">
        仅有 1 个快照点（{it.snapshot_date}），需多于 1 天数据才能画趋势线。
      </div>
    );
  }

  const data = q.data.items.map((it) => ({
    date: it.snapshot_date,
    net_inflow_yi: it.net_inflow_yi ?? 0,
    rank: it.rank ?? null,
    leader: it.leader_inflow_stock ?? "",
  }));

  return (
    <div className="space-y-2">
      <div className="mono text-[11px] text-ink-secondary">
        {name} · 净流入(亿) 趋势 · {q.data.items.length} 个快照
      </div>
      <div className="h-[180px]">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 4 }}>
            <CartesianGrid stroke="rgba(255,255,255,0.04)" />
            <XAxis
              dataKey="date"
              tick={{ fontSize: 10, fill: "var(--ink-tertiary, #888)" }}
              tickFormatter={(d: string) => d.slice(5)}
              stroke="rgba(255,255,255,0.1)"
            />
            <YAxis
              tick={{ fontSize: 10, fill: "var(--ink-tertiary, #888)" }}
              tickFormatter={(v: number) => v.toFixed(1)}
              stroke="rgba(255,255,255,0.1)"
              width={40}
            />
            <ReferenceLine y={0} stroke="rgba(255,255,255,0.15)" />
            <Tooltip
              contentStyle={{
                background: "#1a1a1a",
                border: "1px solid #333",
                fontSize: 11,
              }}
              labelStyle={{ color: "#aaa" }}
              formatter={(v) => [
                `${(typeof v === "number" ? v : Number(v)).toFixed(2)} 亿`,
                "净流入",
              ]}
            />
            <Line
              type="monotone"
              dataKey="net_inflow_yi"
              stroke="hsl(var(--accent, 200 70% 55%))"
              strokeWidth={1.8}
              dot={{ r: 2 }}
              isAnimationActive={false}
            />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}
