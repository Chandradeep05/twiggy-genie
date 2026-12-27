"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  LogOut,
  Menu,
  MessageSquare,
  Plus,
  Receipt,
  RotateCcw,
  Sparkles,
  Trash2,
  User,
  X,
} from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { useCart } from "@/contexts/CartContext";
import { useOrderPreview } from "@/contexts/OrderPreviewContext";
import {
  getToolDisplayLabel,
  type ConversationResponse,
  type DisplayTurn,
  type ToolActivityItem,
} from "@/lib/api/chat-types";
import type { DietType } from "@/lib/api/types";
import { ApiError } from "@/lib/api/errors";
import { consumeSseStream } from "@/lib/api/sse";
import { applySseEventToTurn, buildTurnsFromMessages, generateClientTurnId } from "@/lib/api/turns";
import { useDialogFocusTrap } from "@/lib/useDialogFocusTrap";
import { BannerAlert, Button } from "@/components/ui/primitives";
import { CartDrawer } from "@/components/cart/CartDrawer";
import { LiveCartPanel } from "@/components/cart/LiveCartPanel";
import { OrderPreviewDrawer } from "@/components/orders/OrderPreviewDrawer";
import { ChatComposer } from "./ChatComposer";
import { ToolActivityStrip } from "./ToolActivityStrip";

const STARTER_PROMPTS = [
  "Find veg North Indian restaurants open now under ₹350",
  "Show me Jain-friendly dinner options nearby",
  "What is currently in my cart?",
  "Check the status of my latest order",
];

function formatShortTime(iso: string): string {
  try {
    return new Intl.DateTimeFormat("en-IN", {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    }).format(new Date(iso));
  } catch {
    return "";
  }
}

