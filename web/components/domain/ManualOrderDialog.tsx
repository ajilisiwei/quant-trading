"use client";

import { useEffect, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import {
  formatAmount,
  formatPercent,
} from "@/lib/format";
import type { ManualOrderRequest, TradeItem } from "@/lib/types";

interface Props {
  open: boolean;
  onClose: () => void;
  defaultCurrency?: string;
  /** 当前现金，用于显示成交后预估 */
  cash?: number;
  /** 估算的手续费率，仅用于 dialog 内预览 */
  commissionRate?: number;
}

const COMMISSION_DEFAULT = 0.00025;

export function ManualOrderDialog({
  open,
  onClose,
  defaultCurrency = "RMB",
  cash,
  commissionRate = COMMISSION_DEFAULT,
}: Props) {
  const queryClient = useQueryClient();
  const [side, setSide] = useState<"BUY" | "SELL">("BUY");
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [price, setPrice] = useState("");
  const [qty, setQty] = useState("");
  const [note, setNote] = useState("");
  const [confirmed, setConfirmed] = useState(false);

  const reset = () => {
    setSide("BUY");
    setCode("");
    setName("");
    setPrice("");
    setQty("");
    setNote("");
    setConfirmed(false);
  };

  // ESC 关闭
  useEffect(() => {
    if (!open) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [open, onClose]);

  // 关闭时重置表单
  useEffect(() => {
    if (!open) reset();
  }, [open]);

  const submit = useMutation({
    mutationFn: (body: ManualOrderRequest) =>
      api<TradeItem>("/api/account/manual_order", {
        method: "POST",
        body,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["account"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      onClose();
    },
  });

  if (!open) return null;

  const priceN = parseFloat(price);
  const qtyN = parseFloat(qty);
  const valid =
    code.trim().length > 0 &&
    Number.isFinite(priceN) &&
    priceN > 0 &&
    Number.isFinite(qtyN) &&
    qtyN > 0;

  const gross = valid ? priceN * qtyN : 0;
  const commission = gross * commissionRate;
  const cashDelta = side === "BUY" ? -(gross + commission) : gross - commission;
  const cashAfter = cash !== undefined ? cash + cashDelta : null;

  const handleSubmit = () => {
    if (!valid) return;
    if (!confirmed) {
      setConfirmed(true);
      return;
    }
    // 根据代码推断 market/currency（含 / 或 - 视为加密交易对）
    const trimmedCode = code.trim();
    const isCrypto =
      trimmedCode.includes("/") || /[A-Z]+-[A-Z]+/.test(trimmedCode);
    const market = isCrypto ? "BINANCE" : "ASHARE";
    const currency = isCrypto
      ? trimmedCode.split(/[/-]/)[1]?.toUpperCase() || "USDT"
      : defaultCurrency;

    submit.mutate({
      code: trimmedCode,
      name: name.trim(),
      side,
      price: priceN,
      qty: qtyN,
      note: note.trim(),
      market,
      currency,
    });
  };

  const error = submit.error as ApiError | null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-base/80 backdrop-blur"
      role="dialog"
      aria-modal="true"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="w-[480px] bg-surface border border-line-subtle">
        <header className="flex items-center justify-between px-4 py-3 border-b border-line-subtle">
          <div className="flex items-center gap-2">
            <h2 className="text-[14px] font-medium tracking-tight">
              手动模拟下单
            </h2>
            <span className="mono text-[10px] text-ink-tertiary tracking-wider">
              PAPER · {defaultCurrency}
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-ink-tertiary hover:text-ink-primary mono text-[14px]"
            aria-label="关闭"
          >
            ✕
          </button>
        </header>

        <div className="p-4 space-y-3">
          {/* Side */}
          <Field label="方向">
            <div className="flex border border-line-subtle">
              {(["BUY", "SELL"] as const).map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => setSide(s)}
                  className={cn(
                    "flex-1 h-8 mono text-[12px] tracking-wider transition-colors",
                    side === s
                      ? s === "BUY"
                        ? "bg-up/15 text-up"
                        : "bg-down/15 text-down"
                      : "text-ink-tertiary hover:text-ink-secondary",
                  )}
                >
                  {s}
                </button>
              ))}
            </div>
          </Field>

          <div className="grid grid-cols-2 gap-3">
            <Field label="代码">
              <Input
                value={code}
                onChange={setCode}
                placeholder="600506"
                autoFocus
              />
            </Field>
            <Field label="名称（可选）">
              <Input value={name} onChange={setName} placeholder="统一股份" />
            </Field>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <Field label="价格">
              <Input
                value={price}
                onChange={setPrice}
                placeholder="22.64"
                type="number"
              />
            </Field>
            <Field label="数量">
              <Input
                value={qty}
                onChange={setQty}
                placeholder="100"
                type="number"
              />
            </Field>
          </div>

          <Field label="备注（可选）">
            <Input
              value={note}
              onChange={setNote}
              placeholder="手动 / SmaCross 等"
            />
          </Field>

          {/* Preview */}
          {valid && (
            <div className="bg-base border border-line-subtle p-3 mono text-[11px] space-y-1">
              <Row k="名义" v={formatAmount(gross, defaultCurrency)} />
              <Row k="手续费" v={`${formatAmount(commission, defaultCurrency)} (${formatPercent(commissionRate * 100, { sign: false, precision: 4 })})`} />
              <Row
                k="现金变动"
                v={
                  <span
                    className={cashDelta >= 0 ? "text-up" : "text-down"}
                  >
                    {formatAmount(cashDelta, defaultCurrency, { sign: true })}
                  </span>
                }
              />
              {cashAfter !== null && (
                <Row k="操作后现金" v={formatAmount(cashAfter, defaultCurrency)} />
              )}
              {confirmed && (
                <div className="mt-2 pt-2 border-t border-dashed border-line-subtle text-warn">
                  ⚠ 再次点击确认提交
                </div>
              )}
            </div>
          )}

          {/* API error */}
          {error && (
            <div className="bg-down/10 border border-down/40 px-3 py-2 mono text-[11px]">
              <div className="text-down mb-0.5">⚠ {error.code}</div>
              <div className="text-ink-secondary">{error.message}</div>
              <div className="text-ink-tertiary text-[10px] mt-1">
                request_id={error.requestId}
              </div>
            </div>
          )}
        </div>

        <footer className="flex items-center justify-end gap-2 px-4 py-3 border-t border-line-subtle">
          <button
            type="button"
            onClick={onClose}
            className="h-8 px-3 border border-line-subtle hover:border-line bg-surface text-[12px] text-ink-secondary"
          >
            取消
          </button>
          <button
            type="button"
            disabled={!valid || submit.isPending}
            onClick={handleSubmit}
            className={cn(
              "h-8 px-4 mono text-[12px] font-medium border transition-colors",
              !valid || submit.isPending
                ? "bg-elevated text-ink-tertiary border-line-subtle cursor-not-allowed"
                : confirmed
                  ? side === "BUY"
                    ? "bg-up/20 text-up border-up/50 hover:bg-up/30"
                    : "bg-down/20 text-down border-down/50 hover:bg-down/30"
                  : "bg-accent text-base border-accent hover:bg-accent-hover",
            )}
          >
            {submit.isPending
              ? "提交中…"
              : confirmed
                ? `确认 ${side}`
                : "下一步"}
          </button>
        </footer>
      </div>
    </div>
  );
}

function Field({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <label className="block">
      <span className="label-caps">{label}</span>
      <div className="mt-1">{children}</div>
    </label>
  );
}

function Input({
  value,
  onChange,
  placeholder,
  type = "text",
  autoFocus,
}: {
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  type?: string;
  autoFocus?: boolean;
}) {
  return (
    <input
      type={type}
      value={value}
      onChange={(e) => onChange(e.target.value)}
      placeholder={placeholder}
      autoFocus={autoFocus}
      className="w-full h-8 px-2.5 mono text-[12px] bg-base border border-line-subtle text-ink-primary placeholder:text-ink-tertiary focus:outline-none focus:border-accent"
    />
  );
}

function Row({
  k,
  v,
}: {
  k: string;
  v: React.ReactNode;
}) {
  return (
    <div className="flex justify-between gap-3">
      <span className="text-ink-tertiary">{k}</span>
      <span>{v}</span>
    </div>
  );
}
