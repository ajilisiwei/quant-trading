"use client";

import { ChevronDown } from "lucide-react";
import {
  forwardRef,
  type ReactNode,
  type SelectHTMLAttributes,
} from "react";
import { cn } from "@/lib/cn";

type Size = "sm" | "md";

export interface SelectProps
  extends Omit<SelectHTMLAttributes<HTMLSelectElement>, "size"> {
  /** sm = h-7（紧凑，分页器/topbar 用）/ md = h-8（默认，表单用） */
  size?: Size;
  /** 包装容器 className（控制宽度等） */
  wrapperClassName?: string;
}

/**
 * 系统统一下拉框 — 与其他 input 视觉对齐.
 *
 * 设计要点（见 docs/web/design-system.md "受控控件"）：
 * - 不允许在新页面用 native ``<select>`` 直接渲染（系统默认箭头与 design tokens
 *   不协调；macOS / Windows 渲染差异大）。
 * - 这里实际仍是 native ``<select>``，但用 ``appearance: none`` 抹掉默认外观，
 *   保留**键盘可达性 + 移动端 native picker** 的全部好处。
 * - 自绘箭头用 lucide ChevronDown，色调 ink-tertiary。
 *
 * 与 Input 的视觉规范一致：mono / 12px / bg-base / 1px line-subtle 边线 /
 * focus 收缩到 accent。
 */
export const Select = forwardRef<HTMLSelectElement, SelectProps>(
  function Select(
    {
      size = "md",
      className,
      wrapperClassName,
      children,
      ...rest
    }: SelectProps,
    ref,
  ): ReactNode {
    const hSize = size === "sm" ? "h-7" : "h-8";
    const fontSize = size === "sm" ? "text-[11.5px]" : "text-[12px]";
    return (
      <span
        className={cn(
          "relative inline-flex items-stretch",
          wrapperClassName,
        )}
      >
        <select
          ref={ref}
          {...rest}
          className={cn(
            // 复位 native 外观
            "appearance-none w-full pl-2.5 pr-7",
            // 通用 input 风格
            "mono bg-base border border-line-subtle text-ink-primary",
            "hover:border-line focus:outline-none focus:border-accent",
            "transition-colors disabled:opacity-50 disabled:cursor-not-allowed",
            hSize,
            fontSize,
            // option 的颜色（部分浏览器会读 select 自身）— 让其在弹层中可读
            "[&>option]:bg-elevated [&>option]:text-ink-primary",
            className,
          )}
        >
          {children}
        </select>
        <span
          aria-hidden="true"
          className="pointer-events-none absolute right-2 inset-y-0 flex items-center text-ink-tertiary"
        >
          <ChevronDown
            className={cn(size === "sm" ? "w-3 h-3" : "w-3.5 h-3.5")}
            strokeWidth={1.75}
          />
        </span>
      </span>
    );
  },
);
