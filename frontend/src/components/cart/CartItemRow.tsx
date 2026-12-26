"use client";

import React from "react";
import { AlertTriangle, Loader2, Minus, Plus, Trash2 } from "lucide-react";
import { MAX_CART_ITEM_QUANTITY, type CartItemResponse } from "@/lib/api/cart-types";
import { formatPaise } from "@/lib/format";

function VegDot({ vegType, jainFriendly }: { vegType: string; jainFriendly: boolean }) {
  const isVeg = vegType === "veg";
  const isEgg = vegType === "egg";
  const borderClass = isVeg ? "border-veg" : isEgg ? "border-egg" : "border-nonveg";
  const dotClass = isVeg ? "bg-veg" : isEgg ? "bg-egg" : "bg-nonveg";
  const label = jainFriendly ? "Jain friendly" : isVeg ? "Vegetarian" : isEgg ? "Egg" : "Non-vegetarian";

  return (
    <span className="inline-flex items-center gap-1" title={label}>
      <span
        aria-label={label}
        className={`inline-flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-[3px] border ${borderClass}`}
      >
        <span className={`h-1.5 w-1.5 rounded-full ${dotClass}`} />
      </span>
      {jainFriendly && (
        <span className="rounded bg-jain/10 px-1 py-0.5 text-[10px] font-medium text-jain">
          Jain
        </span>
      )}
    </span>
  );
}

export interface CartItemRowProps {
  item: CartItemResponse;
  isBusy: boolean;
  disabled: boolean;
  onChangeQuantity: (dishId: string, quantity: number) => void;
  onRemove: (dishId: string) => void;
}

export function CartItemRow({
  item,
  isBusy,
  disabled,
  onChangeQuantity,
  onRemove,
}: CartItemRowProps) {
  const controlsDisabled = disabled || isBusy;
  const hasIssue = !item.is_available || item.stale_reasons.length > 0 || item.price_changed;

  return (
    <li className="space-y-2 border-b border-border/80 py-3 last:border-b-0">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <VegDot vegType={item.veg_type} jainFriendly={item.jain_friendly} />
            <p className="truncate text-sm font-medium text-ink">{item.name}</p>
          </div>
          <p className="text-xs text-ink-muted tabular-nums">
            {formatPaise(item.unit_price_paise)} each
          </p>
        </div>
        <p className="shrink-0 text-sm font-semibold text-ink tabular-nums">
          {formatPaise(item.line_subtotal_paise)}
        </p>
      </div>

      {hasIssue && (
        <div className="flex items-start gap-1.5 rounded bg-warning-soft px-2 py-1 text-[11px] text-warning">
          <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
          <span>
            {item.price_changed &&
              `Price updated from ${formatPaise(item.unit_price_paise_at_add)}. `}
            {!item.is_available && "Currently unavailable. "}
            {item.stale_reasons.length > 0 && item.stale_reasons.join(", ")}
          </span>
        </div>
      )}

      <div className="flex items-center justify-between gap-2">
        <div className="inline-flex items-center rounded-[var(--radius-control)] border border-border bg-canvas">
          <button
            type="button"
            disabled={controlsDisabled}
            aria-label={`Decrease quantity of ${item.name}`}
            onClick={() => onChangeQuantity(item.dish_id, Math.max(0, item.quantity - 1))}
            className="flex h-9 w-9 items-center justify-center text-ink-secondary transition-colors hover:bg-surface-muted hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Minus className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
          <span
            aria-label={`Quantity of ${item.name}`}
            className="flex min-w-[2rem] items-center justify-center text-xs font-semibold text-ink tabular-nums"
          >
            {isBusy ? <Loader2 className="h-3 w-3 animate-spin text-brand" aria-hidden="true" /> : item.quantity}
          </span>
          <button
            type="button"
            disabled={controlsDisabled || item.quantity >= MAX_CART_ITEM_QUANTITY}
            aria-label={`Increase quantity of ${item.name}`}
            onClick={() => onChangeQuantity(item.dish_id, item.quantity + 1)}
            className="flex h-9 w-9 items-center justify-center text-ink-secondary transition-colors hover:bg-surface-muted hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>

        <button
          type="button"
          disabled={controlsDisabled}
          aria-label={`Remove ${item.name}`}
          onClick={() => onRemove(item.dish_id)}
          className="inline-flex min-h-9 items-center gap-1 rounded px-2.5 text-xs text-ink-muted transition-colors hover:bg-danger-soft hover:text-danger disabled:cursor-not-allowed disabled:opacity-50"
        >
          <Trash2 className="h-3 w-3" aria-hidden="true" />
          Remove
        </button>
      </div>
    </li>
  );
}
