"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import {
  LayoutDashboard,
  TrendingUp,
  Activity,
  Radio,
  Briefcase,
  Shield,
  Settings,
  Microscope,
  History,
  ChevronsUpDown,
  ChevronLeft,
  ChevronRight,
  LogOut,
  MessageSquare,
  Wand2,
  Waves,
  X,
} from "lucide-react";
import { clearApiToken } from "@/lib/api";
import { cn } from "@/lib/cn";
import { api } from "@/lib/api";
interface UnreadCount {
  eod: number;
  intraday: number;
  total: number;
  as_of: string;
}

const COLLAPSE_STORAGE_KEY = "qt.sidebar.collapsed.v1";

interface NavItem {
  label: string;
  href: string;
  icon: typeof LayoutDashboard;
}

const NAV: NavItem[] = [
  { label: "控制台", href: "/dashboard", icon: LayoutDashboard },
  { label: "行情", href: "/market", icon: TrendingUp },
  { label: "板块资金", href: "/sectors", icon: Waves },
  { label: "研究", href: "/research", icon: Microscope },
  { label: "交易策略", href: "/strategies", icon: Wand2 },
  { label: "AI 问股", href: "/chat", icon: MessageSquare },
  { label: "策略评测", href: "/backtest", icon: Activity },
  { label: "实盘演练", href: "/replay", icon: History },
  { label: "信号", href: "/signals", icon: Radio },
  { label: "账户", href: "/accounts", icon: Briefcase },
  { label: "风控", href: "/risk", icon: Shield },
  { label: "设置", href: "/settings", icon: Settings },
];

interface SidebarProps {
  /** 移动端 drawer 是否打开（lg 以上忽略，默认显示） */
  mobileOpen?: boolean;
  /** drawer 关闭回调（点导航 / 点遮罩 / 点关闭按钮） */
  onMobileClose?: () => void;
}

