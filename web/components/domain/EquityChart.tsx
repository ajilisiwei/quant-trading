"use client";

import {
  Area,
  AreaChart,
  CartesianGrid,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { formatAmount, formatTimestamp } from "@/lib/format";

export interface EquityPoint {
  date: string;          // YYYY-MM-DD
  portfolio_value: number;
  /** 可选：账户快照场景才有；回测复用时缺省 */
  cash?: number;
  positions_value?: number;
}

interface Props {
  data: EquityPoint[];
  /** 计价币（用于 tooltip / Y 轴格式化），默认 RMB */
  currency?: string;
  /** 初始资金；展示为水平虚线基准 */
  baseline?: number;
  height?: number;
}

export function EquityChart({
  data,
  currency = "RMB",
  baseline,
  height = 240,
}: Props) {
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
  const sorted = [...data].sort((a, b) => a.date.localeCompare(b.date));

  const values = sorted.map((d) => d.portfolio_value);
  const yMin = Math.min(...values, baseline ?? Infinity);
  const yMax = Math.max(...values, baseline ?? -Infinity);
  const padding = (yMax - yMin) * 0.1 || yMax * 0.001;

  return (
    <ResponsiveContainer width="100%" height={height}>
      <AreaChart
        data={sorted}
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
      </AreaChart>
    </ResponsiveContainer>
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
