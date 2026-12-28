import { expect, type Page, test } from "@playwright/test";

const EMAIL = process.env.E2E_EMAIL ?? "admin@example.com";
const PASSWORD = process.env.E2E_PASSWORD ?? "ChangeMe-12345";

/** Arabic is the default language; the journey reads the English texts. */
async function signInInEnglish(page: Page) {
  await page.addInitScript(() => {
    if (!window.localStorage.getItem("lh-locale")) window.localStorage.setItem("lh-locale", "en");
  });
  await page.goto("/login");
  await page.getByLabel("Email").fill(EMAIL);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/app/);
}

test("the wizard checks each step and saves a draft", async ({ page }) => {
  await signInInEnglish(page);
  await page.goto("/app/campaigns/new");
  await expect(page.getByRole("heading", { name: "New campaign" })).toBeVisible();
  await page.getByLabel("Country").selectOption("SA");
  await page.getByLabel("City").fill("Jeddah");
  await page.getByRole("button", { name: "Next" }).click();
  // Targeting: the industry is required
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByText("Choose or type an industry")).toBeVisible();
  await page.locator("#industry").fill("dental_clinics");
  await page.locator("#target_count").fill("6");
  await page.getByRole("button", { name: "Next" }).click();
  // Review: the name is suggested from the choices
  await expect(page.locator("#name")).toHaveValue(/Jeddah/);
  await page.getByRole("button", { name: "Save draft" }).click();
  await expect(page).toHaveURL(/\/app\/campaigns\/[0-9a-f-]{36}/);
  await expect(page.getByText("Draft", { exact: true }).first()).toBeVisible();
});

test("a demo campaign completes in the live monitor, down to a lead and the CSV export", async ({ page }) => {
  await signInInEnglish(page);
  // The wizard always uses the platform's sources, so the demo campaign (fictional data) is started through the API.
  const csrf = (await page.context().cookies()).find((c) => c.name === "lh_csrf")?.value ?? "";
  const created = await page.request.post("/api/v1/campaigns", {
    headers: { "X-CSRF-Token": csrf },
    data: {
      name: "E2E demo",
      country: "SA",
      city: "Riyadh",
      industry: "dental_clinics",
      sources: [{ provider_key: "demo" }],
      settings: { target_count: 6, max_companies: 8, min_score: 40 },
      start: true,
    },
  });
  expect(created.status(), await created.text()).toBe(201);
  const { id } = (await created.json()) as { id: string };

  await page.goto(`/app/campaigns/${id}`);
  await expect(page.getByRole("heading", { name: "E2E demo" })).toBeVisible();
  await expect(page.getByText("Live monitor")).toBeVisible();
  await expect(page.getByText(/^(Completed|Partially completed)$/i).first()).toBeVisible({ timeout: 90_000 });

  // The leads tables list real leads only, so the demo lead is opened by its address.
  const leads = (await (await page.request.get(`/api/v1/leads?campaign_id=${id}`)).json()) as { items: { id: string }[] };
  expect(leads.items.length).toBeGreaterThan(0);
  await page.goto(`/app/leads/${leads.items[0].id}`);
  // Drafts are always in Arabic, so there is no language to choose.
  await expect(page.getByText("Pitch drafts")).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Language" })).toHaveCount(0);

  // Export the campaign's leads
  await page.goto(`/app/campaigns/${id}`);
  await page.getByRole("button", { name: "More", exact: true }).click();
  const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("menuitem", { name: /CSV/ }).click()]);
  expect(download.suggestedFilename()).toMatch(/\.csv$/);
});

test("the interface starts in Arabic (RTL) and switches to English", async ({ page }) => {
  await page.goto("/login");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(page.getByText("تسجيل الدخول إلى مساحة العمل")).toBeVisible();
  await page.getByRole("button", { name: "English" }).click();
  await expect(page.locator("html")).toHaveAttribute("dir", "ltr");
});
