"use client";

import { useEffect, useMemo, useState } from "react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { cn } from "@/lib/cn";

export interface SeriesPoint {
  date: string;
  value: number;
}

export interface EquitySeries {
  name: string;
  points: SeriesPoint[];
  color: string;
  /** 虚线样式（基准账户用） */
  dashed?: boolean;
  /** 是否归一化到 100 = 起始净值（默认 false，按原始值展示） */
  normalized?: boolean;
}

interface Props {
  series: EquitySeries[];
  height?: number;
  /** Y 轴 tick 格式化；缺省按 K/M 缩写 */
  yAxisFormat?: (v: number) => string;
  /**
   * 图例可见性记忆 key —— 设了之后，用户切换显示 / 隐藏会写到 localStorage。
   * 缺省时图例可见但状态不持久化（重渲染会重置）。
   */
  legendStateKey?: string;
}

/**
 * 多账户净值叠加曲线 —— 每条 series 一条线，支持虚线 / 自定义色 / 归一化.
 *
 * 与 ``EquityChart`` 的区别：
 * - 不带区间 chip / stats strip（多账户场景下区间统一外部控制）
 * - 不画填充面积（叠加场景下面积会互相遮挡）
 * - 多条线在 join 时会用日期对齐（缺失点 connectNulls）
 */
