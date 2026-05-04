"use client";

import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";
import { cn } from "@/lib/cn";

type Variant = "primary" | "ghost" | "danger" | "subtle";
type Size = "sm" | "md";

interface Props extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "type"> {
  variant?: Variant;
  size?: Size;
  /** type 默认 ``button`` —— form 内手动传 ``submit`` */
  type?: "button" | "submit" | "reset";
  /** 左侧图标（推荐 lucide-react 的 ``<Icon className="..." />``，组件会强制尺寸） */
  leftIcon?: ReactNode;
  rightIcon?: ReactNode;
  children?: ReactNode;
}

/**
 * 系统统一按钮 —— 跨页面消除尺寸 / 字号 / 间距分歧.
 *
 * 设计基线（terminal 紧凑）：
 * - md: h-8 / px-3 / text-[12px] / icon 3.5 / gap-1.5
 * - sm: h-7 / px-2.5 / text-[11.5px] / icon 3 / gap-1.5
 * - 主操作 ``primary``：accent emerald 填充
 * - 次操作 ``ghost``：1px border-line-subtle，hover 加深
 * - 危险 ``danger``：down red 填充
 * - 弱化 ``subtle``：仅文字按钮（无背景）
 *
 * 用法：
 * ``<Button variant="primary" leftIcon={<Plus className="" />}>新建</Button>``
 */
export const Button = forwardRef<HTMLButtonElement, Props>(function Button(
  {
    variant = "primary",
    size = "md",
    type = "button",
    leftIcon,
    rightIcon,
    className,
    children,
    disabled,
    ...rest
  },
  ref,
) {
  const sizeClass =
    size === "sm"
      ? "h-5 px-1.5 text-[11.5px] gap-1"
      : "h-6 px-2 text-[13px] gap-1";

  const iconClass =
    size === "sm" ? "[&_svg]:w-2 [&_svg]:h-2" : "[&_svg]:w-2.5 [&_svg]:h-2.5";

  // 注意：``text-base`` 在 Tailwind 里是 font-size 工具类（1rem=16px），
  // 会覆盖我们的 ``text-[Npx]``。要用设计系统的"基础底色"做对比文字色，
  // 必须用 hex 字面量 ``text-[#08090A]`` —— 与 ``--bg-base`` 同色。
  const variantClass = {
    primary:
      "bg-accent hover:bg-accent-hover text-[#08090A] border border-transparent",
    ghost:
      "bg-transparent hover:bg-elevated/40 border border-line-subtle hover:border-line text-ink-secondary hover:text-ink-primary",
    danger:
      "bg-down hover:bg-down/90 text-[#08090A] border border-transparent",
    subtle:
      "bg-transparent hover:bg-elevated/40 text-ink-secondary hover:text-ink-primary border border-transparent",
  }[variant];

  return (
    <button
      ref={ref}
      type={type}
      disabled={disabled}
      className={cn(
        "inline-flex items-center justify-center whitespace-nowrap select-none",
        "transition-colors duration-100",
        "disabled:opacity-50 disabled:cursor-not-allowed",
        "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-accent",
        sizeClass,
        iconClass,
        variantClass,
        className,
      )}
      {...rest}
    >
      {leftIcon}
      {children}
      {rightIcon}
    </button>
  );
});
