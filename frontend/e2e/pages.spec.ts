import { expect, type Page, type TestInfo } from "@playwright/test";

import { test, useLocale } from "./helpers";

/** Every page, in both languages, on a phone and a desktop: it must open without a script error, a failed
 * request or sideways scrolling. */
const PUBLIC = [
  "/", "/how-it-works", "/pricing", "/use-cases", "/use-cases/agency", "/contact", "/privacy", "/terms",
  "/login", "/register", "/forgot-password", "/reset-password?token=x", "/verify-email", "/unsubscribe",
];
const SETTINGS = ["business", "workspace", "users", "mailbox", "integrations", "notifications", "telegram", "audit"];
const ADMIN = [
  "overview", "users", "workspaces", "topups", "packages", "usage", "payments", "jobs", "activity", "notifications",
  "testimonials", "contacts", "providers", "settings",
];
const APP = [
  "/app", "/app/campaigns", "/app/campaigns/new", "/app/campaigns/:campaign", "/app/leads", "/app/leads/:lead",
  "/app/outreach", ...["mailbox", "style", "templates", "guide"].map((t) => `/app/outreach/settings?tab=${t}`),
  "/app/billing", "/app/notifications", "/app/suppression", "/app/welcome",
  ...SETTINGS.map((t) => `/app/settings?tab=${t}`),
  ...ADMIN.map((t) => `/app/admin?tab=${t}`),
];
test.describe.configure({ mode: "parallel" });

const VIEWPORTS = { mobile: { width: 375, height: 812 }, desktop: { width: 1366, height: 900 } };

async function check(page: Page, path: string, info: TestInfo) {
  const problems: string[] = [];
  page.on("pageerror", (e) => problems.push(`script error: ${e.message}`));
  page.on("console", (m) => {
    // A failed request is reported below with its address.
    if (m.type() === "error" && !m.text().startsWith("Failed to load resource")) problems.push(`console: ${m.text()}`);
  });
  page.on("response", (r) => {
    const signedOutProbe = r.status() === 401 && r.url().endsWith("/auth/me");
    if (r.status() >= 400 && !signedOutProbe) problems.push(`${r.status()} ${r.request().method()} ${r.url()}`);
  });
  await page.goto(path);
  await expect(page.locator("h1, h2").first()).toBeVisible();
  // Pages with a live connection never go idle; two seconds are enough for their first data.
  await page.waitForLoadState("networkidle", { timeout: 2_000 }).catch(() => {});
  const wide = await page.evaluate(() => {
    const limit = document.documentElement.clientWidth;
    if (document.documentElement.scrollWidth <= limit + 1) return null;
    const out = [...document.querySelectorAll("body *")].filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && (r.right > limit + 1 || r.left < -1);
    });
    return out.slice(-3).map((el) => `<${el.tagName.toLowerCase()} class="${el.getAttribute("class") ?? ""}">`).join(" ");
  });
  if (wide !== null) problems.push(`scrolls sideways: ${wide}`);
  await info.attach("page", { body: await page.screenshot(), contentType: "image/png" });
  expect(problems).toEqual([]);
}

for (const [device, viewport] of Object.entries(VIEWPORTS)) {
  for (const locale of ["ar", "en"] as const) {
    test.describe(`${device} ${locale}`, () => {
      test.use({ viewport });

      for (const path of PUBLIC) {
        test(`${path}`, async ({ page }, info) => {
          await useLocale(page, locale);
          await check(page, path, info);
          await expect(page.locator("html")).toHaveAttribute("dir", locale === "ar" ? "rtl" : "ltr");
        });
      }

      for (const path of APP) {
        test(`${path}`, async ({ page, context, admin }, info) => {
          await context.addCookies(admin.state.cookies);
          await useLocale(page, locale);
          const url = path.replace(":campaign", admin.campaignId).replace(":lead", admin.leadId);
          await check(page, url, info);
          expect(new URL(page.url()).pathname).toBe(url.split("?")[0]); // not sent elsewhere
        });
      }
    });
  }
}
