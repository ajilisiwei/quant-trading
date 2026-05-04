import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

type Align = "right" | "left" | "between";

interface Props {
  /** 对齐方式（默认 right —— 主操作钉右下） */
  align?: Align;
  /** 顶部分隔线（默认 true，与字段区视觉分块） */
  divider?: boolean;
  /** 自定义类（覆盖间距 / 上下 padding） */
  className?: string;
  children: ReactNode;
}

/**
 * 表单 / 卡片底部的操作按钮容器 —— 全站统一钉**右下**.
 *
 * 设计规范（design-system.md「表单 / 卡片底部 action 按钮」）：
 *
 * - 主操作（``Button variant="primary"``）尺寸由文案自适应（不再 ``w-full``）
 * - 默认右对齐；多个按钮间隔 8px（``gap-2``）
 * - 顶部 1px 边线分隔配置区与操作区，``mt-1 pt-3`` 视觉透气
 *
 * 用法：
 * ```tsx
 * <FormActions>
 *   <Button variant="ghost">重置</Button>
 *   <Button variant="primary" leftIcon={<Play />}>运行回测</Button>
 * </FormActions>
 * ```
 *
 * 当多个按钮需要左 / 右分布（如「取消 ↔ 运行」）：
 * ```tsx
 * <FormActions align="between">
 *   <Button variant="ghost">取消</Button>
 *   <Button variant="primary">运行</Button>
 * </FormActions>
 * ```
 */
export function FormActions({
  align = "right",
  divider = true,
  className,
  children,
}: Props) {
  return (
    <div
      className={cn(
        "flex items-center gap-2",
        divider && "pt-3 mt-1 border-t border-line-subtle",
        align === "right" && "justify-end",
        align === "left" && "justify-start",
        align === "between" && "justify-between",
        className,
      )}
    >
      {children}
    </div>
  );
}
