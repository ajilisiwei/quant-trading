"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { cn } from "@/lib/cn";

export interface ResizableColumn<T> {
  /** 列稳定 id —— 用于 localStorage 持久化列宽 */
  key: string;
  /** 表头 ReactNode（中文为主） */
  header: ReactNode;
  /** 行渲染器 */
  cell: (row: T, rowIndex: number) => ReactNode;
  /** 初始宽度 px。运行期可被持久化的拖动值覆盖 */
  width: number;
  /** 最小宽度 px，默认 60 */
  minWidth?: number;
  /** 单元格 className（行级，作用于 ``<td>``） */
  className?: string;
  /** 表头 className（作用于 ``<th>``） */
  headerClassName?: string;
  /** 列右对齐（数字常用） */
  align?: "left" | "right" | "center";
}

/** 行渲染回调入参；cells 已含 spacer，调用方按顺序放进自己的 ``<tr>`` 即可 */
export interface RenderRowArgs<T> {
  row: T;
  index: number;
  rowKey: string | number;
  /** 标准 ``<td>`` 数组（含末尾 spacer），按 columns 顺序对齐 colgroup */
  cells: ReactNode[];
  /** 默认 ``<tr>`` 属性（className / style），方便自定义行复用默认样式 */
  defaultRowProps: {
    className: string;
    style: React.CSSProperties;
  };
}

interface Props<T> {
  /** 列宽持久化 key —— 同表多处复用同一个 key 共享列宽 */
  storageKey: string;
  columns: ResizableColumn<T>[];
  rows: T[];
  /** 每行 ``key`` 取值；缺省时回退到 index */
  rowKey?: (row: T, index: number) => string | number;
  /** 行点击 */
  onRowClick?: (row: T, index: number) => void;
  /** 行 className 计算（活跃 / 选中等态） */
  rowClassName?: (row: T, index: number) => string | undefined;
  /** ``<table>`` 容器额外类（min-w 之类） */
  className?: string;
  /** 表行高（默认 36 = h-9） */
  rowHeightPx?: number;
  /** 是否在 thead 添加 sticky top-0；默认 ``true`` */
  stickyHeader?: boolean;
  /** 空数据态显示 */
  emptyState?: ReactNode;
  /**
   * 自定义行渲染（默认按 columns 渲染 ``<tr>``；可选）.
   *
   * 用于需要在 ``<tr>`` 挂额外 ref / handler 的场景（如 dnd-kit ``useSortable``）.
   * ``cells`` 已经按列定义渲染好（含末尾 spacer），调用方组装 ``<tr>`` 即可，
   * 列宽由 ``colgroup`` + ``tableLayout: fixed`` 自动保持一致.
   */
  renderRow?: (args: RenderRowArgs<T>) => ReactNode;
}

/**
 * 通用可拖动列宽表格 —— 设计规范配套.
 *
 * 用法（替代写死宽度的 ``<table>``）：
 *
 * ```tsx
 * import { ResizableTable, type ResizableColumn } from "@/components/ui/ResizableTable";
 *
 * const cols: ResizableColumn<TradeRow>[] = [
 *   { key: "date",  header: "日期", cell: r => r.filled_at, width: 110 },
 *   { key: "code",  header: "代码", cell: r => <StockLink code={r.code} />, width: 80 },
 *   { key: "price", header: "价格", cell: r => r.price.toFixed(2), width: 80, align: "right" },
 * ];
 * <ResizableTable storageKey="account.trades" columns={cols} rows={trades} />
 * ```
 *
 * 特性：
 * - 表头 right border 拖动改宽，松手写 ``localStorage[storageKey]``
 * - 双击 border 重置该列宽度
 * - ``min-w-table`` 自动按所有列宽求和
 * - 行内 ``<td>`` 复用 ``style.width`` —— colgroup 强制对齐
 * - sticky 表头默认开
 *
 * 持久化结构：``{ [colKey]: pxWidth }``，部分列没有持久值则用 ``column.width`` 默认.
 */
