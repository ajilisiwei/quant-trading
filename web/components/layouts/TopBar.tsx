"use client";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { useIsFetching, useQueryClient } from "@tanstack/react-query";
import { Search, RefreshCw, Menu } from "lucide-react";

import { cn } from "@/lib/cn";
import { NotificationsPopover } from "@/components/layouts/NotificationsPopover";
import { SystemModeBadge } from "@/components/layouts/SystemModeBadge";

const PAGE_LABELS: Record<string, string> = {
  dashboard: "控制台",
  market: "行情",
  research: "研究",
  strategies: "交易策略",
  chat: "AI 问股",
  backtest: "策略评测",
  replay: "实盘演练",
  signals: "信号",
  accounts: "账户",
  account: "账户",
  risk: "风控",
  settings: "设置",
};

interface TopBarProps {
  onMenuClick?: () => void;
  /** 触发命令面板 */
  onCommandClick?: () => void;
}

export function TopBar({ onMenuClick, onCommandClick }: TopBarProps) {
  const pathname = usePathname() ?? "/";
  const segments = pathname.split("/").filter(Boolean);
  const root = segments[0] ?? "dashboard";
  const sub = segments[1];
  const label = PAGE_LABELS[root] ?? root;

  // ── 刷新：重置所有 useQuery 让本页面重新拉取 ─────────────────── //
  const queryClient = useQueryClient();
  const inFlight = useIsFetching();
  const [recentlyRefreshed, setRecentlyRefreshed] = useState(false);

  // 刷新动画：手动点击后短暂置 true 让图标转圈，避免「2ms 内拉完」感知不到
  useEffect(() => {
    if (!recentlyRefreshed) return;
    const t = setTimeout(() => setRecentlyRefreshed(false), 800);
    return () => clearTimeout(t);
  }, [recentlyRefreshed]);

  const refreshing = inFlight > 0 || recentlyRefreshed;

  const handleRefresh = () => {
    setRecentlyRefreshed(true);
    queryClient.invalidateQueries();
  };

  // ⌘R / Ctrl+R 全局快捷刷新（不与浏览器原生冲突 —— 用 Cmd+Shift+R 给浏览器，
  // 我们这里只接 ⌘+R 但默认拦截）—— 取舍：浏览器原生硬刷优先，所以仅在 ⌘+Shift+L 时触发软刷新
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.shiftKey && e.key.toLowerCase() === "l") {
        e.preventDefault();
        handleRefresh();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <header className="h-12 border-b border-line-subtle flex items-center justify-between px-3 sm:px-5 bg-base sticky top-0 z-20">
      {/* 左：hamburger（移动端） + 面包屑 */}
      <div className="flex items-center gap-2 min-w-0">
        <button
          type="button"
          aria-label="打开菜单"
          onClick={onMenuClick}
          className="lg:hidden w-7 h-7 -ml-1 flex items-center justify-center text-ink-secondary hover:text-ink-primary border border-line-subtle hover:border-line"
        >
          <Menu className="w-3.5 h-3.5" strokeWidth={1.75} />
        </button>
        <span className="mono text-[10px] text-ink-tertiary tracking-wider hidden sm:inline">
          ~/
        </span>
        <span className="text-[12.5px] font-medium truncate">{label}</span>
        {sub && (
          <>
            <span className="mono text-[10px] text-ink-muted">/</span>
            <span className="text-[12.5px] text-ink-secondary truncate">
              {sub}
            </span>
          </>
        )}
      </div>

      {/* 右：动作区 */}
      <div className="flex items-center gap-1.5 sm:gap-2">
        {/* 跳转 / 命令面板：≥ md 完整显示，< md 仅图标 */}
        <button
          type="button"
          aria-label="跳转 / 搜索"
          onClick={onCommandClick}
          className="hidden md:flex items-center gap-2 h-7 px-2.5 border border-line-subtle hover:border-line bg-surface text-[11.5px] text-ink-tertiary hover:text-ink-secondary transition-colors"
        >
          <Search className="w-3 h-3" strokeWidth={1.75} />
          <span>跳转 / 搜索股票</span>
          <kbd className="mono text-[10px] px-1.5 py-0.5 border border-line-subtle bg-elevated text-ink-tertiary">
            ⌘K
          </kbd>
        </button>
        <button
          type="button"
          aria-label="跳转 / 搜索"
          onClick={onCommandClick}
          className="md:hidden w-7 h-7 flex items-center justify-center border border-line-subtle hover:border-line text-ink-tertiary hover:text-ink-secondary transition-colors"
        >
          <Search className="w-3 h-3" strokeWidth={1.75} />
        </button>

        <div className="h-4 w-px bg-line-subtle hidden sm:block" />

        {/* 刷新：现在真的会触发 invalidateQueries —— in-flight 时图标转动 */}
        <button
          type="button"
          aria-label="刷新当前页面所有数据 (⌘+Shift+L)"
          onClick={handleRefresh}
          disabled={refreshing}
          className={cn(
            "hidden sm:flex h-7 px-2.5 border border-line-subtle hover:border-line bg-surface text-[11.5px] items-center gap-1.5 transition-colors",
            refreshing
              ? "text-accent cursor-wait"
              : "text-ink-secondary hover:text-ink-primary",
          )}
          title="刷新所有数据 ⌘+Shift+L"
        >
          <RefreshCw
            className={cn("w-3 h-3", refreshing && "animate-spin")}
            strokeWidth={1.5}
          />
          {refreshing ? "刷新中…" : "刷新"}
        </button>
        <button
          type="button"
          aria-label="刷新"
          onClick={handleRefresh}
          disabled={refreshing}
          className={cn(
            "sm:hidden w-7 h-7 flex items-center justify-center border border-line-subtle hover:border-line",
            refreshing ? "text-accent" : "text-ink-secondary",
          )}
        >
          <RefreshCw
            className={cn("w-3 h-3", refreshing && "animate-spin")}
            strokeWidth={1.5}
          />
        </button>

        <SystemModeBadge />
        <NotificationsPopover />
      </div>
    </header>
  );
}
