"use client";

import { useEffect, useRef, useState } from "react";

import { api } from "@/lib/api";

interface StockSuggestion {
  code: string;
  name: string;
}

interface StockCodeInputProps {
  /** 6 位代码字符串；空字符串 = 未填写 */
  value: string;
  onChange: (code: string) => void;
  /** 建议同时回写名称（用于显示）；可选 */
  onSelect?: (suggestion: StockSuggestion) => void;
  placeholder?: string;
  /** 限制宽度；默认 ``w-full`` */
  className?: string;
  /** input 自身样式覆盖，少用；默认与项目其它输入一致 */
  inputClassName?: string;
  /** 是否禁用 */
  disabled?: boolean;
  /** 自动聚焦 */
  autoFocus?: boolean;
}

const DEFAULT_INPUT_CLS =
  "w-full h-8 px-2.5 mono text-[12px] bg-base border border-line-subtle text-ink-primary focus:outline-none focus:border-accent placeholder:text-ink-tertiary";

/**
 * 标的代码输入框 + 自动补全.
 *
 * - 输入 ≥1 个字符（数字前缀 / 名称片段）后，debounce 200ms 调
 *   ``GET /api/market/stocks/search`` 拉建议列表.
 * - ↑/↓ 切换、Enter 选中、Esc 关闭；点击建议项也会选中.
 * - 选中后把代码写回 ``value``，并通过 ``onSelect`` 暴露完整建议项.
 */
export function StockCodeInput({
  value,
  onChange,
  onSelect,
  placeholder = "代码或名称（如 600506 / 茅台）",
  className,
  inputClassName,
  disabled,
  autoFocus,
}: StockCodeInputProps) {
  const [suggestions, setSuggestions] = useState<StockSuggestion[]>([]);
  const [open, setOpen] = useState(false);
  const [highlight, setHighlight] = useState(0);
  const [loading, setLoading] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // 模糊搜索（debounce 200ms）
  useEffect(() => {
    const q = value.trim();
    if (!q) {
      setSuggestions([]);
      return;
    }
    const handle = window.setTimeout(async () => {
      setLoading(true);
      try {
        const res = await api<{ items: StockSuggestion[]; total: number }>(
          `/api/market/stocks/search?q=${encodeURIComponent(q)}&limit=20`
        );
        setSuggestions(res.items || []);
        setHighlight(0);
      } catch {
        setSuggestions([]);
      } finally {
        setLoading(false);
      }
    }, 200);
    return () => window.clearTimeout(handle);
  }, [value]);

  // 点击外部关闭
  useEffect(() => {
    function onDoc(e: MouseEvent) {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    }
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, []);

  function pick(s: StockSuggestion) {
    onChange(s.code);
    onSelect?.(s);
    setOpen(false);
    inputRef.current?.blur();
  }

  function onKey(e: React.KeyboardEvent<HTMLInputElement>) {
    if (!open || suggestions.length === 0) {
      if (e.key === "Enter") setOpen(false);
      return;
    }
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setHighlight((h) => (h + 1) % suggestions.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setHighlight((h) => (h - 1 + suggestions.length) % suggestions.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      const pick0 = suggestions[highlight];
      if (pick0) pick(pick0);
    } else if (e.key === "Escape") {
      setOpen(false);
    }
  }

  const showDropdown =
    open && (suggestions.length > 0 || (loading && value.trim().length > 0));

  return (
    <div ref={wrapRef} className={className ?? "w-full relative"}>
      <input
        ref={inputRef}
        type="text"
        value={value}
        autoFocus={autoFocus}
        disabled={disabled}
        onChange={(e) => {
          onChange(e.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onKeyDown={onKey}
        placeholder={placeholder}
        className={inputClassName ?? DEFAULT_INPUT_CLS}
        autoComplete="off"
        spellCheck={false}
      />
      {showDropdown && (
        <div
          className="absolute left-0 right-0 mt-1 z-50 bg-elevated border border-line-subtle max-h-[280px] overflow-y-auto"
          role="listbox"
        >
          {loading && suggestions.length === 0 && (
            <div className="px-2.5 py-2 text-[11.5px] text-ink-tertiary mono">
              搜索中…
            </div>
          )}
          {suggestions.map((s, i) => (
            <button
              type="button"
              key={s.code}
              role="option"
              aria-selected={i === highlight}
              onMouseDown={(e) => {
                // mousedown 防止 input 先 onBlur 关掉 dropdown
                e.preventDefault();
                pick(s);
              }}
              onMouseEnter={() => setHighlight(i)}
              className={`w-full text-left px-2.5 py-1.5 flex items-center gap-2 cursor-pointer ${
                i === highlight
                  ? "bg-line-subtle text-ink-primary"
                  : "text-ink-secondary hover:bg-line-subtle/60"
              }`}
            >
              <span className="mono text-[12px] text-ink-primary tabular-nums w-[60px]">
                {s.code}
              </span>
              <span className="text-[12px] truncate">{s.name}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
