import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { IntegrationsTab, WEBHOOK_EVENTS } from "@/features/settings/integrations";
import { dictionaries } from "@/i18n/dictionaries";
import { I18nProvider } from "@/i18n/provider";
import type { WebhookEndpoint } from "@/types/api";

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

const ENDPOINT: WebhookEndpoint = {
  id: "E1", url: "https://hooks.example.com/rasd", events: ["lead.qualified"], active: true, last_status: "ok",
  last_error: null, last_success_at: null, disabled_at: null, created_at: "2026-11-07T00:00:00Z",
  inbound_url: "https://rasdclients.com/api/v1/hooks/E1",
};

beforeEach(() => window.localStorage.setItem("lh-locale", "en"));
afterEach(() => vi.restoreAllMocks());

describe("integrations tab", () => {
  it("is closed to members who are not owners or admins", () => {
    const spy = vi.spyOn(global, "fetch");
    wrap(<IntegrationsTab canEdit={false} />);
    expect(screen.getByText(dictionaries.en.integrations.adminOnly)).toBeTruthy();
    expect(spy).not.toHaveBeenCalled();
  });

  it("adds an endpoint and shows its secret once, with the inbound URL", async () => {
    let created = false;
    const posted: unknown[] = [];
    vi.spyOn(global, "fetch").mockImplementation(async (url, init) => {
      const u = String(url);
      if (u.endsWith("/webhooks") && init?.method === "POST") {
        posted.push(JSON.parse(String(init.body)));
        created = true;
        return json({ ...ENDPOINT, secret: "whsec_shown-once" }, 201);
      }
      if (u.includes("/deliveries")) return json([]);
      if (u.endsWith("/webhooks")) return json(created ? [ENDPOINT] : []);
      return json({});
    });
    wrap(<IntegrationsTab canEdit />);
    await userEvent.type(await screen.findByLabelText(dictionaries.en.integrations.url), "https://hooks.example.com/rasd");
    await userEvent.click(screen.getByRole("button", { name: /Add endpoint/ }));
    await waitFor(() => expect(screen.getByDisplayValue("whsec_shown-once")).toBeTruthy());
    expect(screen.getByDisplayValue(ENDPOINT.inbound_url)).toBeTruthy();
    expect(posted).toEqual([{ url: "https://hooks.example.com/rasd", events: ["lead.qualified", "lead.status_changed"] }]);
  });

  it("translates every event and status in both languages", () => {
    for (const lang of ["en", "ar"] as const) {
      const d = dictionaries[lang].integrations;
      for (const ev of [...WEBHOOK_EVENTS, "webhook.test"]) expect(d.eventNames[ev]).toBeTruthy();
      for (const s of ["pending", "sent", "failed"]) expect(d.deliveryStatus[s]).toBeTruthy();
      for (const s of ["ok", "failing", "disabled"]) expect(d.status[s]).toBeTruthy();
    }
    expect(dictionaries.ar.integrations.tab).toBe("التكاملات");
  });
});
