/** Verified backend contracts for Phase 6.4 / 6.5.2 conversations & SSE. */

export const MAX_CHAT_CONTENT_LENGTH = 4000;
export const MAX_CLIENT_TURN_ID_LENGTH = 128;
export const MAX_CONVERSATION_TITLE_LENGTH = 120;

export type ConversationRole = "user" | "assistant" | "tool_call" | "tool_result";

export interface PaginationMeta {
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
}

export interface ConversationResponse {
  id: string;
  title: string | null;
  active_turn_id: string | null;
  constraint_diet?: string | null;
  constraint_allergens?: string[];
  created_at: string;
  updated_at: string;
}

export interface ConversationMessageResponse {
  id: string;
  turn_id: string;
  seq: number;
  role: ConversationRole;
  content: string | null;
  tool_name: string | null;
  tool_call_id: string | null;
  tool_payload: Record<string, unknown> | null;
  is_error: boolean;
  provider: string | null;
  model: string | null;
  created_at: string;
}

export interface ConversationListResponse {
  items: ConversationResponse[];
  pagination: PaginationMeta;
}

/** Backend returns authoritative `cart` alongside conversation & messages. */
export interface ConversationDetailResponse {
  conversation: ConversationResponse;
  messages: ConversationMessageResponse[];
  cart: Record<string, unknown>;
}

/** Exact 10 SSE events emitted by backend/app/api/routes_chat.py. */
export type SseEventName =
  | "message_started"
  | "tool_call_started"
  | "tool_call_completed"
  | "tool_call_failed"
  | "cart_updated"
  | "order_preview_ready"
  | "confirmation_required"
  | "assistant_delta"
  | "message_completed"
  | "error";

export interface MessageStartedPayload {
  conversation_id: string;
  turn_id: string;
  user_message_id: string;
  seq: number;
}

export interface ToolCallStartedPayload {
  tool_call_id: string;
  tool_name: string;
  arguments_summary?: Record<string, unknown>;
}

export interface ToolCallCompletedPayload {
  tool_call_id: string;
  tool_name: string;
  summary: string;
  data?: Record<string, unknown>;
}

export interface ToolCallFailedPayload {
  tool_call_id: string;
  tool_name: string;
  code: string;
  message: string;
}

export interface ConfirmationRequiredPayload {
  preview_session_id?: string | null;
  required_acknowledgements?: string[];
  total_paise?: number | null;
}

export interface AssistantDeltaPayload {
  turn_id: string;
  delta: string;
}

export interface MessageCompletedPayload {
  turn_id: string;
  assistant_message_id: string;
  provider: string | null;
  model: string | null;
  state: "completed" | "replayed";
}

export interface StreamErrorPayload {
  code: string;
  message: string;
  retryable: boolean;
}

export type ParsedSseEvent =
  | { id: string; event: "message_started"; data: MessageStartedPayload }
  | { id: string; event: "tool_call_started"; data: ToolCallStartedPayload }
  | { id: string; event: "tool_call_completed"; data: ToolCallCompletedPayload }
  | { id: string; event: "tool_call_failed"; data: ToolCallFailedPayload }
  | { id: string; event: "cart_updated"; data: Record<string, unknown> }
  | { id: string; event: "order_preview_ready"; data: Record<string, unknown> }
  | { id: string; event: "confirmation_required"; data: ConfirmationRequiredPayload }
  | { id: string; event: "assistant_delta"; data: AssistantDeltaPayload }
  | { id: string; event: "message_completed"; data: MessageCompletedPayload }
  | { id: string; event: "error"; data: StreamErrorPayload };

export type ToolActivityStatus = "running" | "completed" | "failed";

export interface ToolActivityItem {
  toolCallId: string;
  toolName: string;
  status: ToolActivityStatus;
  summary?: string;
  errorCode?: string;
  errorMessage?: string;
  argumentsSummary?: Record<string, unknown>;
  resultData?: Record<string, unknown>;
  paginatedViaRest?: boolean;
}

export interface DisplayTurn {
  turnId: string;
  clientTurnId?: string;
  userContent?: string;
  userMessageId?: string;
  assistantContent: string;
  assistantMessageId?: string;
  provider?: string | null;
  model?: string | null;
  tools: ToolActivityItem[];
  commerceEvents: Array<"cart_updated" | "order_preview_ready" | "confirmation_required">;
  state: "streaming" | "completed" | "replayed" | "interrupted" | "error";
  errorCode?: string;
  errorMessage?: string;
  retryable?: boolean;
  createdAt: string;
}

export const KNOWN_SSE_EVENTS: ReadonlySet<string> = new Set<SseEventName>([
  "message_started",
  "tool_call_started",
  "tool_call_completed",
  "tool_call_failed",
  "cart_updated",
  "order_preview_ready",
  "confirmation_required",
  "assistant_delta",
  "message_completed",
  "error",
]);

export function getToolDisplayLabel(toolName: string, status: ToolActivityStatus): string {
  const labels: Record<string, { running: string; completed: string; failed: string }> = {
    search_restaurants: {
      running: "Finding restaurants",
      completed: "Searched restaurants",
      failed: "Restaurant search failed",
    },
    get_menu: {
      running: "Checking the menu",
      completed: "Checked menu",
      failed: "Menu lookup failed",
    },
    add_to_cart: {
      running: "Updating your cart",
      completed: "Cart updated",
      failed: "Could not update cart",
    },
    view_cart: {
      running: "Checking your cart",
      completed: "Checked cart",
      failed: "Could not check cart",
    },
    preview_order: {
      running: "Reviewing your order",
      completed: "Order preview ready",
      failed: "Order preview failed",
    },
    track_order: {
      running: "Checking order status",
      completed: "Checked order status",
      failed: "Order lookup failed",
    },
    cancel_order: {
      running: "Cancelling order",
      completed: "Order cancelled",
      failed: "Could not cancel order",
    },
  };

  const entry = labels[toolName];
  if (entry) return entry[status];
  if (status === "running") return `Running ${toolName}`;
  if (status === "completed") return `Completed ${toolName}`;
  return `${toolName} failed`;
}

export function isConversationResponse(value: unknown): value is ConversationResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.id === "string" &&
    (v.title === null || typeof v.title === "string") &&
    (v.active_turn_id === null || typeof v.active_turn_id === "string") &&
    (v.constraint_diet === undefined ||
      v.constraint_diet === null ||
      typeof v.constraint_diet === "string") &&
    (v.constraint_allergens === undefined ||
      (Array.isArray(v.constraint_allergens) &&
        v.constraint_allergens.every((a) => typeof a === "string"))) &&
    typeof v.created_at === "string" &&
    typeof v.updated_at === "string"
  );
}

export function isConversationListResponse(value: unknown): value is ConversationListResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    Array.isArray(v.items) &&
    v.items.every(isConversationResponse) &&
    typeof v.pagination === "object" &&
    v.pagination !== null
  );
}

export function isConversationDetailResponse(value: unknown): value is ConversationDetailResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    isConversationResponse(v.conversation) &&
    Array.isArray(v.messages) &&
    typeof v.cart === "object" &&
    v.cart !== null
  );
}
