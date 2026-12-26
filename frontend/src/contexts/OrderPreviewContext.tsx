"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useReducer,
  useRef,
} from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/contexts/AuthContext";
import { useCart } from "@/contexts/CartContext";
import { ApiError, isProfileNotFoundError } from "@/lib/api/errors";
import {
  MAX_CUSTOMER_INSTRUCTIONS_LENGTH,
  type OrderPreviewResponse,
} from "@/lib/api/order-types";

export type PreviewStatus =
  | "closed"
  | "loading"
  | "review"
  | "acknowledging"
  | "confirming"
  | "stale"
  | "error";

export interface DeliveryAddressSummary {
  delivery_address: string | null;
  city: string | null;
}

export interface OrderPreviewStoreState {
  ownerUserId: string | null;
  isOpen: boolean;
  status: PreviewStatus;
  preview: OrderPreviewResponse | null;
  deliverySummary: DeliveryAddressSummary | null;
  ackBudgetChecked: boolean;
  ackHighValueChecked: boolean;
  customerInstructions: string;
  error: {
    code: string;
    message: string;
    existingOrderId?: string | null;
  } | null;
}

const INITIAL_STATE: OrderPreviewStoreState = {
  ownerUserId: null,
  isOpen: false,
  status: "closed",
  preview: null,
  deliverySummary: null,
  ackBudgetChecked: false,
  ackHighValueChecked: false,
  customerInstructions: "",
  error: null,
};

type PreviewAction =
  | { type: "RESET_FOR_USER"; userId: string | null }
  | { type: "OPEN_LOADING" }
  | { type: "CLOSE"; clearInstructions?: boolean }
  | { type: "PREVIEW_LOADED"; preview: OrderPreviewResponse; deliverySummary: DeliveryAddressSummary | null }
  | { type: "PREVIEW_ERROR"; code: string; message: string; existingOrderId?: string | null; markStale?: boolean }
  | { type: "MARK_STALE"; message: string }
  | { type: "SET_ACK_BUDGET"; checked: boolean }
  | { type: "SET_ACK_HIGH_VALUE"; checked: boolean }
  | { type: "SET_INSTRUCTIONS"; value: string }
  | { type: "ACK_START" }
  | { type: "CONFIRM_START" };

function previewReducer(
  state: OrderPreviewStoreState,
  action: PreviewAction
): OrderPreviewStoreState {
  switch (action.type) {
    case "RESET_FOR_USER":
      return { ...INITIAL_STATE, ownerUserId: action.userId };
    case "OPEN_LOADING":
      return {
        ...state,
        isOpen: true,
        status: "loading",
        error: null,
      };
    case "CLOSE":
      return {
        ...state,
        isOpen: false,
        status: "closed",
        error: null,
        ...(action.clearInstructions
          ? {
              preview: null,
              ackBudgetChecked: false,
              ackHighValueChecked: false,
              customerInstructions: "",
            }
          : {}),
      };
    case "PREVIEW_LOADED":
      return {
        ...state,
        isOpen: true,
        status: "review",
        preview: action.preview,
        deliverySummary: action.deliverySummary ?? state.deliverySummary,
        ackBudgetChecked: action.preview.budget_acknowledged,
        ackHighValueChecked: action.preview.high_value_acknowledged,
        error: null,
      };
    case "PREVIEW_ERROR":
      return {
        ...state,
        status: action.markStale ? "stale" : state.preview ? "review" : "error",
        error: {
          code: action.code,
          message: action.message,
          existingOrderId: action.existingOrderId ?? null,
        },
      };
    case "MARK_STALE":
      return {
        ...state,
        status: "stale",
        error: { code: "PREVIEW_STALE", message: action.message },
      };
    case "SET_ACK_BUDGET":
      return { ...state, ackBudgetChecked: action.checked };
    case "SET_ACK_HIGH_VALUE":
      return { ...state, ackHighValueChecked: action.checked };
    case "SET_INSTRUCTIONS":
      return {
        ...state,
        customerInstructions: action.value.slice(0, MAX_CUSTOMER_INSTRUCTIONS_LENGTH),
      };
    case "ACK_START":
      return { ...state, status: "acknowledging", error: null };
    case "CONFIRM_START":
      return { ...state, status: "confirming", error: null };
  }
}

const STALE_CODES = new Set([
  "PREVIEW_EXPIRED",
  "PREVIEW_STALE",
  "CONFIRMATION_EXPIRED",
  "CONFIRMATION_STALE",
]);