export function Sidebar({ mobileOpen = false, onMobileClose }: SidebarProps) {
  const pathname = usePathname() ?? "/";

  // 折叠态：localStorage 持久化；mobileOpen 时强制展开（drawer 形态不能折叠）
  const [collapsed, setCollapsed] = useState(false);
  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(COLLAPSE_STORAGE_KEY);
      if (raw === "1") setCollapsed(true);
    } catch {
      // localStorage 不可用（隐身模式）—— 静默
    }
  }, []);
  const toggleCollapsed = () => {
    setCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(COLLAPSE_STORAGE_KEY, next ? "1" : "0");
      } catch {
        // ignore
      }
      return next;
    });
  };
  // mobile drawer 形态强制展开
  const isCollapsed = collapsed && !mobileOpen;

  // 信号菜单徽章：今日"未读"数（read_at IS NULL，EOD + intraday 分别计）。
  // 旧实现把 ScanResult.passed / IntradayScanResult.total 当徽章来源，会导致
  // "看过了红点也不消失"；现在用 /unread-count 让点开过的信号自动从徽章扣除。
  const unread = useQuery({
    queryKey: ["signals", "unread-count"],
    queryFn: () => api<UnreadCount>("/api/signals/unread-count"),
    refetchInterval: 30_000,
    staleTime: 10_000,
  });
  const eodUnread = unread.data?.eod ?? 0;
  const intradayUnread = unread.data?.intraday ?? 0;
  const totalUnread = unread.data?.total ?? 0;

  return (
    <>
      {/* 移动端遮罩层 */}
      {mobileOpen && (
        <button
          type="button"
          aria-label="关闭菜单"
          onClick={onMobileClose}
          className="lg:hidden fixed inset-0 z-40 bg-base/70 backdrop-blur-sm"
        />
      )}

      <aside
        className={cn(
          "group/aside relative flex-shrink-0 border-r border-line-subtle bg-base flex flex-col",
          isCollapsed ? "w-14" : "w-[208px]",
          "transition-[width] duration-150 ease-out",
          // lg 以上：参与 flex 布局
          "lg:static lg:translate-x-0",
          // 小屏：fixed drawer，根据 mobileOpen 滑入滑出
          "fixed inset-y-0 left-0 z-50 transform transition-transform duration-200 ease-out lg:transition-none",
          mobileOpen ? "translate-x-0" : "-translate-x-full lg:translate-x-0",
        )}
      >
        {/* 折叠/展开按钮 —— 钉在右边线垂直居中（Linear 风格），仅 lg+ 显示 */}
        <button
          type="button"
          aria-label={isCollapsed ? "展开侧边栏" : "折叠侧边栏"}
          aria-pressed={isCollapsed}
          title={isCollapsed ? "展开侧边栏" : "折叠侧边栏"}
          onClick={toggleCollapsed}
          className={cn(
            "hidden lg:flex absolute top-1/2 -translate-y-1/2 right-0 translate-x-1/2 z-30",
            "w-[20px] h-[20px] items-center justify-center rounded-full",
            "bg-base border border-line-subtle shadow-[0_1px_3px_rgba(0,0,0,0.4)]",
            "text-ink-tertiary hover:text-ink-primary hover:border-line hover:bg-elevated",
            "transition-opacity duration-150",
            // 默认半透明，hover 侧边栏 / 聚焦按钮时完全显形
            "opacity-30 group-hover/aside:opacity-100 focus:opacity-100",
          )}
        >
          {isCollapsed ? (
            <ChevronRight className="w-3 h-3" strokeWidth={2} />
          ) : (
            <ChevronLeft className="w-3 h-3" strokeWidth={2} />
          )}
        </button>
        {/* Brand */}
        <div
          className={cn(
            "h-12 flex items-center border-b border-line-subtle",
            isCollapsed ? "px-2 justify-center" : "px-4",
          )}
        >
          <div
            className={cn(
              "w-6 h-6 border border-line-strong flex items-center justify-center flex-shrink-0",
              !isCollapsed && "mr-2.5",
            )}
          >
            <span className="mono text-[9px] font-medium">QT</span>
          </div>
          {!isCollapsed && (
            <div className="flex-1 min-w-0">
              <div className="text-[12px] font-medium leading-tight">
                Quant Terminal
              </div>
              <div className="text-[9.5px] mono text-ink-tertiary leading-tight">
                v0.1.0 · LOCAL
              </div>
            </div>
          )}
          {/* 移动端关闭按钮 */}
          <button
            type="button"
            aria-label="关闭菜单"
            onClick={onMobileClose}
            className="lg:hidden w-7 h-7 -mr-1.5 flex items-center justify-center text-ink-tertiary hover:text-ink-primary"
          >
            <X className="w-4 h-4" strokeWidth={1.5} />
          </button>
        </div>

        {/* Workspace */}
        {!isCollapsed && (
          <div className="px-3 pt-3 pb-1">
            <span className="label-caps">工作区</span>
          </div>
        )}
        <nav className={cn("space-y-px", isCollapsed ? "px-1.5 pt-2" : "px-1.5")}>
          {NAV.map((item) => {
            const active =
              pathname === item.href || pathname.startsWith(`${item.href}/`);
            const Icon = item.icon;
            const showSignalsBadge =
              item.href === "/signals" && totalUnread > 0;
            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={onMobileClose}
                className={cn(
                  "group/nav flex items-center rounded-none text-[12.5px] border-l-2 border-transparent transition-colors relative",
                  isCollapsed
                    ? "justify-center h-9 px-0"
                    : "gap-2.5 px-2.5 py-1.5",
                  active
                    ? "bg-accent/[0.06] text-ink-primary border-l-accent"
                    : "text-ink-secondary hover:bg-elevated hover:text-ink-primary",
                )}
              >
                <Icon className="w-3.5 h-3.5 flex-shrink-0" strokeWidth={1.5} />
                {!isCollapsed && <span className="flex-1">{item.label}</span>}
                {!isCollapsed && showSignalsBadge && (
                  <span className="flex items-center gap-1">
                    {eodUnread > 0 && (
                      <span
                        title={`EOD 未读 ${eodUnread}`}
                        className="mono text-[9.5px] px-1 h-3.5 inline-flex items-center bg-up/15 text-up"
                      >
                        {eodUnread}
                      </span>
                    )}
                    {intradayUnread > 0 && (
                      <span
                        title={`盘中未读 ${intradayUnread}`}
                        className="mono text-[9.5px] px-1 h-3.5 inline-flex items-center bg-accent/15 text-accent"
                      >
                        {intradayUnread}
                      </span>
                    )}
                  </span>
                )}
                {/* 折叠态：未读圆点 —— 盘中优先(强调色)；只 EOD 时绿色 */}
                {isCollapsed && showSignalsBadge && (
                  <span
                    aria-hidden="true"
                    className={cn(
                      "absolute top-1.5 right-2 w-1.5 h-1.5 rounded-full",
                      intradayUnread > 0 ? "bg-accent" : "bg-up",
                    )}
                  />
                )}
                {/* 折叠态：悬浮显示模块名 + 信号徽章 */}
                {isCollapsed && (
                  <span
                    role="tooltip"
                    className={cn(
                      "pointer-events-none absolute left-full top-1/2 -translate-y-1/2 ml-2",
                      "z-[60] whitespace-nowrap",
                      "px-2 h-7 inline-flex items-center gap-1.5",
                      "bg-elevated border border-line text-ink-primary text-[11.5px]",
                      "shadow-[0_4px_12px_rgba(0,0,0,0.35)]",
                      "opacity-0 -translate-x-1 group-hover/nav:opacity-100 group-hover/nav:translate-x-0 transition-all duration-100 ease-out",
                    )}
                  >
                    {item.label}
                    {showSignalsBadge && (
                      <span className="flex items-center gap-1 mono text-[9.5px]">
                        {eodUnread > 0 && (
                          <span className="px-1 h-3.5 inline-flex items-center bg-up/15 text-up">
                            {eodUnread}
                          </span>
                        )}
                        {intradayUnread > 0 && (
                          <span className="px-1 h-3.5 inline-flex items-center bg-accent/15 text-accent">
                            {intradayUnread}
                          </span>
                        )}
                      </span>
                    )}
                  </span>
                )}
              </Link>
            );
          })}
        </nav>

        {/* Status rail */}
        <div className="flex-1" />
        {!isCollapsed ? (
          <div className="border-t border-line-subtle px-3 py-2 space-y-1">
            <StatusRow label="DATA" tone="g" />
            <StatusRow label="BROKER" tone="g" />
            <StatusRow label="FEISHU" tone="g" />
            <StatusRow label="CRON" tone="g" />
          </div>
        ) : (
          <div
            className="border-t border-line-subtle px-2 py-2 flex items-center justify-center gap-1"
            title="DATA · BROKER · FEISHU · CRON 全部 ok"
          >
            <span className="status-dot" style={{ width: 6, height: 6 }} />
            <span className="status-dot" style={{ width: 6, height: 6 }} />
            <span className="status-dot" style={{ width: 6, height: 6 }} />
            <span className="status-dot" style={{ width: 6, height: 6 }} />
          </div>
        )}

        {/* Account selector */}
        <AccountMenu collapsed={isCollapsed} />
      </aside>
    </>
  );
}

