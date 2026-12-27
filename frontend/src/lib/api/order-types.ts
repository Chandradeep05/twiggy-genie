/** Verified backend contracts for Phase 4 / Phase 6.5.4 Order APIs. */

import type { ETABasis } from "./cart-types";
import type { PaginationMeta } from "./chat-types";

export const MAX_CUSTOMER_INSTRUCTIONS_LENGTH = 500;
export const HIGH_VALUE_THRESHOLD_PAISE = 200_000;
export const MAX_ORDER_ITEM_QUANTITY = 50;

export type OrderStatus =
  | "PLACED"
  | "ACCEPTED"
  | "PREPARING"
  | "OUT_FOR_DELIVERY"
  | "DELIVERED"
  | "CANCELLED";

export const ORDER_STATUSES: ReadonlySet<string> = new Set<OrderStatus>([
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
  "CANCELLED",
]);

export type OrderErrorCode =
  | "CART_EMPTY"
  | "RESTAURANT_CLOSED"
  | "DISH_UNAVAILABLE"
  | "DIETARY_CONFLICT"
  | "ALLERGEN_CONFLICT"
  | "UNKNOWN_ALLERGEN_COVERAGE"
  | "PRICE_CHANGED"
  | "BUDGET_EXCEEDED"
  | "HIGH_VALUE_CONFIRMATION_REQUIRED"
  | "PREVIEW_NOT_FOUND"
  | "PREVIEW_EXPIRED"
  | "PREVIEW_STALE"
  | "CONFIRMATION_NOT_FOUND"
  | "CONFIRMATION_EXPIRED"
  | "CONFIRMATION_STALE"
  | "CONFIRMATION_ALREADY_USED"
  | "ORDER_NOT_FOUND"
  | "ORDER_NOT_CANCELLABLE"
  | "INVALID_ORDER_TIMING"
  | "DELIVERY_ADDRESS_REQUIRED"
  | "HUMAN_APPROVAL_REQUIRED"
  | "CONVERSATION_NOT_FOUND"
  | "FORBIDDEN";

export interface OrderPreviewRequest {
  conversation_id?: string | null;
}

export interface OrderPreviewAcknowledgeRequest {
  acknowledge_budget_exceeded: boolean;
  acknowledge_high_value: boolean;
  conversation_id?: string | null;
}

export interface OrderPlaceRequest {
  confirmation_id: string;
  conversation_id?: string | null;
  customer_instructions?: string | null;
}

export interface OrderPreviewItemResponse {
  dish_id: string;
  name: string;
  veg_type: string;
  jain_friendly: boolean;
  quantity: number;
  unit_price_paise: number;
  unit_price_paise_at_add: number;
  price_changed: boolean;
  line_total_paise: number;
  prep_minutes: number;
}

export interface OrderPreviewResponse {
  preview_session_id: string;
  confirmation_id: string | null;
  conversation_id?: string | null;
  cart_version: number;
  restaurant_id: string;
  restaurant_name: string;
  items: OrderPreviewItemResponse[];
  subtotal_paise: number;
  delivery_fee_paise: number;
  platform_fee_paise: number;
  gst_paise: number;
  total_paise: number;
  prep_minutes: number;
  eta_minutes: number;
  eta_basis: ETABasis;
  eta_assumptions: string;
  effective_budget_paise: number | null;
  budget_exceeded: boolean;
  budget_acknowledged: boolean;
  high_value_required: boolean;
  high_value_acknowledged: boolean;
  required_acknowledgements: OrderErrorCode[];
  price_drift_detected: boolean;
  cross_contamination_warning: boolean;
  approval_channel?: string;
  delivery_address?: string | null;
  delivery_city?: string | null;
  warnings: string[];
  expires_at: string;
}

export interface OrderItemResponse {
  id: string;
  dish_id: string;
  dish_name: string;
  veg_type: string;
  jain_friendly: boolean;
  unit_price_paise: number;
  quantity: number;
  line_total_paise: number;
}

