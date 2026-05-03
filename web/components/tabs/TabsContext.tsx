"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { usePathname, useRouter } from "next/navigation";
import { PAGE_REGISTRY, getPageMeta } from "@/components/tabs/pageRegistry";

/**
 * 应用内 tab 系统 — 类似浏览器多标签，但生命在 Web 应用内部。
 *
 * 关键约束：
 * - 同一个 tab href 只能有一个实例（重复打开 = 切换到现有）
 * - 切换 / 关闭 tab 时，**已打开的页面组件不卸载**（仅 display:none 隐藏），
 *   保证用户来回切换能看到之前的搜索条件 / 滚动位置 / form 状态。
 * - URL 与 active tab 双向绑定：URL 改 → 切对应 tab；切 tab → URL 跟随。
 * - 状态持久化到 localStorage（关浏览器再打开能恢复 tab 列表）。
 */

export interface TabState {
  /** 唯一 id（与 href 一一对应；同 href 不会有两个 tab） */
  id: string;
  /** 路径（不含 query，例如 ``/market``） */
  href: string;
  /** 展示名（中文） */
  title: string;
  /** 是否被钉住，不能关闭（dashboard 默认 pinned） */
  pinned: boolean;
}

interface TabsContextValue {
  tabs: TabState[];
  activeTabId: string | null;
  openTab: (href: string, title?: string) => void;
  closeTab: (id: string) => void;
  closeOthers: (id: string) => void;
  closeAll: () => void;
  setActiveTab: (id: string) => void;
  isOpen: (href: string) => boolean;
}

const TabsContext = createContext<TabsContextValue | null>(null);

const STORAGE_KEY = "qt-tabs-v1";

interface PersistedState {
  tabs: TabState[];
  activeTabId: string | null;
}

/** 仅取 pathname (剥掉 query / hash) 作为 tab 标识 — 同一页面不同 query 是同 tab */
function normalizeHref(input: string): string {
  if (!input) return "/";
  const idx = input.indexOf("?");
  const noQuery = idx >= 0 ? input.slice(0, idx) : input;
  const hashIdx = noQuery.indexOf("#");
  return hashIdx >= 0 ? noQuery.slice(0, hashIdx) : noQuery;
}

function loadPersisted(): PersistedState | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as PersistedState;
    if (!Array.isArray(parsed.tabs)) return null;
    // 只保留注册表内的 tab，避免老数据指向已删除的页面；同时按 href 去重
    // （兼容旧版本可能存进的重复条目）
    const seen = new Set<string>();
    const valid = parsed.tabs.filter((t) => {
      if (!Object.keys(PAGE_REGISTRY).includes(t.href)) return false;
      if (seen.has(t.href)) return false;
      seen.add(t.href);
      return true;
    });
    if (valid.length === 0) return null;
    const activeId =
      parsed.activeTabId &&
      valid.some((t) => t.id === parsed.activeTabId)
        ? parsed.activeTabId
        : valid[0].id;
    return { tabs: valid, activeTabId: activeId };
  } catch {
    return null;
  }
}

function savePersisted(state: PersistedState): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  } catch {
    /* 配额满 / 隐私模式 — 忽略 */
  }
}

