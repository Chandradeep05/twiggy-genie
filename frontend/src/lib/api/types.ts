/** Verified backend contracts for Phase 6.5.1 (auth & profile). */

export type DietType = "veg" | "egg" | "nonveg" | "jain";

export const DIET_OPTIONS: ReadonlyArray<{ value: DietType; label: string; description: string }> = [
  { value: "veg", label: "Vegetarian", description: "Plant-based and dairy dishes" },
  { value: "jain", label: "Jain", description: "Strict Jain-friendly dishes only" },
  { value: "egg", label: "Eggetarian", description: "Vegetarian plus egg dishes" },
  { value: "nonveg", label: "Non-Vegetarian", description: "All dishes including meat & seafood" },
];

export const SUPPORTED_ALLERGENS: ReadonlyArray<{ value: string; label: string }> = [
  { value: "dairy", label: "Dairy" },
  { value: "egg", label: "Egg" },
  { value: "gluten", label: "Gluten" },
  { value: "peanut", label: "Peanut" },
  { value: "shellfish", label: "Shellfish" },
  { value: "soy", label: "Soy" },
  { value: "tree_nut", label: "Tree Nut" },
];

export interface CurrentUserResponse {
  user_id: string;
  auth_method: string;
  is_eval: boolean;
}

export interface ProfilePayload {
  diet: DietType;
  allergens: string[];
  city: string | null;
  delivery_address: string | null;
  lat: number | null;
  lng: number | null;
  default_budget_paise: number | null;
}

export interface ProfileResponse {
  user_id: string;
  diet: DietType;
  allergens: string[];
  unsupported_allergens: string[];
  city: string | null;
  delivery_address: string | null;
  lat: number | null;
  lng: number | null;
  default_budget_paise: number | null;
}

export interface StructuredErrorBody {
  code?: string;
  message?: string;
  existing_order_id?: string | null;
  details?: Record<string, string | number | boolean | null>;
}

/** Narrow runtime validator for CurrentUserResponse. */
export function isCurrentUserResponse(value: unknown): value is CurrentUserResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    typeof v.user_id === "string" &&
    typeof v.auth_method === "string" &&
    typeof v.is_eval === "boolean"
  );
}

/** Narrow runtime validator for ProfileResponse. */
export function isProfileResponse(value: unknown): value is ProfileResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  const validDiet = v.diet === "veg" || v.diet === "egg" || v.diet === "nonveg" || v.diet === "jain";
  const nullableStr = (x: unknown) => x === null || typeof x === "string";
  const nullableNum = (x: unknown) => x === null || (typeof x === "number" && Number.isFinite(x));
  return (
    typeof v.user_id === "string" &&
    validDiet &&
    Array.isArray(v.allergens) &&
    v.allergens.every((a) => typeof a === "string") &&
    Array.isArray(v.unsupported_allergens) &&
    v.unsupported_allergens.every((a) => typeof a === "string") &&
    nullableStr(v.city) &&
    nullableStr(v.delivery_address) &&
    nullableNum(v.lat) &&
    nullableNum(v.lng) &&
    nullableNum(v.default_budget_paise)
  );
}
