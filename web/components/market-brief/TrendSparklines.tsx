"use client";

import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { Line, LineChart, ResponsiveContainer, Tooltip } from "recharts";
import { api } from "@/lib/api";
import { changeColor } from "@/lib/format";
import { cn } from "@/lib/cn";
import { Frame } from "@/components/domain/Frame";
import type { MarketBriefSnapshot } from "@/lib/types";

// Phase B M6 — 近 N 日 KPI 趋势 sparkline 三联卡。
// 数据来自 GET /api/market-brief/recent?days=7（slim snapshot 列表）。

interface RecentResponse {
  days: number;
  count: number;
  items: MarketBriefSnapshot[];
}

interface TrendPoint {
  date: string;        // YYYY-MM-DD
  value: number;
}

type ColorTone = "up" | "down" | "neutral";

interface SparkCardProps {
  title: string;
  unit?: string;
  data: TrendPoint[];
  tone?: ColorTone;
  precision?: number;
}

function deltaColorClass(delta: number, tone: ColorTone): string {
  if (delta === 0) return "text-ink-secondary";
  if (tone === "neutral") return changeColor(delta);
  return delta > 0 ? "text-up" : "text-down";
}

function strokeColor(tone: ColorTone, delta: number): string {
  if (tone === "neutral") {
    if (delta > 0) return "var(--color-up)";
    if (delta < 0) return "var(--color-down)";
    return "var(--color-ink-tertiary)";
  }
  return delta >= 0 ? "var(--color-up)" : "var(--color-down)";
}

function fmtValue(v: number, precision: number): string {
  if (!Number.isFinite(v)) return "—";
  const abs = Math.abs(v);
  if (abs >= 100 && precision > 0) return v.toFixed(Math.max(0, precision - 1));
  return v.toFixed(precision);
}

function SparkCard({
  title,
  unit,
  data,
  tone = "neutral",
  precision = 2,
}: SparkCardProps) {
  const last = data.length > 0 ? data[data.length - 1].value : null;
  const first = data.length > 0 ? data[0].value : null;
  const delta = last !== null && first !== null ? last - first : 0;
  const deltaPct =
    last !== null && first !== null && first !== 0 ? (delta / Math.abs(first)) * 100 : 0;

  const stroke = strokeColor(tone, delta);
  const dColor = deltaColorClass(delta, tone);
  const sign = delta > 0 ? "+" : "";

  return (
    <Frame
      title={title}
      meta={data.length > 0 ? `${data.length} 日` : ""}
      className="min-w-0"
    >
      <div className="px-3 pb-3">
        <div className="flex items-end justify-between gap-2 mb-2">
          <div className="mono text-[18px] font-medium text-ink-primary tabular-nums">
            {last !== null ? fmtValue(last, precision) : "—"}
            {unit && (
              <span className="ml-1 text-[11px] text-ink-tertiary font-normal">{unit}</span>
            )}
          </div>
          <div
            className={cn(
              "mono text-[11px] tabular-nums whitespace-nowrap",
              dColor,
            )}
          >
            {data.length > 1 ? `${sign}${fmtValue(delta, precision)} (${sign}${deltaPct.toFixed(1)}%)` : ""}
          </div>
        </div>

        <div className="h-[56px] -mx-1">
          {data.length > 1 ? (
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data} margin={{ top: 4, right: 4, bottom: 4, left: 4 }}>
                <Tooltip
                  cursor={{ stroke: "var(--color-ink-muted)", strokeWidth: 1 }}
                  contentStyle={{
                    background: "var(--color-base)",
                    border: "1px solid var(--color-stroke)",
                    fontSize: "11px",
                    fontFamily: "var(--font-mono)",
                    padding: "4px 8px",
                  }}
                  labelStyle={{ color: "var(--color-ink-tertiary)" }}
                  formatter={(value) => [
                    fmtValue(typeof value === "number" ? value : Number(value) || 0, precision),
                    title,
                  ]}
                />
                <Line
                  type="monotone"
                  dataKey="value"
                  stroke={stroke}
                  strokeWidth={1.5}
                  dot={false}
                  activeDot={{ r: 3, strokeWidth: 0, fill: stroke }}
                  isAnimationActive={false}
                />
              </LineChart>
            </ResponsiveContainer>
          ) : (
            <div className="h-full flex items-center justify-center mono text-[10px] text-ink-tertiary">
              数据不足
            </div>
          )}
        </div>
      </div>
    </Frame>
  );
}

export function TrendSparklines({ days = 7 }: { days?: number }) {
  const { data, isLoading, error } = useQuery({
    queryKey: ["market-brief-recent", days],
    queryFn: () => api<RecentResponse>(`/api/market-brief/recent?days=${days}`),
    refetchInterval: 5 * 60_000,
    staleTime: 60_000,
  });

  const series = useMemo(() => {
    const items = data?.items ?? [];
    return {
      sentiment: items.map((s) => ({
        date: s.date,
        value: s.sentiment?.score ?? 0,
      })),
      north: items.map((s) => ({
        date: s.date,
        value: s.north_flow?.today_net_inflow_yi ?? 0,
      })),
      zt: items.map((s) => ({
        date: s.date,
        value: s.market_breadth?.zt_count ?? 0,
      })),
    };
  }, [data]);

  if (isLoading && !data) {
    return (
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        {[0, 1, 2].map((i) => (
          <div
            key={i}
            className="frame h-[120px] animate-pulse opacity-60"
            aria-hidden
          />
        ))}
      </div>
    );
  }

  if (error || !data || data.count === 0) {
    return (
      <div className="px-3 py-2 mono text-[11px] text-ink-tertiary border border-stroke">
        近 {days} 日趋势数据暂无（已生成的 snapshot 数 = {data?.count ?? 0}）
      </div>
    );
  }

  return (
    <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
      <SparkCard
        title="情绪指数"
        data={series.sentiment}
        tone="up"
        precision={0}
      />
      <SparkCard
        title="北向资金"
        unit="亿"
        data={series.north}
        tone="neutral"
        precision={2}
      />
      <SparkCard
        title="涨停数"
        data={series.zt}
        tone="up"
        precision={0}
      />
    </div>
  );
}
