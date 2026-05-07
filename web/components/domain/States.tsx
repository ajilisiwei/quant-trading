"use client";

import type { ReactNode } from "react";
import type { ApiError } from "@/lib/api";

export function SectionSkeleton({ height = 80 }: { height?: number }) {
  return (
    <div
      className="bg-elevated/30 animate-pulse mx-3 my-3"
      style={{ height }}
    />
  );
}

export function ErrorBanner({ error }: { error: unknown }) {
  const e = error as ApiError;
  return (
    <div className="bg-danger/5 border border-danger/30 mx-3 my-3 px-4 py-3">
      <div className="text-[12px] mono text-danger mb-1">
        ⚠ {e.code ?? "ERROR"}
      </div>
      <div className="text-[12px] text-ink-secondary">
        {e.message ?? String(error)}
      </div>
      {e.requestId && (
        <div className="mono text-[10px] text-ink-tertiary mt-1.5">
          request_id={e.requestId}
        </div>
      )}
    </div>
  );
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string;
  description?: string;
  action?: { label: string; onClick: () => void };
}) {
  return (
    <div className="px-4 py-10 text-center">
      <div className="text-[13px] text-ink-secondary mb-1">{title}</div>
      {description && (
        <div className="text-[11.5px] text-ink-tertiary mb-3">
          {description}
        </div>
      )}
      {action && (
        <button
          type="button"
          onClick={action.onClick}
          className="h-7 px-3 mono text-[11.5px] border border-accent/60 text-accent hover:bg-accent/10"
        >
          {action.label}
        </button>
      )}
    </div>
  );
}

export function InlineNote({ children }: { children: ReactNode }) {
  return (
    <div className="px-4 py-2 mono text-[10.5px] text-ink-tertiary">
      {children}
    </div>
  );
}
