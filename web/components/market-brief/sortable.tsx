"use client";

import { useMemo, useState } from "react";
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
  const sorted = useMemo(() => {
    if (!sort) return rows;
    const get = getters[sort.key];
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
  }, [rows, sort, getters]);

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
