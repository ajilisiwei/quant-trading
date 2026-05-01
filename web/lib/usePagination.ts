"use client";

import { useEffect, useMemo, useState } from "react";
import {
  PAGE_SIZE_OPTIONS,
  type PageSize,
} from "@/components/domain/Pagination";

interface Options {
  defaultPageSize?: PageSize;
  /** 当依赖项变更（例如标签 / 筛选切换）需要重置到第 0 页 */
  resetKey?: unknown;
}

/**
 * 客户端分页 hook — 配套 ``components/domain/Pagination``.
 *
 * 用法（数据已全量载入，本地切片）::
 *
 *     const all = useQuery(...).data?.items ?? [];
 *     const { pageIndex, pageSize, totalPages, sliced, ...controls } =
 *       usePagination(all);
 *
 *     <table>
 *       {sliced.map(...)}
 *     </table>
 *     <Pagination
 *       pageIndex={pageIndex}
 *       pageSize={pageSize}
 *       total={all.length}
 *       totalPages={totalPages}
 *       onPageChange={controls.setPageIndex}
 *       onPageSizeChange={controls.setPageSize}
 *     />
 */
export function usePagination<T>(
  items: T[],
  { defaultPageSize = 20, resetKey }: Options = {},
): {
  pageIndex: number;
  pageSize: PageSize;
  totalPages: number;
  sliced: T[];
  setPageIndex: (i: number) => void;
  setPageSize: (s: PageSize) => void;
} {
  const [pageIndex, setPageIndex] = useState(0);
  const [pageSize, setPageSizeState] = useState<PageSize>(defaultPageSize);

  const total = items.length;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  // resetKey / 总数变小（删除）时回退到第 0 页
  useEffect(() => {
    setPageIndex(0);
  }, [resetKey]);

  useEffect(() => {
    if (pageIndex >= totalPages) {
      setPageIndex(Math.max(0, totalPages - 1));
    }
  }, [pageIndex, totalPages]);

  const sliced = useMemo(
    () => items.slice(pageIndex * pageSize, (pageIndex + 1) * pageSize),
    [items, pageIndex, pageSize],
  );

  const setPageSize = (s: PageSize) => {
    setPageSizeState(s);
    setPageIndex(0);
  };

  return {
    pageIndex,
    pageSize,
    totalPages,
    sliced,
    setPageIndex,
    setPageSize,
  };
}

export { PAGE_SIZE_OPTIONS, type PageSize };
