import { test, expect } from "./fixtures";
import { E2E_USER_A, loginViaUi } from "./auth-helper";

async function sendGenieMessage(page: import("@playwright/test").Page, text: string) {
  const composer = page.getByLabel("Message Twiggy Genie");
  await composer.fill(text);
  await page.getByRole("button", { name: "Send message" }).click();
}

test.describe("Critical commerce journey", () => {
  test("auth -> profile -> search -> menu -> add to cart -> preview -> explicit confirm -> track -> cancel", async ({
    page,
    isMobile,
  }) => {
    // 1–2. Unauthenticated redirect & login via local HS256 auth stub + real FastAPI JWT check
    await loginViaUi(page, E2E_USER_A);

    // Complete profile (veg, Bengaluru, address, budget ₹500)
    await page.getByLabel("City").fill("Bengaluru");
    await page.getByLabel(/Default budget/i).fill("500");
    await page.getByLabel("Delivery address").fill("12 MG Road, Indiranagar");
    await page.getByRole("button", { name: "Save Preferences" }).click();
    await expect(page.getByText("Preferences saved successfully.")).toBeVisible();

    // Go to Genie workspace
    await page.goto("/");
    await expect(page.getByText("What are you craving today?")).toBeVisible();

    // 3. Search restaurants via real GenieOrchestrator + PostgreSQL
    await sendGenieMessage(page, "search paneer restaurants");
    await expect(page.getByText(/Found 1 open restaurant\(s\): E2E Spice Kitchen/i)).toBeVisible();

    // 4. Open menu
    await sendGenieMessage(page, "show menu for E2E Spice Kitchen");
    await expect(page.getByText(/Paneer Tikka Roll \(₹250\)/i)).toBeVisible();

    // 5–6. Add available item to cart & verify server-derived total (₹250 + ₹30 simulated = ₹280)
    await sendGenieMessage(page, "add Paneer Tikka Roll to cart");
    await expect(page.getByText(/Authoritative cart total is ₹280/i)).toBeVisible();

    if (isMobile) {
      const openCart = page.getByRole("button", { name: "Open cart drawer" });
      await expect(openCart).toContainText("₹280");
      await openCart.click();
      await expect(page.getByRole("dialog", { name: "Your Cart" })).toBeVisible();
    } else {
      await expect(page.getByLabel("Cart items")).toContainText("Paneer Tikka Roll");
      await expect(page.locator("dl[aria-live='polite']")).toContainText("₹280");
    }

    // 7–8. Preview order -> explicit confirmation required
    await page.getByRole("button", { name: "Review & Confirm Order" }).click();
    const drawer = page.getByRole("dialog", { name: "Order Preview & Confirmation" });
    await expect(drawer).toBeVisible();
    await expect(drawer).toContainText("E2E Spice Kitchen");
    await expect(drawer).toContainText("₹280");

    // Keyboard Escape closes preview and leaves zero order placed
    await page.keyboard.press("Escape");
    await expect(drawer).not.toBeVisible();

    // Reopen and explicitly confirm
    if (isMobile) {
      await page.getByRole("button", { name: "Open cart drawer" }).click();
    }
    await page.getByRole("button", { name: "Review & Confirm Order" }).click();
    await expect(drawer).toBeVisible();
    const confirmBtn = drawer.getByRole("button", { name: "Confirm & Place Order" });
    await expect(confirmBtn).toBeEnabled();
    await confirmBtn.click();

    // 9. Redirected to /orders/[orderId], track status PLACED, then cancel -> CANCELLED
    await page.waitForURL(/\/orders\/[0-9a-f-]+$/);
    await expect(page.getByText("E2E Spice Kitchen")).toBeVisible();
    await expect(page.getByText("Placed").first()).toBeVisible();

    await page.getByRole("button", { name: "Cancel Order" }).click();
    await page.getByRole("button", { name: "Confirm Cancellation" }).click();
    await expect(page.getByText("Order Cancelled")).toBeVisible();
  });
});