export interface OrderResponse {
  id: string;
  order_number: string;
  status: OrderStatus;
  restaurant_id: string;
  restaurant_name: string;
  items: OrderItemResponse[];
  subtotal_paise: number;
  delivery_fee_paise: number;
  platform_fee_paise: number;
  gst_paise: number;
  total_paise: number;
  prep_minutes: number;
  eta_minutes: number;
  eta_basis: ETABasis;
  delivery_address: string | null;
  delivery_city: string | null;
  customer_instructions: string | null;
  placed_at: string;
  cancelled_at: string | null;
  is_cancellable: boolean;
}

export interface OrderListResponse {
  items: OrderResponse[];
  pagination: PaginationMeta;
}

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const ORDER_ERROR_CODES: ReadonlySet<string> = new Set<OrderErrorCode>([
  "CART_EMPTY",
  "RESTAURANT_CLOSED",
  "DISH_UNAVAILABLE",
  "DIETARY_CONFLICT",
  "ALLERGEN_CONFLICT",
  "UNKNOWN_ALLERGEN_COVERAGE",
  "PRICE_CHANGED",
  "BUDGET_EXCEEDED",
  "HIGH_VALUE_CONFIRMATION_REQUIRED",
  "PREVIEW_NOT_FOUND",
  "PREVIEW_EXPIRED",
  "PREVIEW_STALE",
  "CONFIRMATION_NOT_FOUND",
  "CONFIRMATION_EXPIRED",
  "CONFIRMATION_STALE",
  "CONFIRMATION_ALREADY_USED",
  "ORDER_NOT_FOUND",
  "ORDER_NOT_CANCELLABLE",
  "INVALID_ORDER_TIMING",
  "DELIVERY_ADDRESS_REQUIRED",
  "HUMAN_APPROVAL_REQUIRED",
  "CONVERSATION_NOT_FOUND",
  "FORBIDDEN",
]);

function isUuid(v: unknown): v is string {
  return typeof v === "string" && UUID_RE.test(v);
}

function isNonNegInt(v: unknown): v is number {
  return typeof v === "number" && Number.isInteger(v) && v >= 0;
}

function isPosInt(v: unknown): v is number {
  return typeof v === "number" && Number.isInteger(v) && v > 0;
}

function isEtaBasis(v: unknown): v is ETABasis {
  return v === "coordinate_estimate" || v === "city_estimate";
}

function isPaginationMeta(v: unknown): v is PaginationMeta {
  if (typeof v !== "object" || v === null) return false;
  const p = v as Record<string, unknown>;
  return (
    isPosInt(p.page) &&
    isPosInt(p.page_size) &&
    isNonNegInt(p.total) &&
    isNonNegInt(p.total_pages)
  );
}

export function isOrderPreviewItemResponse(value: unknown): value is OrderPreviewItemResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.dish_id === "string" &&
    typeof v.name === "string" &&
    typeof v.veg_type === "string" &&
    typeof v.jain_friendly === "boolean" &&
    isPosInt(v.quantity) &&
    v.quantity <= MAX_ORDER_ITEM_QUANTITY &&
    isPosInt(v.unit_price_paise) &&
    isPosInt(v.unit_price_paise_at_add) &&
    typeof v.price_changed === "boolean" &&
    isPosInt(v.line_total_paise) &&
    isPosInt(v.prep_minutes)
  );
}

