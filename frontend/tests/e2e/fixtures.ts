import { test as base, expect } from "@playwright/test";
import { E2E_API_URL } from "./auth-helper";

export const test = base.extend<{ e2eErrors: string[] }>({
  e2eErrors: [
    async ({ page }, use) => {
      const errors: string[] = [];

      page.on("pageerror", (err) => {
        errors.push(`PAGEERROR: ${err.message}`);
      });

      page.on("response", (res) => {
        if (res.url().startsWith(E2E_API_URL) && res.status() >= 500) {
          const reqId = res.headers()["x-request-id"] || "unknown";
          errors.push(`API_5XX: ${res.status()} ${res.url()} [request_id=${reqId}]`);
        }
      });

      await use(errors);
      expect(errors, `Unexpected browser/backend errors:\n${errors.join("\n")}`).toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };
