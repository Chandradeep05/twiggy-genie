/** Verified backend contracts for Phase 2 Catalog Discovery & Menu REST APIs. */

import type { ETABasis } from "./cart-types";
import type { PaginationMeta } from "./chat-types";
import type { DietType } from "./types";

export interface DishDiscoveryItem {
  dish_id: string;
  restaurant_id: string;
  restaurant_name: string;
  city: string;
  cuisine: string;
  name: string;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  allergens_verified_complete: boolean;
  price_paise: number;
  source_price_rupees: number;
  prep_minutes: number;
  rating: number;
  is_available: boolean;
  safety_status: string;
  safety_reason: string;
  cross_contamination_warning: boolean;
  allergen_verification_status?: string | null;
}

export interface RestaurantDiscoveryItem {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  rating: number;
  open_hours: string;
  timezone: string;
  is_open_flag: boolean;
  currently_open: boolean;
  price_band: number;
  eta_minutes: number;
  eta_basis: ETABasis;
  eta_assumptions: string;
  distance_km?: number | null;
  matching_dishes: DishDiscoveryItem[];
}

export interface RestaurantDiscoveryResponse {
  items: RestaurantDiscoveryItem[];
  pagination: PaginationMeta;
  applied_diet: string;
  applied_allergens: string[];
  unsupported_allergens: string[];
  filtered_out_safety_count: number;
  filtered_out_closed_count: number;
  confirmed_conflict_count?: number;
  unverified_partial_count?: number;
  unverified_empty_count?: number;
  allergen_verification_summary?: string | null;
  cross_contamination_warning: boolean;
  filter_explanations: string[];
  empty_result_suggestions: string[];
}

export interface MenuResponse {
  restaurant_id: string;
  restaurant_name: string;
  city: string;
  cuisine: string;
  rating: number;
  open_hours: string;
  timezone: string;
  is_open_flag: boolean;
  currently_open: boolean;
  price_band: number;
  eta_minutes: number;
  eta_basis: ETABasis;
  eta_assumptions: string;
  dishes: DishDiscoveryItem[];
  pagination: PaginationMeta | null;
  applied_diet: string;
  applied_allergens: string[];
  unsupported_allergens: string[];
  hidden_for_safety_count: number;
  confirmed_conflict_count?: number;
  unverified_partial_count?: number;
  unverified_empty_count?: number;
  allergen_verification_summary?: string | null;
  cross_contamination_warning: boolean;
  filter_explanations: string[];
}

export interface RestaurantSearchParams {
  city?: string | null;
  cuisine?: string | null;
  dish_query?: string | null;
  restaurant_query?: string | null;
  min_price_paise?: number | null;
  max_price_paise?: number | null;
  diet?: DietType | null;
  allergens?: string[];
  min_rating?: number | null;
  max_eta_minutes?: number | null;
  spice_level_min?: number | null;
  spice_level_max?: number | null;
  price_band?: number | null;
  open_only?: boolean;
  conversation_id?: string | null;
  page?: number;
  page_size?: number;
}

export interface MenuQueryParams {
  diet?: DietType | null;
  allergens?: string[];
  dish_query?: string | null;
  veg_type?: "veg" | "egg" | "nonveg" | null;
  available_only?: boolean;
  conversation_id?: string | null;
  page?: number;
  page_size?: number;
}

function isObj(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null;
}

function isPgMeta(v: unknown): v is PaginationMeta {
  if (!isObj(v)) return false;
  return (
    typeof v.page === "number" &&
    Number.isInteger(v.page) &&
    v.page >= 1 &&
    typeof v.page_size === "number" &&
    Number.isInteger(v.page_size) &&
    v.page_size >= 1 &&
    typeof v.total === "number" &&
    Number.isInteger(v.total) &&
    v.total >= 0 &&
    typeof v.total_pages === "number" &&
    Number.isInteger(v.total_pages) &&
    v.total_pages >= 0
  );
}

export function isRestaurantDiscoveryResponse(value: unknown): value is RestaurantDiscoveryResponse {
  if (!isObj(value)) return false;
  return (
    Array.isArray(value.items) &&
    isPgMeta(value.pagination) &&
    typeof value.applied_diet === "string" &&
    Array.isArray(value.applied_allergens)
  );
}

export function isMenuResponse(value: unknown): value is MenuResponse {
  if (!isObj(value)) return false;
  return (
    typeof value.restaurant_id === "string" &&
    typeof value.restaurant_name === "string" &&
    Array.isArray(value.dishes) &&
    (value.pagination === null || value.pagination === undefined || isPgMeta(value.pagination))
  );
}