export function ConversationWorkspace({
  initialConversationId,
}: {
  initialConversationId?: string;
}) {
  const router = useRouter();
  const { user, isLoading: authLoading, apiClient, signOut } = useAuth();
  const { handleSseCartUpdated } = useCart();
  const { openPreview, setActiveConversationId } = useOrderPreview();

  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [mobileCartOpen, setMobileCartOpen] = useState(false);
  const [conversations, setConversations] = useState<ConversationResponse[]>([]);
  const [isLoadingList, setIsLoadingList] = useState(false);
  const [listError, setListError] = useState<string | null>(null);

  const [activeConversation, setActiveConversation] = useState<ConversationResponse | null>(null);
  const [turns, setTurns] = useState<DisplayTurn[]>([]);
  const [isLoadingConversation, setIsLoadingConversation] = useState(false);
  const [conversationError, setConversationError] = useState<string | null>(null);

  const [draft, setDraft] = useState("");
  const [isStreaming, setIsStreaming] = useState(false);
  const [statusAnnouncement, setStatusAnnouncement] = useState("");
  const [pendingRetry, setPendingRetry] = useState<{
    conversationId: string;
    content: string;
    clientTurnId: string;
  } | null>(null);
  const [deleteConfirmId, setDeleteConfirmId] = useState<string | null>(null);
  const [isDeletingId, setIsDeletingId] = useState<string | null>(null);
  const [isClearingRestrictions, setIsClearingRestrictions] = useState(false);
  const [paginatingToolId, setPaginatingToolId] = useState<string | null>(null);
  const [pageErrorByTool, setPageErrorByTool] = useState<Record<string, string>>({});

  const abortRef = useRef<AbortController | null>(null);
  const listAbortRef = useRef<AbortController | null>(null);
  const paginateAbortRef = useRef<AbortController | null>(null);
  const currentUserIdRef = useRef<string | null>(user?.id ?? null);
  const activeConversationIdRef = useRef<string | null>(
    activeConversation?.id ?? initialConversationId ?? null
  );
  const prevUserIdRef = useRef<string | null>(null);
  const timelineEndRef = useRef<HTMLDivElement | null>(null);
  const mobileDrawerRef = useRef<HTMLElement | null>(null);

  useDialogFocusTrap(mobileMenuOpen, mobileDrawerRef, () => setMobileMenuOpen(false));

  currentUserIdRef.current = user?.id ?? null;
  activeConversationIdRef.current = activeConversation?.id ?? initialConversationId ?? null;

  useEffect(() => {
    setActiveConversationId?.(activeConversation?.id ?? initialConversationId ?? null);
    return () => {
      setActiveConversationId?.(null);
    };
  }, [activeConversation?.id, initialConversationId, setActiveConversationId]);

  // Clear all conversation state on logout or account switch so nothing leaks across users.
  useEffect(() => {
    const currentUserId = user?.id ?? null;
    if (prevUserIdRef.current !== currentUserId) {
      abortRef.current?.abort();
      abortRef.current = null;
      listAbortRef.current?.abort();
      listAbortRef.current = null;
      paginateAbortRef.current?.abort();
      paginateAbortRef.current = null;
      activeConversationIdRef.current = null;
      setConversations([]);
      setActiveConversation(null);
      setTurns([]);
      setDraft("");
      setIsStreaming(false);
      setStatusAnnouncement("");
      setPendingRetry(null);
      setConversationError(null);
      setListError(null);
      setDeleteConfirmId(null);
      setPaginatingToolId(null);
      setPageErrorByTool({});
      prevUserIdRef.current = currentUserId;
    }
  }, [user?.id]);

  useEffect(() => {
    if (!authLoading && !user) {
      router.replace("/auth");
    }
  }, [authLoading, user, router]);

  const loadConversations = useCallback(async () => {
    const requestUserId = user?.id ?? null;
    if (!requestUserId) return;
    listAbortRef.current?.abort();
    const controller = new AbortController();
    listAbortRef.current = controller;
    setIsLoadingList(true);
    setListError(null);
    try {
      const res = await apiClient.listConversations(1, 30, controller.signal);
      if (controller.signal.aborted || currentUserIdRef.current !== requestUserId) return;
      setConversations(res.items);
    } catch (err) {
      if (controller.signal.aborted || currentUserIdRef.current !== requestUserId) return;
      if (err instanceof ApiError && err.code === "REQUEST_ABORTED") return;
      setListError(err instanceof Error ? err.message : "Could not load conversation history.");
    } finally {
      if (!controller.signal.aborted && currentUserIdRef.current === requestUserId) {
        setIsLoadingList(false);
      }
      if (listAbortRef.current === controller) {
        listAbortRef.current = null;
      }
    }
  }, [user, apiClient]);

  useEffect(() => {
    if (authLoading || !user) return;
    void loadConversations();
  }, [authLoading, user, loadConversations]);

  const openConversation = useCallback(
    async (conversationId: string, signal?: AbortSignal) => {
      if (activeConversationIdRef.current !== conversationId) {
        abortRef.current?.abort();
        abortRef.current = null;
        paginateAbortRef.current?.abort();
        paginateAbortRef.current = null;
        setActiveConversation(null);
        setTurns([]);
        setIsStreaming(false);
        setStatusAnnouncement("");
        setPendingRetry(null);
        setPaginatingToolId(null);
        setPageErrorByTool({});
        activeConversationIdRef.current = conversationId;
      }
      setIsLoadingConversation(true);
      setConversationError(null);
      try {
        const detail = await apiClient.getConversation(conversationId, signal);
        if (signal?.aborted) return;
        setActiveConversation(detail.conversation);
        setTurns(buildTurnsFromMessages(detail.messages));
      } catch (err) {
        if (signal?.aborted) return;
        if (err instanceof ApiError && err.code === "REQUEST_ABORTED") return;
        setActiveConversation(null);
        setTurns([]);
        setPendingRetry(null);
        setConversationError(
          err instanceof Error ? err.message : "Could not open this conversation."
        );
      } finally {
        if (!signal?.aborted) setIsLoadingConversation(false);
      }
    },
    [apiClient]
  );

  useEffect(() => {
    if (authLoading || !user || !initialConversationId) return;
    const controller = new AbortController();
    void openConversation(initialConversationId, controller.signal);
    return () => controller.abort();
  }, [authLoading, user, initialConversationId, openConversation]);

  useEffect(() => {
    timelineEndRef.current?.scrollIntoView?.({ behavior: "smooth", block: "end" });
  }, [turns]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
      listAbortRef.current?.abort();
      paginateAbortRef.current?.abort();
    };
  }, []);

  async function handleNewConversation() {
    abortRef.current?.abort();
    setConversationError(null);
    setPendingRetry(null);
    setMobileMenuOpen(false);
    try {
      const created = await apiClient.createConversation(null);
      setConversations((prev) => [created, ...prev.filter((c) => c.id !== created.id)]);
      setActiveConversation(created);
      setTurns([]);
      router.push(`/c/${created.id}`);
    } catch (err) {
      setConversationError(
        err instanceof Error ? err.message : "Could not create a new conversation."
      );
    }
  }

  async function handleDeleteConversation(conversationId: string) {
    setIsDeletingId(conversationId);
    setListError(null);
    try {
      await apiClient.deleteConversation(conversationId);
      setConversations((prev) => prev.filter((c) => c.id !== conversationId));
      setDeleteConfirmId(null);
      if (activeConversation?.id === conversationId) {
        abortRef.current?.abort();
        setActiveConversation(null);
        setTurns([]);
        setPendingRetry(null);
        router.push("/");
      }
    } catch (err) {
      setListError(err instanceof Error ? err.message : "Could not delete conversation.");
    } finally {
      setIsDeletingId(null);
    }
  }

  function handleStop() {
    abortRef.current?.abort();
  }

  async function sendTurn(options: { content: string; clientTurnId: string; conversationId?: string }) {
    if (isStreaming) return;
    const trimmed = options.content.trim();
    if (!trimmed) return;
    const requestUserId = user?.id ?? null;
    if (!requestUserId) return;

    setConversationError(null);
    setStatusAnnouncement("Genie is thinking.");
    setIsStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;

    let targetConversation = activeConversation;
    let targetConversationId = options.conversationId ?? targetConversation?.id;

    try {
      if (!targetConversationId) {
        const created = await apiClient.createConversation(trimmed.slice(0, 60), controller.signal);
        if (controller.signal.aborted || currentUserIdRef.current !== requestUserId) {
          return;
        }
        targetConversation = created;
        targetConversationId = created.id;
        activeConversationIdRef.current = created.id;
        setActiveConversation(created);
        setConversations((prev) => [created, ...prev.filter((c) => c.id !== created.id)]);
        // Update the URL without triggering a Next.js App Router remount, which would
        // abort the active Turn 1 SSE stream mid-flight and race the backend lease.
        if (typeof window !== "undefined") {
          window.history.replaceState(null, "", `/c/${created.id}`);
        }
      }
    } catch (err) {
      if (abortRef.current === controller) abortRef.current = null;
      if (currentUserIdRef.current === requestUserId) {
        setIsStreaming(false);
        if (!(err instanceof ApiError && err.code === "REQUEST_ABORTED")) {
          setConversationError(
            err instanceof Error ? err.message : "Could not start a conversation."
          );
        }
      }
      return;
    }

    const tempTurnId = `client-${options.clientTurnId}`;
    const optimisticTurn: DisplayTurn = {
      turnId: tempTurnId,
      clientTurnId: options.clientTurnId,
      userContent: trimmed,
      assistantContent: "",
      tools: [],
      commerceEvents: [],
      state: "streaming",
      createdAt: new Date().toISOString(),
    };

    // Reuse existing turn entry on replay/retry, resetting transient response state
    // so new or replayed deltas never concatenate onto stale partial output.
    setTurns((prev) => {
      const idx = prev.findIndex((t) => t.clientTurnId === options.clientTurnId || t.turnId === tempTurnId);
      if (idx >= 0) {
        const next = [...prev];
        next[idx] = {
          ...next[idx],
          assistantContent: "",
          tools: [],
          commerceEvents: [],
          state: "streaming",
          errorCode: undefined,
          errorMessage: undefined,
          retryable: undefined,
        };
        return next;
      }
      return [...prev, optimisticTurn];
    });
    setDraft("");

    let sawTerminal = false;
    let hadError = false;

    const isStillTargetConversation = () =>
      currentUserIdRef.current === requestUserId &&
      (!targetConversationId || activeConversationIdRef.current === targetConversationId);

    const updateActiveTurn = (updater: (t: DisplayTurn) => DisplayTurn) => {
      if (!isStillTargetConversation()) return;
      setTurns((prev) =>
        prev.map((t) =>
          t.clientTurnId === options.clientTurnId || t.turnId === tempTurnId ? updater(t) : t
        )
      );
    };

    try {
      const response = await apiClient.openConversationStream(
        targetConversationId,
        { content: trimmed, client_turn_id: options.clientTurnId },
        controller.signal
      );

      if (!response.body) {
        throw new ApiError({
          status: 500,
          code: "EMPTY_STREAM",
          message: "The server returned an empty response stream.",
        });
      }

      await consumeSseStream(response.body, {
        signal: controller.signal,
        onEvent: (ev) => {
          if (!isStillTargetConversation()) return;
          if (ev.event === "tool_call_started") {
            setStatusAnnouncement(
              `Running step: ${getToolDisplayLabel(ev.data.tool_name, "running")}.`
            );
          } else if (ev.event === "tool_call_failed") {
            setStatusAnnouncement(
              `Step failed: ${getToolDisplayLabel(ev.data.tool_name, "failed")}.`
            );
          } else if (ev.event === "cart_updated") {
            setStatusAnnouncement("Cart updated.");
            handleSseCartUpdated();
          } else if (ev.event === "order_preview_ready") {
            setStatusAnnouncement("Order preview ready for review.");
          }
          if (ev.event === "message_completed") {
            sawTerminal = true;
            setStatusAnnouncement("Genie response completed.");
          }
          if (ev.event === "error") {
            sawTerminal = true;
            hadError = true;
            setStatusAnnouncement("");
            if (ev.data.retryable) {
              setDraft((cur) => (cur.trim() ? cur : trimmed));
              setPendingRetry({
                conversationId: targetConversationId!,
                content: trimmed,
                clientTurnId: options.clientTurnId,
              });
            }
          }
          updateActiveTurn((t) => applySseEventToTurn(t, ev));
        },
        onMalformed: () => {
          // Non-fatal: continue reading valid frames.
        },
      });

      if (!isStillTargetConversation()) return;

      if (!sawTerminal && !controller.signal.aborted) {
        hadError = true;
        setStatusAnnouncement("");
        updateActiveTurn((t) => ({
          ...t,
          state: "interrupted",
          errorCode: "STREAM_CLOSED",
          errorMessage: "Connection closed before the response completed.",
          retryable: true,
        }));
        setPendingRetry({
          conversationId: targetConversationId,
          content: trimmed,
          clientTurnId: options.clientTurnId,
        });
      } else if (!hadError) {
        setPendingRetry(null);
      }

      void loadConversations();
      if (targetConversationId) {
        try {
          const refreshed = await apiClient.getConversation(targetConversationId);
          if (
            currentUserIdRef.current === requestUserId &&
            activeConversationIdRef.current === targetConversationId
          ) {
            setActiveConversation(refreshed.conversation);
          }
        } catch {
          // Non-fatal: active restriction pill sync best-effort.
        }
      }
    } catch (err) {
      if (!isStillTargetConversation()) return;
      if (err instanceof ApiError && err.code === "REQUEST_ABORTED") {
        setStatusAnnouncement("");
        updateActiveTurn((t) => ({
          ...t,
          state: "interrupted",
          errorCode: "CANCELLED",
          errorMessage: "Response stopped.",
          retryable: true,
        }));
        setPendingRetry({
          conversationId: targetConversationId,
          content: trimmed,
          clientTurnId: options.clientTurnId,
        });
      } else if (err instanceof ApiError && err.code === "CONVERSATION_BUSY") {
        setStatusAnnouncement("");
        setDraft(trimmed);
        setTurns((prev) => prev.filter((t) => t.clientTurnId !== options.clientTurnId));
        setConversationError("Genie is still finishing the previous turn. Please wait a moment and try again.");
      } else if (err instanceof ApiError && err.code === "IDEMPOTENCY_CONFLICT") {
        setStatusAnnouncement("");
        setDraft(trimmed);
        setTurns((prev) => prev.filter((t) => t.clientTurnId !== options.clientTurnId));
        setConversationError(
          "This turn identifier was already used for different message content. Please send again."
        );
        setPendingRetry(null);
      } else {
        // Preserve draft and client_turn_id for safe retry.
        setStatusAnnouncement("");
        setDraft(trimmed);
        updateActiveTurn((t) => ({
          ...t,
          state: "error",
          errorCode: err instanceof ApiError ? err.code : "NETWORK_ERROR",
          errorMessage: err instanceof Error ? err.message : "Failed to send message.",
          retryable: true,
        }));
        setPendingRetry({
          conversationId: targetConversationId,
          content: trimmed,
          clientTurnId: options.clientTurnId,
        });
      }
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null;
      }
      if (isStillTargetConversation()) {
        setIsStreaming(false);
      }
    }
  }

  function handleSubmit() {
    const clientTurnId =
      pendingRetry && pendingRetry.content === draft.trim()
        ? pendingRetry.clientTurnId
        : generateClientTurnId();
    void sendTurn({ content: draft, clientTurnId });
  }

  function handleRetry() {
    if (!pendingRetry) return;
    void sendTurn(pendingRetry);
  }

  async function handlePaginateTool(tool: ToolActivityItem, targetPage: number) {
    const requestUserId = currentUserIdRef.current;
    const convId = activeConversation?.id ?? initialConversationId ?? null;
    if (!requestUserId || targetPage < 1 || paginatingToolId) return;

    paginateAbortRef.current?.abort();
    const controller = new AbortController();
    paginateAbortRef.current = controller;

    setPaginatingToolId(tool.toolCallId);
    setPageErrorByTool((prev) => {
      const next = { ...prev };
      delete next[tool.toolCallId];
      return next;
    });

    const isSamePaginationContext = () =>
      !controller.signal.aborted &&
      currentUserIdRef.current === requestUserId &&
      activeConversationIdRef.current === convId;

    const args = (tool.argumentsSummary ?? {}) as Record<string, unknown>;
    try {
      let nextData: Record<string, unknown> | null = null;
      if (tool.toolName === "search_restaurants") {
        const res = await apiClient.searchRestaurants(
          {
            city: typeof args.city === "string" ? args.city : undefined,
            cuisine: typeof args.cuisine === "string" ? args.cuisine : undefined,
            dish_query: typeof args.dish_query === "string" ? args.dish_query : undefined,
            restaurant_query:
              typeof args.restaurant_query === "string" ? args.restaurant_query : undefined,
            min_price_paise:
              typeof args.min_price_paise === "number" ? args.min_price_paise : undefined,
            max_price_paise:
              typeof args.max_price_paise === "number" ? args.max_price_paise : undefined,
            diet: typeof args.diet === "string" ? (args.diet as DietType) : undefined,
            allergens: Array.isArray(args.allergens)
              ? args.allergens.filter((a): a is string => typeof a === "string")
              : undefined,
            min_rating: typeof args.min_rating === "number" ? args.min_rating : undefined,
            max_eta_minutes:
              typeof args.max_eta_minutes === "number" ? args.max_eta_minutes : undefined,
            spice_level_min:
              typeof args.spice_level_min === "number" ? args.spice_level_min : undefined,
            spice_level_max:
              typeof args.spice_level_max === "number" ? args.spice_level_max : undefined,
            price_band: typeof args.price_band === "number" ? args.price_band : undefined,
            open_only: typeof args.open_only === "boolean" ? args.open_only : undefined,
            conversation_id: convId,
            page: targetPage,
            page_size: typeof args.page_size === "number" ? args.page_size : 10,
          },
          controller.signal
        );
        nextData = res as unknown as Record<string, unknown>;
      } else if (tool.toolName === "get_menu" && typeof args.restaurant_id === "string") {
        const res = await apiClient.getRestaurantMenu(
          args.restaurant_id,
          {
            dish_query: typeof args.dish_query === "string" ? args.dish_query : undefined,
            veg_type:
              args.veg_type === "veg" || args.veg_type === "egg" || args.veg_type === "nonveg"
                ? args.veg_type
                : undefined,
            diet: typeof args.diet === "string" ? (args.diet as DietType) : undefined,
            allergens: Array.isArray(args.allergens)
              ? args.allergens.filter((a): a is string => typeof a === "string")
              : undefined,
            available_only:
              typeof args.available_only === "boolean" ? args.available_only : undefined,
            conversation_id: convId,
            page: targetPage,
            page_size: typeof args.page_size === "number" ? args.page_size : 12,
          },
          controller.signal
        );
        nextData = res as unknown as Record<string, unknown>;
      }

      if (!nextData || !isSamePaginationContext()) return;
      setTurns((prev) =>
        prev.map((turn) => ({
          ...turn,
          tools: turn.tools.map((t) =>
            t.toolCallId === tool.toolCallId
              ? { ...t, resultData: nextData!, paginatedViaRest: true }
              : t
          ),
        }))
      );
    } catch (err) {
      if (!isSamePaginationContext()) return;
      setPageErrorByTool((prev) => ({
        ...prev,
        [tool.toolCallId]:
          err instanceof Error ? err.message : "Could not load the requested page.",
      }));
    } finally {
      if (paginateAbortRef.current === controller) {
        paginateAbortRef.current = null;
      }
      if (isSamePaginationContext()) {
        setPaginatingToolId(null);
      }
    }
  }

  if (authLoading || !user) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-canvas px-4">
        <p className="text-sm text-ink-muted">Loading workspace…</p>
      </main>
    );
  }

  const sidebarContent = (
    <div className="flex h-full flex-col bg-surface">
      <div className="flex h-14 items-center justify-between border-b border-border px-4">
        <Link href="/" className="flex items-center gap-2 font-display text-base font-bold text-ink">
          <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-brand text-white">
            <Sparkles className="h-4 w-4" aria-hidden="true" />
          </span>
          Twiggy Genie
        </Link>
        <button
          type="button"
          aria-label="Close navigation"
          onClick={() => setMobileMenuOpen(false)}
          className="rounded-md p-1 text-ink-secondary hover:bg-surface-muted lg:hidden"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      <div className="p-3">
        <Button onClick={handleNewConversation} className="w-full justify-start" size="md">
          <Plus className="h-4 w-4" aria-hidden="true" />
          New Conversation
        </Button>
      </div>

      <div className="flex-1 overflow-y-auto px-2 pb-3">
        <p className="px-2 pb-1.5 text-[11px] font-semibold uppercase tracking-wide text-ink-muted">
          Conversations
        </p>
        {listError && (
          <div className="px-2 pb-2">
            <BannerAlert tone="error">{listError}</BannerAlert>
          </div>
        )}
        {isLoadingList && conversations.length === 0 ? (
          <p className="px-2 py-3 text-xs text-ink-muted">Loading history…</p>
        ) : conversations.length === 0 ? (
          <p className="px-2 py-3 text-xs text-ink-muted">
            No conversations yet. Start a new order chat to discover restaurants.
          </p>
        ) : (
          <ul className="space-y-0.5">
            {conversations.map((conv) => {
              const active = activeConversation?.id === conv.id;
              const confirming = deleteConfirmId === conv.id;
              return (
                <li
                  key={conv.id}
                  className={`group rounded-[var(--radius-control)] transition-colors ${
                    active ? "bg-brand-soft/70 text-ink" : "text-ink-secondary hover:bg-surface-muted"
                  }`}
                >
                  <div className="flex items-center gap-1 px-2 py-2">
                    <Link
                      href={`/c/${conv.id}`}
                      onClick={() => setMobileMenuOpen(false)}
                      className="flex min-w-0 flex-1 items-start gap-2"
                    >
                      <MessageSquare
                        className={`mt-0.5 h-3.5 w-3.5 shrink-0 ${active ? "text-brand" : "text-ink-muted"}`}
                        aria-hidden="true"
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium">
                          {conv.title || "Untitled order chat"}
                        </span>
                        <span className="block text-[11px] text-ink-muted">
                          {formatShortTime(conv.updated_at)}
                        </span>
                      </span>
                    </Link>
                    {confirming ? (
                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          aria-label={`Confirm delete ${conv.title || "conversation"}`}
                          disabled={isDeletingId === conv.id}
                          onClick={() => void handleDeleteConversation(conv.id)}
                          className="min-h-7 rounded bg-danger px-2 py-1 text-[11px] font-medium text-white hover:opacity-90 disabled:opacity-50"
                        >
                          Delete
                        </button>
                        <button
                          type="button"
                          aria-label="Cancel delete"
                          onClick={() => setDeleteConfirmId(null)}
                          className="min-h-7 rounded px-2 py-1 text-[11px] text-ink-secondary hover:bg-surface"
                        >
                          Cancel
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        aria-label={`Delete ${conv.title || "conversation"}`}
                        onClick={() => setDeleteConfirmId(conv.id)}
                        className="flex min-h-7 min-w-7 items-center justify-center rounded p-1.5 text-ink-muted opacity-100 transition-opacity hover:bg-surface hover:text-danger focus:opacity-100 lg:opacity-0 lg:group-hover:opacity-100"
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="border-t border-border p-3 space-y-1">
        <Link
          href="/orders"
          onClick={() => setMobileMenuOpen(false)}
          className="flex items-center gap-2 rounded-[var(--radius-control)] px-2.5 py-2 text-sm font-medium text-ink-secondary transition-colors hover:bg-surface-muted hover:text-ink"
        >
          <Receipt className="h-4 w-4" aria-hidden="true" />
          <span>Orders</span>
        </Link>
        <Link
          href="/profile"
          className="flex items-center gap-2 rounded-[var(--radius-control)] px-2.5 py-2 text-sm font-medium text-ink-secondary transition-colors hover:bg-surface-muted hover:text-ink"
        >
          <User className="h-4 w-4" aria-hidden="true" />
          <span className="truncate">{user.email ?? "Profile"}</span>
        </Link>
        <button
          type="button"
          onClick={signOut}
          className="flex w-full items-center gap-2 rounded-[var(--radius-control)] px-2.5 py-2 text-sm font-medium text-ink-secondary transition-colors hover:bg-surface-muted hover:text-ink"
        >
          <LogOut className="h-4 w-4" aria-hidden="true" />
          Sign Out
        </button>
      </div>
    </div>
  );

  return (
    <div className="flex h-dvh w-full overflow-hidden bg-canvas">
      {/* Desktop Left Sidebar */}
      <aside className="hidden w-[260px] shrink-0 border-r border-border lg:block">
        {sidebarContent}
      </aside>

      {/* Mobile Drawer */}
      {mobileMenuOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Conversations navigation"
          className="fixed inset-0 z-40 flex lg:hidden"
        >
          <div
            className="fixed inset-0 bg-ink/40"
            onClick={() => setMobileMenuOpen(false)}
            aria-hidden="true"
          />
          <aside
            ref={mobileDrawerRef}
            tabIndex={-1}
            className="relative z-50 w-[280px] max-w-[85vw] border-r border-border shadow-lg focus:outline-none"
          >
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Center Conversation Stage */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center justify-between border-b border-border bg-surface px-4 sm:px-6">
          <div className="flex min-w-0 items-center gap-2.5">
            <button
              type="button"
              aria-label="Open conversations menu"
              onClick={() => setMobileMenuOpen(true)}
              className="rounded-md p-1.5 text-ink-secondary hover:bg-surface-muted lg:hidden"
            >
              <Menu className="h-5 w-5" aria-hidden="true" />
            </button>
            <h1 className="truncate font-display text-base font-semibold text-ink">
              {activeConversation?.title || "New Order Chat"}
            </h1>
          </div>
          <div className="flex items-center gap-3 lg:hidden">
            <Link href="/orders" className="text-xs font-medium text-ink-secondary hover:text-ink">
              Orders
            </Link>
            <Link href="/profile" className="text-xs font-medium text-ink-secondary hover:text-ink">
              Profile
            </Link>
          </div>
        </header>

        <div role="status" aria-live="polite" aria-atomic="true" className="sr-only">
          {statusAnnouncement}
        </div>

        {activeConversation &&
          (activeConversation.constraint_diet ||
            (activeConversation.constraint_allergens?.length ?? 0) > 0) && (
            <div
              data-testid="conversation-temp-restrictions"
              className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-brand-soft/40 px-4 py-2 text-xs sm:px-6"
            >
              <span className="text-ink-secondary">
                <strong className="font-semibold text-ink">Temporary chat restrictions</strong>{" "}
                (this conversation only):{" "}
                {[
                  activeConversation.constraint_diet
                    ? `diet=${activeConversation.constraint_diet}`
                    : null,
                  activeConversation.constraint_allergens &&
                  activeConversation.constraint_allergens.length > 0
                    ? `allergens=${activeConversation.constraint_allergens.join(", ")}`
                    : null,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </span>
              <button
                type="button"
                disabled={isClearingRestrictions}
                onClick={async () => {
                  const reqUserId = user?.id ?? null;
                  const targetConvId = activeConversation.id;
                  setIsClearingRestrictions(true);
                  try {
                    const updated = await apiClient.clearConversationRestrictions(
                      targetConvId
                    );
                    if (
                      currentUserIdRef.current === reqUserId &&
                      activeConversationIdRef.current === targetConvId
                    ) {
                      setActiveConversation(updated);
                    }
                  } catch (err) {
                    if (
                      currentUserIdRef.current === reqUserId &&
                      activeConversationIdRef.current === targetConvId
                    ) {
                      setConversationError(
                        err instanceof Error
                          ? err.message
                          : "Could not clear conversation restrictions."
                      );
                    }
                  } finally {
                    setIsClearingRestrictions(false);
                  }
                }}
                className="min-h-7 rounded border border-border bg-surface px-2.5 py-1 text-[11px] font-medium text-ink-secondary hover:bg-surface-muted hover:text-ink disabled:opacity-50"
              >
                {isClearingRestrictions ? "Clearing..." : "Clear chat restrictions"}
              </button>
            </div>
          )}

        <main className="flex-1 overflow-y-auto px-4 py-6 sm:px-6">
          <div className="mx-auto max-w-3xl space-y-6">
            {conversationError && (
              <BannerAlert tone="error" title="Conversation error">
                {conversationError}
              </BannerAlert>
            )}

            {isLoadingConversation ? (
              <p className="text-sm text-ink-muted">Loading conversation…</p>
            ) : turns.length === 0 ? (
              <section className="py-10 text-center sm:py-16">
                <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-xl bg-brand-soft text-brand">
                  <Sparkles className="h-6 w-6" aria-hidden="true" />
                </div>
                <h2 className="font-display text-xl font-bold text-ink sm:text-2xl">
                  What are you craving today?
                </h2>
                <p className="mx-auto mt-2 max-w-md text-sm text-ink-secondary">
                  Tell Genie your cuisine, budget, or dietary needs. All prices, menus, and safety
                  checks come directly from the commerce engine.
                </p>
                <div className="mx-auto mt-6 grid max-w-xl gap-2 text-left sm:grid-cols-2">
                  {STARTER_PROMPTS.map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      onClick={() => setDraft(prompt)}
                      className="rounded-[var(--radius-control)] border border-border bg-surface px-3.5 py-2.5 text-sm text-ink-secondary transition-colors hover:border-brand hover:text-ink"
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </section>
            ) : (
              turns.map((turn) => (
                <article key={turn.turnId} className="space-y-3">
                  {turn.userContent && (
                    <div className="flex justify-end">
                      <div className="max-w-[85%] rounded-[var(--radius-card)] bg-ink-accent px-4 py-2.5 text-sm leading-relaxed text-white sm:max-w-[75%]">
                        <p className="whitespace-pre-wrap">{turn.userContent}</p>
                      </div>
                    </div>
                  )}

                  <div className="flex items-start gap-3">
                    <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-brand-soft text-brand">
                      <Sparkles className="h-4 w-4" aria-hidden="true" />
                    </span>
                    <div className="min-w-0 flex-1 space-y-2">
                      <ToolActivityStrip
                        tools={turn.tools}
                        onPaginateTool={(tool, targetPage) =>
                          void handlePaginateTool(tool, targetPage)
                        }
                        paginatingToolId={paginatingToolId}
                        pageErrorByTool={pageErrorByTool}
                      />

                      {turn.assistantContent ? (
                        <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink">
                          {turn.assistantContent}
                          {turn.state === "streaming" && (
                            <span
                              className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-brand align-text-bottom"
                              aria-hidden="true"
                            />
                          )}
                        </p>
                      ) : turn.state === "streaming" ? (
                        <p className="text-sm text-ink-muted">Thinking…</p>
                      ) : null}

                      {turn.commerceEvents.length > 0 && (
                        <div className="flex flex-wrap items-center gap-2 pt-1">
                          {turn.commerceEvents.map((evName) => (
                            <span
                              key={evName}
                              className="rounded-full border border-border bg-surface px-2.5 py-0.5 text-[11px] font-medium text-ink-secondary"
                            >
                              {evName === "cart_updated"
                                ? "Cart updated"
                                : evName === "order_preview_ready"
                                  ? "Order preview ready"
                                  : "Confirmation required"}
                            </span>
                          ))}
                          {(turn.commerceEvents.includes("order_preview_ready") ||
                            turn.commerceEvents.includes("confirmation_required")) && (
                            <Button
                              type="button"
                              size="sm"
                              variant="secondary"
                              onClick={() =>
                                void openPreview(
                                  activeConversation?.id ?? initialConversationId ?? null
                                )
                              }
                            >
                              Review & Confirm Order
                            </Button>
                          )}
                        </div>
                      )}

                      {(turn.state === "error" || turn.state === "interrupted") &&
                        turn.errorMessage && (
                          <BannerAlert tone={turn.state === "interrupted" ? "warning" : "error"}>
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <span>{turn.errorMessage}</span>
                              {turn.retryable && pendingRetry && (
                                <Button size="sm" variant="secondary" onClick={handleRetry}>
                                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                                  Retry turn
                                </Button>
                              )}
                            </div>
                          </BannerAlert>
                        )}
                    </div>
                  </div>
                </article>
              ))
            )}
            <div ref={timelineEndRef} />
          </div>
        </main>

        <CartDrawer open={mobileCartOpen} onOpenChange={setMobileCartOpen} />

        <ChatComposer
          value={draft}
          onChange={setDraft}
          onSubmit={handleSubmit}
          onStop={handleStop}
          isStreaming={isStreaming}
          disabled={isLoadingConversation}
        />
      </div>

      {/* Desktop Right Live Cart Panel */}
      <aside className="hidden w-[360px] shrink-0 border-l border-border bg-surface xl:block">
        <LiveCartPanel />
      </aside>

      <OrderPreviewDrawer />
    </div>
  );
}
