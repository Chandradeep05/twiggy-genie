/** Verified backend contracts for Phase 3 / Phase 6.5.3 Cart APIs. */

export const MAX_CART_ITEM_QUANTITY = 50;
export const MAX_MUTATION_ID_LENGTH = 128;

export type CartMutationMode = "add" | "set";
export type ETABasis = "coordinate_estimate" | "city_estimate";

export type CartErrorCode =
  | "CART_NOT_FOUND"
  | "DISH_NOT_FOUND"
  | "DIFFERENT_RESTAURANT"
  | "CART_VERSION_CONFLICT"
  | "IDEMPOTENCY_CONFLICT"
  | "QUANTITY_LIMIT_EXCEEDED"
  | "RESTAURANT_CLOSED"
  | "DISH_UNAVAILABLE"
  | "DIETARY_CONFLICT"
  | "ALLERGEN_CONFLICT"
  | "UNKNOWN_ALLERGEN_COVERAGE"
  | "PRICE_CHANGED"
  | "INVALID_MUTATION";

export interface CartMutationRequest {
  dish_id: string;
  quantity: number;
  mode: CartMutationMode;
  mutation_id: string;
  expected_version?: number | null;
}

export interface CartClearRequest {
  mutation_id: string;
  expected_version?: number | null;
}

export interface CartRestaurantSummary {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  open_hours: string;
  timezone: string;
  currently_open: boolean;
  eta_minutes: number;
  eta_basis: ETABasis;
  eta_assumptions: string;
}

export interface CartItemResponse {
  cart_item_id: string;
  dish_id: string;
  name: string;
  veg_type: string;
  jain_friendly: boolean;
  quantity: number;
  unit_price_paise: number;
  unit_price_paise_at_add: number;
  price_changed: boolean;
  line_subtotal_paise: number;
  is_available: boolean;
  safety_status: string;
  safety_reason: string;
  cross_contamination_warning: boolean;
  stale_reasons: string[];
}

export interface CartResponse {
  cart_id: string | null;
  version: number;
  restaurant_id: string | null;
  restaurant: CartRestaurantSummary | null;
  items: CartItemResponse[];
  subtotal_paise: number;
  delivery_fee_paise: number;
  platform_fee_paise: number;
  gst_paise: number;
  total_paise: number;
  is_simulation_policy: boolean;
  has_stale_items: boolean;
  stale_reasons: string[];
  cross_contamination_warning: boolean;
  active_diet?: string | null;
  active_allergens?: string[];
  warnings: string[];
  idempotent_replay: boolean;
}

function isNonNegInt(v: unknown): v is number {
  return typeof v === "number" && Number.isInteger(v) && v >= 0;
}

function isPosInt(v: unknown): v is number {
  return typeof v === "number" && Number.isInteger(v) && v > 0;
}

export function isCartRestaurantSummary(value: unknown): value is CartRestaurantSummary {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.id === "string" &&
    typeof v.name === "string" &&
    typeof v.city === "string" &&
    typeof v.cuisine === "string" &&
    typeof v.open_hours === "string" &&
    typeof v.timezone === "string" &&
    typeof v.currently_open === "boolean" &&
    isNonNegInt(v.eta_minutes) &&
    (v.eta_basis === "coordinate_estimate" || v.eta_basis === "city_estimate") &&
    typeof v.eta_assumptions === "string"
  );
}

export function isCartItemResponse(value: unknown): value is CartItemResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.cart_item_id === "string" &&
    typeof v.dish_id === "string" &&
    typeof v.name === "string" &&
    typeof v.veg_type === "string" &&
    typeof v.jain_friendly === "boolean" &&
    isPosInt(v.quantity) &&
    v.quantity <= MAX_CART_ITEM_QUANTITY &&
    isPosInt(v.unit_price_paise) &&
    isPosInt(v.unit_price_paise_at_add) &&
    typeof v.price_changed === "boolean" &&
    isPosInt(v.line_subtotal_paise) &&
    typeof v.is_available === "boolean" &&
    typeof v.safety_status === "string" &&
    typeof v.safety_reason === "string" &&
    typeof v.cross_contamination_warning === "boolean" &&
    Array.isArray(v.stale_reasons) &&
    v.stale_reasons.every((r) => typeof r === "string")
  );
}

/** Strict runtime validator matching backend/app/schemas/cart.py CartResponse. */
export function isCartResponse(value: unknown): value is CartResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    (v.cart_id === null || typeof v.cart_id === "string") &&
    isNonNegInt(v.version) &&
    (v.restaurant_id === null || typeof v.restaurant_id === "string") &&
    (v.restaurant === null || isCartRestaurantSummary(v.restaurant)) &&
    Array.isArray(v.items) &&
    v.items.every(isCartItemResponse) &&
    isNonNegInt(v.subtotal_paise) &&
    isNonNegInt(v.delivery_fee_paise) &&
    isNonNegInt(v.platform_fee_paise) &&
    isNonNegInt(v.gst_paise) &&
    isNonNegInt(v.total_paise) &&
    typeof v.is_simulation_policy === "boolean" &&
    typeof v.has_stale_items === "boolean" &&
    Array.isArray(v.stale_reasons) &&
    v.stale_reasons.every((r) => typeof r === "string") &&
    typeof v.cross_contamination_warning === "boolean" &&
    (v.active_diet === undefined || v.active_diet === null || typeof v.active_diet === "string") &&
    (v.active_allergens === undefined ||
      (Array.isArray(v.active_allergens) &&
        v.active_allergens.every((a) => typeof a === "string"))) &&
    Array.isArray(v.warnings) &&
    v.warnings.every((w) => typeof w === "string") &&
    typeof v.idempotent_replay === "boolean"
  );
}
