"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  LayoutDashboard,
  TrendingUp,
  Activity,
  Radio,
  Wallet,
  Shield,
  Settings,
  ChevronsUpDown,
} from "lucide-react";
import { cn } from "@/lib/cn";

interface NavItem {
  label: string;
  href: string;
  icon: typeof LayoutDashboard;
  badge?: { text: string; tone?: "default" | "up" | "down" };
}

const NAV: NavItem[] = [
  { label: "Dashboard", href: "/dashboard", icon: LayoutDashboard },
  { label: "Market", href: "/market", icon: TrendingUp },
  { label: "Backtest", href: "/backtest", icon: Activity },
  { label: "Signals", href: "/signals", icon: Radio },
  { label: "Account", href: "/account", icon: Wallet },
  { label: "Risk", href: "/risk", icon: Shield },
  { label: "Settings", href: "/settings", icon: Settings },
];

export function Sidebar() {
  const pathname = usePathname() ?? "/";

  return (
    <aside className="w-[208px] flex-shrink-0 border-r border-line-subtle bg-base flex flex-col">
      {/* Brand */}
      <div className="h-12 flex items-center px-4 border-b border-line-subtle">
        <div className="w-6 h-6 border border-line-strong flex items-center justify-center mr-2.5">
          <span className="mono text-[9px] font-medium">QT</span>
        </div>
        <div className="flex-1 min-w-0">
          <div className="text-[12px] font-medium leading-tight">
            Quant Terminal
          </div>
          <div className="text-[9.5px] mono text-ink-tertiary leading-tight">
            v0.1.0 · LOCAL
          </div>
        </div>
      </div>

      {/* Workspace */}
      <div className="px-3 pt-3 pb-1">
        <span className="label-caps">Workspace</span>
      </div>
      <nav className="px-1.5 space-y-px">
        {NAV.map((item) => {
          const active =
            pathname === item.href || pathname.startsWith(`${item.href}/`);
          const Icon = item.icon;
          return (
            <Link
              key={item.href}
              href={item.href}
              className={cn(
                "flex items-center gap-2.5 px-2.5 py-1.5 rounded-none text-[12.5px] border-l-2 border-transparent transition-colors",
                active
                  ? "bg-accent/[0.06] text-ink-primary border-l-accent"
                  : "text-ink-secondary hover:bg-elevated hover:text-ink-primary",
              )}
            >
              <Icon className="w-3.5 h-3.5" strokeWidth={1.5} />
              <span className="flex-1">{item.label}</span>
              {item.badge && (
                <span
                  className={cn(
                    "mono text-[10px] px-1.5 h-4 inline-flex items-center rounded-sm",
                    item.badge.tone === "up"
                      ? "bg-up/15 text-up"
                      : item.badge.tone === "down"
                        ? "bg-down/15 text-down"
                        : "bg-elevated text-ink-secondary border border-line-subtle",
                  )}
                >
                  {item.badge.text}
                </span>
              )}
            </Link>
          );
        })}
      </nav>

      {/* Status rail */}
      <div className="flex-1" />
      <div className="border-t border-line-subtle px-3 py-2 space-y-1">
        <StatusRow label="DATA" tone="g" />
        <StatusRow label="BROKER" tone="g" />
        <StatusRow label="FEISHU" tone="g" />
        <StatusRow label="CRON" tone="g" />
      </div>

      {/* Account selector */}
      <div className="border-t border-line-subtle px-3 py-2 flex items-center gap-2.5">
        <div className="w-6 h-6 bg-elevated border border-line flex items-center justify-center mono text-[10px]">
          P
        </div>
        <div className="flex-1 min-w-0 leading-tight">
          <div className="text-[11.5px] font-medium">PAPER · single user</div>
          <div className="mono text-[10px] text-ink-tertiary">paper local</div>
        </div>
        <ChevronsUpDown className="w-3.5 h-3.5 text-ink-tertiary" strokeWidth={1.5} />
      </div>
    </aside>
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
