"use client";

import { useEffect, type ReactNode } from "react";
import { AlertTriangle, X } from "lucide-react";
import { cn } from "@/lib/cn";

/**
 * 系统风格统一的确认弹窗 —— 替代 ``window.confirm``.
 *
 * 用法：搭配 :func:`useConfirm` 钩子在任何组件里弹出，
 * 不需要每个调用点维护 open 状态：
 *
 *   const confirm = useConfirm();
 *   await confirm({ title: "归档？", description: "..." });
 *
 * 或者直接渲染 ``<ConfirmDialog open={...} ... />`` 也可以。
 */
export interface ConfirmDialogProps {
  open: boolean;
  title: string;
  description?: ReactNode;
  /** 确认按钮文案，默认「确认」 */
  confirmLabel?: string;
  /** 取消按钮文案，默认「取消」 */
  cancelLabel?: string;
  /** 高危操作（红色） / 普通操作（accent 绿） */
  tone?: "danger" | "primary";
  onConfirm: () => void;
  onCancel: () => void;
}

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel = "确认",
  cancelLabel = "取消",
  tone = "primary",
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  // ESC 关闭
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onCancel();
      } else if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        onConfirm();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onCancel, onConfirm]);

  if (!open) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="confirm-title"
      className="fixed inset-0 z-[80] flex items-center justify-center px-4 bg-base/70 backdrop-blur-sm"
      onClick={onCancel}
    >
      <div
        className="w-full max-w-[440px] bg-elevated border border-line"
        style={{ boxShadow: "0 24px 64px rgba(0,0,0,0.6)" }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-start gap-2.5 px-4 pt-3.5 pb-2 border-b border-line-subtle">
          {tone === "danger" ? (
            <AlertTriangle
              className="w-4 h-4 text-danger flex-shrink-0 mt-0.5"
              strokeWidth={1.75}
            />
          ) : (
            <span className="w-4 h-4 mt-0.5 flex-shrink-0 text-accent mono text-[14px]">
              ?
            </span>
          )}
          <h2
            id="confirm-title"
            className="flex-1 text-[14px] font-medium text-ink-primary"
          >
            {title}
          </h2>
          <button
            type="button"
            aria-label="关闭"
            onClick={onCancel}
            className="w-5 h-5 -mt-0.5 -mr-1 flex items-center justify-center text-ink-tertiary hover:text-ink-primary"
          >
            <X className="w-3.5 h-3.5" strokeWidth={1.5} />
          </button>
        </div>

        {/* Body */}
        {description && (
          <div className="px-4 py-3 text-[12.5px] leading-relaxed text-ink-secondary whitespace-pre-wrap">
            {description}
          </div>
        )}

        {/* Footer */}
        <div className="px-3 py-2.5 border-t border-line-subtle flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={onCancel}
            className="h-8 px-3 border border-line-subtle hover:border-line text-[12px] text-ink-secondary"
          >
            {cancelLabel}
          </button>
          <button
            type="button"
            onClick={onConfirm}
            autoFocus
            className={cn(
              "h-8 px-3.5 text-base text-[12px] font-medium",
              tone === "danger"
                ? "bg-danger hover:bg-danger/85 text-white"
                : "bg-accent hover:bg-accent-hover",
            )}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
