"use client";

import React, { useRef } from "react";
import Link from "next/link";
import { AlertTriangle, Clock, MapPin, RefreshCw, ShieldAlert, X } from "lucide-react";
import { useOrderPreview } from "@/contexts/OrderPreviewContext";
import { MAX_CUSTOMER_INSTRUCTIONS_LENGTH } from "@/lib/api/order-types";
import { formatPaise } from "@/lib/format";
import { useDialogFocusTrap } from "@/lib/useDialogFocusTrap";
import { BannerAlert, Button, Textarea } from "@/components/ui/primitives";

export function OrderPreviewDrawer() {
  const {
    state,
    openPreview,
    closePreview,
    setAckBudgetChecked,
    setAckHighValueChecked,
    setCustomerInstructions,
    submitAcknowledgements,
    confirmOrder,
  } = useOrderPreview();

  const {
    isOpen,
    status,
    preview,
    deliverySummary,
    ackBudgetChecked,
    ackHighValueChecked,
    customerInstructions,
    error,
  } = state;

  const drawerRef = useRef<HTMLDivElement | null>(null);
  useDialogFocusTrap(isOpen, drawerRef, closePreview, status !== "confirming");

  if (!isOpen) return null;

  const isBusy = status === "loading" || status === "acknowledging" || status === "confirming";
  const needsBudgetAck = preview?.required_acknowledgements.includes("BUDGET_EXCEEDED") ?? false;
  const needsHighValueAck =
    preview?.required_acknowledgements.includes("HIGH_VALUE_CONFIRMATION_REQUIRED") ?? false;
  const hasPendingAcks = (preview?.required_acknowledgements.length ?? 0) > 0;
  const allRequiredAcksChecked =
    (!needsBudgetAck || ackBudgetChecked) && (!needsHighValueAck || ackHighValueChecked);

  const hasDeliveryAddress = Boolean(
    deliverySummary?.delivery_address && deliverySummary.delivery_address.trim().length > 0
  );
  const canConfirm =
    status === "review" &&
    preview !== null &&
    preview.confirmation_id !== null &&
    !hasPendingAcks &&
    hasDeliveryAddress;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Order Preview & Confirmation"
      className="fixed inset-0 z-50 flex justify-end"
    >
      <div
        className="fixed inset-0 bg-ink/40"
        onClick={() => {
          if (status !== "confirming") closePreview();
        }}
        aria-hidden="true"
      />

      <div
        ref={drawerRef}
        tabIndex={-1}
        className="relative z-10 flex h-full w-full max-w-lg flex-col border-l border-border bg-surface shadow-xl focus:outline-none"
      >
        <header className="flex h-14 shrink-0 items-center justify-between border-b border-border px-5">
          <div>
            <h2 className="font-display text-base font-bold text-ink">Review & Confirm Order</h2>
            <p className="text-[11px] text-ink-muted">
              Authoritative backend preview · explicit confirmation required
            </p>
          </div>
          <button
            type="button"
            disabled={status === "confirming"}
            aria-label="Close order preview"
            onClick={closePreview}
            className="rounded-md p-1.5 text-ink-secondary hover:bg-surface-muted hover:text-ink disabled:opacity-40"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </header>

        <div className="flex-1 space-y-5 overflow-y-auto px-5 py-5">
          {error && (
            <BannerAlert tone={status === "stale" ? "warning" : "error"}>
              <div className="space-y-2">
                <p>{error.message}</p>
                {status === "stale" && (
                  <Button size="sm" variant="secondary" onClick={() => void openPreview()}>
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                    Refresh Preview
                  </Button>
                )}
              </div>
            </BannerAlert>
          )}

          {status === "loading" && !preview ? (
            <div className="space-y-3" aria-label="Loading order preview">
              <div className="h-16 animate-pulse rounded-[var(--radius-control)] bg-surface-muted" />
              <div className="h-28 animate-pulse rounded-[var(--radius-control)] bg-surface-muted" />
              <div className="h-24 animate-pulse rounded-[var(--radius-control)] bg-surface-muted" />
            </div>
          ) : status === "error" && !preview ? (
            <div className="text-center">
              <Button variant="secondary" onClick={() => void openPreview()}>
                Retry Preview
              </Button>
            </div>
          ) : preview ? (
            <>
              <section className="rounded-[var(--radius-control)] border border-border bg-canvas p-3.5">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <p className="text-sm font-semibold text-ink">{preview.restaurant_name}</p>
                    <p
                      className="mt-1 inline-flex items-center gap-1 text-xs text-ink-secondary"
                      title={preview.eta_assumptions}
                    >
                      <Clock className="h-3.5 w-3.5 text-brand" aria-hidden="true" />
                      Est. {preview.eta_minutes} mins (prep {preview.prep_minutes} mins)
                    </p>
                  </div>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={isBusy}
                    onClick={() => void openPreview()}
                    aria-label="Refresh preview"
                  >
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  </Button>
                </div>

                <div className="mt-2.5 flex items-start gap-1.5 border-t border-border/80 pt-2.5 text-xs text-ink-secondary">
                  <MapPin className="mt-0.5 h-3.5 w-3.5 shrink-0 text-ink-muted" aria-hidden="true" />
                  {deliverySummary?.delivery_address ? (
                    <span>
                      {deliverySummary.delivery_address}
                      {deliverySummary.city ? `, ${deliverySummary.city}` : ""}
                    </span>
                  ) : (
                    <span className="text-danger">
                      Delivery address required before placing an order.{" "}
                      <Link href="/profile" className="font-medium text-brand underline">
                        Add in Profile
                      </Link>
                    </span>
                  )}
                </div>
              </section>

              {(preview.price_drift_detected ||
                preview.cross_contamination_warning ||
                preview.warnings.length > 0) && (
                <BannerAlert tone="warning" title="Order notices">
                  <ul className="space-y-1 text-xs">
                    {preview.price_drift_detected && (
                      <li className="flex items-center gap-1">
                        <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
                        One or more item prices changed since being added to cart.
                      </li>
                    )}
                    {preview.warnings.map((w, idx) => (
                      <li key={idx}>{w}</li>
                    ))}
                  </ul>
                </BannerAlert>
              )}

              <section aria-label="Preview items" className="space-y-2">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
                  Items ({preview.items.length})
                </h3>
                <ul className="divide-y divide-border rounded-[var(--radius-control)] border border-border bg-surface px-3.5">
                  {preview.items.map((item) => (
                    <li key={item.dish_id} className="flex items-center justify-between gap-2 py-2.5 text-sm">
                      <div className="min-w-0">
                        <p className="truncate font-medium text-ink">
                          {item.quantity} × {item.name}
                        </p>
                        <p className="text-xs text-ink-muted tabular-nums">
                          {formatPaise(item.unit_price_paise)} each
                          {item.price_changed &&
                            ` (was ${formatPaise(item.unit_price_paise_at_add)})`}
                        </p>
                      </div>
                      <span className="shrink-0 font-semibold text-ink tabular-nums">
                        {formatPaise(item.line_total_paise)}
                      </span>
                    </li>
                  ))}
                </ul>
              </section>

              <section className="rounded-[var(--radius-control)] border border-border bg-canvas p-3.5">
                <dl className="space-y-1.5 text-xs">
                  <div className="flex justify-between text-ink-secondary">
                    <dt>Item subtotal</dt>
                    <dd className="tabular-nums">{formatPaise(preview.subtotal_paise)}</dd>
                  </div>
                  <div className="flex justify-between text-ink-secondary">
                    <dt>
                      Delivery fee <span className="text-[10px] text-ink-muted">(simulated)</span>
                    </dt>
                    <dd className="tabular-nums">{formatPaise(preview.delivery_fee_paise)}</dd>
                  </div>
                  {preview.platform_fee_paise > 0 && (
                    <div className="flex justify-between text-ink-secondary">
                      <dt>Platform fee</dt>
                      <dd className="tabular-nums">{formatPaise(preview.platform_fee_paise)}</dd>
                    </div>
                  )}
                  {preview.gst_paise > 0 && (
                    <div className="flex justify-between text-ink-secondary">
                      <dt>GST</dt>
                      <dd className="tabular-nums">{formatPaise(preview.gst_paise)}</dd>
                    </div>
                  )}
                  <div className="flex justify-between border-t border-border pt-2 text-sm font-bold text-ink">
                    <dt>Total to pay</dt>
                    <dd className="tabular-nums">{formatPaise(preview.total_paise)}</dd>
                  </div>
                </dl>
              </section>

              <section className="space-y-1.5">
                <label
                  htmlFor="customer-instructions"
                  className="block text-xs font-semibold uppercase tracking-wide text-ink-muted"
                >
                  Delivery / cooking instructions (optional)
                </label>
                <Textarea
                  id="customer-instructions"
                  rows={2}
                  maxLength={MAX_CUSTOMER_INSTRUCTIONS_LENGTH}
                  disabled={isBusy || status === "stale"}
                  placeholder="e.g. Less spicy, ring the doorbell"
                  value={customerInstructions}
                  onChange={(e) => setCustomerInstructions(e.target.value)}
                />
                <p className="text-right text-[11px] text-ink-muted tabular-nums">
                  {customerInstructions.length}/{MAX_CUSTOMER_INSTRUCTIONS_LENGTH}
                </p>
              </section>

              {hasPendingAcks && (
                <section
                  aria-label="Required acknowledgements"
                  className="space-y-3 rounded-[var(--radius-control)] border border-warning/40 bg-warning-soft/50 p-3.5"
                >
                  <div className="flex items-center gap-2 text-xs font-semibold text-warning">
                    <ShieldAlert className="h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>Explicit acknowledgement required before confirmation</span>
                  </div>

                  {needsBudgetAck && (
                    <label className="flex cursor-pointer items-start gap-2.5 text-xs text-ink">
                      <input
                        type="checkbox"
                        checked={ackBudgetChecked}
                        disabled={isBusy}
                        onChange={(e) => setAckBudgetChecked(e.target.checked)}
                        className="mt-0.5 accent-brand"
                      />
                      <span>
                        I acknowledge this order ({formatPaise(preview.total_paise)}) exceeds my
                        default budget
                        {preview.effective_budget_paise !== null
                          ? ` of ${formatPaise(preview.effective_budget_paise)}`
                          : ""}
                        .
                      </span>
                    </label>
                  )}

                  {needsHighValueAck && (
                    <label className="flex cursor-pointer items-start gap-2.5 text-xs text-ink">
                      <input
                        type="checkbox"
                        checked={ackHighValueChecked}
                        disabled={isBusy}
                        onChange={(e) => setAckHighValueChecked(e.target.checked)}
                        className="mt-0.5 accent-brand"
                      />
                      <span>
                        I confirm placing this high-value order (strictly above ₹2,000:{" "}
                        {formatPaise(preview.total_paise)}).
                      </span>
                    </label>
                  )}

                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={!allRequiredAcksChecked || isBusy || status === "stale"}
                    isLoading={status === "acknowledging"}
                    onClick={() => void submitAcknowledgements()}
                  >
                    Acknowledge & Continue
                  </Button>
                </section>
              )}
            </>
          ) : null}
        </div>

        <footer className="shrink-0 border-t border-border bg-surface px-5 py-4">
          <div className="flex items-center gap-3">
            <Button
              type="button"
              variant="secondary"
              disabled={status === "confirming"}
              onClick={closePreview}
            >
              Cancel
            </Button>
            <Button
              type="button"
              className="flex-1"
              disabled={!canConfirm}
              isLoading={status === "confirming"}
              onClick={() => void confirmOrder()}
            >
              Confirm & Place Order
            </Button>
          </div>
        </footer>
      </div>
    </div>
  );
}
