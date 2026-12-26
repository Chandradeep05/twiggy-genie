import { test, expect } from "./fixtures";
import { E2E_USER_A, loginViaUi } from "./auth-helper";

test.describe("Mobile responsiveness & drawer accessibility", () => {
  test("mobile nav & cart drawers trap focus, close on Escape, and avoid horizontal overflow", async ({
    page,
    isMobile,
  }) => {
    test.skip(!isMobile, "Mobile-viewport specific drawer check");

    await loginViaUi(page, E2E_USER_A);
    await page.goto("/");
    await expect(page.getByText("What are you craving today?")).toBeVisible();

    // Zero horizontal overflow
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth
    );
    expect(overflow).toBe(false);

    // Main region must not hold broad aria-live; dedicated status region exists
    await expect(page.getByRole("main")).not.toHaveAttribute("aria-live");
    await expect(page.locator("[role='status'][aria-live='polite']")).toHaveCount(1);

    // Mobile navigation drawer semantics, initial focus, Escape & restoration
    const openMenu = page.getByRole("button", { name: "Open conversations menu" });
    await openMenu.click();
    const navDialog = page.getByRole("dialog", { name: "Conversations navigation" });
    await expect(navDialog).toBeVisible();
    await expect(navDialog).toHaveAttribute("aria-modal", "true");
    const focusInsideNav = await navDialog.evaluate((el) => el.contains(document.activeElement));
    expect(focusInsideNav).toBe(true);

    await page.keyboard.press("Escape");
    await expect(navDialog).not.toBeVisible();
    await expect(openMenu).toBeFocused();

    // Mobile cart drawer semantics, initial focus, Escape & restoration
    const openCart = page.getByRole("button", { name: "Open cart drawer" });
    await openCart.click();
    const cartDialog = page.getByRole("dialog", { name: "Your Cart" });
    await expect(cartDialog).toBeVisible();
    await expect(cartDialog).toHaveAttribute("aria-modal", "true");
    const focusInsideCart = await cartDialog.evaluate((el) => el.contains(document.activeElement));
    expect(focusInsideCart).toBe(true);

    await page.keyboard.press("Escape");
    await expect(cartDialog).not.toBeVisible();
    await expect(openCart).toBeFocused();
  });
});