export function TabsProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();

  const [tabs, setTabs] = useState<TabState[]>([]);
  const [activeTabId, setActiveTabId] = useState<string | null>(null);
  // 防止 setActiveTab → router.push → pathname change → 又 setActiveTab 形成循环
  const skipNextUrlSyncRef = useRef(false);

  // 启动时：恢复 localStorage + 当前 URL 注入
  useEffect(() => {
    const restored = loadPersisted();
    const initialTabs = restored?.tabs ?? [];
    let initialActive = restored?.activeTabId ?? null;

    // 当前 URL 没在 tab 列表里 → 自动加进去
    const currentHref = pathname ? normalizeHref(pathname) : "/dashboard";
    const currentMeta = getPageMeta(currentHref);
    if (currentMeta) {
      const existing = initialTabs.find((t) => t.href === currentHref);
      if (!existing) {
        initialTabs.push({
          id: currentHref,
          href: currentHref,
          title: currentMeta.title,
          pinned: currentMeta.pinned ?? false,
        });
      }
      initialActive = currentHref;
    } else if (initialTabs.length > 0 && !initialActive) {
      initialActive = initialTabs[0].id;
    }

    if (initialTabs.length === 0) {
      // 兜底：至少有一个 dashboard tab
      const dash = getPageMeta("/dashboard");
      if (dash) {
        initialTabs.push({
          id: "/dashboard",
          href: "/dashboard",
          title: dash.title,
          pinned: true,
        });
        initialActive = "/dashboard";
      }
    }

    setTabs(initialTabs);
    setActiveTabId(initialActive);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // active tab 改变 → URL 跟随（push 而不是 replace，方便浏览器后退）
  useEffect(() => {
    if (!activeTabId) return;
    if (skipNextUrlSyncRef.current) {
      skipNextUrlSyncRef.current = false;
      return;
    }
    const tab = tabs.find((t) => t.id === activeTabId);
    if (!tab) return;
    if (pathname && normalizeHref(pathname) === tab.href) return;
    router.push(tab.href);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTabId]);

  // URL 变化（用户点 stockLink / 浏览器前进后退） → 切到对应 tab
  useEffect(() => {
    if (!pathname) return;
    const href = normalizeHref(pathname);
    if (!getPageMeta(href)) return; // 不在注册表里 - 不动
    const existing = tabs.find((t) => t.href === href);
    if (existing) {
      if (existing.id !== activeTabId) {
        skipNextUrlSyncRef.current = true;
        setActiveTabId(existing.id);
      }
    } else {
      const meta = getPageMeta(href)!;
      const newTab: TabState = {
        id: href,
        href,
        title: meta.title,
        pinned: meta.pinned ?? false,
      };
      // 用 functional update + 同 href 判重，避免与 bootstrap effect 在
      // 同一渲染周期都 append 出现 React 重复 key 警告。
      setTabs((prev) =>
        prev.some((t) => t.href === href) ? prev : [...prev, newTab],
      );
      skipNextUrlSyncRef.current = true;
      setActiveTabId(href);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pathname]);

  // 持久化
  useEffect(() => {
    if (tabs.length === 0) return;
    savePersisted({ tabs, activeTabId });
  }, [tabs, activeTabId]);

  const openTab = useCallback(
    (href: string, title?: string) => {
      const norm = normalizeHref(href);
      const meta = getPageMeta(norm);
      if (!meta) {
        // 不在注册表，直接走 Next.js router
        router.push(href);
        return;
      }
      setTabs((prev) => {
        const existing = prev.find((t) => t.href === norm);
        if (existing) return prev;
        return [
          ...prev,
          {
            id: norm,
            href: norm,
            title: title ?? meta.title,
            pinned: meta.pinned ?? false,
          },
        ];
      });
      setActiveTabId(norm);
    },
    [router],
  );

  const closeTab = useCallback(
    (id: string) => {
      setTabs((prev) => {
        const idx = prev.findIndex((t) => t.id === id);
        if (idx < 0) return prev;
        const target = prev[idx];
        if (target.pinned) return prev;
        const next = prev.filter((t) => t.id !== id);
        // 如果关的是 active，激活前一个或第一个
        if (id === activeTabId) {
          const fallback = next[idx - 1] ?? next[0];
          setActiveTabId(fallback?.id ?? null);
        }
        return next;
      });
    },
    [activeTabId],
  );

  const closeOthers = useCallback((id: string) => {
    setTabs((prev) => prev.filter((t) => t.id === id || t.pinned));
    setActiveTabId(id);
  }, []);

  const closeAll = useCallback(() => {
    setTabs((prev) => {
      const kept = prev.filter((t) => t.pinned);
      if (kept.length > 0) {
        setActiveTabId(kept[0].id);
      } else {
        setActiveTabId(null);
      }
      return kept;
    });
  }, []);

  const setActive = useCallback((id: string) => {
    setActiveTabId(id);
  }, []);

  const isOpen = useCallback(
    (href: string) => {
      const norm = normalizeHref(href);
      return tabs.some((t) => t.href === norm);
    },
    [tabs],
  );

  const value = useMemo<TabsContextValue>(
    () => ({
      tabs,
      activeTabId,
      openTab,
      closeTab,
      closeOthers,
      closeAll,
      setActiveTab: setActive,
      isOpen,
    }),
    [tabs, activeTabId, openTab, closeTab, closeOthers, closeAll, setActive, isOpen],
  );

  return <TabsContext.Provider value={value}>{children}</TabsContext.Provider>;
}

export function useTabs(): TabsContextValue {
  const ctx = useContext(TabsContext);
  if (!ctx) {
    throw new Error("useTabs() 必须在 <TabsProvider> 内调用");
  }
  return ctx;
}
