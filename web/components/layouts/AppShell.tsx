"use client";

import { useEffect, useState, type ReactNode } from "react";
import { Sidebar } from "./Sidebar";
import { TopBar } from "./TopBar";
import { TickerTape } from "@/components/domain/TickerTape";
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

  return (
    <div className="flex h-screen overflow-hidden">
      <Sidebar
        mobileOpen={mobileOpen}
        onMobileClose={() => setMobileOpen(false)}
      />
      <main className="flex-1 overflow-y-auto bg-base min-w-0">
        <TickerTape />
        <TopBar
          onMenuClick={() => setMobileOpen(true)}
          onCommandClick={() => setPaletteOpen(true)}
        />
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
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
      />
    </div>
  );
}
