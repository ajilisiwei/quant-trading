"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useRouter } from "next/navigation";
import {
  LayoutDashboard,
  TrendingUp,
  Activity,
  Radio,
  Wallet,
  Shield,
  Settings,
  ArrowRight,
} from "lucide-react";
import { cn } from "@/lib/cn";

interface Command {
  id: string;
  label: string;
  hint?: string;
  href: string;
  icon: typeof LayoutDashboard;
  keywords: string[];
}

const COMMANDS: Command[] = [
  {
    id: "dashboard",
    label: "控制台",
    hint: "Dashboard / 总览",
    href: "/dashboard",
    icon: LayoutDashboard,
    keywords: ["dashboard", "控制台", "总览", "首页"],
  },
  {
    id: "market",
    label: "行情",
    hint: "Market / Watchlist + K 线",
    href: "/market",
    icon: TrendingUp,
    keywords: ["market", "行情", "watchlist", "kline", "k线"],
  },
  {
    id: "backtest",
    label: "回测",
    hint: "Backtest / 单股 + 组合 + 网格",
    href: "/backtest",
    icon: Activity,
    keywords: ["backtest", "回测", "单股", "组合", "optimize", "网格"],
  },
  {
    id: "signals",
    label: "信号",
    hint: "Signals / 当日扫描结果",
    href: "/signals",
    icon: Radio,
    keywords: ["signals", "信号", "扫描", "scan"],
  },
  {
    id: "account",
    label: "账户",
    hint: "Account / PAPER 持仓 + 流水",
    href: "/account",
    icon: Wallet,
    keywords: ["account", "账户", "持仓", "positions", "trades", "流水"],
  },
  {
    id: "risk",
    label: "风控",
    hint: "Risk / 黑名单 + 阈值",
    href: "/risk",
    icon: Shield,
    keywords: ["risk", "风控", "blacklist", "黑名单"],
  },
  {
    id: "settings",
    label: "设置",
    hint: "Settings / config + env + 健康",
    href: "/settings",
    icon: Settings,
    keywords: ["settings", "设置", "config", "env"],
  },
];

interface Props {
  open: boolean;
  onClose: () => void;
}

export function CommandPalette({ open, onClose }: Props) {
  const router = useRouter();
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  const list = useMemo(() => {
    const needle = q.trim().toLowerCase();
    if (!needle) return COMMANDS;
    return COMMANDS.filter((c) =>
      [c.label, c.hint ?? "", ...c.keywords]
        .join(" ")
        .toLowerCase()
        .includes(needle),
    );
  }, [q]);

  useEffect(() => {
    if (open) {
      setQ("");
      setActive(0);
      // 下一帧 focus 输入框
      requestAnimationFrame(() => inputRef.current?.focus());
    }
  }, [open]);

  useEffect(() => {
    setActive(0);
  }, [q]);

  const choose = useCallback(
    (cmd: Command) => {
      onClose();
      router.push(cmd.href);
    },
    [onClose, router],
  );

  if (!open) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="命令面板"
      className="fixed inset-0 z-[60] flex items-start justify-center pt-[10vh] px-4 bg-base/70 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="w-full max-w-[560px] bg-elevated border border-line"
        style={{ boxShadow: "0 24px 64px rgba(0,0,0,0.6)" }}
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            e.preventDefault();
            onClose();
          } else if (e.key === "ArrowDown") {
            e.preventDefault();
            setActive((i) => Math.min(i + 1, list.length - 1));
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setActive((i) => Math.max(i - 1, 0));
          } else if (e.key === "Enter") {
            e.preventDefault();
            const target = list[active];
            if (target) choose(target);
          }
        }}
      >
        <input
          ref={inputRef}
          type="text"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="跳转到 / 搜索命令…"
          className="w-full h-11 px-4 bg-transparent border-b border-line-subtle text-[13px] text-ink-primary placeholder:text-ink-muted focus:outline-none"
        />
        <ul className="max-h-[60vh] overflow-y-auto py-1.5">
          {list.length === 0 && (
            <li className="px-4 py-6 text-center text-[12px] text-ink-tertiary">
              无匹配项
            </li>
          )}
          {list.map((cmd, i) => {
            const Icon = cmd.icon;
            const isActive = i === active;
            return (
              <li key={cmd.id}>
                <button
                  type="button"
                  onMouseEnter={() => setActive(i)}
                  onClick={() => choose(cmd)}
                  className={cn(
                    "w-full text-left flex items-center gap-3 px-4 py-2",
                    isActive ? "bg-accent/[0.08]" : "hover:bg-elevated/60",
                  )}
                >
                  <Icon
                    className={cn(
                      "w-3.5 h-3.5 flex-shrink-0",
                      isActive ? "text-accent" : "text-ink-tertiary",
                    )}
                    strokeWidth={1.5}
                  />
                  <span className="flex-1 min-w-0">
                    <span className="text-[12.5px] font-medium">
                      {cmd.label}
                    </span>
                    {cmd.hint && (
                      <span className="ml-2 mono text-[10.5px] text-ink-tertiary">
                        {cmd.hint}
                      </span>
                    )}
                  </span>
                  <ArrowRight
                    className={cn(
                      "w-3 h-3 flex-shrink-0 transition-opacity",
                      isActive ? "opacity-100 text-accent" : "opacity-0",
                    )}
                  />
                </button>
              </li>
            );
          })}
        </ul>
        <div className="px-3 py-2 border-t border-line-subtle flex items-center justify-between mono text-[10px] text-ink-tertiary">
          <span className="flex items-center gap-1.5">
            <kbd>↑</kbd>
            <kbd>↓</kbd>
            导航
          </span>
          <span className="flex items-center gap-1.5">
            <kbd>↵</kbd>
            打开
          </span>
          <span className="flex items-center gap-1.5">
            <kbd>esc</kbd>
            关闭
          </span>
        </div>
      </div>
    </div>
  );
}
