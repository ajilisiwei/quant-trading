"use client";

import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

interface Tab {
  id: string;
  label: string;
  badge?: ReactNode;
}

interface Props {
  tabs: Tab[];
  active: string;
  onChange: (id: string) => void;
  className?: string;
}

/** Terminal-style tabs with bracket counters [N] */
export function Tabs({ tabs, active, onChange, className }: Props) {
  return (
    <div
      className={cn(
        "flex items-end border-b border-line-subtle",
        className,
      )}
    >
      {tabs.map((tab) => {
        const isActive = tab.id === active;
        return (
          <button
            key={tab.id}
            type="button"
            onClick={() => onChange(tab.id)}
            className={cn(
              "px-3 py-1.5 mono text-[12px] tracking-[0.04em] border-b-2 transition-colors",
              isActive
                ? "text-ink-primary border-accent"
                : "text-ink-tertiary hover:text-ink-secondary border-transparent",
            )}
          >
            {tab.label}
            {tab.badge !== undefined && (
              <span className="ml-1 text-ink-tertiary">[{tab.badge}]</span>
            )}
          </button>
        );
      })}
    </div>
  );
}
