"use client";

import { ChevronDown, Check } from "lucide-react";
import {
  Children,
  isValidElement,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { cn } from "@/lib/cn";

type Size = "sm" | "md";

export interface SelectOption<V extends string = string> {
  value: V;
  label: ReactNode;
  disabled?: boolean;
}

export interface SelectProps<V extends string = string> {
  value: V;
  /** 选中变化回调；接收**新 value 字符串**（非 native event） */
  onChange?: (value: V) => void;
  /** 选项也可用 ``<option value="…">…</option>`` 子元素声明（与 native 习惯一致） */
  children?: ReactNode;
  /** 或显式传 options 数组 */
  options?: SelectOption<V>[];
  /** sm = h-7（分页器 / 工具栏）/ md = h-8（默认） */
  size?: Size;
  /** 包装容器 className（控制宽度等） */
  wrapperClassName?: string;
  /** 触发器 className */
  className?: string;
  placeholder?: string;
  disabled?: boolean;
  name?: string;
  id?: string;
  "aria-label"?: string;
}

/**
 * 完全自绘的下拉框 — 系统级视觉一致.
 *
 * **不再使用 native ``<select>``**。原生 select 即使套 ``appearance: none``，
 * 弹出列表仍是 OS 原生（macOS 灰色卡片 / Windows 白底），与 design tokens 冲突。
 * 这里改为 button + 浮层 listbox 实现，所有像素都受我们控制。
 *
 * 视觉与 design-system 一致：
 * - 触发器：mono / 12px / `bg-base` / 1px `line-subtle` 边线 / focus + open 时收到 `accent`
 * - 弹层：`bg-elevated` / 1px `line` / 无圆角 / popover shadow / 自定义滚动条
 * - 选项：hover / 键盘高亮 → `bg-accent/10 text-accent`；当前选中 → 右侧 ✓
 *
 * 交互：
 * - 鼠标点击触发器开/关；点击选项选中并关闭
 * - 键盘：Tab 进入；空格 / Enter / ↓ 打开；↑↓ 移动；Home/End 头/尾；Enter 选中；Esc 关闭
 * - 点击外部自动关闭
 *
 * API：``onChange`` 直接收 value 字符串（不再是 native event 包裹）。
 */
export function Select<V extends string = string>({
  value,
  onChange,
  children,
  options: optionsProp,
  size = "md",
  wrapperClassName,
  className,
  placeholder = "请选择",
  disabled = false,
  name,
  id,
  "aria-label": ariaLabel,
}: SelectProps<V>): ReactNode {
  const [open, setOpen] = useState(false);
  const [highlight, setHighlight] = useState(-1);
  const [placement, setPlacement] = useState<"bottom" | "top">("bottom");
  const triggerRef = useRef<HTMLButtonElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const listId = useId();

  // children → options 兼容
  const options: SelectOption<V>[] = useMemo(() => {
    if (optionsProp) return optionsProp;
    const out: SelectOption<V>[] = [];
    Children.forEach(children, (child) => {
      if (!isValidElement(child)) return;
      const c = child as React.ReactElement<{
        value?: string | number;
        children?: ReactNode;
        disabled?: boolean;
      }>;
      if (c.type !== "option") return;
      out.push({
        value: String(c.props.value ?? "") as V,
        label: c.props.children,
        disabled: c.props.disabled,
      });
    });
    return out;
  }, [children, optionsProp]);

  const valueStr = String(value);
  const selectedIndex = options.findIndex((o) => o.value === valueStr);
  const selected = selectedIndex >= 0 ? options[selectedIndex] : null;

  // 点击外部关闭
  useEffect(() => {
    if (!open) return;
    const onMouseDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (triggerRef.current?.contains(target)) return;
      if (listRef.current?.contains(target)) return;
      setOpen(false);
    };
    document.addEventListener("mousedown", onMouseDown);
    return () => document.removeEventListener("mousedown", onMouseDown);
  }, [open]);

  // 自动选择 placement —— 下方空间不足则向上展开
  const computePlacement = useCallback(() => {
    const t = triggerRef.current;
    if (!t) return;
    const r = t.getBoundingClientRect();
    // 估算弹层高度：每条 ~28px + 上下 padding（8px），上限 max-h-60 = 240px
    const estimated = Math.min(240, options.length * 28 + 16);
    const margin = 8;
    const below = window.innerHeight - r.bottom - margin;
    const above = r.top - margin;
    // 下方装得下 → bottom；装不下且上方更宽敞 → top
    if (below >= estimated) {
      setPlacement("bottom");
    } else if (above > below) {
      setPlacement("top");
    } else {
      setPlacement("bottom");
    }
  }, [options.length]);

  useEffect(() => {
    if (!open) return;
    computePlacement();
    const onChange = () => computePlacement();
    window.addEventListener("resize", onChange);
    // 捕获阶段监听 scroll —— 弹层在内层滚动容器里也能跟随
    window.addEventListener("scroll", onChange, true);
    return () => {
      window.removeEventListener("resize", onChange);
      window.removeEventListener("scroll", onChange, true);
    };
  }, [open, computePlacement]);

  // 打开时 highlight 选中项；高亮项始终保持在视图内
  useEffect(() => {
    if (open) {
      setHighlight(selectedIndex >= 0 ? selectedIndex : 0);
    }
  }, [open, selectedIndex]);

  useEffect(() => {
    if (!open || highlight < 0) return;
    const li = listRef.current?.querySelector<HTMLLIElement>(
      `[data-idx="${highlight}"]`,
    );
    li?.scrollIntoView({ block: "nearest" });
  }, [open, highlight]);

  const moveHighlight = (delta: number) => {
    setHighlight((cur) => {
      if (options.length === 0) return -1;
      let next = cur < 0 ? 0 : cur + delta;
      // 跳过 disabled
      let guard = options.length;
      while (guard-- > 0) {
        if (next < 0) next = options.length - 1;
        if (next >= options.length) next = 0;
        if (!options[next].disabled) return next;
        next += delta > 0 ? 1 : -1;
      }
      return cur;
    });
  };

  const choose = (idx: number) => {
    const opt = options[idx];
    if (!opt || opt.disabled) return;
    onChange?.(opt.value);
    setOpen(false);
    triggerRef.current?.focus();
  };

  const onKey = (e: ReactKeyboardEvent<HTMLButtonElement>) => {
    if (disabled) return;
    if (!open) {
      if (
        e.key === "ArrowDown" ||
        e.key === "ArrowUp" ||
        e.key === "Enter" ||
        e.key === " "
      ) {
        e.preventDefault();
        setOpen(true);
      }
      return;
    }
    switch (e.key) {
      case "Escape":
        e.preventDefault();
        setOpen(false);
        break;
      case "ArrowDown":
        e.preventDefault();
        moveHighlight(1);
        break;
      case "ArrowUp":
        e.preventDefault();
        moveHighlight(-1);
        break;
      case "Home":
        e.preventDefault();
        setHighlight(options.findIndex((o) => !o.disabled));
        break;
      case "End":
        e.preventDefault();
        for (let i = options.length - 1; i >= 0; i--) {
          if (!options[i].disabled) {
            setHighlight(i);
            break;
          }
        }
        break;
      case "Enter":
      case " ":
        e.preventDefault();
        if (highlight >= 0) choose(highlight);
        break;
    }
  };

  const hSize = size === "sm" ? "h-7" : "h-8";
  const fontSize = size === "sm" ? "text-[11.5px]" : "text-[12px]";
  const iconSize = size === "sm" ? "w-3 h-3" : "w-3.5 h-3.5";

  return (
    <div className={cn("relative inline-flex items-stretch", wrapperClassName)}>
      <button
        ref={triggerRef}
        id={id}
        type="button"
        role="combobox"
        aria-expanded={open}
        aria-haspopup="listbox"
        aria-controls={open ? listId : undefined}
        aria-label={ariaLabel}
        disabled={disabled}
        onClick={() => !disabled && setOpen((v) => !v)}
        onKeyDown={onKey}
        className={cn(
          "flex items-center gap-1.5 w-full pl-2.5 pr-1.5",
          "mono bg-base border text-left",
          "transition-colors disabled:opacity-50 disabled:cursor-not-allowed",
          open
            ? "border-accent text-ink-primary"
            : "border-line-subtle text-ink-primary hover:border-line",
          "focus:outline-none focus:border-accent",
          hSize,
          fontSize,
          className,
        )}
      >
        <span className="flex-1 truncate">
          {selected ? (
            selected.label
          ) : (
            <span className="text-ink-tertiary">{placeholder}</span>
          )}
        </span>
        <ChevronDown
          aria-hidden="true"
          className={cn(
            "flex-shrink-0 text-ink-tertiary transition-transform",
            iconSize,
            open && "rotate-180",
          )}
          strokeWidth={1.75}
        />
      </button>

      {/* 隐藏的 native input 让原生 form submit 仍可拿到 value */}
      {name && <input type="hidden" name={name} value={valueStr} />}

      {open && (
        <ul
          ref={listRef}
          id={listId}
          role="listbox"
          tabIndex={-1}
          className={cn(
            // 至少与触发器同宽（min-w-full），但允许内容更长时按需撑（w-max）
            // 兼容超长 label：max-w 兜底
            "absolute z-50 left-0 min-w-full w-max max-w-[20rem]",
            // 自动 flip：下方空间不足时向上展开
            placement === "bottom" ? "top-full mt-1" : "bottom-full mb-1",
            "bg-elevated border border-line py-1",
            "max-h-60 overflow-y-auto",
            "shadow-[0_8px_24px_rgba(0,0,0,0.5)]",
          )}
        >
          {options.length === 0 && (
            <li
              className={cn(
                "px-3 py-1.5 mono text-ink-tertiary",
                fontSize,
              )}
            >
              无选项
            </li>
          )}
          {options.map((opt, i) => {
            const isSelected = opt.value === valueStr;
            const isHl = i === highlight;
            return (
              <li
                key={opt.value}
                data-idx={i}
                role="option"
                aria-selected={isSelected}
                aria-disabled={opt.disabled}
                onMouseEnter={() => !opt.disabled && setHighlight(i)}
                onMouseDown={(e) => {
                  // 阻止 button blur 引发的关闭
                  e.preventDefault();
                }}
                onClick={() => choose(i)}
                className={cn(
                  "flex items-center gap-1.5 px-3 py-1.5 mono cursor-pointer",
                  fontSize,
                  opt.disabled && "opacity-40 cursor-not-allowed",
                  !opt.disabled &&
                    isHl &&
                    "bg-accent/10 text-accent",
                  !isHl && isSelected && "bg-base/40 text-ink-primary",
                  !isHl && !isSelected && "text-ink-secondary",
                )}
              >
                <span className="flex-1 truncate">{opt.label}</span>
                {isSelected && (
                  <Check
                    className={cn("flex-shrink-0", iconSize)}
                    strokeWidth={2}
                  />
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
