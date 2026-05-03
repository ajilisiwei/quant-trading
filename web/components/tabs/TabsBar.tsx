"use client";

import { X } from "lucide-react";
import { useTabs } from "@/components/tabs/TabsContext";
import { getPageMeta } from "@/components/tabs/pageRegistry";
import { cn } from "@/lib/cn";

/**
 * Tab 栏 — 显示在 TopBar 下方，TabsHost 上方。
 *
 * - 单击 tab → 切换激活
 * - hover 显示 ×（pinned 不显示）
 * - 中键点击 = 关闭（与浏览器一致）
 * - 右键 = 上下文菜单（关闭其他 / 关闭全部 — 简化用 alt+click）
 */
export function TabsBar() {
  const { tabs, activeTabId, closeTab, setActiveTab, closeOthers, closeAll } = useTabs();

  if (tabs.length === 0) return null;

  return (
    <div className="flex items-stretch h-9 border-b border-line-subtle bg-base/60 overflow-x-auto">
      {tabs.map((tab) => {
        const meta = getPageMeta(tab.href);
        const Icon = meta?.icon;
        const isActive = tab.id === activeTabId;
        return (
          <div
            key={tab.id}
            role="tab"
            aria-selected={isActive}
            onClick={() => setActiveTab(tab.id)}
            onAuxClick={(e) => {
              if (e.button === 1 && !tab.pinned) {
                e.preventDefault();
                closeTab(tab.id);
              }
            }}
            onContextMenu={(e) => {
              e.preventDefault();
              if (e.altKey) {
                closeAll();
              } else if (e.shiftKey) {
                closeOthers(tab.id);
              }
            }}
            className={cn(
              "group relative flex items-center gap-1.5 px-3 cursor-pointer select-none transition-colors",
              "border-r border-line-subtle whitespace-nowrap",
              isActive
                ? "bg-elevated text-ink-primary"
                : "text-ink-secondary hover:bg-elevated/50 hover:text-ink-primary",
            )}
            title={tab.pinned ? `${tab.title}（已钉住）` : `${tab.title} · 中键关闭 · 右键(Shift)关闭其他`}
          >
            {Icon && <Icon className="w-3 h-3" strokeWidth={1.75} />}
            <span className="text-[11.5px]">{tab.title}</span>
            {!tab.pinned && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  closeTab(tab.id);
                }}
                aria-label={`关闭 ${tab.title}`}
                className={cn(
                  "ml-0.5 inline-flex items-center justify-center w-4 h-4 rounded-sm",
                  "text-ink-tertiary hover:text-ink-primary hover:bg-line-subtle",
                  isActive ? "" : "opacity-0 group-hover:opacity-100",
                )}
              >
                <X className="w-3 h-3" strokeWidth={2} />
              </button>
            )}
            {isActive && (
              <span className="absolute left-0 right-0 bottom-0 h-[2px] bg-accent" />
            )}
          </div>
        );
      })}
    </div>
  );
}
