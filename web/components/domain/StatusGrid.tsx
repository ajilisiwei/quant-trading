import { cn } from "@/lib/cn";

interface Cell {
  label: string;
  status: string;
  meta?: string;
}

interface Props {
  cells: Cell[];
}

const STATUS_TONE: Record<string, string> = {
  ok: "g",
  warn: "a",
  error: "r",
  degraded: "a",
};

/** 系统健康四灯（与 prototype 风格一致） */
export function StatusGrid({ cells }: Props) {
  return (
    <div
      className="grid gap-px bg-line-subtle border border-line-subtle"
      style={{ gridTemplateColumns: `repeat(${cells.length}, minmax(0,1fr))` }}
    >
      {cells.map((c) => {
        const tone = STATUS_TONE[c.status] ?? "g";
        return (
          <div
            key={c.label}
            className="bg-base px-3 py-2.5"
          >
            <div className="flex items-center gap-1.5 mb-1.5">
              <span
                className={cn(
                  "status-dot",
                  tone === "a" && "amber",
                  tone === "r" && "red",
                )}
                style={{ width: 7, height: 7 }}
              />
              <span className="mono text-[10.5px] tracking-wider text-ink-secondary uppercase">
                {c.label}
              </span>
            </div>
            <div className="mono text-[10.5px] text-ink-tertiary leading-tight whitespace-pre-line">
              {c.meta ?? c.status}
            </div>
          </div>
        );
      })}
    </div>
  );
}
