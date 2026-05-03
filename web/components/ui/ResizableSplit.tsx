"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { cn } from "@/lib/cn";

interface Props {
  /** localStorage 键名，按页面+模块独一无二，例如 ``dashboard.split.bottom`` */
  storageKey: string;
  /** 初次渲染左侧占比 0-100，默认 50 */
  defaultRatio?: number;
  /** 左侧最小占比，默认 25 */
  minRatio?: number;
  /** 左侧最大占比，默认 75 */
  maxRatio?: number;
  /** 面板间距 px，默认 16 */
  gap?: number;
  className?: string;
  /** 必须正好两个 ReactNode；左 / 右 */
  children: [ReactNode, ReactNode];
}

/**
 * 两栏可拖拽分割容器（仅 lg+ 启用拖拽，小屏堆叠）.
 *
 * - 拖动中间 handle 实时调整左右占比
 * - 双击 handle 重置为 ``defaultRatio``
 * - 占比写入 ``localStorage[storageKey]``，下次进入恢复
 * - 拖动期间锁住 body 的 cursor / user-select，避免文本被框选
 */
export function ResizableSplit({
  storageKey,
  defaultRatio = 50,
  minRatio = 25,
  maxRatio = 75,
  gap = 16,
  className,
  children,
}: Props) {
  const [ratio, setRatio] = useState(defaultRatio);
  const [dragging, setDragging] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);

  // 载入持久化值
  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(storageKey);
      if (raw == null) return;
      const v = Number(raw);
      if (Number.isFinite(v) && v >= minRatio && v <= maxRatio) {
        setRatio(v);
      }
    } catch {
      // localStorage 不可用 → 忽略
    }
  }, [storageKey, minRatio, maxRatio]);

  // 拖动结束后落盘（拖动中不落，避免高频写）
  useEffect(() => {
    if (dragging) return;
    try {
      window.localStorage.setItem(storageKey, ratio.toFixed(2));
    } catch {
      // ignore
    }
  }, [ratio, dragging, storageKey]);

  const onPointerDown = useCallback((e: React.PointerEvent) => {
    e.preventDefault();
    setDragging(true);
  }, []);

  // 全局 pointer 监听 —— 鼠标移出 handle 仍可拖
  useEffect(() => {
    if (!dragging) return;
    const onMove = (e: PointerEvent) => {
      const el = containerRef.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const pct = (x / rect.width) * 100;
      setRatio(Math.min(maxRatio, Math.max(minRatio, pct)));
    };
    const onUp = () => setDragging(false);
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    const prevCursor = document.body.style.cursor;
    const prevSelect = document.body.style.userSelect;
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      document.body.style.cursor = prevCursor;
      document.body.style.userSelect = prevSelect;
    };
  }, [dragging, minRatio, maxRatio]);

  const onDoubleClick = useCallback(() => {
    setRatio(defaultRatio);
  }, [defaultRatio]);

  // 键盘可达性：←/→ 各调 2%
  const onKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        setRatio((r) => Math.max(minRatio, r - 2));
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        setRatio((r) => Math.min(maxRatio, r + 2));
      } else if (e.key === "Home") {
        e.preventDefault();
        setRatio(defaultRatio);
      }
    },
    [minRatio, maxRatio, defaultRatio],
  );

  return (
    <div
      ref={containerRef}
      className={cn("flex flex-col lg:flex-row", className)}
      style={{ gap: `${gap}px` }}
    >
      <div
        className="min-w-0 lg:flex-shrink-0 lg:flex-grow-0"
        style={{ flexBasis: `${ratio}%` }}
      >
        {children[0]}
      </div>
      {/* 拖拽 handle —— 小屏隐藏 */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-valuenow={Math.round(ratio)}
        aria-valuemin={minRatio}
        aria-valuemax={maxRatio}
        aria-label="左右模块宽度（拖动 / 方向键调整 · 双击重置）"
        tabIndex={0}
        onPointerDown={onPointerDown}
        onDoubleClick={onDoubleClick}
        onKeyDown={onKeyDown}
        className={cn(
          "group/handle hidden lg:flex relative items-center justify-center w-1 cursor-col-resize",
          "before:absolute before:inset-y-0 before:left-1/2 before:-translate-x-1/2 before:w-px before:bg-line-subtle",
          "hover:before:bg-accent/60",
          (dragging || false) && "before:!bg-accent",
        )}
      />
      <div className="min-w-0" style={{ flexBasis: `${100 - ratio}%` }}>
        {children[1]}
      </div>
    </div>
  );
}
