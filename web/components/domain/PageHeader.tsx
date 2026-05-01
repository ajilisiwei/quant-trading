import type { ReactNode } from "react";

interface Props {
  title: string;
  badges?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
}

/** 7 个一级页面共用的克制 PageHeader */
export function PageHeader({ title, badges, meta, actions }: Props) {
  return (
    <header className="flex items-end justify-between border-b border-line-subtle pb-3 mb-5">
      <div>
        <div className="flex items-center gap-2.5 mb-1">
          <h1 className="text-[18px] font-medium tracking-tight">{title}</h1>
          {badges}
        </div>
        {meta && (
          <div className="flex items-center gap-2 mono text-[10.5px] text-ink-tertiary">
            {meta}
          </div>
        )}
      </div>
      {actions && (
        <div className="flex items-center gap-2">{actions}</div>
      )}
    </header>
  );
}
