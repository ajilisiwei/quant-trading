"use client";

import { usePathname } from "next/navigation";
import { Search, Bell, RefreshCw } from "lucide-react";

const PAGE_LABELS: Record<string, string> = {
  dashboard: "dashboard",
  market: "market",
  backtest: "backtest",
  signals: "signals",
  account: "account",
  risk: "risk",
  settings: "settings",
};

export function TopBar() {
  const pathname = usePathname() ?? "/";
  const segments = pathname.split("/").filter(Boolean);
  const root = segments[0] ?? "dashboard";
  const sub = segments[1];
  const label = PAGE_LABELS[root] ?? root;

  return (
    <header className="h-12 border-b border-line-subtle flex items-center justify-between px-5 bg-base sticky top-0 z-10">
      {/* Breadcrumb */}
      <div className="flex items-center gap-2">
        <span className="mono text-[10px] text-ink-tertiary tracking-wider">
          ~/
        </span>
        <span className="text-[12.5px] font-medium">{label}</span>
        {sub && (
          <>
            <span className="mono text-[10px] text-ink-muted">/</span>
            <span className="text-[12.5px] text-ink-secondary">{sub}</span>
          </>
        )}
      </div>

      {/* Actions */}
      <div className="flex items-center gap-2">
        <button
          type="button"
          className="flex items-center gap-2 h-7 px-2.5 border border-line-subtle hover:border-line bg-surface text-[11.5px] text-ink-tertiary hover:text-ink-secondary transition-colors"
        >
          <Search className="w-3 h-3" strokeWidth={1.75} />
          <span>跳转 / 命令</span>
          <kbd className="mono text-[10px] px-1.5 py-0.5 border border-line-subtle bg-elevated text-ink-tertiary">
            ⌘K
          </kbd>
        </button>

        <div className="h-4 w-px bg-line-subtle" />

        <button
          type="button"
          className="h-7 px-2.5 border border-line-subtle hover:border-line bg-surface text-[11.5px] text-ink-secondary flex items-center gap-1.5"
        >
          <RefreshCw className="w-3 h-3" strokeWidth={1.5} />
          刷新
        </button>

        <button
          type="button"
          className="w-7 h-7 hover:bg-elevated flex items-center justify-center text-ink-tertiary hover:text-ink-primary transition-colors relative"
        >
          <Bell className="w-3.5 h-3.5" strokeWidth={1.5} />
          <span className="absolute top-1.5 right-1.5 w-1.5 h-1.5 rounded-full bg-accent" />
        </button>
      </div>
    </header>
  );
}
