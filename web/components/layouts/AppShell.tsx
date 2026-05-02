"use client";

import { useEffect, useState, type ReactNode } from "react";
import { Sidebar } from "./Sidebar";
import { TopBar } from "./TopBar";
// TickerTape 暂时隐藏（产品决定 — 让顶部更安静）；保留 import 防止后续重启用
// import { TickerTape } from "@/components/domain/TickerTape";
import { CommandPalette } from "@/components/CommandPalette";

export function AppShell({ children }: { children: ReactNode }) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);

  // 全局 ⌘K / Ctrl+K 切换命令面板
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // 布局结构（与 design-system "顶部不可滚出"约束一致）：
  //   横向：sidebar | content-column
  //   content-column 是 flex-col：[TopBar][main(scroll)]
  //   关键点：滚动只发生在 <main> 内，TopBar 在 main 之上但同列，
  //   所以页面滚动时这条 bar 永远不会被滚出视口。
  return (
    <div className="flex h-screen overflow-hidden">
      <Sidebar
        mobileOpen={mobileOpen}
        onMobileClose={() => setMobileOpen(false)}
      />
      <div className="flex-1 flex flex-col min-w-0 bg-base">
        <TopBar
          onMenuClick={() => setMobileOpen(true)}
          onCommandClick={() => setPaletteOpen(true)}
        />
        <main className="flex-1 overflow-y-auto min-w-0">
          {/*
            自适应宽度：
            - <= 1920：填满，左对齐（宽屏不浪费像素）
            - >  1920：max-w-[1920px] 居中（4K/超宽屏避免行长过宽影响阅读）
            内边距随屏幕递进：4/5/6/8/10
          */}
          <div className="px-4 sm:px-5 md:px-6 xl:px-8 2xl:px-10 py-4 sm:py-5 max-w-[1920px] mx-auto">
            {children}
          </div>
        </main>
      </div>
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
      />
    </div>
  );
}
