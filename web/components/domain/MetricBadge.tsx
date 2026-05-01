import { cn } from "@/lib/cn";
import { changeColor, formatChangeArrow, formatPercent } from "@/lib/format";

interface Props {
  /** 百分比数值（如 0.27 / -3.41 / 0），不要带 % */
  value: number;
  /** 是否显示箭头 */
  arrow?: boolean;
  /** 用百分号还是绝对单位（默认 % ） */
  unit?: "percent" | "raw";
  className?: string;
}

/** 涨跌徽章：颜色 + 箭头双重传达，永远不只靠颜色 */
export function MetricBadge({
  value,
  arrow = true,
  unit = "percent",
  className,
}: Props) {
  const color = changeColor(value);
  const symbol = formatChangeArrow(value);
  const text =
    unit === "percent" ? formatPercent(value, { sign: false }) : `${value}`;

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 mono font-medium tabular-nums",
        color,
        className,
      )}
    >
      {arrow && <span aria-hidden>{symbol}</span>}
      <span aria-label={`变化 ${text}`}>{text}</span>
    </span>
  );
}
