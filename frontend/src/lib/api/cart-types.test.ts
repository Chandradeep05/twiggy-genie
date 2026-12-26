import { describe, expect, it } from "vitest";
import { isCartResponse } from "./cart-types";

describe("isCartResponse", () => {
  it("accepts virtual unpersisted empty cart (cart_id: null, version: 0)", () => {
    expect(
      isCartResponse({
        cart_id: null,
        version: 0,
        restaurant_id: null,
        restaurant: null,
        items: [],
        subtotal_paise: 0,
        delivery_fee_paise: 0,
        platform_fee_paise: 0,
        gst_paise: 0,
        total_paise: 0,
        is_simulation_policy: true,
        has_stale_items: false,
        stale_reasons: [],
        cross_contamination_warning: false,
        warnings: [],
        idempotent_replay: false,
      })
    ).toBe(true);
  });

  it("rejects non-integer paise totals or missing required fields", () => {
    expect(
      isCartResponse({
        cart_id: null,
        version: 0,
        restaurant_id: null,
        restaurant: null,
        items: [],
        subtotal_paise: 12.5,
        delivery_fee_paise: 0,
        platform_fee_paise: 0,
        gst_paise: 0,
        total_paise: 12.5,
        is_simulation_policy: true,
        has_stale_items: false,
        stale_reasons: [],
        cross_contamination_warning: false,
        warnings: [],
        idempotent_replay: false,
      })
    ).toBe(false);
    expect(isCartResponse({ version: 1 })).toBe(false);
  });
});
