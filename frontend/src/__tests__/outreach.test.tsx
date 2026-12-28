import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { toast } from "sonner";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ConfirmProvider } from "@/components/ui/confirm";
import { EmailDialog, outreachError, useWhatsappLogger } from "@/features/leads/outreach";
import { OutreachQueuePage } from "@/features/outreach/queue";
import { MailboxTab } from "@/features/settings/mailbox";
import { dictionaries } from "@/i18n/dictionaries";
import { I18nProvider } from "@/i18n/provider";
import { ApiError } from "@/lib/api";
import type { LeadDetail, Mailbox, QueueItem } from "@/types/api";

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <I18nProvider>
      <QueryClientProvider client={qc}>{ui}</QueryClientProvider>
    </I18nProvider>,
  );
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const MAILBOX: Mailbox = {
  connected: true, host: "smtp.example.com", port: 587, security: "starttls", username: "me@shop.example",
  from_name: "My Shop", from_email: "me@shop.example", password_set: true, verified: true, paused: null,
  sent_today: 0, daily_limit: 50, queue_limit: 10, hours: "business",
};

const contact = (id: string, type: string, value: string, extra: Partial<LeadDetail["contacts"][number]> = {}) => ({
  id, type, subtype: null, value, person_name: null, person_role: null, source_url: null, source_provider: "website",
  retrieved_at: "2026-11-01T00:00:00Z", verification_status: "discovered", confidence: 0.8, usage_restrictions: null,
  is_suppressed: false, ...extra,
});

const LEAD = {
  business: { id: "L1", name: "Lead Co", website_url: null, crm_status: "new", is_demo: false, country: "SA", city: null,
    industry: null, description: null, latest_score: 80, latest_priority: "high", address: null },
  contacts: [
    contact("C1", "email", "owner@lead.example"),
    contact("C2", "email", "blocked@lead.example", { is_suppressed: true }),
    contact("C3", "email", "gone@lead.example", { verification_status: "invalid" }),
  ],
  drafts: [{ id: "D1", language: "en", tone: "professional", length: "short", service: null, short_intro: "",
    email_subject: "An idea for Lead Co", email_body: "Hello team", whatsapp_message: "", follow_up: "",
    proposal_summary: "", provider: "template", created_at: "2026-11-01T00:00:00Z" }],
  sources: [], evidence: [], assessment: null, assessments: [], score: null, campaigns: [], notes: [], tags: [],
  activities: [], outreach_eligible: true, suppressed: false,
} as unknown as LeadDetail;

beforeEach(() => window.localStorage.setItem("lh-locale", "en"));
afterEach(() => vi.restoreAllMocks());

describe("outreach errors", () => {
  const t = dictionaries.en;
  it("explains limits and the mailbox's refusal in the customer's words", () => {
    expect(outreachError(t, new ApiError(429, "daily_limit", "x"))).toBe(t.outreach.errors.daily_limit);
    const failed = new ApiError(502, "send_failed", "x", { reason: "auth" });
    expect(outreachError(t, failed)).toBe("Your mailbox did not accept the message: wrong username or password (Gmail and Outlook need an app password, not your normal one).");
    expect(outreachError(dictionaries.ar, failed)).toContain("كلمة المرور");
  });
});

describe("send email dialog", () => {
  it("points to the mailbox settings when no mailbox is connected", async () => {
    vi.spyOn(global, "fetch").mockImplementation(async () => json({ ...MAILBOX, connected: false }));
    wrap(<EmailDialog lead={LEAD} open onOpenChange={() => undefined} />);
    const link = await screen.findByRole("link", { name: "Open mailbox settings" });
    expect(link).toHaveAttribute("href", "/app/settings?tab=mailbox");
    expect(screen.queryByRole("button", { name: /Send/ })).not.toBeInTheDocument();
  });

  it("prefills the latest draft, offers only usable addresses, and sends the edited text", async () => {
    const spy = vi.spyOn(global, "fetch").mockImplementation(async (url) =>
      String(url).includes("/outreach/email") ? json({ status: "queued", expected_at: null }, 201) : json(MAILBOX));
    const success = vi.spyOn(toast, "success");
    const closed = vi.fn();
    wrap(<EmailDialog lead={LEAD} open onOpenChange={closed} />);
    const subject = await screen.findByDisplayValue("An idea for Lead Co");
    expect(screen.getByDisplayValue("Hello team")).toBeInTheDocument();
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["owner@lead.example"]);
    await userEvent.clear(subject);
    await userEvent.type(subject, "Edited subject");
    await userEvent.click(screen.getByRole("button", { name: /Send/ }));
    await waitFor(() => expect(closed).toHaveBeenCalledWith(false));
    expect(success).toHaveBeenCalledWith("Added to the sending queue");
    const call = spy.mock.calls.find(([u]) => String(u).includes("/leads/L1/outreach/email"));
    expect(JSON.parse(String((call![1] as RequestInit).body))).toEqual({
      contact_id: "C1", subject: "Edited subject", body: "Hello team", draft_id: "D1",
    });
  });
});