export interface OrderPreviewContextValue {
  state: OrderPreviewStoreState;
  openPreview: () => Promise<void>;
  closePreview: () => void;
  setAckBudgetChecked: (checked: boolean) => void;
  setAckHighValueChecked: (checked: boolean) => void;
  setCustomerInstructions: (value: string) => void;
  submitAcknowledgements: () => Promise<void>;
  confirmOrder: () => Promise<void>;
}

const OrderPreviewContext = createContext<OrderPreviewContextValue | null>(null);

export function OrderPreviewProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const { user, apiClient } = useAuth();
  const { state: cartState, refreshCart } = useCart();

  const [state, dispatch] = useReducer(previewReducer, INITIAL_STATE);
  const currentUserIdRef = useRef<string | null>(user?.id ?? null);
  const prevUserIdRef = useRef<string | null>(null);
  const stateRef = useRef(state);
  const requestSeqRef = useRef(0);
  const latestAppliedSeqRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const confirmingRef = useRef(false);

  currentUserIdRef.current = user?.id ?? null;
  stateRef.current = state;

  // Reset immediately on logout or account switch.
  useEffect(() => {
    const nextUserId = user?.id ?? null;
    if (prevUserIdRef.current !== nextUserId) {
      abortRef.current?.abort();
      abortRef.current = null;
      confirmingRef.current = false;
      latestAppliedSeqRef.current = requestSeqRef.current;
      prevUserIdRef.current = nextUserId;
      dispatch({ type: "RESET_FOR_USER", userId: nextUserId });
    }
  }, [user?.id]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  // Mark open preview stale if cart version changes underneath it.
  useEffect(() => {
    const s = stateRef.current;
    const cartVer = cartState.cart?.version;
    if (
      s.isOpen &&
      s.preview &&
      s.status === "review" &&
      typeof cartVer === "number" &&
      cartVer !== s.preview.cart_version
    ) {
      dispatch({
        type: "MARK_STALE",
        message: "Your cart changed. Please refresh the order preview.",
      });
    }
  }, [cartState.cart?.version]);

  // Mark preview stale when its backend TTL (expires_at) elapses.
  useEffect(() => {
    if (!state.isOpen || !state.preview || state.status !== "review") return;
    const expiresMs = Date.parse(state.preview.expires_at);
    if (!Number.isFinite(expiresMs)) return;
    const remaining = expiresMs - Date.now();
    if (remaining <= 0) {
      dispatch({
        type: "MARK_STALE",
        message: "This order preview has expired. Please refresh to get updated prices and availability.",
      });
      return;
    }
    const timer = window.setTimeout(() => {
      dispatch({
        type: "MARK_STALE",
        message: "This order preview has expired. Please refresh to get updated prices and availability.",
      });
    }, remaining);
    return () => window.clearTimeout(timer);
  }, [state.isOpen, state.preview, state.status]);

  const openPreview = useCallback(async () => {
    const requestUserId = currentUserIdRef.current;
    if (!requestUserId || confirmingRef.current) return;

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const seq = ++requestSeqRef.current;

    dispatch({ type: "OPEN_LOADING" });

    try {
      const [preview, profileResult] = await Promise.all([
        apiClient.previewOrder(controller.signal),
        apiClient.getProfile(controller.signal).catch((err) => {
          if (isProfileNotFoundError(err)) return null;
          return null;
        }),
      ]);

      if (
        controller.signal.aborted ||
        currentUserIdRef.current !== requestUserId ||
        seq < latestAppliedSeqRef.current
      ) {
        return;
      }
      latestAppliedSeqRef.current = seq;
      dispatch({
        type: "PREVIEW_LOADED",
        preview,
        deliverySummary: profileResult
          ? {
              delivery_address: profileResult.delivery_address,
              city: profileResult.city,
            }
          : { delivery_address: null, city: null },
      });
    } catch (err) {
      if (
        controller.signal.aborted ||
        currentUserIdRef.current !== requestUserId ||
        seq < latestAppliedSeqRef.current
      ) {
        return;
      }
      if (err instanceof ApiError && err.code === "REQUEST_ABORTED") return;
      const code = err instanceof ApiError ? err.code : "PREVIEW_FAILED";
      dispatch({
        type: "PREVIEW_ERROR",
        code,
        message: err instanceof Error ? err.message : "Could not generate order preview.",
      });
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null;
      }
    }
  }, [apiClient]);

  const closePreview = useCallback(() => {
    if (confirmingRef.current) return;
    abortRef.current?.abort();
    abortRef.current = null;
    dispatch({ type: "CLOSE" });
  }, []);

  const setAckBudgetChecked = useCallback((checked: boolean) => {
    dispatch({ type: "SET_ACK_BUDGET", checked });
  }, []);

  const setAckHighValueChecked = useCallback((checked: boolean) => {
    dispatch({ type: "SET_ACK_HIGH_VALUE", checked });
  }, []);

  const setCustomerInstructions = useCallback((value: string) => {
    dispatch({ type: "SET_INSTRUCTIONS", value });
  }, []);

  const submitAcknowledgements = useCallback(async () => {
    const requestUserId = currentUserIdRef.current;
    const currentPreview = stateRef.current.preview;
    if (!requestUserId || !currentPreview || confirmingRef.current) return;

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const seq = ++requestSeqRef.current;

    dispatch({ type: "ACK_START" });

    try {
      const updated = await apiClient.acknowledgePreview(
        currentPreview.preview_session_id,
        {
          acknowledge_budget_exceeded: stateRef.current.ackBudgetChecked,
          acknowledge_high_value: stateRef.current.ackHighValueChecked,
        },
        controller.signal
      );
      if (
        controller.signal.aborted ||
        currentUserIdRef.current !== requestUserId ||
        seq < latestAppliedSeqRef.current
      ) {
        return;
      }
      latestAppliedSeqRef.current = seq;
      dispatch({ type: "PREVIEW_LOADED", preview: updated, deliverySummary: null });
    } catch (err) {
      if (controller.signal.aborted || currentUserIdRef.current !== requestUserId) return;
      if (err instanceof ApiError && err.code === "REQUEST_ABORTED") return;
      const code = err instanceof ApiError ? err.code : "ACK_FAILED";
      dispatch({
        type: "PREVIEW_ERROR",
        code,
        message: err instanceof Error ? err.message : "Could not submit acknowledgements.",
        markStale: STALE_CODES.has(code),
      });
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null;
      }
    }
  }, [apiClient]);

  const confirmOrder = useCallback(async () => {
    const requestUserId = currentUserIdRef.current;
    const current = stateRef.current;
    const preview = current.preview;
    if (
      !requestUserId ||
      confirmingRef.current ||
      !preview ||
      !preview.confirmation_id ||
      preview.required_acknowledgements.length > 0 ||
      current.status !== "review"
    ) {
      return;
    }

    confirmingRef.current = true;
    const controller = new AbortController();
    abortRef.current = controller;

    dispatch({ type: "CONFIRM_START" });

    try {
      const cleanedInstructions = current.customerInstructions.trim() || null;
      const order = await apiClient.confirmOrder(
        {
          confirmation_id: preview.confirmation_id,
          customer_instructions: cleanedInstructions,
        },
        controller.signal
      );

      if (controller.signal.aborted || currentUserIdRef.current !== requestUserId) {
        return;
      }

      dispatch({ type: "CLOSE", clearInstructions: true });
      void refreshCart();
      router.push(`/orders/${order.id}`);
    } catch (err) {
      if (controller.signal.aborted || currentUserIdRef.current !== requestUserId) return;
      if (err instanceof ApiError && err.code === "CONFIRMATION_ALREADY_USED" && err.existingOrderId) {
        dispatch({ type: "CLOSE", clearInstructions: true });
        void refreshCart();
        router.push(`/orders/${err.existingOrderId}`);
        return;
      }
      const code = err instanceof ApiError ? err.code : "CONFIRM_FAILED";
      dispatch({
        type: "PREVIEW_ERROR",
        code,
        message: err instanceof Error ? err.message : "Could not place order.",
        existingOrderId: err instanceof ApiError ? err.existingOrderId : null,
        markStale: STALE_CODES.has(code),
      });
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null;
      }
      confirmingRef.current = false;
    }
  }, [apiClient, refreshCart, router]);

  const value = useMemo<OrderPreviewContextValue>(
    () => ({
      state,
      openPreview,
      closePreview,
      setAckBudgetChecked,
      setAckHighValueChecked,
      setCustomerInstructions,
      submitAcknowledgements,
      confirmOrder,
    }),
    [
      state,
      openPreview,
      closePreview,
      setAckBudgetChecked,
      setAckHighValueChecked,
      setCustomerInstructions,
      submitAcknowledgements,
      confirmOrder,
    ]
  );

  return <OrderPreviewContext.Provider value={value}>{children}</OrderPreviewContext.Provider>;
}

export function useOrderPreview(): OrderPreviewContextValue {
  const ctx = useContext(OrderPreviewContext);
  if (!ctx) {
    throw new Error("useOrderPreview must be used within an OrderPreviewProvider.");
  }
  return ctx;
}
