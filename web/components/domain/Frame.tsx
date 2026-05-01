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

/** "Frame" 容器 — 配套顶角小标签的卡片，prototype 标志性元素 */
export function Frame({
  title,
  meta,
  className,
  contentClassName,
  children,
}: Props) {
  return (
    <section className={cn("relative border border-line-subtle bg-surface", className)}>
      {title && (
        <span
          className="absolute -top-[7px] left-3 px-2 mono text-[10px] tracking-[0.14em] uppercase text-ink-tertiary"
          style={{ background: "#08090A" }}
        >
          [ {title} ]
        </span>
      )}
      {meta && (
        <span
          className="absolute -top-[7px] right-3 px-2 mono text-[10px] text-ink-muted"
          style={{ background: "#08090A" }}
        >
          {meta}
        </span>
      )}
      <div className={cn("pt-6", contentClassName)}>{children}</div>
    </section>
  );
}
