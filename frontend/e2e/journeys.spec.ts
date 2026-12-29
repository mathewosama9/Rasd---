import { expect, type Page } from "@playwright/test";

import { dictionaries, EMAIL, mailbox, PASSWORD, send, test, useLocale } from "./helpers";

const t = dictionaries.en;
const u = t.admin.users;
const SMTP_PORT = Number(process.env.E2E_SMTP_PORT ?? 0);
const unique = () => `${Date.now().toString(36)}${Math.floor(Math.random() * 1e4)}`;

test.beforeEach(async ({ page }) => useLocale(page, "en"));

/** From the sign-in page. */
async function signIn(page: Page, email: string, password: string) {
  await page.getByLabel(t.auth.email).fill(email);
  await page.getByLabel(t.auth.password, { exact: true }).fill(password);
  await page.getByRole("button", { name: t.auth.submit }).click();
}

test("a new customer signs up, confirms the email, is approved and resets the password", async ({ page, browser, admin, baseURL }) => {
  test.skip(!SMTP_PORT, "needs an API that sends its mail to E2E_SMTP_PORT");
  const inbox = await mailbox(SMTP_PORT);
  const id = unique();
  const email = `e2e-${id}@example.com`;
  try {
    await page.goto("/register");
    await page.getByRole("button", { name: t.register.submit }).click();
    await expect(page.locator("[aria-invalid=true]")).toHaveCount(6); // every field is required
    await page.locator("#full_name").fill(`Mona ${id}`);
    await page.locator("#company").fill(`E2E ${id}`);
    await page.locator("#email").fill(email);
    await page.locator("#phone").fill(`+2010${String(Date.now()).slice(-8)}`);
    await page.locator("#nationality").selectOption("EG");
    await page.locator("#password").fill("First-Pass-123");
    await page.getByRole("button", { name: t.register.submit }).click();

    // Onboarding: what you sell, to whom, then the first campaign
    await expect(page).toHaveURL(/\/app\/welcome/);
    await page.getByRole("button", { name: t.welcome.next }).click();
    await expect(page.getByText(t.welcome.pickCategory)).toBeVisible();
    await page.locator("button[aria-pressed]").first().click();
    await page.getByRole("button", { name: t.welcome.next }).click();
    await expect(page.getByRole("heading", { name: t.welcome.whoTitle })).toBeVisible();
    await page.getByRole("button", { name: t.welcome.next }).click();
    await page.getByRole("button", { name: t.welcome.run }).click();
    await expect(page.getByText(t.welcome.verifyFirst)).toBeVisible();
    await page.getByRole("button", { name: t.welcome.skip }).click();
    await expect(page).toHaveURL(/\/app$/);

    await page.goto(await inbox.link(email, "verify-email"));
    await expect(page.getByText(t.account.verified)).toBeVisible();
    expect(page.url()).not.toContain("token");

    // The platform admin finds the sign-up; accounts from one machine can wait for a review.
    const adminContext = await browser.newContext({ baseURL, storageState: admin.state });
    const adminPage = await adminContext.newPage();
    await useLocale(adminPage, "en");
    await adminPage.goto("/app/admin?tab=users");
    await adminPage.getByRole("button", { name: u.all, exact: true }).click();
    await adminPage.getByLabel(u.search).fill(email);
    await expect(adminPage.getByText(email).first()).toBeVisible();
    const found = await send(adminContext.request, "GET", `/admin/users?q=${encodeURIComponent(email)}`);
    expect(found.items).toHaveLength(1);
    if (found.items[0].approval_status === "pending") {
      await adminPage.goto(`/app/admin?tab=users&user=${found.items[0].id}`);
      const approve = adminPage.getByRole("dialog").getByRole("button", { name: u.approve, exact: true });
      await approve.click();
      await adminPage.getByRole("dialog", { name: t.common.areYouSure }).getByRole("button", { name: u.approve }).click();
      await expect(adminPage.getByText(u.approvedToast)).toBeVisible();
    }
    await adminContext.close();

    // The trial has started
    await page.goto("/app/billing");
    await expect(page.getByText(/Free trial: \d+ days left/).first()).toBeVisible();

    // Password reset signs out everywhere
    const other = await browser.newContext({ baseURL });
    const otherPage = await other.newPage();
    await useLocale(otherPage, "en");
    await otherPage.goto("/forgot-password");
    await otherPage.getByLabel(t.auth.email).fill(email);
    await otherPage.getByRole("button", { name: t.account.sendLink }).click();
    await expect(otherPage.getByText(t.account.forgotSent)).toBeVisible();
    const link = await inbox.link(email, "reset-password");
    await otherPage.goto(link);
    await otherPage.locator("#password").fill("Second-Pass-123");
    await otherPage.locator("#confirm").fill("Second-Pass-12");
    await otherPage.getByRole("button", { name: t.account.savePassword }).click();
    await expect(otherPage.locator("#confirm")).toHaveAttribute("aria-invalid", "true");
    await otherPage.locator("#confirm").fill("Second-Pass-123");
    await otherPage.getByRole("button", { name: t.account.savePassword }).click();
    await expect(otherPage.getByText(t.account.resetDone)).toBeVisible();

    await page.goto("/app/leads");
    await expect(page).toHaveURL(/\/login/);
    await signIn(page, email, "First-Pass-123");
    await expect(page.getByText(t.auth.invalid)).toBeVisible();
    await signIn(page, email, "Second-Pass-123");
    await expect(page).toHaveURL(/\/app/);

    // The link works once
    await otherPage.goto(link);
    await otherPage.locator("#password").fill("Third-Pass-1234");
    await otherPage.locator("#confirm").fill("Third-Pass-1234");
    await otherPage.getByRole("button", { name: t.account.savePassword }).click();
    await expect(otherPage.getByText(t.account.resetInvalid)).toBeVisible();
    await other.close();
  } finally {
    await inbox.close();
  }
});