export function isOrderPreviewResponse(value: unknown): value is OrderPreviewResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    isUuid(v.preview_session_id) &&
    (v.confirmation_id === null || isUuid(v.confirmation_id)) &&
    (v.conversation_id === undefined || v.conversation_id === null || isUuid(v.conversation_id)) &&
    isPosInt(v.cart_version) &&
    typeof v.restaurant_id === "string" &&
    typeof v.restaurant_name === "string" &&
    Array.isArray(v.items) &&
    v.items.every(isOrderPreviewItemResponse) &&
    isPosInt(v.subtotal_paise) &&
    isNonNegInt(v.delivery_fee_paise) &&
    isNonNegInt(v.platform_fee_paise) &&
    isNonNegInt(v.gst_paise) &&
    isPosInt(v.total_paise) &&
    isPosInt(v.prep_minutes) &&
    isPosInt(v.eta_minutes) &&
    isEtaBasis(v.eta_basis) &&
    typeof v.eta_assumptions === "string" &&
    (v.effective_budget_paise === null || isNonNegInt(v.effective_budget_paise)) &&
    typeof v.budget_exceeded === "boolean" &&
    typeof v.budget_acknowledged === "boolean" &&
    typeof v.high_value_required === "boolean" &&
    typeof v.high_value_acknowledged === "boolean" &&
    Array.isArray(v.required_acknowledgements) &&
    v.required_acknowledgements.every((c) => typeof c === "string" && ORDER_ERROR_CODES.has(c)) &&
    typeof v.price_drift_detected === "boolean" &&
    typeof v.cross_contamination_warning === "boolean" &&
    (v.approval_channel === undefined || typeof v.approval_channel === "string") &&
    (v.delivery_address === undefined ||
      v.delivery_address === null ||
      typeof v.delivery_address === "string") &&
    (v.delivery_city === undefined ||
      v.delivery_city === null ||
      typeof v.delivery_city === "string") &&
    Array.isArray(v.warnings) &&
    v.warnings.every((w) => typeof w === "string") &&
    typeof v.expires_at === "string"
  );
}

export function isOrderItemResponse(value: unknown): value is OrderItemResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    isUuid(v.id) &&
    typeof v.dish_id === "string" &&
    typeof v.dish_name === "string" &&
    typeof v.veg_type === "string" &&
    typeof v.jain_friendly === "boolean" &&
    isPosInt(v.unit_price_paise) &&
    isPosInt(v.quantity) &&
    v.quantity <= MAX_ORDER_ITEM_QUANTITY &&
    isPosInt(v.line_total_paise)
  );
}

export function isOrderResponse(value: unknown): value is OrderResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    isUuid(v.id) &&
    typeof v.order_number === "string" &&
    typeof v.status === "string" &&
    ORDER_STATUSES.has(v.status) &&
    typeof v.restaurant_id === "string" &&
    typeof v.restaurant_name === "string" &&
    Array.isArray(v.items) &&
    v.items.every(isOrderItemResponse) &&
    isPosInt(v.subtotal_paise) &&
    isNonNegInt(v.delivery_fee_paise) &&
    isNonNegInt(v.platform_fee_paise) &&
    isNonNegInt(v.gst_paise) &&
    isPosInt(v.total_paise) &&
    isPosInt(v.prep_minutes) &&
    isPosInt(v.eta_minutes) &&
    isEtaBasis(v.eta_basis) &&
    (v.delivery_address === null || typeof v.delivery_address === "string") &&
    (v.delivery_city === null || typeof v.delivery_city === "string") &&
    (v.customer_instructions === null ||
      (typeof v.customer_instructions === "string" &&
        v.customer_instructions.length <= MAX_CUSTOMER_INSTRUCTIONS_LENGTH)) &&
    typeof v.placed_at === "string" &&
    (v.cancelled_at === null || typeof v.cancelled_at === "string") &&
    typeof v.is_cancellable === "boolean"
  );
}

export function isOrderListResponse(value: unknown): value is OrderListResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    Array.isArray(v.items) &&
    v.items.every(isOrderResponse) &&
    isPaginationMeta(v.pagination)
  );
}

export function isOrderPlaceRequestValid(payload: OrderPlaceRequest): {
  valid: boolean;
  error?: string;
} {
  if (!isUuid(payload.confirmation_id)) {
    return { valid: false, error: "confirmation_id must be a valid UUID." };
  }
  if (
    payload.customer_instructions !== undefined &&
    payload.customer_instructions !== null &&
    payload.customer_instructions.length > MAX_CUSTOMER_INSTRUCTIONS_LENGTH
  ) {
    return {
      valid: false,
      error: `customer_instructions must not exceed ${MAX_CUSTOMER_INSTRUCTIONS_LENGTH} characters.`,
    };
  }
  return { valid: true };
}
