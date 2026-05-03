"use client";

import { useEffect, useState, type ReactNode } from "react";
import { getApiToken, setApiToken } from "@/lib/api";

/**
 * 首次访问时弹出输入 token 的覆盖层。
 * Token 存到 localStorage，刷新后保留。
 *
 * 这是开发期最简单方案；生产可换 OAuth / 反向代理注入。
 */
export function TokenGate({ children }: { children: ReactNode }) {
  const [hasToken, setHasToken] = useState<boolean | null>(null);
  const [input, setInput] = useState("");

  useEffect(() => {
    setHasToken(Boolean(getApiToken()));
  }, []);

  if (hasToken === null) return null; // 等水合

  if (!hasToken) {
    return (
      <div className="fixed inset-0 z-50 flex items-center justify-center bg-base/90 backdrop-blur">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const trimmed = input.trim();
            if (!trimmed) return;
            setApiToken(trimmed);
            setHasToken(true);
          }}
          className="w-[420px] max-w-[calc(100vw-32px)] bg-surface border border-line-subtle p-5 sm:p-6"
        >
          <div className="mb-4">
            <div className="text-[11px] mono tracking-wider text-ink-tertiary mb-1">
              QUANT TERMINAL · LOCAL
            </div>
            <h1 className="text-[18px] font-medium tracking-tight">
              输入 API Token
            </h1>
            <p className="text-[12px] text-ink-tertiary mt-1.5">
              本地后端 (uvicorn) 启动时会在控制台打印 token。
              填进来后存在浏览器 localStorage，刷新保留。
            </p>
          </div>

          <input
            autoFocus
            type="password"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="粘贴 Bearer Token"
            className="w-full h-9 px-3 mono text-[12px] bg-base border border-line text-ink-primary placeholder:text-ink-muted focus:outline-none focus:border-accent"
          />

          <button
            type="submit"
            disabled={!input.trim()}
            className="mt-3 w-full h-9 bg-accent hover:bg-accent-hover text-base text-[13px] font-medium disabled:opacity-50 disabled:cursor-not-allowed"
          >
            登入
          </button>

          <div className="mt-4 mono text-[10.5px] text-ink-tertiary leading-relaxed">
            提示：终端 export QT_API_TOKEN=&quot;...&quot; 后启动 uvicorn，
            可避免每次随机生成。
          </div>
        </form>
      </div>
    );
  }

  return <>{children}</>;
}
