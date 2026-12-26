import React from "react";
import { Check, XCircle } from "lucide-react";
import type { OrderStatus } from "@/lib/api/order-types";

export const ORDER_LIFECYCLE_STEPS: ReadonlyArray<{ status: OrderStatus; label: string }> = [
  { status: "PLACED", label: "Placed" },
  { status: "ACCEPTED", label: "Accepted" },
  { status: "PREPARING", label: "Preparing" },
  { status: "OUT_FOR_DELIVERY", label: "Out for delivery" },
  { status: "DELIVERED", label: "Delivered" },
];

export function isTerminalOrderStatus(status: OrderStatus): boolean {
  return status === "DELIVERED" || status === "CANCELLED";
}

export function getOrderStatusBadgeClass(status: OrderStatus): string {
  if (status === "DELIVERED") return "bg-success-soft text-success";
  if (status === "CANCELLED") return "bg-danger-soft text-danger";
  return "bg-warning-soft text-warning";
}

export function getOrderStatusLabel(status: OrderStatus): string {
  if (status === "OUT_FOR_DELIVERY") return "Out for delivery";
  return status.charAt(0) + status.slice(1).toLowerCase();
}

export function OrderStatusStepper({
  status,
  cancelledAt,
}: {
  status: OrderStatus;
  cancelledAt?: string | null;
}) {
  if (status === "CANCELLED") {
    return (
      <div
        role="status"
        className="flex items-start gap-2.5 rounded-[var(--radius-control)] border border-danger/30 bg-danger-soft px-4 py-3 text-sm text-danger"
      >
        <XCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
        <div>
          <p className="font-semibold">Order Cancelled</p>
          {cancelledAt && (
            <p className="text-xs opacity-90">
              Cancelled at {new Date(cancelledAt).toLocaleString("en-IN")}
            </p>
          )}
        </div>
      </div>
    );
  }

  const activeIdx = ORDER_LIFECYCLE_STEPS.findIndex((s) => s.status === status);

  return (
    <ol aria-label="Order progress" className="grid gap-3 sm:grid-cols-5">
      {ORDER_LIFECYCLE_STEPS.map((step, idx) => {
        const done = idx < activeIdx || status === "DELIVERED";
        const current = idx === activeIdx && status !== "DELIVERED";
        return (
          <li
            key={step.status}
            aria-current={current ? "step" : undefined}
            className={`flex items-center gap-2.5 rounded-[var(--radius-control)] border px-3 py-2.5 text-xs ${
              done
                ? "border-success/40 bg-success-soft/50 text-ink"
                : current
                  ? "border-brand bg-brand-soft/70 font-semibold text-ink"
                  : "border-border bg-canvas text-ink-muted"
            }`}
          >
            <span
              className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px] font-bold ${
                done
                  ? "bg-success text-white"
                  : current
                    ? "bg-brand text-white"
                    : "bg-surface-muted text-ink-muted"
              }`}
            >
              {done ? <Check className="h-3 w-3" aria-hidden="true" /> : idx + 1}
            </span>
            <span>{step.label}</span>
          </li>
        );
      })}
    </ol>
  );
}
