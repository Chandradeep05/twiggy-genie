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
import { useAuth } from "@/contexts/AuthContext";
import type { CartResponse } from "@/lib/api/cart-types";
import { ApiError } from "@/lib/api/errors";

export type CartSyncStatus =
  | "idle"
  | "loading"
  | "confirmed"
  | "refreshing"
  | "mutating"
  | "stale"
  | "error";

export interface CartMutationError {
  code: string;
  message: string;
  dishId?: string;
}

export interface CartStoreState {
  ownerUserId: string | null;
  status: CartSyncStatus;
  cart: CartResponse | null;
  loadError: string | null;
  mutationError: CartMutationError | null;
  pendingTarget: string | null;
  lastUpdatedAt: string | null;
}

const INITIAL_STATE: CartStoreState = {
  ownerUserId: null,
  status: "idle",
  cart: null,
  loadError: null,
  mutationError: null,
  pendingTarget: null,
  lastUpdatedAt: null,
};

type CartAction =
  | { type: "RESET_FOR_USER"; userId: string | null }
  | { type: "FETCH_START" }
  | { type: "FETCH_SUCCESS"; cart: CartResponse; updatedAt: string }
  | { type: "FETCH_ERROR"; code: string; message: string }
  | { type: "MUTATION_START"; target: string }
  | { type: "MUTATION_SUCCESS"; cart: CartResponse; updatedAt: string }
  | { type: "MUTATION_ERROR"; error: CartMutationError; markStale: boolean }
  | { type: "CLEAR_MUTATION_ERROR" };

function cartReducer(state: CartStoreState, action: CartAction): CartStoreState {
  switch (action.type) {
    case "RESET_FOR_USER":
      return {
        ...INITIAL_STATE,
        ownerUserId: action.userId,
        status: action.userId ? "loading" : "idle",
      };
    case "FETCH_START":
      return {
        ...state,
        status: state.cart === null ? "loading" : "refreshing",
        loadError: null,
      };
    case "FETCH_SUCCESS":
      return {
        ...state,
        status: action.cart.has_stale_items ? "stale" : "confirmed",
        cart: action.cart,
        loadError: null,
        pendingTarget: null,
        lastUpdatedAt: action.updatedAt,
      };
    case "FETCH_ERROR":
      if (state.cart === null) {
        return { ...state, status: "error", loadError: action.message };
      }
      return {
        ...state,
        status: "stale",
        mutationError: { code: action.code, message: action.message },
      };
    case "MUTATION_START":
      return {
        ...state,
        status: "mutating",
        pendingTarget: action.target,
        mutationError: null,
      };
    case "MUTATION_SUCCESS":
      return {
        ...state,
        status: action.cart.has_stale_items ? "stale" : "confirmed",
        cart: action.cart,
        pendingTarget: null,
        mutationError: null,
        loadError: null,
        lastUpdatedAt: action.updatedAt,
      };
    case "MUTATION_ERROR":
      return {
        ...state,
        status: action.markStale ? "stale" : state.cart ? "confirmed" : "error",
        pendingTarget: null,
        mutationError: action.error,
      };
    case "CLEAR_MUTATION_ERROR":
      return { ...state, mutationError: null };
  }
}

