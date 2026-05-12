"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { cn } from "@/lib/cn";

// 通用列排序：三态切换 desc → asc → 原始顺序。
// null 值永远沉到末尾。数字按数值，字符串按 zh-CN locale。

export type SortDir = "asc" | "desc";
export type SortState<K extends string> = { key: K; dir: SortDir } | null;
export type SortGetter<T> = (row: T) => number | string | null | undefined;

export function useSortable<T, K extends string>(
  rows: T[],
  getters: Record<K, SortGetter<T>>,
  defaultSort: SortState<K> = null,
) {
  const [sort, setSort] = useState<SortState<K>>(defaultSort);
  // 用 ref 锁住 getters 引用，避免调用方每次 render 重建 getter 对象
  // 触发 useMemo 无效重排。仅当 key set 变化时刷新 ref，
  // getter 函数引用变化忽略（业务上 getter 是纯函数，逻辑稳定）。
  const gettersRef = useRef(getters);
  useEffect(() => {
    const prevKeys = Object.keys(gettersRef.current).sort().join("|");
    const nextKeys = Object.keys(getters).sort().join("|");
    if (prevKeys !== nextKeys) {
      gettersRef.current = getters;
    }
  }, [getters]);

  const sorted = useMemo(() => {
    if (!sort) return rows;
    const get = gettersRef.current[sort.key];
    if (!get) return rows;
    const factor = sort.dir === "asc" ? 1 : -1;
    return [...rows].sort((a, b) => {
      const va = get(a);
      const vb = get(b);
      const an = va == null;
      const bn = vb == null;
      if (an && bn) return 0;
      if (an) return 1;
      if (bn) return -1;
      let cmp = 0;
      if (typeof va === "number" && typeof vb === "number") cmp = va - vb;
      else cmp = String(va).localeCompare(String(vb), "zh-CN");
      return cmp * factor;
    });
  }, [rows, sort]);

  const toggle = (key: K) =>
    setSort((cur) => {
      if (!cur || cur.key !== key) return { key, dir: "desc" };
      if (cur.dir === "desc") return { key, dir: "asc" };
      return null;
    });

  return { sorted, sort, toggle };
}

interface SortableThProps<K extends string> {
  sortKey: K;
  label: string;
  align?: "left" | "right" | "center";
  state: SortState<string>;
  onToggle: (key: K) => void;
  className?: string;
}

export function SortableTh<K extends string>({
  sortKey,
  label,
  align = "left",
  state,
  onToggle,
  className,
}: SortableThProps<K>) {
  const active = state?.key === sortKey;
  const dir = active ? state?.dir : null;
  return (
    <th
      onClick={() => onToggle(sortKey)}
      className={cn(
        "px-3 py-1.5 cursor-pointer select-none hover:text-ink-secondary transition-colors",
        align === "right" && "text-right",
        align === "left" && "text-left",
        align === "center" && "text-center",
        active && "text-ink-primary",
        className,
      )}
    >
      <span
        className={cn(
          "inline-flex items-center gap-1",
          align === "right" && "justify-end",
        )}
      >
        {label}
        <span
          className={cn(
            "mono text-[9px] leading-none",
            active ? "text-accent" : "text-ink-tertiary opacity-40",
          )}
          aria-hidden
        >
          {dir === "asc" ? "▲" : dir === "desc" ? "▼" : "↕"}
        </span>
      </span>
    </th>
  );
}
