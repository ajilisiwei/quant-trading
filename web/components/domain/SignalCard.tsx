import { cn } from "@/lib/cn";
import { formatAmount } from "@/lib/format";
import type { SignalItem } from "@/lib/types";
import { StockLink } from "@/components/domain/StockLink";

interface Props {
  sig: SignalItem;
  /** 拦截态：左条变红、底色加 hatch、底部展示 risk_rule */
  blocked?: boolean;
  /** 紧凑（dashboard 信号侧栏 / 仪表盘）；默认完整 */
  compact?: boolean;
  className?: string;
}

/**
 * SignalCard — BUY / SELL / BLOCKED 三态信号卡片，与原型/spec 一致：
 *
 * - 左侧 2px 高亮条（BUY=up, SELL=down, BLOCKED=down）
 * - 顶部 side chip + 名称 + 代码 + 日期
 * - 价格行 + 策略名
 * - 信号理由（reason）
 * - 拦截时叠加 hatch 红底纹 + 显示 risk_rule + risk_reason
 */
export function SignalCard({ sig, blocked = false, compact = false, className }: Props) {
  const sideTone =
    sig.type === "BUY"
      ? "bg-up/15 text-up"
      : sig.type === "SELL"
        ? "bg-down/15 text-down"
        : "bg-elevated text-ink-secondary";
  const accentColor =
    sig.type === "BUY" ? "bg-up" : sig.type === "SELL" ? "bg-down" : "bg-line";

  return (
    <div
      className={cn(
        "relative bg-base",
        compact ? "px-3 py-2" : "px-4 py-3",
        blocked && "hatch",
        className,
      )}
    >
      <span
        className={cn(
          "absolute left-0 top-0 bottom-0 w-0.5",
          blocked ? "bg-down" : accentColor,
        )}
      />
      <div
        className={cn(
          "flex items-start justify-between gap-2",
          compact ? "mb-0.5" : "mb-1",
        )}
      >
        <div className="flex items-center gap-2 min-w-0 flex-wrap">
          <span
            className={cn(
              "mono font-medium px-1.5 h-4 inline-flex items-center tracking-wider whitespace-nowrap",
              compact ? "text-[9.5px]" : "text-[10px]",
              blocked ? "border border-down/40 text-down bg-base" : sideTone,
            )}
          >
            {blocked ? `BLK·${sig.type}` : sig.type}
          </span>
          <StockLink
            code={sig.code}
            name={sig.name}
            show="name"
            className={cn(
              "truncate",
              compact ? "text-[11.5px]" : "text-[12.5px]",
            )}
          />
          <StockLink
            code={sig.code}
            className={cn(
              "mono text-ink-tertiary",
              compact ? "text-[10px]" : "text-[10.5px]",
            )}
          />
        </div>
        <span className="mono text-[10px] text-ink-tertiary whitespace-nowrap">
          {sig.date}
        </span>
      </div>
      <div
        className={cn(
          "flex items-baseline gap-2",
          compact ? "mb-0.5" : "mb-1",
        )}
      >
        <span
          className={cn(
            "mono num-tight",
            compact ? "text-[13px]" : "text-[15px]",
          )}
        >
          {formatAmount(sig.price, "RMB")}
        </span>
        <span className="mono text-[10.5px] text-ink-tertiary truncate">
          {sig.strategy}
        </span>
      </div>
      {!compact && (
        <div className="text-[11px] text-ink-secondary truncate">
          {sig.reason}
        </div>
      )}
      {sig.type === "BUY" &&
        (sig.stop_loss != null || sig.take_profit != null) &&
        !blocked && (
          <div
            className={cn(
              "mt-1 flex items-center gap-2 mono whitespace-nowrap",
              compact ? "text-[10px]" : "text-[10.5px]",
            )}
          >
            <span className="text-ink-tertiary">SL/TP</span>
            <span className="text-down">
              {sig.stop_loss != null ? sig.stop_loss.toFixed(2) : "—"}
            </span>
            <span className="text-ink-tertiary">/</span>
            <span className="text-up">
              {sig.take_profit != null ? sig.take_profit.toFixed(2) : "—"}
            </span>
            {sig.stop_loss != null &&
              sig.take_profit != null &&
              sig.price > sig.stop_loss && (
                <span className="text-ink-tertiary">
                  · R:R{" "}
                  {(
                    (sig.take_profit - sig.price) /
                    (sig.price - sig.stop_loss)
                  ).toFixed(2)}
                </span>
              )}
          </div>
        )}
      {blocked && sig.risk_reason && (
        <div className="mt-1.5 flex items-center gap-1.5 flex-wrap">
          <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-down/10 border border-down/30 text-down tracking-wider">
            {sig.risk_rule ?? "RISK"}
          </span>
          <span className="mono text-[10.5px] text-down truncate">
            {sig.risk_reason}
          </span>
        </div>
      )}
    </div>
  );
}

/** 信号网格容器：响应式列数（mobile 1/md 2/xl 3/2xl 4） */
export function SignalGrid({
  items,
  blocked = false,
  className,
}: {
  items: SignalItem[];
  blocked?: boolean;
  /** 调用方控制 viewport-tracked 高度（如 `max-h-[calc(100vh-540px)] min-h-[300px] overflow-y-auto`） */
  className?: string;
}) {
  return (
    <div
      className={cn(
        "grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4 gap-px bg-line-subtle border-t border-line-subtle",
        className,
      )}
    >
      {items.map((sig, i) => (
        <SignalCard key={`${sig.code}-${i}`} sig={sig} blocked={blocked} />
      ))}
    </div>
  );
}
