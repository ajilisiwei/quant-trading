import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

interface Props {
  /** 顶部左侧装饰标题（与 prototype 一致风格 [ block_name ]） */
  title?: string;
  /** 顶部右侧装饰元信息 */
  meta?: string;
  className?: string;
  contentClassName?: string;
  children: ReactNode;
}

/**
 * "Frame" — terminal-style 切角卡片，与 design-system / prototype 一致。
 *
 * 视觉特征：
 * - 1px subtle 边线 + frame::before 在四角切出 8px 装饰缺口
 * - ftitle / fmeta 绝对定位悬浮在边线上（用 base 色挖空一段边线）
 * - 不带圆角，不带阴影
 */
export function Frame({
  title,
  meta,
  className,
  contentClassName,
  children,
}: Props) {
  return (
    <section className={cn("frame", className)}>
      {title && (
        <span
          className="absolute -top-[7px] left-3 px-2 mono text-[10px] tracking-[0.14em] uppercase text-ink-tertiary z-[1]"
          style={{ background: "#08090A" }}
        >
          [ {title} ]
        </span>
      )}
      {meta && (
        <span
          className="absolute -top-[7px] right-3 px-2 mono text-[10px] text-ink-muted z-[1]"
          style={{ background: "#08090A" }}
        >
          {meta}
        </span>
      )}
      <div className={cn("relative pt-6", contentClassName)}>{children}</div>
    </section>
  );
}
