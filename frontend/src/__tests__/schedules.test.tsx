import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { canRepeat, PausedBanner, RepeatPicker, ScheduleCard } from "@/features/campaigns/schedule";
import { dictionaries } from "@/i18n/dictionaries";
import { I18nProvider } from "@/i18n/provider";
import type { Campaign, CampaignSchedule } from "@/types/api";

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

const CAMPAIGN = {
  id: "C1", name: "Dentists Riyadh", status: "completed", is_demo: false, schedule_id: null,
  sources: [{ id: "s", provider_key: "osm", status: "done", results_count: 3, last_error: null }],
} as unknown as Campaign;

const PAUSED: CampaignSchedule = {
  id: "S1", campaign_id: "C1", campaign_name: "Dentists Riyadh", frequency: "weekly", active: false,
  next_run_at: "2026-11-14T09:00:00Z", paused_reason: "credits", paused_at: "2026-11-07T09:00:00Z",
  last_run_at: "2026-11-07T09:00:00Z",
  last_cycle: { id: "C2", name: "Dentists Riyadh · 2026-11-07", status: "completed", new_clients: 4, credits_used: 4,
                created_at: "2026-11-07T09:00:00Z" },
  created_at: "2026-10-31T09:00:00Z",
};

function me(role: string) {
  return { user: { id: "U1", email: "a@b.c", full_name: "A", is_superuser: false }, role, workspace: { id: "W1" } };
}

beforeEach(() => window.localStorage.setItem("lh-locale", "en"));
afterEach(() => vi.restoreAllMocks());

describe("recurring campaigns", () => {
  it("only searches by place can repeat", () => {
    expect(canRepeat(CAMPAIGN)).toBe(true);
    expect(canRepeat({ ...CAMPAIGN, is_demo: true })).toBe(false);
    expect(canRepeat({ ...CAMPAIGN, schedule_id: "S1" })).toBe(false);
    expect(canRepeat({ ...CAMPAIGN, sources: [{ ...CAMPAIGN.sources[0], provider_key: "import" }] })).toBe(false);
  });

  it("the wizard picker says points are charged for new clients only (fusha)", async () => {
    window.localStorage.setItem("lh-locale", "ar");
    const onChange = vi.fn();
    wrap(<RepeatPicker value="" onChange={onChange} />);
    expect(await screen.findByText(dictionaries.ar.schedules.toggleHint)).toBeTruthy();
    expect(dictionaries.ar.schedules.toggleHint).toContain("ستُخصم النقاط على العملاء الجدد فقط في كل دورة");
    await userEvent.selectOptions(screen.getByLabelText(dictionaries.ar.schedules.toggle), "weekly");
    expect(onChange).toHaveBeenCalledWith("weekly");
  });

  it("a schedule paused for credits links to billing and reactivates only on request", async () => {
    const calls: string[] = [];
    vi.spyOn(global, "fetch").mockImplementation(async (url, init) => {
      const u = String(url);
      calls.push(`${init?.method ?? "GET"} ${u}`);
      if (u.endsWith("/auth/me")) return json(me("analyst"));
      if (u.endsWith("/schedules/S1/resume")) return json({ ...PAUSED, active: true, paused_reason: null });
      if (u.endsWith("/campaigns/C1/schedule")) return json(PAUSED);
      return json({});
    });
    wrap(<ScheduleCard c={CAMPAIGN} />);
    expect(await screen.findByText(dictionaries.en.schedules.reasons.credits)).toBeTruthy();
    expect(screen.getByRole("link", { name: dictionaries.en.schedules.topUp }).getAttribute("href")).toBe("/app/billing");
    expect(screen.getByText("4 new clients · 4 points")).toBeTruthy();
    expect(calls.some((c) => c.includes("/resume"))).toBe(false);
    await userEvent.click(await screen.findByRole("button", { name: new RegExp(dictionaries.en.schedules.resume) }));
    await waitFor(() => expect(calls).toContain("POST /api/v1/schedules/S1/resume"));
  });

  it("viewers see the schedule but no buttons", async () => {
    vi.spyOn(global, "fetch").mockImplementation(async (url) =>
      String(url).endsWith("/auth/me") ? json(me("viewer")) : json(PAUSED),
    );
    wrap(<ScheduleCard c={CAMPAIGN} />);
    expect(await screen.findByText(dictionaries.en.schedules.reasons.credits)).toBeTruthy();
    await waitFor(() => expect(screen.queryByRole("button", { name: new RegExp(dictionaries.en.schedules.resume) })).toBeNull());
  });

  it("a demo search shows nothing and asks for nothing", () => {
    const spy = vi.spyOn(global, "fetch").mockImplementation(async () => json(me("owner")));
    const { container } = wrap(<ScheduleCard c={{ ...CAMPAIGN, is_demo: true }} />);
    expect(container.textContent).toBe("");
    expect(spy.mock.calls.some(([u]) => String(u).includes("/schedule"))).toBe(false);
  });

  it("a manual pause is not shown as a billing problem", () => {
    wrap(<PausedBanner s={{ ...PAUSED, paused_reason: "manual" }} />);
    expect(screen.getByText(dictionaries.en.schedules.reasons.manual)).toBeTruthy();
    expect(screen.queryByRole("link", { name: dictionaries.en.schedules.topUp })).toBeNull();
  });
});
