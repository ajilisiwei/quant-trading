import { formatAmount } from "@/lib/format";

interface Segment {
  label: string;
  value: number;
  color?: string;
}

interface Props {
  segments: Segment[];
  total?: number;
  currency?: string;
  /** 是否显示底部 legend */
  showLegend?: boolean;
}

const DEFAULT_COLORS = ["#3A3F47", "#0EA5E9", "#3B82F6", "#F59E0B", "#A855F7"];

/** 水平堆叠条：现金 + 各持仓占比可视化 */
export function AllocationBar({
  segments,
  total,
  currency = "RMB",
  showLegend = true,
}: Props) {
  const sum = total ?? segments.reduce((s, x) => s + x.value, 0);
  const safeSum = sum > 0 ? sum : 1;

  return (
    <div className="space-y-2.5">
      <div className="h-2 bg-line-subtle flex overflow-hidden">
        {segments.map((s, i) => {
          const pct = (s.value / safeSum) * 100;
          if (pct <= 0) return null;
          return (
            <div
              key={s.label + i}
              className="h-full"
              style={{
                width: `${Math.max(pct, 0.3)}%`,
                background: s.color ?? DEFAULT_COLORS[i % DEFAULT_COLORS.length],
              }}
              title={`${s.label}: ${formatAmount(s.value, currency)}（${pct.toFixed(2)}%）`}
            />
          );
        })}
      </div>

      {showLegend && (
        <div className="grid grid-cols-2 gap-x-6 gap-y-1.5 text-[11px] mono">
          {segments.map((s, i) => {
            const pct = (s.value / safeSum) * 100;
            return (
              <div
                key={s.label + i}
                className="flex items-center justify-between"
              >
                <div className="flex items-center gap-1.5 min-w-0">
                  <span
                    className="w-2 h-2 rounded-sm flex-shrink-0"
                    style={{
                      background:
                        s.color ?? DEFAULT_COLORS[i % DEFAULT_COLORS.length],
                    }}
                  />
                  <span className="text-ink-secondary truncate">
                    {s.label}
                  </span>
                </div>
                <div className="text-right whitespace-nowrap">
                  <span className="text-ink-primary">{pct.toFixed(2)}%</span>
                  <span className="text-ink-tertiary ml-1.5">
                    {formatAmount(s.value, currency, { precision: 0 })}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
