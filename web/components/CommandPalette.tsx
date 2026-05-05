"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import {
  LayoutDashboard,
  TrendingUp,
  Activity,
  Radio,
  Wallet,
  Shield,
  Settings,
  ArrowRight,
  Microscope,
  Wand2,
  MessageSquare,
  History,
  Briefcase,
  CandlestickChart,
} from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import type { CachedStock, ListResult, WatchlistItem } from "@/lib/types";

// ─────────────────────────────────────────────────────────── //
// 1) 静态命令（页面跳转）
// ─────────────────────────────────────────────────────────── //
interface NavCommand {
  kind: "nav";
  id: string;
  label: string;
  hint?: string;
  href: string;
  icon: typeof LayoutDashboard;
  keywords: string[];
}

const NAV_COMMANDS: NavCommand[] = [
  { kind: "nav", id: "dashboard", label: "控制台", hint: "总览首页", href: "/dashboard", icon: LayoutDashboard, keywords: ["dashboard", "控制台", "总览", "首页"] },
  { kind: "nav", id: "market", label: "行情", hint: "自选列表 + K 线", href: "/market", icon: TrendingUp, keywords: ["market", "行情", "watchlist", "kline", "k线", "自选"] },
  { kind: "nav", id: "research", label: "研究", hint: "评分扫描 + 因子 + 剧本", href: "/research", icon: Microscope, keywords: ["research", "研究", "scan", "factor", "playbook"] },
  { kind: "nav", id: "strategies", label: "交易策略", hint: "内置 + AI 策略管理", href: "/strategies", icon: Wand2, keywords: ["strategy", "策略", "ai", "llm", "dsl", "内置", "交易"] },
  { kind: "nav", id: "chat", label: "AI 问股", hint: "工具调用 · 数据来源引用", href: "/chat", icon: MessageSquare, keywords: ["ai", "chat", "问股", "qa", "对话"] },
  { kind: "nav", id: "backtest", label: "策略评测", hint: "单股 / 组合 / 寻优 / 全表（cerebro 快速）", href: "/backtest", icon: Activity, keywords: ["backtest", "回测", "评测", "单股", "组合", "optimize", "寻优", "网格", "sweep"] },
  { kind: "nav", id: "replay", label: "实盘演练", hint: "真账户 / 真飞书沙盒 / 时间机器", href: "/replay", icon: History, keywords: ["replay", "回放", "演练", "时间机器", "盘中", "live-day"] },
  { kind: "nav", id: "signals", label: "信号", hint: "当日扫描结果", href: "/signals", icon: Radio, keywords: ["signals", "信号", "扫描", "scan"] },
  { kind: "nav", id: "accounts", label: "账户", hint: "多账户 · 持仓 + 流水", href: "/accounts", icon: Briefcase, keywords: ["account", "账户", "持仓", "positions", "trades", "流水"] },
  { kind: "nav", id: "risk", label: "风控", hint: "黑名单 + 阈值", href: "/risk", icon: Shield, keywords: ["risk", "风控", "blacklist", "黑名单"] },
  { kind: "nav", id: "settings", label: "设置", hint: "配置 + 环境变量 + 系统健康", href: "/settings", icon: Settings, keywords: ["settings", "设置", "config", "env"] },
];

// ─────────────────────────────────────────────────────────── //
// 2) 动态命令（股票搜索）
// ─────────────────────────────────────────────────────────── //
interface StockCommand {
  kind: "stock";
  id: string;
  code: string;
  name: string;
  source: "watchlist" | "cached";
}

type Command = NavCommand | StockCommand;

interface Props {
  open: boolean;
  onClose: () => void;
}

