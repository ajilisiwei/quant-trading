"use client";

import { useMemo, useState } from "react";
import type { DailyKLine } from "@/lib/types";
import { cn } from "@/lib/cn";

interface Props {
  rows: DailyKLine[];
  /** 显示最近 N 根，默认 90 */
  tail?: number;
  /** 整体高度（含 K 线 + volume 副图） */
  height?: number;
  className?: string;
  /** 在指定日期画一根竖线 marker（如标注信号触发日 / 成交日） */
  highlightDate?: string | null;
  /** highlight marker 的标签文字（出现在 marker 顶部） */
  highlightLabel?: string;
  /**
   * X 轴日期格式：
   * - ``"date"`` (默认)：``r.date`` 视为 ``YYYY-MM-DD``，原样显示
   * - ``"datetime"``：``r.date`` 视为 ISO datetime（如 ``2026-04-30T14:00:00``），
   *   X 轴显示 ``MM-DD HH:mm`` 短格式 / tooltip 同上
   */
  xAxisFormat?: "date" | "datetime";
}

function formatTick(d: string, fmt: "date" | "datetime"): string {
  if (fmt === "datetime") {
    // "2026-04-30T14:00:00" -> "04-30 14:00"
    const [date, time] = d.split("T");
    if (!date || !time) return d;
    return `${date.slice(5)} ${time.slice(0, 5)}`;
  }
  return d;
}

/**
 * 轻量 SVG K 线图：阴阳实体 + 上下影线 + 成交量副图。
 *
 * - 不引第三方图表库（Recharts/visx），保持 ~300 行可控。
 * - hover 高亮单根 + tooltip。
 * - 适合 60-200 根日 K（>200 视觉密度过高）。
 */