test("signed-out visitors are sent to sign in and back", async ({ page }) => {
  await page.goto("/app/leads");
  await expect(page).toHaveURL(/\/login\?next=/);
  await signIn(page, EMAIL, PASSWORD);
  await expect(page).toHaveURL(/\/app\/leads/);
});

test.describe("signed in", () => {
  test.beforeEach(async ({ context, admin }) => context.addCookies(admin.state.cookies));

  test("a lead's status and notes are kept", async ({ page, admin }) => {
    const note = `Call back ${unique()}`;
    await page.goto(`/app/leads/${admin.leadId}`);
    const status = page.getByLabel(t.leads.crmStatus);
    const saved = page.waitForResponse((r) => r.request().method() === "PATCH" && r.ok());
    await status.selectOption("meeting_scheduled");
    await saved;
    await page.getByLabel(t.leads.addNote).fill(note);
    await page.getByRole("button", { name: t.leads.addNote }).click();
    await expect(page.getByRole("listitem").filter({ hasText: note })).toBeVisible();
    await page.reload();
    await expect(status).toHaveValue("meeting_scheduled");
    await expect(page.getByRole("listitem").filter({ hasText: note })).toBeVisible();
  });

  test("a do-not-contact entry is added and removed", async ({ page }) => {
    const domain = `blocked-${unique()}.com`;
    await page.goto("/app/suppression");
    await page.getByLabel(t.suppression.value).fill(domain);
    await page.getByLabel(t.suppression.reason).fill("Asked us to stop");
    await page.getByRole("button", { name: t.suppression.add }).click();
    const row = page.getByRole("row").filter({ hasText: domain });
    await expect(row).toContainText("Asked us to stop");
    await row.getByRole("button", { name: t.common.delete }).click();
    await page.getByRole("button", { name: t.common.confirm }).click();
    await expect(row).toHaveCount(0);
  });

  test("workspace settings are saved", async ({ page }) => {
    await page.goto("/app/settings?tab=workspace");
    const field = page.locator("#retention");
    const next = (await field.inputValue()) === "200" ? "220" : "200";
    await field.fill(next);
    await page.getByRole("button", { name: t.common.save, exact: true }).click();
    await expect(page.getByText(t.common.saved, { exact: true })).toBeVisible();
    await page.reload();
    await expect(field).toHaveValue(next);
  });

  test("outreach opens on the review list and links to its settings", async ({ page }) => {
    await page.goto("/app/outreach");
    await expect(page.getByText(t.outreachHub.tabs.pending_review).first()).toBeVisible();
    await page.getByRole("link", { name: t.outreachHub.settingsLink }).click();
    await expect(page).toHaveURL(/\/app\/outreach\/settings/);
  });
});
