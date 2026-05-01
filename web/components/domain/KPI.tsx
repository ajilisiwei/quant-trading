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
  className?: string;
}

const VALUE_SIZE: Record<NonNullable<Props["size"]>, string> = {
  sm: "text-[18px]",
  md: "text-[26px]",
  lg: "text-[40px]",
};

export function KPI({
  label,
  value,
  hint,
  badge,
  size = "md",
  className,
}: Props) {
  return (
    <div
      className={cn(
        "px-5 py-4 bg-base flex flex-col gap-2 min-w-0",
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
    </div>
  );
}

/** 一排 KPI 用 1px hairline 间隔（避免 box shadow），与 prototype 风格一致 */
export function KPIStrip({
  children,
  cols = 5,
}: {
  children: ReactNode;
  cols?: number;
}) {
  return (
    <div
      className="grid gap-px bg-line-subtle border border-line-subtle"
      style={{ gridTemplateColumns: `repeat(${cols}, minmax(0,1fr))` }}
    >
      {children}
    </div>
  );
}
