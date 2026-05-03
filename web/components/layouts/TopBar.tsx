"use client";

import { usePathname } from "next/navigation";
import { Search, Bell, RefreshCw, Menu } from "lucide-react";

const PAGE_LABELS: Record<string, string> = {
  dashboard: "控制台",
  market: "行情",
  research: "研究",
  strategies: "AI 策略",
  chat: "AI 问股",
  backtest: "回测",
  replay: "历史回放",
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
        {/* 命令面板：≥ md 完整显示，< md 仅图标 */}
        <button
          type="button"
          aria-label="跳转 / 命令"
          onClick={onCommandClick}
          className="hidden md:flex items-center gap-2 h-7 px-2.5 border border-line-subtle hover:border-line bg-surface text-[11.5px] text-ink-tertiary hover:text-ink-secondary transition-colors"
        >
          <Search className="w-3 h-3" strokeWidth={1.75} />
          <span>跳转 / 命令</span>
          <kbd className="mono text-[10px] px-1.5 py-0.5 border border-line-subtle bg-elevated text-ink-tertiary">
            ⌘K
          </kbd>
        </button>
        <button
          type="button"
          aria-label="跳转 / 命令"
          onClick={onCommandClick}
          className="md:hidden w-7 h-7 flex items-center justify-center border border-line-subtle hover:border-line text-ink-tertiary hover:text-ink-secondary transition-colors"
        >
          <Search className="w-3 h-3" strokeWidth={1.75} />
        </button>

        <div className="h-4 w-px bg-line-subtle hidden sm:block" />

        {/* 刷新：≥ sm 完整显示，< sm 仅图标 */}
        <button
          type="button"
          aria-label="刷新"
          className="hidden sm:flex h-7 px-2.5 border border-line-subtle hover:border-line bg-surface text-[11.5px] text-ink-secondary items-center gap-1.5"
        >
          <RefreshCw className="w-3 h-3" strokeWidth={1.5} />
          刷新
        </button>
        <button
          type="button"
          aria-label="刷新"
          className="sm:hidden w-7 h-7 flex items-center justify-center border border-line-subtle hover:border-line text-ink-secondary"
        >
          <RefreshCw className="w-3 h-3" strokeWidth={1.5} />
        </button>

        <button
          type="button"
          aria-label="通知"
          className="w-7 h-7 hover:bg-elevated flex items-center justify-center text-ink-tertiary hover:text-ink-primary transition-colors relative"
        >
          <Bell className="w-3.5 h-3.5" strokeWidth={1.5} />
          <span className="absolute top-1.5 right-1.5 w-1.5 h-1.5 rounded-full bg-accent" />
        </button>
      </div>
    </header>
  );
}