function generateMutationId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `cart-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export interface CartContextValue {
  state: CartStoreState;
  refreshCart: () => Promise<void>;
  handleSseCartUpdated: () => void;
  setItemQuantity: (dishId: string, quantity: number) => Promise<void>;
  removeItem: (dishId: string) => Promise<void>;
  clearCart: () => Promise<void>;
  clearCartRestrictions: () => Promise<void>;
  dismissMutationError: () => void;
}

const CartContext = createContext<CartContextValue | null>(null);

export function CartProvider({ children }: { children: React.ReactNode }) {
  const { user, isLoading: authLoading, apiClient } = useAuth();
  const [state, dispatch] = useReducer(cartReducer, INITIAL_STATE);

  const currentUserIdRef = useRef<string | null>(user?.id ?? null);
  const prevUserIdRef = useRef<string | null>(null);
  const stateRef = useRef<CartStoreState>(state);
  const requestSeqRef = useRef(0);
  const latestAppliedSeqRef = useRef(0);
  const fetchAbortRef = useRef<AbortController | null>(null);
  const mutationAbortRef = useRef<AbortController | null>(null);
  const refreshInFlightRef = useRef(false);
  const trailingRefreshQueuedRef = useRef(false);
  const mutatingRef = useRef(false);

  currentUserIdRef.current = user?.id ?? null;
  stateRef.current = state;

  const executeRefresh = useCallback(async () => {
    const requestUserId = currentUserIdRef.current;
    if (!requestUserId) return;

    if (refreshInFlightRef.current || mutatingRef.current) {
      trailingRefreshQueuedRef.current = true;
      return;
    }

    refreshInFlightRef.current = true;
    trailingRefreshQueuedRef.current = false;

    const seq = ++requestSeqRef.current;
    fetchAbortRef.current?.abort();
    const controller = new AbortController();
    fetchAbortRef.current = controller;

    dispatch({ type: "FETCH_START" });

    try {
      const cart = await apiClient.getCart(controller.signal);
      if (
        controller.signal.aborted ||
        currentUserIdRef.current !== requestUserId ||
        seq < latestAppliedSeqRef.current
      ) {
        return;
      }
      latestAppliedSeqRef.current = seq;
      dispatch({ type: "FETCH_SUCCESS", cart, updatedAt: new Date().toISOString() });
    } catch (err) {
      if (
        controller.signal.aborted ||
        currentUserIdRef.current !== requestUserId ||
        seq < latestAppliedSeqRef.current
      ) {
        return;
      }
      if (err instanceof ApiError && err.code === "REQUEST_ABORTED") return;
      dispatch({
        type: "FETCH_ERROR",
        code: err instanceof ApiError ? err.code : "CART_FETCH_FAILED",
        message: err instanceof Error ? err.message : "Could not load your cart.",
      });
    } finally {
      if (fetchAbortRef.current === controller) {
        fetchAbortRef.current = null;
        refreshInFlightRef.current = false;
        if (
          trailingRefreshQueuedRef.current &&
          currentUserIdRef.current === requestUserId &&
          !mutatingRef.current
        ) {
          trailingRefreshQueuedRef.current = false;
          void executeRefresh();
        }
      }
    }
  }, [apiClient]);

  // Reset immediately on logout or account switch, and load cart for authenticated users.
  useEffect(() => {
    const nextUserId = user?.id ?? null;
    if (prevUserIdRef.current !== nextUserId) {
      fetchAbortRef.current?.abort();
      fetchAbortRef.current = null;
      mutationAbortRef.current?.abort();
      mutationAbortRef.current = null;
      refreshInFlightRef.current = false;
      trailingRefreshQueuedRef.current = false;
      mutatingRef.current = false;
      latestAppliedSeqRef.current = requestSeqRef.current;
      prevUserIdRef.current = nextUserId;
      dispatch({ type: "RESET_FOR_USER", userId: nextUserId });
    }

    if (!authLoading && nextUserId) {
      void executeRefresh();
    }
  }, [authLoading, user?.id, executeRefresh]);

  useEffect(() => {
    return () => {
      fetchAbortRef.current?.abort();
      mutationAbortRef.current?.abort();
    };
  }, []);

  const handleSseCartUpdated = useCallback(() => {
    if (!currentUserIdRef.current) return;
    void executeRefresh();
  }, [executeRefresh]);

  const setItemQuantity = useCallback(
    async (dishId: string, quantity: number) => {
      const requestUserId = currentUserIdRef.current;
      if (!requestUserId || mutatingRef.current) return;

      mutatingRef.current = true;
      // Abort any in-flight GET so a pre-mutation snapshot cannot race with this mutation.
      if (fetchAbortRef.current) {
        fetchAbortRef.current.abort();
        fetchAbortRef.current = null;
        refreshInFlightRef.current = false;
      }
      const seq = ++requestSeqRef.current;
      const controller = new AbortController();
      mutationAbortRef.current = controller;
      const expectedVersion = stateRef.current.cart?.version ?? null;
      const mutationId = generateMutationId();

      dispatch({ type: "MUTATION_START", target: dishId });

      try {
        const updated = await apiClient.mutateCartItem(
          {
            dish_id: dishId,
            quantity,
            mode: "set",
            mutation_id: mutationId,
            expected_version: expectedVersion,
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
        dispatch({ type: "MUTATION_SUCCESS", cart: updated, updatedAt: new Date().toISOString() });
      } catch (err) {
        if (controller.signal.aborted || currentUserIdRef.current !== requestUserId) return;
        const code = err instanceof ApiError ? err.code : "CART_MUTATION_FAILED";
        const isVersionConflict = code === "CART_VERSION_CONFLICT";
        const isDrift =
          isVersionConflict ||
          code === "PRICE_CHANGED" ||
          code === "RESTAURANT_CLOSED" ||
          code === "DISH_UNAVAILABLE";
        dispatch({
          type: "MUTATION_ERROR",
          error: {
            code,
            message: isVersionConflict
              ? "Your cart changed elsewhere. Refreshing the latest items."
              : err instanceof Error
                ? err.message
                : "Could not update cart item.",
            dishId,
          },
          markStale: isDrift,
        });
        if (isDrift) {
          trailingRefreshQueuedRef.current = true;
        }
      } finally {
        if (mutationAbortRef.current === controller) {
          mutationAbortRef.current = null;
          mutatingRef.current = false;
          if (
            trailingRefreshQueuedRef.current &&
            currentUserIdRef.current === requestUserId &&
            !refreshInFlightRef.current
          ) {
            trailingRefreshQueuedRef.current = false;
            void executeRefresh();
          }
        }
      }
    },
    [apiClient, executeRefresh]
  );

  const removeItem = useCallback(
    (dishId: string) => setItemQuantity(dishId, 0),
    [setItemQuantity]
  );

  const clearCart = useCallback(async () => {
    const requestUserId = currentUserIdRef.current;
    if (!requestUserId || mutatingRef.current) return;

    mutatingRef.current = true;
    // Abort any in-flight GET so a pre-clear snapshot cannot race with clearCart.
    if (fetchAbortRef.current) {
      fetchAbortRef.current.abort();
      fetchAbortRef.current = null;
      refreshInFlightRef.current = false;
    }
    const seq = ++requestSeqRef.current;
    const controller = new AbortController();
    mutationAbortRef.current = controller;
    const expectedVersion = stateRef.current.cart?.version ?? null;
    const mutationId = generateMutationId();

    dispatch({ type: "MUTATION_START", target: "__clear__" });

    try {
      const updated = await apiClient.clearCart(
        { mutation_id: mutationId, expected_version: expectedVersion },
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
      dispatch({ type: "MUTATION_SUCCESS", cart: updated, updatedAt: new Date().toISOString() });
    } catch (err) {
      if (controller.signal.aborted || currentUserIdRef.current !== requestUserId) return;
      const code = err instanceof ApiError ? err.code : "CART_CLEAR_FAILED";
      const isVersionConflict = code === "CART_VERSION_CONFLICT";
      dispatch({
        type: "MUTATION_ERROR",
        error: {
          code,
          message: isVersionConflict
            ? "Your cart changed elsewhere. Refreshing the latest items."
            : err instanceof Error
              ? err.message
              : "Could not clear your cart.",
        },
        markStale: isVersionConflict,
      });
      if (isVersionConflict) {
        trailingRefreshQueuedRef.current = true;
      }
    } finally {
      if (mutationAbortRef.current === controller) {
        mutationAbortRef.current = null;
        mutatingRef.current = false;
        if (
          trailingRefreshQueuedRef.current &&
          currentUserIdRef.current === requestUserId &&
          !refreshInFlightRef.current
        ) {
          trailingRefreshQueuedRef.current = false;
          void executeRefresh();
        }
      }
    }
  }, [apiClient, executeRefresh]);

  const clearCartRestrictions = useCallback(async () => {
    const requestUserId = currentUserIdRef.current;
    if (!requestUserId || mutatingRef.current) return;

    mutatingRef.current = true;
    const seq = ++requestSeqRef.current;
    const controller = new AbortController();
    mutationAbortRef.current = controller;
    dispatch({ type: "MUTATION_START", target: "__restrictions__" });

    try {
      const updated = await apiClient.clearCartRestrictions(controller.signal);
      if (
        controller.signal.aborted ||
        currentUserIdRef.current !== requestUserId ||
        seq < latestAppliedSeqRef.current
      ) {
        return;
      }
      latestAppliedSeqRef.current = seq;
      dispatch({ type: "MUTATION_SUCCESS", cart: updated, updatedAt: new Date().toISOString() });
    } catch (err) {
      if (controller.signal.aborted || currentUserIdRef.current !== requestUserId) return;
      dispatch({
        type: "MUTATION_ERROR",
        error: {
          code: err instanceof ApiError ? err.code : "RESTRICTION_CLEAR_FAILED",
          message: err instanceof Error ? err.message : "Could not clear temporary restrictions.",
        },
        markStale: false,
      });
    } finally {
      if (mutationAbortRef.current === controller) {
        mutationAbortRef.current = null;
        mutatingRef.current = false;
        if (
          trailingRefreshQueuedRef.current &&
          currentUserIdRef.current === requestUserId &&
          !refreshInFlightRef.current
        ) {
          trailingRefreshQueuedRef.current = false;
          void executeRefresh();
        }
      }
    }
  }, [apiClient, executeRefresh]);

  const dismissMutationError = useCallback(() => {
    dispatch({ type: "CLEAR_MUTATION_ERROR" });
  }, []);

  const value = useMemo<CartContextValue>(
    () => ({
      state,
      refreshCart: executeRefresh,
      handleSseCartUpdated,
      setItemQuantity,
      removeItem,
      clearCart,
      clearCartRestrictions,
      dismissMutationError,
    }),
    [
      state,
      executeRefresh,
      handleSseCartUpdated,
      setItemQuantity,
      removeItem,
      clearCart,
      clearCartRestrictions,
      dismissMutationError,
    ]
  );

  return <CartContext.Provider value={value}>{children}</CartContext.Provider>;
}

export function useOptionalCart(): CartContextValue | null {
  return useContext(CartContext);
}

export function useCart(): CartContextValue {
  const ctx = useContext(CartContext);
  if (!ctx) {
    throw new Error("useCart must be used within a CartProvider.");
  }
  return ctx;
}
