import { createServer, type Server } from "node:net";

import { type APIRequestContext, type Browser, expect, type Page, test as base } from "@playwright/test";

import { dictionaries, type Locale } from "../src/i18n/dictionaries";

export const EMAIL = process.env.E2E_EMAIL ?? "admin@example.com";
export const PASSWORD = process.env.E2E_PASSWORD ?? "ChangeMe-12345";
export { dictionaries };

export async function useLocale(page: Page, locale: Locale) {
  await page.addInitScript((l) => {
    if (!window.localStorage.getItem("lh-locale")) window.localStorage.setItem("lh-locale", l);
  }, locale);
}

async function csrf(request: APIRequestContext) {
  const { cookies } = await request.storageState();
  return { "X-CSRF-Token": cookies.find((c) => c.name === "lh_csrf")?.value ?? "" };
}

export async function send(request: APIRequestContext, method: string, path: string, data?: unknown) {
  const res = await request.fetch(`/api/v1${path}`, { method, data, headers: await csrf(request) });
  expect(res.ok(), `${method} ${path}: ${res.status()} ${await res.text()}`).toBe(true);
  return res.json();
}

type State = Awaited<ReturnType<APIRequestContext["storageState"]>>;
export interface Admin {
  /** The signed-in platform admin's cookies. */
  state: State;
  /** A finished demo campaign and one of its leads. */
  campaignId: string;
  leadId: string;
}

async function prepare(browser: Browser, baseURL: string): Promise<Admin> {
  const context = await browser.newContext({ baseURL });
  const { request } = context;
  await send(request, "POST", "/auth/login", { email: EMAIL, password: PASSWORD });
  const campaign = await send(request, "POST", "/campaigns", {
    name: "E2E pages",
    country: "SA",
    city: "Riyadh",
    industry: "dental_clinics",
    sources: [{ provider_key: "demo" }],
    settings: { target_count: 3, max_companies: 5, min_score: 40 },
    start: true,
  });
  await expect
    .poll(async () => (await send(request, "GET", `/campaigns/${campaign.id}`)).status, { timeout: 90_000 })
    .toMatch(/completed/);
  const leads = await send(request, "GET", `/leads?campaign_id=${campaign.id}`);
  const state = await context.storageState();
  await context.close();
  return { state, campaignId: campaign.id, leadId: leads.items[0].id };
}

export const test = base.extend<object, { admin: Admin }>({
  admin: [
    async ({ browser }, use, info) => use(await prepare(browser, info.project.use.baseURL!)),
    { scope: "worker", timeout: 120_000 },
  ],
});

/** A mail server that keeps what it receives. The API under test must run with SMTP_HOST=127.0.0.1,
 * SMTP_PORT=$E2E_SMTP_PORT, SMTP_SECURITY=none and SMTP_FROM set. */
export async function mailbox(port: number) {
  const mails: string[] = [];
  const server: Server = createServer((socket) => {
    let buffer = "";
    let body = false;
    socket.on("error", () => {});
    socket.write("220 e2e\r\n");
    socket.on("data", (chunk) => {
      buffer += chunk.toString("latin1");
      for (;;) {
        const end = body ? "\r\n.\r\n" : "\r\n";
        const at = buffer.indexOf(end);
        if (at < 0) return;
        const part = buffer.slice(0, at);
        buffer = buffer.slice(at + end.length);
        if (body) {
          mails.push(part);
          body = false;
          socket.write("250 ok\r\n");
        } else if (/^data$/i.test(part)) {
          body = true;
          socket.write("354 go\r\n");
        } else if (/^quit/i.test(part)) {
          socket.end("221 bye\r\n");
        } else socket.write("250 ok\r\n");
      }
    });
  });
  await new Promise<void>((ok, fail) => server.once("error", fail).listen(port, "127.0.0.1", ok));

  /** The plain text of a mail: its first text/plain part, decoded. */
  const text = (raw: string) => {
    const part = raw.slice(raw.search(/content-type: text\/plain/i));
    const head = part.slice(0, part.indexOf("\r\n\r\n"));
    const content = part.slice(head.length + 4).split(/\r\n--/)[0];
    if (/base64/i.test(head)) return Buffer.from(content, "base64").toString("utf8");
    if (!/quoted-printable/i.test(head)) return content;
    const bytes = content.replace(/=\r\n/g, "").replace(/=([0-9A-F]{2})/g, (_, h) => String.fromCharCode(parseInt(h, 16)));
    return Buffer.from(bytes, "latin1").toString("utf8");
  };
  return {
    close: () => new Promise((done) => server.close(done)),
    /** The path (with its token) of the newest link to `page` mailed to `to`. */
    async link(to: string, page: string) {
      let found = "";
      await expect
        .poll(() => {
          for (const m of mails.filter((x) => x.includes(to))) {
            const url = text(m).match(new RegExp(`https?://[^/\\s]+(/${page}\\?[^\\s]+)`));
            if (url) found = url[1];
          }
          return found;
        }, { message: `no ${page} link was mailed to ${to}`, timeout: 60_000 })
        .not.toBe("");
      return found;
    },
  };
}
