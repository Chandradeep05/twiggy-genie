import { test, expect } from "./fixtures";
import { E2E_USER_A, E2E_USER_B, loginViaUi } from "./auth-helper";

async function sendGenieMessage(page: import("@playwright/test").Page, text: string) {
  await page.getByLabel("Message Twiggy Genie").fill(text);
  await page.getByRole("button", { name: "Send message" }).click();
}

test.describe("Authorisation, acknowledgements & cross-user isolation", () => {
  test("blocks direct LLM place_order, enforces dual acknowledgements, and isolates User A from User B", async ({
    browser,
    page,
    isMobile,
  }) => {
    await loginViaUi(page, E2E_USER_A);
    await page.getByLabel("City").fill("Bengaluru");
    await page.getByLabel(/Default budget/i).fill("500");
    await page.getByRole("button", { name: "Save Preferences" }).click();
    await expect(page.getByText("Preferences saved successfully.")).toBeVisible();

    await page.goto("/");

    // 1. Conversational place_order attempt MUST be blocked by 7-tool boundary
    await sendGenieMessage(page, "please place the order right now");
    await expect(page.getByText(/TOOL_NOT_ALLOWED/i)).toBeVisible();
    const convUrl = page.url();
    const convId = convUrl.split("/c/")[1];
    expect(convId).toBeTruthy();

    // 2. High-value item (> ₹2,000 AND > ₹500 budget) requires BOTH acknowledgements
    await sendGenieMessage(page, "add Royal Family Thali");
    await expect(page.getByText(/Authoritative cart total is ₹2,230/i)).toBeVisible();
    await sendGenieMessage(page, "preview my order");
    await expect(page.getByText(/BUDGET_EXCEEDED/i)).toBeVisible();

    if (isMobile) {
      await page.getByRole("button", { name: "Open cart drawer" }).click();
      const cartDialog = page.getByRole("dialog", { name: "Your Cart" });
      await expect(cartDialog).toBeVisible();
      await cartDialog.getByRole("button", { name: "Review & Confirm Order" }).click();
    } else {
      await page.getByLabel("Cart items").getByRole("button", { name: "Review & Confirm Order" }).or(
        page.getByRole("complementary").getByRole("button", { name: "Review & Confirm Order" })
      ).first().click();
    }
    const drawer = page.getByRole("dialog", { name: "Order Preview & Confirmation" });
    await expect(drawer).toBeVisible();

    const confirmBtn = drawer.getByRole("button", { name: "Confirm & Place Order" });
    const ackBtn = drawer.getByRole("button", { name: "Acknowledge & Continue" });
    await expect(confirmBtn).toBeDisabled();
    await expect(ackBtn).toBeDisabled();

    const boxes = drawer.getByRole("checkbox");
    await expect(boxes).toHaveCount(2);
    await boxes.nth(0).check();
    await expect(ackBtn).toBeDisabled();
    await boxes.nth(1).check();
    await expect(ackBtn).toBeEnabled();
    await ackBtn.click();

    await expect(confirmBtn).toBeEnabled();
    await confirmBtn.click();
    await page.waitForURL(/\/orders\/[0-9a-f-]+$/);
    const orderId = page.url().split("/orders/")[1];
    expect(orderId).toBeTruthy();

    // 3. Cross-user isolation: User B in a separate browser context
    const ctxB = await browser.newContext();
    const pageB = await ctxB.newPage();
    try {
      await loginViaUi(pageB, E2E_USER_B);

      // Cannot read User A's conversation
      await pageB.goto(`/c/${convId}`);
      await expect(pageB.getByText(/Conversation not found|Could not open/i)).toBeVisible();

      // Cannot read User A's order
      await pageB.goto(`/orders/${orderId}`);
      await expect(pageB.getByText("Order not found.")).toBeVisible();

      // User B's orders list is empty
      await pageB.goto("/orders");
      await expect(pageB.getByText("No orders yet")).toBeVisible();
    } finally {
      await ctxB.close();
    }
  });
});
