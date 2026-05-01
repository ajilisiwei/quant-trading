import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

interface Props {
  label: string;
  value: ReactNode;
  /** 副信息（金额变动 / 占比 / 时间戳等） */
  hint?: ReactNode;
  /** 右上角 badge（如 "PAPER" / "LIVE"） */
  badge?: ReactNode;
  /** 字号尺寸：sm 用于副 KPI；lg 用于核心数字（如净值） */
  size?: "sm" | "md" | "lg";
  /** 嵌入卡片右下区域的微图（Sparkline / MiniBar / MiniStackedBar 等） */
  chart?: ReactNode;
  className?: string;
}

const VALUE_SIZE: Record<NonNullable<Props["size"]>, string> = {
  sm: "text-[16px] sm:text-[18px]",
  md: "text-[20px] sm:text-[24px] lg:text-[26px]",
  lg: "text-[24px] sm:text-[32px] lg:text-[40px]",
};

export function KPI({
  label,
  value,
  hint,
  badge,
  size = "md",
  chart,
  className,
}: Props) {
  return (
    <div
      className={cn(
        "px-3 sm:px-4 lg:px-5 py-3 sm:py-4 bg-base flex flex-col gap-1.5 sm:gap-2 min-w-0 overflow-hidden",
        className,
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="label-caps truncate">{label}</span>
        {badge && (
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
            {badge}
          </span>
        )}
      </div>
      <div
        className={cn(
          "mono num-tight leading-none whitespace-nowrap",
          VALUE_SIZE[size],
        )}
      >
        {value}
      </div>
      {hint && (
        <div className="mono text-[11px] text-ink-tertiary">{hint}</div>
      )}
      {chart && <div className="mt-1 -mb-0.5">{chart}</div>}
    </div>
  );
}

/** 一排 KPI 用 1px hairline 间隔（避免 box shadow），与 prototype 风格一致 */
export function KPIStrip({
  children,
  cols = 5,
}: {
  children: ReactNode;
  /** 桌面端列数（lg 断点起生效）。移动端固定 2 列、平板 3 列。 */
  cols?: number;
}) {
  // 响应式：mobile 2 列 → md 3 列 → lg 起按 cols 展开
  const lgClass = LG_COLS[Math.min(Math.max(cols, 1), 6)] ?? "lg:grid-cols-5";
  return (
    <div
      className={cn(
        "grid gap-px bg-line-subtle border border-line-subtle",
        "grid-cols-2 md:grid-cols-3",
        lgClass,
      )}
    >
      {children}
    </div>
  );
}

const LG_COLS: Record<number, string> = {
  1: "lg:grid-cols-1",
  2: "lg:grid-cols-2",
  3: "lg:grid-cols-3",
  4: "lg:grid-cols-4",
  5: "lg:grid-cols-5",
  6: "lg:grid-cols-6",
};
