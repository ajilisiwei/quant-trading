interface Props {
  title: string;
  subtitle?: string;
  description?: string;
}

export function PagePlaceholder({ title, subtitle, description }: Props) {
  return (
    <div>
      <header className="border-b border-line-subtle pb-3 mb-6">
        <div className="flex items-center gap-2 mb-1">
          <h1 className="text-[18px] font-medium tracking-tight">{title}</h1>
          {subtitle && (
            <span className="mono text-[10px] px-1.5 h-4 inline-flex items-center bg-elevated border border-line-subtle text-ink-secondary tracking-wider">
              {subtitle}
            </span>
          )}
        </div>
        {description && (
          <p className="text-[11.5px] mono text-ink-tertiary">{description}</p>
        )}
      </header>

      <div className="bg-surface border border-line-subtle p-12 text-center">
        <div className="mono text-[10.5px] tracking-wider text-ink-tertiary mb-2">
          PLACEHOLDER · SPRINT 0
        </div>
        <p className="text-[13px] text-ink-secondary">
          页面骨架已就位，业务实现见 docs/web/pages/
        </p>
      </div>
    </div>
  );
}
