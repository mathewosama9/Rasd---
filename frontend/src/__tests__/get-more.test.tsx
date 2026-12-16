import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { GetMore } from "@/features/campaigns/get-more";
import { I18nProvider } from "@/i18n/provider";
import type { Campaign } from "@/types/api";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <I18nProvider>
      <QueryClientProvider client={qc}>{ui}</QueryClientProvider>
    </I18nProvider>,
  );
}

const json = (body: unknown) => new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } });

const campaign = { id: "c1", name: "Dentists", status: "completed", is_demo: false, stats: { target: 20, unique_leads: 20 }, settings: { target_count: 20 } } as unknown as Campaign;

function mockApi(balance: number, role = "owner") {
  const calls: { path: string; body: unknown }[] = [];
  const spy = vi.spyOn(global, "fetch").mockImplementation(async (input, init) => {
    const path = String(input).replace("/api/v1", "").split("?")[0];
    if (path === "/auth/me") return json({ user: { id: "u", email: "o@x.co", full_name: "O", is_active: true, locale: "en" }, workspace_id: "w", workspace_name: "W", role, csrf_token: null, demo_mode: false });
    if (path === "/billing/summary") return json({ billing_exempt: false, balance, credits_per_contact: 1, on_trial: false, trial_expired: false });
    calls.push({ path, body: init?.body ? JSON.parse(String(init.body)) : null });
    return json({ ...campaign, status: "queued" });
  });
  return { spy, calls };
}

beforeEach(() => window.localStorage.setItem("lh-locale", "en"));
afterEach(() => vi.restoreAllMocks());

describe("GetMore", () => {
  it("asks for the chosen number of extra clients and shows the cost", async () => {
    const { calls } = mockApi(100);
    wrap(<GetMore c={campaign} />);
    await userEvent.click(await screen.findByRole("radio", { name: "+20" }));
    expect(await screen.findByText(/Cost: 20 points/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Get 20 more clients/ }));
    await waitFor(() => expect(calls).toEqual([{ path: "/campaigns/c1/more", body: { count: 20 } }]));
  });

  it("takes a custom number and blocks it when the balance is short", async () => {
    mockApi(15);
    wrap(<GetMore c={campaign} />);
    await userEvent.type(await screen.findByLabelText("Other number"), "30");
    expect(await screen.findByText(/not sufficient/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Get 30 more clients/ })).toBeDisabled();
  });

  it("is not offered while a campaign runs, nor to viewers", async () => {
    mockApi(100);
    const { container } = wrap(<GetMore c={{ ...campaign, status: "enriching" } as Campaign} />);
    expect(container).toBeEmptyDOMElement();
    vi.restoreAllMocks();
    mockApi(100, "viewer");
    const viewer = wrap(<GetMore c={campaign} />);
    await waitFor(() => expect(viewer.container).toBeEmptyDOMElement());
  });
});
