"use client";

import React, { useEffect } from "react";
import { ChevronUp, ShoppingBag, X } from "lucide-react";
import { useCart } from "@/contexts/CartContext";
import { formatPaise } from "@/lib/format";
import { LiveCartPanel } from "./LiveCartPanel";

export interface CartDrawerProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function CartDrawer({ open, onOpenChange }: CartDrawerProps) {
  const { state } = useCart();
  const { cart } = state;
  const itemCount = cart ? cart.items.reduce((sum, item) => sum + item.quantity, 0) : 0;

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onOpenChange(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onOpenChange]);

  return (
    <>
      {/* Compact mobile summary bar */}
      <div className="border-t border-border bg-surface px-4 py-2 xl:hidden">
        <button
          type="button"
          onClick={() => onOpenChange(true)}
          aria-expanded={open}
          aria-label="Open cart drawer"
          className="flex w-full items-center justify-between rounded-[var(--radius-control)] border border-border bg-canvas px-3 py-2 text-left text-xs transition-colors hover:border-brand"
        >
          <span className="flex min-w-0 items-center gap-2">
            <ShoppingBag className="h-4 w-4 shrink-0 text-brand" aria-hidden="true" />
            <span className="truncate font-medium text-ink">
              {itemCount > 0 && cart?.restaurant
                ? `${cart.restaurant.name} · ${itemCount} item${itemCount === 1 ? "" : "s"}`
                : "Your cart is empty"}
            </span>
          </span>
          <span className="flex shrink-0 items-center gap-1.5 font-semibold text-ink tabular-nums">
            {itemCount > 0 && cart ? formatPaise(cart.total_paise) : "View"}
            <ChevronUp className="h-3.5 w-3.5 text-ink-muted" aria-hidden="true" />
          </span>
        </button>
      </div>

      {/* Slide-up mobile drawer */}
      {open && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Your Cart"
          className="fixed inset-0 z-50 flex flex-col justify-end xl:hidden"
        >
          <div
            className="fixed inset-0 bg-ink/40"
            onClick={() => onOpenChange(false)}
            aria-hidden="true"
          />
          <div className="relative z-10 flex max-h-[82dvh] flex-col overflow-hidden rounded-t-2xl border-t border-border bg-surface shadow-xl">
            <div className="flex items-center justify-end border-b border-border px-3 py-1.5">
              <button
                type="button"
                aria-label="Close cart drawer"
                onClick={() => onOpenChange(false)}
                className="rounded-md p-1.5 text-ink-secondary hover:bg-surface-muted hover:text-ink"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-hidden">
              <LiveCartPanel onReviewOrder={() => onOpenChange(false)} />
            </div>
          </div>
        </div>
      )}
    </>
  );
}