describe("whatsapp logging", () => {
  function Link() {
    const log = useWhatsappLogger();
    return <a href="https://wa.me/966500000009" onClick={(e) => { e.preventDefault(); log("L1", "C9", "D1"); }}>WhatsApp</a>;
  }

  it("records the send without waiting, and a failed log never surfaces", async () => {
    const spy = vi.spyOn(global, "fetch").mockRejectedValue(new TypeError("offline"));
    wrap(<Link />);
    await userEvent.click(screen.getByRole("link", { name: "WhatsApp" }));
    await waitFor(() => expect(spy).toHaveBeenCalled());
    const [url, init] = spy.mock.calls[0];
    expect(String(url)).toContain("/leads/L1/outreach/log");
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ type: "sent_whatsapp", contact_id: "C9", draft_id: "D1" });
  });
});

describe("sending mailbox settings", () => {
  it("never shows the saved password and keeps it when the field is left empty", async () => {
    const spy = vi.spyOn(global, "fetch").mockImplementation(async (url, init) => {
      if (String(url).endsWith("/auth/me")) return json({ user: { email: "me@shop.example" } });
      return json(MAILBOX, (init as RequestInit | undefined)?.method === "PUT" ? 200 : 200);
    });
    wrap(<MailboxTab canEdit />);
    const pass = await screen.findByLabelText("Password");
    expect(pass).toHaveValue("");
    expect(screen.getByText("A password is saved. Leave this empty to keep it.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Send test email/ })).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText("Sender name"));
    await userEvent.type(screen.getByLabelText("Sender name"), "Shop 2");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(spy.mock.calls.some(([, i]) => (i as RequestInit | undefined)?.method === "PUT")).toBe(true));
    const put = spy.mock.calls.find(([, i]) => (i as RequestInit | undefined)?.method === "PUT")!;
    expect(JSON.parse(String((put[1] as RequestInit).body))).toMatchObject({ password: "", from_name: "Shop 2", port: 587 });
  });

  it("saves the sending hours without clearing what is being typed", async () => {
    const spy = vi.spyOn(global, "fetch").mockImplementation(async (url) => {
      if (String(url).endsWith("/auth/me")) return json({ user: { email: "me@shop.example" } });
      return json(String(url).endsWith("/outreach/hours") ? { ...MAILBOX, hours: "any" } : MAILBOX);
    });
    wrap(<MailboxTab canEdit />);
    await userEvent.type(await screen.findByLabelText("Password"), "typed");
    expect(screen.getByRole("radio", { name: /office hours/ })).toBeChecked();
    expect(screen.getByText("0 of 10 emails today")).toBeInTheDocument(); // this week's number, not the platform's 50
    await userEvent.click(screen.getByRole("radio", { name: /Any time/ }));
    await waitFor(() => expect(screen.getByRole("radio", { name: /Any time/ })).toBeChecked());
    const put = spy.mock.calls.find(([u]) => String(u).endsWith("/outreach/hours"))!;
    expect(JSON.parse(String((put[1] as RequestInit).body))).toEqual({ hours: "any" });
    expect(screen.getByLabelText("Password")).toHaveValue("typed");
  });

  it("is read-only for non-admins", async () => {
    vi.spyOn(global, "fetch").mockImplementation(async () => json(MAILBOX));
    wrap(<MailboxTab canEdit={false} />);
    expect(await screen.findByLabelText("SMTP server")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Any time/ })).toBeDisabled();
  });
});

describe("the review queue", () => {
  const ITEM: QueueItem = {
    id: "D1", status: "pending_review", business_id: "L1", business_name: "Lead Co", city: null, campaign_id: null,
    campaign_name: null, contact_id: "C1", recipients: [{ id: "C1", value: "owner@lead.example", person_name: null, person_role: null }],
    email_subject: "Hi", email_body: "Hello", language: "en", edited: false, expected_at: null, sent_at: null,
    error: null, created_at: "2026-12-01T00:00:00Z",
  };
  const serve = (item: QueueItem, approved: QueueItem = item) =>
    vi.spyOn(global, "fetch").mockImplementation(async (url) => {
      const u = String(url);
      if (u.endsWith("/auth/me")) return json({ user: { email: "me@shop.example" }, role: "owner" });
      if (u.includes("/outreach/mailbox")) return json(MAILBOX);
      if (u.includes("/drafts/counts")) return json({ pending_review: 1, approved: 0, sent: 0, failed: 0, skipped: 0 });
      if (u.endsWith("/approve")) return json(approved);
      return json({ items: u.includes("/outreach/drafts") ? [item] : [], total: 1, page: 1, page_size: 50 });
    });

  it("says that an approved email joined the queue, not that it was sent", async () => {
    serve(ITEM, { ...ITEM, status: "approved" });
    const success = vi.spyOn(toast, "success");
    wrap(<ConfirmProvider><OutreachQueuePage /></ConfirmProvider>);
    await userEvent.click(await screen.findByRole("button", { name: "Approve and add to queue" }));
    await waitFor(() => expect(success).toHaveBeenCalledWith("Added to the sending queue"));
  });

  it("shows about when a queued email leaves", async () => {
    serve({ ...ITEM, status: "approved", expected_at: "2027-01-05T08:00:00Z" });
    wrap(<ConfirmProvider><OutreachQueuePage /></ConfirmProvider>);
    expect(await screen.findByText(/Goes out around 5 Jan 2027/)).toBeInTheDocument();
  });
});
