"use client";

import { useEffect, useState, type ReactNode } from "react";
import { ApiError, api, getApiToken, setApiToken } from "@/lib/api";

/**
 * 首次访问时弹出输入 token 的覆盖层。
 * Token 校验通过后才落 localStorage，避免无效 token 被错误"登入"。
 *
 * 这是开发期最简单方案；生产可换 OAuth / 反向代理注入。
 */
export function TokenGate({ children }: { children: ReactNode }) {
  const [hasToken, setHasToken] = useState<boolean | null>(null);
  const [input, setInput] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    setHasToken(Boolean(getApiToken()));
  }, []);

  if (hasToken === null) return null; // 等水合

  if (!hasToken) {
    const handleSubmit = async (e: React.FormEvent) => {
      e.preventDefault();
      const trimmed = input.trim();
      if (!trimmed || submitting) return;
      setSubmitting(true);
      setErrorMsg(null);
      try {
        // 用提交的 token 直接打验签端点；不用 getApiToken，因为还没存
        await api("/api/auth/verify", {
          requireAuth: false,
          headers: { Authorization: `Bearer ${trimmed}` },
        });
        setApiToken(trimmed);
        setHasToken(true);
      } catch (err: unknown) {
        if (err instanceof ApiError && err.status === 401) {
          setErrorMsg("Token 无效，请检查后重试");
        } else if (err instanceof ApiError) {
          setErrorMsg(`登录失败：${err.message}`);
        } else {
          setErrorMsg("登录失败：无法连接后端，请确认 uvicorn 已启动");
        }
      } finally {
        setSubmitting(false);
      }
    };

    return (
      <div className="fixed inset-0 z-50 flex items-center justify-center bg-base/90 backdrop-blur">
        <form
          onSubmit={handleSubmit}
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
              校验通过后才会存到浏览器 localStorage。
            </p>
          </div>

          <input
            autoFocus
            type="password"
            value={input}
            onChange={(e) => {
              setInput(e.target.value);
              if (errorMsg) setErrorMsg(null);
            }}
            placeholder="粘贴 Bearer Token"
            disabled={submitting}
            className="w-full h-9 px-3 mono text-[12px] bg-base border border-line text-ink-primary placeholder:text-ink-tertiary focus:outline-none focus:border-accent disabled:opacity-60"
          />

          {errorMsg && (
            <div className="mt-2 text-[11.5px] text-down border border-down/40 bg-down/10 px-2.5 py-1.5">
              {errorMsg}
            </div>
          )}

          <button
            type="submit"
            disabled={!input.trim() || submitting}
            className="mt-3 w-full h-9 bg-accent hover:bg-accent-hover text-base text-[13px] font-medium disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {submitting ? "校验中…" : "登入"}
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
