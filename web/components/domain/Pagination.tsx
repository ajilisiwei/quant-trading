"use client";

import { cn } from "@/lib/cn";
import { Select } from "./Select";

export const PAGE_SIZE_OPTIONS = [20, 50, 100] as const;
export type PageSize = (typeof PAGE_SIZE_OPTIONS)[number];

interface Props {
  pageIndex: number;
  pageSize: PageSize;
  total: number;
  totalPages: number;
  /** 服务端分页时正在请求新页 */
  isFetching?: boolean;
  onPageChange: (i: number) => void;
  onPageSizeChange: (s: PageSize) => void;
  /** 自定义页面大小选项（默认 20/50/100） */
  pageSizeOptions?: readonly number[];
  className?: string;
  /**
   * 紧凑模式（窄侧栏专用）：
   * - 隐藏『每页』选择器
   * - 计数 + 翻页按钮单行紧凑布局
   * 默认 false。
   */
  compact?: boolean;
}

/**
 * 通用分页控件 — design-system 内容容器规范配套.
 *
 * 摆放：必须放在**滚动容器外部**，这样表格内滚动 + pagination 贴底才能成立。
 * 用法（服务端 + 客户端共用）：
 *
 *     <div className="overflow-y-auto max-h-[calc(100vh-...)] min-h-[300px]">
 *       <table>...</table>
 *     </div>
 *     <Pagination
 *       pageIndex={p} pageSize={ps} total={N} totalPages={Math.ceil(N/ps)}
 *       onPageChange={setP} onPageSizeChange={setPs}
 *     />
 */
export function Pagination({
  pageIndex,
  pageSize,
  total,
  totalPages,
  isFetching = false,
  onPageChange,
  onPageSizeChange,
  pageSizeOptions = PAGE_SIZE_OPTIONS,
  className,
  compact = false,
}: Props) {
  // compact 模式下避免 onPageSizeChange 未使用的 lint 警告
  void onPageSizeChange;
  const from = total === 0 ? 0 : pageIndex * pageSize + 1;
  const to = Math.min(total, (pageIndex + 1) * pageSize);
  const canPrev = pageIndex > 0;
  const canNext = pageIndex < totalPages - 1;

  return (
    <div
      className={cn(
        "mt-3 pt-3 border-t border-line-subtle flex items-center mono text-[11px] gap-2",
        compact ? "justify-between" : "justify-between flex-wrap",
        className,
      )}
    >
      <div className="flex items-center gap-3 text-ink-tertiary">
        <span>
          {from}–{to} / {total.toLocaleString()}
        </span>
        {isFetching && (
          <span className="text-accent pulse-soft">同步中…</span>
        )}
      </div>
      <div className="flex items-center gap-2">
        {!compact && (
        <label className="flex items-center gap-1.5 text-ink-tertiary">
          每页
          <Select
            size="sm"
            value={String(pageSize)}
            onChange={(v) => onPageSizeChange(Number(v) as PageSize)}
            aria-label="每页行数"
          >
            {pageSizeOptions.map((s) => (
              <option key={s} value={String(s)}>
                {s}
              </option>
            ))}
          </Select>
        </label>
        )}
        <div className="flex border border-line-subtle">
          <NavBtn
            disabled={!canPrev}
            onClick={() => onPageChange(0)}
            label="第一页"
          >
            «
          </NavBtn>
          <NavBtn
            disabled={!canPrev}
            onClick={() => onPageChange(pageIndex - 1)}
            label="上一页"
          >
            ‹
          </NavBtn>
          <span className="h-6 px-2.5 inline-flex items-center text-ink-primary border-r border-line-subtle">
            {pageIndex + 1} / {Math.max(1, totalPages)}
          </span>
          <NavBtn
            disabled={!canNext}
            onClick={() => onPageChange(pageIndex + 1)}
            label="下一页"
          >
            ›
          </NavBtn>
          <NavBtn
            disabled={!canNext}
            onClick={() => onPageChange(totalPages - 1)}
            label="最后一页"
            last
          >
            »
          </NavBtn>
        </div>
      </div>
    </div>
  );
}

function NavBtn({
  disabled,
  onClick,
  children,
  label,
  last = false,
}: {
  disabled: boolean;
  onClick: () => void;
  children: React.ReactNode;
  label: string;
  last?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      className={cn(
        "h-6 px-2",
        !last && "border-r border-line-subtle",
        disabled
          ? "text-ink-muted cursor-not-allowed"
          : "text-ink-secondary hover:bg-elevated/40",
      )}
    >
      {children}
    </button>
  );
}