export function MultiEquityChart({
  series,
  height = 280,
  yAxisFormat,
  legendStateKey,
}: Props) {
  // 隐藏的 series 名称集合 —— 持久化到 localStorage（按 legendStateKey 命名空间）
  const [hidden, setHidden] = useState<Set<string>>(() => {
    if (typeof window === "undefined" || !legendStateKey) return new Set();
    try {
      const raw = window.localStorage.getItem(`qt:chart-hidden:${legendStateKey}`);
      if (!raw) return new Set();
      return new Set(JSON.parse(raw) as string[]);
    } catch {
      return new Set();
    }
  });

  // 状态变化时写回（仅有 key 时）
  useEffect(() => {
    if (typeof window === "undefined" || !legendStateKey) return;
    try {
      window.localStorage.setItem(
        `qt:chart-hidden:${legendStateKey}`,
        JSON.stringify(Array.from(hidden)),
      );
    } catch {
      /* 配额满 / 隐私模式 — 忽略 */
    }
  }, [hidden, legendStateKey]);

  const toggleHidden = (name: string) => {
    setHidden((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  };

  // 显示中的 series（计算 Y 轴范围 + 渲染线）
  const visibleSeries = useMemo(
    () => series.filter((s) => !hidden.has(s.name)),
    [series, hidden],
  );

  // 合并所有日期为唯一时间轴
  const merged = useMemo(() => {
    const dates = new Set<string>();
    for (const s of series) {
      for (const p of s.points) dates.add(p.date);
    }
    const sortedDates = [...dates].sort();
    return sortedDates.map((date) => {
      const row: Record<string, number | string | null> = { date };
      for (const s of series) {
        const found = s.points.find((p) => p.date === date);
        row[s.name] = found ? toValue(found.value, s) : null;
      }
      return row;
    });
  }, [series]);

  const allValues = merged.flatMap((row) =>
    visibleSeries
      .map((s) => row[s.name])
      .filter((v): v is number => typeof v === "number"),
  );
  const yMin = allValues.length ? Math.min(...allValues) : 0;
  const yMax = allValues.length ? Math.max(...allValues) : 1;
  const padding = (yMax - yMin) * 0.1 || yMax * 0.001;

  const formatter =
    yAxisFormat ??
    ((v: number) =>
      v >= 1_000_000
        ? `${(v / 1_000_000).toFixed(2)}M`
        : v >= 1000
          ? `${(v / 1000).toFixed(0)}K`
          : v.toFixed(0));

  return (
    <div className="flex flex-col gap-2">
      {/* 自定义图例 —— 点击切换显示 / 隐藏 */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 mono text-[10.5px] tracking-wide">
        {series.map((s) => {
          const isHidden = hidden.has(s.name);
          return (
            <button
              key={s.name}
              type="button"
              onClick={() => toggleHidden(s.name)}
              title={isHidden ? `显示 ${s.name}` : `隐藏 ${s.name}`}
              className={cn(
                "inline-flex items-center gap-1.5 transition-opacity",
                isHidden ? "opacity-40 line-through" : "opacity-100",
              )}
            >
              <span
                className="inline-block w-3 h-[2px]"
                style={{
                  background: s.color,
                  borderTop: s.dashed ? `1px dashed ${s.color}` : undefined,
                }}
              />
              <span className="text-ink-secondary">{s.name}</span>
            </button>
          );
        })}
        {hidden.size > 0 && (
          <button
            type="button"
            onClick={() => setHidden(new Set())}
            className="ml-auto text-ink-tertiary hover:text-ink-secondary"
          >
            全部显示 ↺
          </button>
        )}
      </div>

      <ResponsiveContainer width="100%" height={height}>
      <LineChart
        data={merged}
        margin={{ top: 10, right: 12, left: 12, bottom: 0 }}
      >
        <CartesianGrid stroke="#1A1D21" strokeDasharray="0" vertical={false} />
        <XAxis
          dataKey="date"
          tick={{
            fontFamily: "Geist Mono, monospace",
            fontSize: 10,
            fill: "#6B7280",
          }}
          tickFormatter={(d: string) => (typeof d === "string" ? d.slice(5) : "")}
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
          tickFormatter={formatter}
          stroke="#1A1D21"
          tickLine={false}
          axisLine={false}
          width={56}
        />
        <Tooltip
          cursor={{ stroke: "#3A3F47", strokeWidth: 0.6 }}
          content={(props: unknown) => (
            <CustomTooltip
              {...(props as TooltipShape)}
              series={series}
              formatter={formatter}
            />
          )}
        />
        {visibleSeries.map((s) => (
          <Line
            key={s.name}
            type="monotone"
            dataKey={s.name}
            stroke={s.color}
            strokeWidth={1.4}
            strokeDasharray={s.dashed ? "4 3" : undefined}
            dot={false}
            activeDot={{ r: 3, stroke: s.color, strokeWidth: 1.4, fill: "#08090A" }}
            connectNulls
            name={s.name}
            isAnimationActive={false}
          />
        ))}
      </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

function toValue(raw: number, s: EquitySeries): number {
  if (!s.normalized) return raw;
  const first = s.points[0]?.value ?? raw;
  if (!first || !Number.isFinite(first)) return raw;
  return (raw / first) * 100;
}

interface TooltipShape {
  active?: boolean;
  payload?: Array<{ name: string; value: number; color: string }>;
  label?: string;
}

function CustomTooltip({
  active,
  payload,
  label,
  series,
  formatter,
}: TooltipShape & {
  series: EquitySeries[];
  formatter: (v: number) => string;
}) {
  if (!active || !payload?.length) return null;
  return (
    <div className="bg-elevated border border-line px-3 py-2 mono text-[10.5px] leading-relaxed min-w-[140px]">
      <div className="text-ink-tertiary mb-1">{label}</div>
      {payload.map((p) => {
        const s = series.find((x) => x.name === p.name);
        return (
          <div
            key={p.name}
            className="flex items-center justify-between gap-3"
          >
            <span className="flex items-center gap-1.5">
              <span
                className="inline-block"
                style={{
                  width: 8,
                  height: 2,
                  background: p.color,
                  borderTop: s?.dashed ? `2px dashed ${p.color}` : undefined,
                }}
              />
              <span className="text-ink-secondary">{p.name}</span>
            </span>
            <span className="text-ink-primary">{formatter(p.value)}</span>
          </div>
        );
      })}
    </div>
  );
}
