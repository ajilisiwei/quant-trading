"use client";

import { useMemo, useState } from "react";
import {
  Area,
  ComposedChart,
  CartesianGrid,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { formatAmount, formatPercent, formatTimestamp } from "@/lib/format";
import { cn } from "@/lib/cn";

export interface EquityPoint {
  date: string;          // YYYY-MM-DD
  portfolio_value: number;
  /** 可选：账户快照场景才有；回测复用时缺省 */
  cash?: number;
  positions_value?: number;
}

/** 区间预设；MAX = 全部数据 */
type RangeKey = "7D" | "1M" | "3M" | "6M" | "1Y" | "MAX";
const RANGE_DAYS: Record<RangeKey, number | null> = {
  "7D": 7,
  "1M": 30,
  "3M": 90,
  "6M": 180,
  "1Y": 365,
  MAX: null,
};
const RANGE_ORDER: RangeKey[] = ["7D", "1M", "3M", "6M", "1Y", "MAX"];

interface Props {
  data: EquityPoint[];
  /** 计价币（用于 tooltip / Y 轴格式化），默认 RMB */
  currency?: string;
  /** 初始资金；展示为水平虚线基准 */
  baseline?: number;
  height?: number;
  /** 显示顶部区间 chip + 指标 strip（默认开） */
  showStats?: boolean;
  /** 默认区间，默认 1M（不足则降级到 MAX） */
  defaultRange?: RangeKey;
  /** 基准曲线 buy-and-hold（同区间持有不动）—— 提供时叠加显示 */
  baselineEquity?: EquityPoint[];
  baselineLabel?: string;
  /** 大盘指数基准（如沪深 300）—— 提供时叠加第二条对比曲线 */
  indexEquity?: EquityPoint[];
  indexLabel?: string;
}

export function EquityChart({
  data,
  currency = "RMB",
  baseline,
  height = 240,
  showStats = true,
  defaultRange = "1M",
  baselineEquity,
  baselineLabel = "买入并持有",
  indexEquity,
  indexLabel = "沪深300",
}: Props) {
  const [range, setRange] = useState<RangeKey>(defaultRange);

  if (data.length === 0) {
    return (
      <div
        className="flex items-center justify-center bg-surface border border-line-subtle"
        style={{ height }}
      >
        <span className="mono text-[11px] text-ink-tertiary">
          没有快照数据 · 请先 take_snapshot
        </span>
      </div>
    );
  }

  // 升序：日期早 → 晚
  const sorted = useMemo(
    () => [...data].sort((a, b) => a.date.localeCompare(b.date)),
    [data],
  );
  const sortedBaseline = useMemo(
    () =>
      baselineEquity
        ? [...baselineEquity].sort((a, b) => a.date.localeCompare(b.date))
        : null,
    [baselineEquity],
  );
  const sortedIndex = useMemo(
    () =>
      indexEquity
        ? [...indexEquity].sort((a, b) => a.date.localeCompare(b.date))
        : null,
    [indexEquity],
  );

  // 区间过滤
  const filtered = useMemo(() => {
    const days = RANGE_DAYS[range];
    if (days === null) return sorted;
    return sorted.slice(-days);
  }, [sorted, range]);

  // 把 baseline + index 按日期 join 到 filtered 上
  const merged = useMemo(() => {
    const baselineMap = new Map<string, number>();
    if (sortedBaseline) {
      for (const b of sortedBaseline) baselineMap.set(b.date, b.portfolio_value);
    }
    const indexMap = new Map<string, number>();
    if (sortedIndex) {
      for (const b of sortedIndex) indexMap.set(b.date, b.portfolio_value);
    }
    return filtered.map((p) => ({
      ...p,
      baseline_value: baselineMap.get(p.date),
      index_value: indexMap.get(p.date),
    }));
  }, [filtered, sortedBaseline, sortedIndex]);

  // 区间统计
  const stats = useMemo(() => computeStats(filtered), [filtered]);
  const baselineStats = useMemo(() => {
    if (!sortedBaseline || sortedBaseline.length === 0) return null;
    const dates = new Set(filtered.map((p) => p.date));
    const sliced = sortedBaseline.filter((p) => dates.has(p.date));
    if (sliced.length < 2) return null;
    return computeStats(sliced);
  }, [filtered, sortedBaseline]);
  const indexStats = useMemo(() => {
    if (!sortedIndex || sortedIndex.length === 0) return null;
    const dates = new Set(filtered.map((p) => p.date));
    const sliced = sortedIndex.filter((p) => dates.has(p.date));
    if (sliced.length < 2) return null;
    return computeStats(sliced);
  }, [filtered, sortedIndex]);

  const values = merged.flatMap((d) => {
    const arr = [d.portfolio_value];
    if (d.baseline_value !== undefined) arr.push(d.baseline_value);
    if (d.index_value !== undefined) arr.push(d.index_value);
    return arr;
  });
  const yMin = Math.min(...values, baseline ?? Infinity);
  const yMax = Math.max(...values, baseline ?? -Infinity);
  const padding = (yMax - yMin) * 0.1 || yMax * 0.001;

  return (
    <div className="space-y-3">
      {showStats && (
        <div className="flex items-end justify-between gap-3 flex-wrap">
          <div className="flex items-center gap-3 sm:gap-4 flex-wrap">
            <StatCol
              label="区间收益"
              value={formatPercent(stats.totalReturn)}
              tone={
                stats.totalReturn > 0
                  ? "up"
                  : stats.totalReturn < 0
                    ? "down"
                    : undefined
              }
            />
            <Divider />
            <StatCol
              label="最大回撤"
              value={formatPercent(stats.maxDrawdown, { sign: false })}
              tone="down"
            />
            <Divider />
            <StatCol
              label="夏普 (年化)"
              value={
                filtered.length < 30
                  ? "样本不足"
                  : Number.isFinite(stats.sharpe)
                    ? stats.sharpe.toFixed(2)
                    : "—"
              }
              tone={filtered.length < 30 ? undefined : undefined}
            />
            <Divider />
            <StatCol
              label="波动"
              value={
                filtered.length < 30
                  ? "样本不足"
                  : formatPercent(stats.volatility, { sign: false })
              }
            />
            {baselineStats && (
              <>
                <Divider />
                <StatCol
                  label={`vs ${baselineLabel}`}
                  value={formatPercent(
                    stats.totalReturn - baselineStats.totalReturn,
                  )}
                  tone={
                    stats.totalReturn > baselineStats.totalReturn
                      ? "up"
                      : stats.totalReturn < baselineStats.totalReturn
                        ? "down"
                        : undefined
                  }
                />
              </>
            )}
            {indexStats && (
              <>
                <Divider />
                <StatCol
                  label={`vs ${indexLabel}`}
                  value={formatPercent(
                    stats.totalReturn - indexStats.totalReturn,
                  )}
                  tone={
                    stats.totalReturn > indexStats.totalReturn
                      ? "up"
                      : stats.totalReturn < indexStats.totalReturn
                        ? "down"
                        : undefined
                  }
                />
              </>
            )}
          </div>
          <RangeChips active={range} onChange={setRange} disabledKeys={
            // 数据不足时禁用过短区间
            sorted.length < 7 ? ["7D"] : []
          } />
        </div>
      )}

    <ResponsiveContainer width="100%" height={height}>
      <ComposedChart
        data={merged}
        margin={{ top: 10, right: 12, left: 12, bottom: 0 }}
      >
        <defs>
          <linearGradient id="equityFill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#10B981" stopOpacity={0.22} />
            <stop offset="100%" stopColor="#10B981" stopOpacity={0} />
          </linearGradient>
        </defs>

        <CartesianGrid stroke="#1A1D21" strokeDasharray="0" vertical={false} />

        <XAxis
          dataKey="date"
          tick={{
            fontFamily: "Geist Mono, monospace",
            fontSize: 10,
            fill: "#6B7280",
          }}
          tickFormatter={(d: string) => d.slice(5)}
          stroke="#1A1D21"
          tickLine={false}
          minTickGap={36}
        />
        <YAxis
          domain={[yMin - padding, yMax + padding]}
          tick={{
            fontFamily: "Geist Mono, monospace",
            fontSize: 10,
            fill: "#6B7280",
          }}
          tickFormatter={(v: number) =>
            v >= 1_000_000 ? `${(v / 1_000_000).toFixed(2)}M` : `${(v / 1000).toFixed(0)}K`
          }
          stroke="#1A1D21"
          tickLine={false}
          axisLine={false}
          width={48}
        />

        {baseline !== undefined && (
          <ReferenceLine
            y={baseline}
            stroke="#3A3F47"
            strokeDasharray="3 4"
            label={{
              value: `基准 ${formatAmount(baseline, currency)}`,
              fill: "#6B7280",
              fontSize: 9,
              fontFamily: "Geist Mono, monospace",
              position: "insideBottomLeft",
            }}
          />
        )}

        <Tooltip
          cursor={{ stroke: "#3A3F47", strokeWidth: 0.6 }}
          content={(props: unknown) => (
            <CustomTooltip
              {...(props as TooltipShape)}
              currency={currency}
            />
          )}
        />

        <Area
          type="monotone"
          dataKey="portfolio_value"
          stroke="#10B981"
          strokeWidth={1.5}
          fill="url(#equityFill)"
          dot={false}
          activeDot={{ r: 3, stroke: "#10B981", strokeWidth: 1.5, fill: "#08090A" }}
        />
        {sortedBaseline && sortedBaseline.length > 0 && (
          <Line
            type="monotone"
            dataKey="baseline_value"
            stroke="#9CA3AF"
            strokeWidth={1.25}
            strokeDasharray="4 3"
            dot={false}
            activeDot={{
              r: 3,
              stroke: "#9CA3AF",
              strokeWidth: 1.25,
              fill: "#08090A",
            }}
            name={baselineLabel}
            connectNulls
          />
        )}
        {sortedIndex && sortedIndex.length > 0 && (
          <Line
            type="monotone"
            dataKey="index_value"
            stroke="#F59E0B"
            strokeWidth={1.25}
            strokeDasharray="2 3"
            dot={false}
            activeDot={{
              r: 3,
              stroke: "#F59E0B",
              strokeWidth: 1.25,
              fill: "#08090A",
            }}
            name={indexLabel}
            connectNulls
          />
        )}
      </ComposedChart>
    </ResponsiveContainer>
    </div>
  );
}

// ─────────────────────────────────────────────────────────── //
// 区间统计
// ─────────────────────────────────────────────────────────── //
interface RangeStats {
  totalReturn: number; // %
  maxDrawdown: number; // %
  sharpe: number;       // 年化
  volatility: number;   // %（年化）
}

function computeStats(points: EquityPoint[]): RangeStats {
  if (points.length < 2) {
    return { totalReturn: 0, maxDrawdown: 0, sharpe: NaN, volatility: 0 };
  }
  const first = points[0].portfolio_value;
  const last = points[points.length - 1].portfolio_value;
  const totalReturn = first > 0 ? ((last - first) / first) * 100 : 0;

  // 日收益序列
  const rets: number[] = [];
  for (let i = 1; i < points.length; i++) {
    const prev = points[i - 1].portfolio_value;
    const cur = points[i].portfolio_value;
    if (prev > 0) rets.push((cur - prev) / prev);
  }
  const mean = rets.reduce((a, b) => a + b, 0) / Math.max(rets.length, 1);
  const variance =
    rets.reduce((a, b) => a + (b - mean) ** 2, 0) / Math.max(rets.length, 1);
  const stdev = Math.sqrt(variance);
  // 年化 (252 个交易日)
  const annStdev = stdev * Math.sqrt(252);
  const annMean = mean * 252;
  // 简化夏普：rf=0
  const sharpe = annStdev > 0 ? annMean / annStdev : NaN;

  // 最大回撤
  let peak = points[0].portfolio_value;
  let maxDD = 0;
  for (const p of points) {
    if (p.portfolio_value > peak) peak = p.portfolio_value;
    const dd = peak > 0 ? ((p.portfolio_value - peak) / peak) * 100 : 0;
    if (dd < maxDD) maxDD = dd;
  }

  return {
    totalReturn,
    maxDrawdown: maxDD,
    sharpe,
    volatility: annStdev * 100,
  };
}

function StatCol({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone?: "up" | "down";
}) {
  return (
    <div>
      <div className="label-caps mb-1">{label}</div>
      <div
        className={cn(
          "mono num-tight text-[16px] sm:text-[18px] leading-none",
          tone === "up" && "text-up",
          tone === "down" && "text-down",
          !tone && "text-ink-secondary",
        )}
      >
        {value}
      </div>
    </div>
  );
}

function Divider() {
  return <div className="h-7 w-px bg-line-subtle" />;
}

function RangeChips({
  active,
  onChange,
  disabledKeys,
}: {
  active: RangeKey;
  onChange: (k: RangeKey) => void;
  disabledKeys?: RangeKey[];
}) {
  const disabled = new Set(disabledKeys ?? []);
  return (
    <div className="flex border border-line-subtle">
      {RANGE_ORDER.map((k) => {
        const isActive = k === active;
        const isDisabled = disabled.has(k);
        return (
          <button
            key={k}
            type="button"
            disabled={isDisabled}
            onClick={() => onChange(k)}
            className={cn(
              "h-6 px-2 mono text-[10.5px] tracking-wider border-r border-line-subtle last:border-r-0",
              isActive
                ? "bg-accent/[0.10] text-accent"
                : "text-ink-tertiary hover:text-ink-secondary hover:bg-elevated/40",
              isDisabled && "opacity-40 cursor-not-allowed hover:text-ink-tertiary hover:bg-transparent",
            )}
          >
            {k}
          </button>
        );
      })}
    </div>
  );
}

interface TooltipShape {
  active?: boolean;
  payload?: Array<{ payload: EquityPoint }>;
  label?: string;
}

function CustomTooltip({
  active,
  payload,
  label,
  currency,
}: TooltipShape & { currency: string }) {
  if (!active || !payload?.length) return null;
  const point = payload[0].payload;
  return (
    <div className="bg-elevated border border-line px-3 py-2 mono text-[10.5px] leading-relaxed">
      <div className="flex items-center justify-between gap-3 text-ink-tertiary">
        <span>{label}</span>
        <span className="text-ink-primary">
          {formatAmount(point.portfolio_value, currency)}
        </span>
      </div>
      {(point.cash !== undefined || point.positions_value !== undefined) && (
        <div className="text-ink-tertiary mt-1">
          {point.cash !== undefined && (
            <>cash {formatAmount(point.cash, currency, { precision: 0 })}</>
          )}
          {point.cash !== undefined && point.positions_value !== undefined && " · "}
          {point.positions_value !== undefined && (
            <>pos {formatAmount(point.positions_value, currency, { precision: 0 })}</>
          )}
        </div>
      )}
      <div className="text-ink-muted text-[9.5px] mt-0.5">
        {formatTimestamp(`${point.date}T15:00:00`).slice(0, 10)}
      </div>
    </div>
  );
}