export function ResizableTable<T>({
  storageKey,
  columns,
  rows,
  rowKey,
  onRowClick,
  rowClassName,
  className,
  rowHeightPx = 36,
  stickyHeader = true,
  emptyState,
  renderRow,
}: Props<T>) {
  // 列宽 state（id -> px）
  const [widthMap, setWidthMap] = useState<Record<string, number>>({});
  const containerRef = useRef<HTMLDivElement | null>(null);

  // 从 localStorage 加载
  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(`tableWidths.${storageKey}`);
      if (!raw) return;
      const parsed = JSON.parse(raw) as Record<string, number>;
      if (parsed && typeof parsed === "object") {
        setWidthMap(parsed);
      }
    } catch {
      // ignore
    }
  }, [storageKey]);

  // 持久化（debounce 不必要，拖动结束才会 set）
  const persist = useCallback(
    (next: Record<string, number>) => {
      try {
        window.localStorage.setItem(
          `tableWidths.${storageKey}`,
          JSON.stringify(next),
        );
      } catch {
        // ignore
      }
    },
    [storageKey],
  );

  const getWidth = (col: ResizableColumn<T>): number =>
    widthMap[col.key] ?? col.width;

  // 拖动 handle
  const draggingRef = useRef<{
    key: string;
    startX: number;
    startWidth: number;
    minWidth: number;
  } | null>(null);

  const onPointerDown = (
    e: React.PointerEvent,
    col: ResizableColumn<T>,
  ) => {
    e.preventDefault();
    e.stopPropagation();
    draggingRef.current = {
      key: col.key,
      startX: e.clientX,
      startWidth: getWidth(col),
      minWidth: col.minWidth ?? 60,
    };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
  };

  const onPointerMove = (e: React.PointerEvent) => {
    const d = draggingRef.current;
    if (!d) return;
    const delta = e.clientX - d.startX;
    const next = Math.max(d.minWidth, d.startWidth + delta);
    setWidthMap((prev) => ({ ...prev, [d.key]: next }));
  };

  const onPointerUp = (e: React.PointerEvent) => {
    const d = draggingRef.current;
    if (!d) return;
    draggingRef.current = null;
    document.body.style.cursor = "";
    document.body.style.userSelect = "";
    setWidthMap((prev) => {
      persist(prev);
      return prev;
    });
  };

  const onDoubleClick = (col: ResizableColumn<T>) => {
    setWidthMap((prev) => {
      const next = { ...prev };
      delete next[col.key];
      persist(next);
      return next;
    });
  };

  const totalWidth = useMemo(
    () => columns.reduce((s, c) => s + getWidth(c), 0),
    [columns, widthMap], // eslint-disable-line react-hooks/exhaustive-deps
  );

  // 末尾"留白列" —— 让表格在父容器够宽时自然填满，不至于右侧大片空白；
  // 父容器不够时整表横向滚动. 用 ``minWidth: totalWidth + width: 100%`` + 一个
  // 没显式宽度的 spacer ``<col>`` 实现：spacer 会自动吃掉父容器多余的空间.
  const spacerCount = 1;

  return (
    <div ref={containerRef} className="overflow-x-auto">
      <table
        className={cn("text-[12px] border-collapse w-full", className)}
        style={{ minWidth: totalWidth, tableLayout: "fixed" }}
      >
        <colgroup>
          {columns.map((c) => (
            <col key={c.key} style={{ width: getWidth(c) }} />
          ))}
          {/* spacer：吃掉多余宽度，让最后一列右边线不露白 */}
          <col aria-hidden="true" />
        </colgroup>
        <thead
          className={cn(
            "bg-base/40",
            stickyHeader && "sticky top-0 z-[1] bg-surface",
          )}
        >
          <tr className="border-b border-line-subtle">
            {columns.map((c, idx) => {
              const isLast = idx === columns.length - 1;
              return (
                <th
                  key={c.key}
                  className={cn(
                    "label-caps font-medium py-2 relative select-none",
                    c.align === "right" && "text-right pr-3",
                    c.align === "center" && "text-center",
                    !c.align && "text-left",
                    idx === 0 && "pl-3",
                    c.headerClassName,
                  )}
                >
                  {c.header}
                  {!isLast && (
                    <span
                      role="separator"
                      aria-orientation="vertical"
                      title="拖动调整列宽 · 双击重置"
                      onPointerDown={(e) => onPointerDown(e, c)}
                      onPointerMove={onPointerMove}
                      onPointerUp={onPointerUp}
                      onDoubleClick={() => onDoubleClick(c)}
                      className={cn(
                        "absolute top-0 bottom-0 right-0 w-1.5 cursor-col-resize",
                        "before:absolute before:right-0 before:top-1/4 before:bottom-1/4 before:w-px before:bg-line-subtle",
                        "hover:before:bg-accent/60",
                      )}
                    />
                  )}
                </th>
              );
            })}
            {/* spacer 列 head —— 不渲染内容、不可点拖动 */}
            {Array.from({ length: spacerCount }).map((_, k) => (
              <th key={`spacer-th-${k}`} aria-hidden="true" className="p-0" />
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && emptyState && (
            <tr>
              <td
                colSpan={columns.length + spacerCount}
                className="py-6"
              >
                {emptyState}
              </td>
            </tr>
          )}
          {rows.map((row, i) => {
            const rk = rowKey ? rowKey(row, i) : i;
            const defaultClassName = cn(
              "border-b border-line-subtle last:border-b-0 hover:bg-elevated/30",
              onRowClick && "cursor-pointer",
              rowClassName?.(row, i),
            );
            const defaultStyle: React.CSSProperties = { height: rowHeightPx };
            const cells: ReactNode[] = [
              ...columns.map((c, idx) => (
                <td
                  key={c.key}
                  className={cn(
                    "truncate",
                    c.align === "right" && "text-right pr-3",
                    c.align === "center" && "text-center",
                    idx === 0 && "pl-3",
                    c.className,
                  )}
                >
                  {c.cell(row, i)}
                </td>
              )),
              ...Array.from({ length: spacerCount }).map((_, k) => (
                <td key={`spacer-td-${k}`} aria-hidden="true" className="p-0" />
              )),
            ];

            if (renderRow) {
              return renderRow({
                row,
                index: i,
                rowKey: rk,
                cells,
                defaultRowProps: {
                  className: defaultClassName,
                  style: defaultStyle,
                },
              });
            }

            return (
              <tr
                key={rk}
                onClick={onRowClick ? () => onRowClick(row, i) : undefined}
                style={defaultStyle}
                className={defaultClassName}
              >
                {cells}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