// ─────────────────────────────────────────────────────────── //
// 账户菜单 —— 点开后浮出"退出登录"
// ─────────────────────────────────────────────────────────── //
function AccountMenu({ collapsed }: { collapsed: boolean }) {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement | null>(null);

  // 点外部 / Esc → 关闭
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const handleLogout = () => {
    setOpen(false);
    clearApiToken();
    // TokenGate 是基于初次挂载读 token —— 直接 reload 让其重渲染并显示登录页
    window.location.reload();
  };

  return (
    <div ref={wrapRef} className="relative border-t border-line-subtle">
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        title={collapsed ? "PAPER · single user" : undefined}
        className={cn(
          "w-full py-2 flex items-center text-left transition-colors",
          collapsed ? "px-2 justify-center" : "px-3 gap-2.5",
          "hover:bg-elevated/40",
          open && "bg-elevated/40",
        )}
      >
        <div className="w-6 h-6 bg-elevated border border-line flex items-center justify-center mono text-[10px] flex-shrink-0">
          P
        </div>
        {!collapsed && (
          <>
            <div className="flex-1 min-w-0 leading-tight">
              <div className="text-[11.5px] font-medium">PAPER · single user</div>
              <div className="mono text-[10px] text-ink-tertiary">paper local</div>
            </div>
            <ChevronsUpDown
              className="w-3.5 h-3.5 text-ink-tertiary"
              strokeWidth={1.5}
            />
          </>
        )}
      </button>

      {open && (
        <div
          role="menu"
          className={cn(
            "absolute z-50 bottom-full mb-1 bg-elevated border border-line shadow-[0_6px_20px_rgba(0,0,0,0.45)]",
            collapsed
              ? "left-full ml-1 w-[160px]"
              : "left-2 right-2",
          )}
        >
          <button
            type="button"
            role="menuitem"
            onClick={handleLogout}
            className={cn(
              "w-full px-3 h-9 flex items-center gap-2 text-[12px]",
              "text-ink-secondary hover:bg-base hover:text-down",
            )}
          >
            <LogOut className="w-3.5 h-3.5" strokeWidth={1.5} />
            <span>退出登录</span>
          </button>
        </div>
      )}
    </div>
  );
}

function StatusRow({ label, tone }: { label: string; tone: "g" | "a" | "r" }) {
  return (
    <div className="flex items-center justify-between text-[10.5px] mono">
      <span className="text-ink-tertiary">{label}</span>
      <div className="flex items-center gap-1.5">
        <span
          className={cn(
            "status-dot",
            tone === "a" && "amber",
            tone === "r" && "red",
          )}
          style={{ width: 6, height: 6 }}
        />
        <span className="text-ink-secondary">ok</span>
      </div>
    </div>
  );
}