export function CandleChart({
  rows,
  tail = 90,
  height = 320,
  className,
  highlightDate,
  highlightLabel,
  xAxisFormat = "date",
}: Props) {
  // 取数据窗口：默认尾部 tail 根；highlight 时改为以 highlight 为中心 ±45 根
  // —— 防止 highlight 在很久以前时整张图变成长史窗、密度过高
  const data = useMemo(() => {
    if (highlightDate) {
      const idx = rows.findIndex((r) => r.date === highlightDate);
      if (idx >= 0) {
        const before = 45;
        const after = 45;
        const start = Math.max(0, idx - before);
        const end = Math.min(rows.length, idx + after + 1);
        return rows.slice(start, end);
      }
    }
    return rows.slice(-tail);
  }, [rows, tail, highlightDate]);
  const [hover, setHover] = useState<number | null>(null);
  // 在 data 内查 highlight 的索引
  const highlightIdx = useMemo(() => {
    if (!highlightDate) return -1;
    return data.findIndex((r) => r.date === highlightDate);
  }, [data, highlightDate]);

  if (data.length === 0) {
    return (
      <div
        className={cn(
          "flex items-center justify-center text-[12px] text-ink-tertiary border border-line-subtle bg-surface",
          className,
        )}
        style={{ height }}
      >
        无数据
      </div>
    );
  }

  // 价格 / 量值范围
  const high = Math.max(...data.map((r) => r.high));
  const low = Math.min(...data.map((r) => r.low));
  const padPct = 0.04;
  const pHigh = high + (high - low) * padPct;
  const pLow = Math.max(0, low - (high - low) * padPct);
  const pRange = pHigh - pLow || 1;
  const vMax = Math.max(...data.map((r) => r.volume)) || 1;

  // 布局 (viewBox)
  const W = 1000;
  const H = height;
  const padL = 48;
  const padR = 12;
  const padT = 8;
  const volH = Math.round(H * 0.22);
  const gap = 6;
  const priceH = H - volH - gap - padT - 16; // 16 留给底部日期
  const usableW = W - padL - padR;
  const candleW = Math.max(2, (usableW / data.length) * 0.7);
  const stepX = usableW / data.length;

  const yPrice = (p: number) =>
    padT + ((pHigh - p) / pRange) * priceH;
  const yVol = (v: number) =>
    padT + priceH + gap + (1 - v / vMax) * volH;

  // 价格轴 5 条参考线
  const yTicks = 5;
  const tickValues: number[] = [];
  for (let i = 0; i <= yTicks; i++) {
    tickValues.push(pLow + (pRange * i) / yTicks);
  }

  return (
    <div className={cn("relative", className)}>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        preserveAspectRatio="none"
        className="w-full select-none"
        style={{ height }}
      >
        {/* 网格 + 价格刻度 */}
        {tickValues.map((tv, i) => {
          const y = yPrice(tv);
          return (
            <g key={i}>
              <line
                x1={padL}
                x2={W - padR}
                y1={y}
                y2={y}
                stroke="#1A1D21"
                strokeDasharray="2 3"
                strokeWidth={1}
              />
              <text
                x={padL - 6}
                y={y + 3}
                fontSize={10}
                fill="#6B7280"
                textAnchor="end"
                fontFamily="Geist Mono, monospace"
              >
                {tv.toFixed(2)}
              </text>
            </g>
          );
        })}
        {/* volume 区域底分隔 */}
        <line
          x1={padL}
          x2={W - padR}
          y1={padT + priceH + gap}
          y2={padT + priceH + gap}
          stroke="#26292F"
          strokeWidth={0.5}
        />

        {/* candles + volume bars */}
        {data.map((r, i) => {
          const x = padL + stepX * i + (stepX - candleW) / 2;
          const cx = padL + stepX * i + stepX / 2;
          const up = r.close >= r.open;
          // A 股惯例：阳线红、阴线绿
          const color = up ? "#EF4444" : "#22C55E";
          const yO = yPrice(r.open);
          const yC = yPrice(r.close);
          const yH = yPrice(r.high);
          const yL = yPrice(r.low);
          const bodyTop = Math.min(yO, yC);
          const bodyH = Math.max(1, Math.abs(yC - yO));
          const isHover = hover === i;
          return (
            <g
              key={r.date}
              onMouseEnter={() => setHover(i)}
              onMouseLeave={() => setHover(null)}
            >
              {/* 透明热区，方便 hover */}
              <rect
                x={padL + stepX * i}
                y={padT}
                width={stepX}
                height={priceH + gap + volH}
                fill="transparent"
              />
              {/* 影线 */}
              <line
                x1={cx}
                x2={cx}
                y1={yH}
                y2={yL}
                stroke={color}
                strokeWidth={1}
              />
              {/* 实体 */}
              <rect
                x={x}
                y={bodyTop}
                width={candleW}
                height={bodyH}
                fill={color}
                opacity={isHover ? 1 : 0.92}
              />
              {/* volume bar */}
              <rect
                x={x}
                y={yVol(r.volume)}
                width={candleW}
                height={padT + priceH + gap + volH - yVol(r.volume)}
                fill={color}
                opacity={0.5}
              />
              {/* hover 竖线 */}
              {isHover && (
                <line
                  x1={cx}
                  x2={cx}
                  y1={padT}
                  y2={padT + priceH + gap + volH}
                  stroke="#3A3F47"
                  strokeWidth={0.6}
                  strokeDasharray="2 2"
                  pointerEvents="none"
                />
              )}
            </g>
          );
        })}

        {/* highlight marker — 信号 / 成交触发日 */}
        {highlightIdx >= 0 && (
          <g>
            <line
              x1={padL + highlightIdx * stepX + stepX / 2}
              x2={padL + highlightIdx * stepX + stepX / 2}
              y1={padT}
              y2={padT + priceH + gap + volH}
              stroke="#10B981"
              strokeWidth={1.25}
              strokeDasharray="4 3"
              opacity={0.85}
            />
            <text
              x={padL + highlightIdx * stepX + stepX / 2}
              y={padT + 10}
              fontSize={10}
              fill="#10B981"
              textAnchor="middle"
              fontFamily="Geist Mono, monospace"
              style={{ paintOrder: "stroke", stroke: "#08090A", strokeWidth: 3 }}
            >
              {highlightLabel ?? "▼"}
            </text>
            <text
              x={padL + highlightIdx * stepX + stepX / 2}
              y={H - 18}
              fontSize={9.5}
              fill="#10B981"
              textAnchor="middle"
              fontFamily="Geist Mono, monospace"
              style={{ paintOrder: "stroke", stroke: "#08090A", strokeWidth: 3 }}
            >
              {data[highlightIdx]
                ? formatTick(data[highlightIdx].date, xAxisFormat)
                : ""}
            </text>
          </g>
        )}

        {/* 起止日期标签 */}
        <text
          x={padL}
          y={H - 4}
          fontSize={10}
          fill="#6B7280"
          fontFamily="Geist Mono, monospace"
        >
          {data[0] ? formatTick(data[0].date, xAxisFormat) : ""}
        </text>
        <text
          x={W - padR}
          y={H - 4}
          fontSize={10}
          fill="#6B7280"
          textAnchor="end"
          fontFamily="Geist Mono, monospace"
        >
          {data[data.length - 1]
            ? formatTick(data[data.length - 1].date, xAxisFormat)
            : ""}
        </text>
      </svg>

      {/* tooltip */}
      {hover !== null && data[hover] && (
        <div className="pointer-events-none absolute top-2 right-2 bg-elevated border border-line-subtle px-2.5 py-1.5 mono text-[10.5px] leading-tight space-y-0.5 min-w-[160px]">
          <div className="text-ink-tertiary">
            {formatTick(data[hover].date, xAxisFormat)}
          </div>
          <RowKv k="O" v={data[hover].open.toFixed(2)} />
          <RowKv k="H" v={data[hover].high.toFixed(2)} />
          <RowKv k="L" v={data[hover].low.toFixed(2)} />
          <RowKv k="C" v={data[hover].close.toFixed(2)} />
          <RowKv k="V" v={(data[hover].volume / 10000).toFixed(0) + "万"} />
          <RowKv
            k="Δ"
            v={`${data[hover].change_pct >= 0 ? "+" : ""}${data[hover].change_pct.toFixed(2)}%`}
            tone={
              data[hover].change_pct > 0
                ? "text-up"
                : data[hover].change_pct < 0
                  ? "text-down"
                  : ""
            }
          />
        </div>
      )}
    </div>
  );
}

function RowKv({ k, v, tone }: { k: string; v: string; tone?: string }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <span className="text-ink-tertiary">{k}</span>
      <span className={cn("text-ink-primary", tone)}>{v}</span>
    </div>
  );
}