export function CommandPalette({ open, onClose }: Props) {
  const router = useRouter();
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  // 自选列表 / 已缓存股票一次性拉好缓存（数量级 < 100）
  const watchlist = useQuery({
    queryKey: ["palette", "watchlist"],
    queryFn: () => api<ListResult<WatchlistItem>>("/api/market/watchlist"),
    enabled: open,
    staleTime: 5 * 60_000,
  });
  const cached = useQuery({
    queryKey: ["palette", "cached"],
    queryFn: () => api<ListResult<CachedStock>>("/api/market/stocks/cached?limit=200"),
    enabled: open,
    staleTime: 5 * 60_000,
  });

  // 把 watchlist + cached 合并为搜索源（dedupe by code）
  const stockCommands = useMemo<StockCommand[]>(() => {
    const seen = new Set<string>();
    const out: StockCommand[] = [];
    for (const w of watchlist.data?.items ?? []) {
      if (!w.code || seen.has(w.code)) continue;
      seen.add(w.code);
      out.push({ kind: "stock", id: `wl-${w.code}`, code: w.code, name: w.name || "", source: "watchlist" });
    }
    for (const c of cached.data?.items ?? []) {
      if (!c.code || seen.has(c.code)) continue;
      seen.add(c.code);
      out.push({ kind: "stock", id: `c-${c.code}`, code: c.code, name: c.name || "", source: "cached" });
    }
    return out;
  }, [watchlist.data, cached.data]);

  const list = useMemo<Command[]>(() => {
    const needle = q.trim().toLowerCase();
    if (!needle) return NAV_COMMANDS;
    const matchedNav = NAV_COMMANDS.filter((c) =>
      [c.label, c.hint ?? "", ...c.keywords].join(" ").toLowerCase().includes(needle),
    );
    // 数字优先按 code 前缀匹配（短码 / 完整码）
    const isNumeric = /^[0-9]/.test(needle);
    const matchedStocks = stockCommands.filter((s) => {
      const codeHit = s.code.toLowerCase().includes(needle);
      const nameHit = s.name.toLowerCase().includes(needle);
      return codeHit || (!isNumeric && nameHit);
    });
    matchedStocks.sort((a, b) => {
      // 完整码精确匹配最优先
      if (a.code === needle) return -1;
      if (b.code === needle) return 1;
      // code 前缀匹配次之
      const aPrefix = a.code.startsWith(needle);
      const bPrefix = b.code.startsWith(needle);
      if (aPrefix && !bPrefix) return -1;
      if (!aPrefix && bPrefix) return 1;
      return a.code.localeCompare(b.code);
    });
    return [...matchedNav, ...matchedStocks.slice(0, 30)];
  }, [q, stockCommands]);

  useEffect(() => {
    if (open) {
      setQ("");
      setActive(0);
      requestAnimationFrame(() => inputRef.current?.focus());
    }
  }, [open]);

  useEffect(() => {
    setActive(0);
  }, [q]);

  const choose = useCallback(
    (cmd: Command) => {
      onClose();
      if (cmd.kind === "nav") {
        router.push(cmd.href);
      } else {
        // 股票 → 跳行情 K 线详情
        router.push(`/market?code=${cmd.code}`);
      }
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
        className="w-full max-w-[600px] bg-elevated border border-line"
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
          placeholder="跳转页面 / 搜索股票（代码 600519 或名称 茅台）…"
          className="w-full h-11 px-4 bg-transparent border-b border-line-subtle text-[13px] text-ink-primary placeholder:text-ink-tertiary focus:outline-none"
        />
        <ul className="max-h-[60vh] overflow-y-auto py-1.5">
          {list.length === 0 && (
            <li className="px-4 py-6 text-center text-[12px] text-ink-tertiary">
              无匹配项
            </li>
          )}
          {list.map((cmd, i) => {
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
                  {cmd.kind === "nav" ? (
                    <NavRow cmd={cmd} active={isActive} />
                  ) : (
                    <StockRow cmd={cmd} active={isActive} />
                  )}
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
            <kbd>↑</kbd> <kbd>↓</kbd> 导航
          </span>
          <span className="flex items-center gap-1.5">
            <kbd>↵</kbd> 打开
          </span>
          <span className="flex items-center gap-1.5">
            <kbd>esc</kbd> 关闭
          </span>
        </div>
      </div>
    </div>
  );
}

function NavRow({ cmd, active }: { cmd: NavCommand; active: boolean }) {
  const Icon = cmd.icon;
  return (
    <>
      <Icon
        className={cn(
          "w-3.5 h-3.5 flex-shrink-0",
          active ? "text-accent" : "text-ink-tertiary",
        )}
        strokeWidth={1.5}
      />
      <span className="flex-1 min-w-0">
        <span className="text-[12.5px] font-medium">{cmd.label}</span>
        {cmd.hint && (
          <span className="ml-2 mono text-[10.5px] text-ink-tertiary">
            {cmd.hint}
          </span>
        )}
      </span>
    </>
  );
}

function StockRow({ cmd, active }: { cmd: StockCommand; active: boolean }) {
  return (
    <>
      <CandlestickChart
        className={cn(
          "w-3.5 h-3.5 flex-shrink-0",
          active ? "text-accent" : "text-ink-tertiary",
        )}
        strokeWidth={1.5}
      />
      <span className="flex-1 min-w-0 flex items-center gap-2">
        <span className="mono text-[12.5px] text-ink-primary">{cmd.code}</span>
        <span className="text-[12px] text-ink-secondary truncate">
          {cmd.name || "—"}
        </span>
        <span
          className={cn(
            "ml-auto mono text-[9.5px] tracking-wider uppercase",
            cmd.source === "watchlist" ? "text-accent" : "text-ink-muted",
          )}
        >
          {cmd.source === "watchlist" ? "自选" : "缓存"}
        </span>
      </span>
    </>
  );
}
