import { cn } from "@/lib/cn";

interface SparkProps {
  values: number[];
  /** 视觉高度（px） */
  height?: number;
  /** 视觉宽度（px）；省略则跟随容器 */
  width?: number;
  /** 涂色：自动 = 末值与起值比较；或强制 up/down/flat */
  tone?: "auto" | "up" | "down" | "flat";
  /** 是否在末点画一个圆点（accent 色） */
  showLastDot?: boolean;
  /** baseline 虚线（如初始资金） */
  baseline?: number;
  className?: string;
}

/**
 * Sparkline — 单数据集 SVG 折线（无填充 / 无坐标轴）.
 *
 * 用于 KPI 卡片内嵌 30D 微图。
 * 颜色规则：tone="auto" 时按 (last - first) 选 up/down/flat。
 */
export function Sparkline({
  values,
  height = 32,
  width,
  tone = "auto",
  showLastDot = true,
  baseline,
  className,
}: SparkProps) {
  if (values.length < 2) {
    return (
      <span
        className={cn("inline-block text-ink-tertiary mono text-[10px]", className)}
        style={{ height }}
      >
        —
      </span>
    );
  }

  const W = width ?? 160;
  const H = height;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const range = max - min || 1;
  const stepX = W / (values.length - 1);

  const points = values
    .map((v, i) => `${i * stepX},${H - ((v - min) / range) * H}`)
    .join(" ");

  const last = values[values.length - 1];
  const first = values[0];
  const autoTone = last > first ? "up" : last < first ? "down" : "flat";
  const effectiveTone = tone === "auto" ? autoTone : tone;
  // A 股惯例：红涨绿跌
  const stroke =
    effectiveTone === "up"
      ? "#EF4444"
      : effectiveTone === "down"
        ? "#22C55E"
        : "#9CA3AF";

  const baselineY =
    baseline !== undefined
      ? H - ((baseline - min) / range) * H
      : null;

  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      className={cn("inline-block", className)}
      style={{
        width: width ?? "100%",
        height,
      }}
    >
      {baselineY !== null && Number.isFinite(baselineY) && (
        <line
          x1={0}
          x2={W}
          y1={baselineY}
          y2={baselineY}
          stroke="#3A3F47"
          strokeDasharray="3 3"
          strokeWidth={0.6}
        />
      )}
      <polyline
        points={points}
        fill="none"
        stroke={stroke}
        strokeWidth={1.25}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      {showLastDot && (
        <circle
          cx={(values.length - 1) * stepX}
          cy={H - ((last - min) / range) * H}
          r={2}
          fill={stroke}
        />
      )}
    </svg>
  );
}

interface MiniBarProps {
  values: number[];
  height?: number;
  /** 单根 bar 宽度（px），默认 8 */
  barWidth?: number;
  /** 间隔像素，默认 2 */
  gap?: number;
  className?: string;
}

/**
 * MiniBar — 涨跌双向柱状图（>0 → up 色，<0 → down 色）.
 * 居中基线在中线，正值向上，负值向下。
 */
export function MiniBar({
  values,
  height = 28,
  barWidth = 8,
  gap = 2,
  className,
}: MiniBarProps) {
  if (values.length === 0) {
    return (
      <span
        className={cn("inline-block text-ink-tertiary mono text-[10px]", className)}
        style={{ height }}
      >
        —
      </span>
    );
  }
  const absMax = Math.max(...values.map((v) => Math.abs(v))) || 1;
  const half = height / 2;
  return (
    <div
      className={cn("flex items-center", className)}
      style={{ height, gap }}
    >
      {values.map((v, i) => {
        const h = (Math.abs(v) / absMax) * (half - 1);
        const tone = v > 0 ? "bg-up/70" : v < 0 ? "bg-down/70" : "bg-line";
        return (
          <span
            key={i}
            className="inline-flex items-end relative"
            style={{ width: barWidth, height: half * 2 }}
          >
            {/* 中线 */}
            <span
              className="absolute left-0 right-0 bg-line-subtle"
              style={{ top: half - 0.5, height: 1 }}
            />
            <span
              className={cn("absolute left-0 right-0", tone)}
              style={
                v >= 0
                  ? { bottom: half, height: h }
                  : { top: half, height: h }
              }
            />
          </span>
        );
      })}
    </div>
  );
}

interface MiniStackedBarProps {
  /** 上方占比（0-1） */
  upRatio: number;
  className?: string;
  height?: number;
}

/** 双段堆叠条：放行 / 拦截 比例。 */
export function MiniStackedBar({
  upRatio,
  height = 6,
  className,
}: MiniStackedBarProps) {
  const up = Math.max(0, Math.min(1, upRatio));
  const down = 1 - up;
  return (
    <div
      className={cn("flex w-full overflow-hidden", className)}
      style={{ height, gap: 1 }}
    >
      <span className="bg-up" style={{ width: `${up * 100}%` }} />
      <span className="bg-down" style={{ width: `${down * 100}%` }} />
    </div>
  );
}
