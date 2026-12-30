import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ConfirmProvider } from "@/components/ui/confirm";
import { RULE_SOURCES, SOURCES } from "@/features/outreach/guide";
import { OutreachSettingsPage, VARIABLES } from "@/features/outreach/settings-page";
import { dictionaries } from "@/i18n/dictionaries";
import { I18nProvider } from "@/i18n/provider";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

function open(role: string) {
  window.history.replaceState(null, "", "/app/outreach/settings?tab=guide");
  const spy = vi.spyOn(global, "fetch").mockImplementation(async (url, init) => {
    if (String(url).endsWith("/auth/me")) return json({ user: { email: "me@shop.example" }, role });
    if ((init as RequestInit | undefined)?.method === "POST") return json({ id: "T1" }, 201);
    return json([]);
  });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <I18nProvider>
      <QueryClientProvider client={qc}><ConfirmProvider><OutreachSettingsPage /></ConfirmProvider></QueryClientProvider>
    </I18nProvider>,
  );
  return spy;
}

const words = (text: string) => text.trim().split(/\s+/).length;

beforeEach(() => window.localStorage.setItem("lh-locale", "en"));
afterEach(() => {
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
});

describe.each(["en", "ar"] as const)("the writing guide's content (%s)", (locale) => {
  const g = dictionaries[locale].outreachHub.guide;

  it("gives every rule its evidence and at least one listed source", () => {
    expect(RULE_SOURCES).toHaveLength(g.rules.length);
    g.rules.forEach((rule, i) => {
      expect(rule.evidence).not.toBe("");
      expect(RULE_SOURCES[i].length).toBeGreaterThan(0);
      RULE_SOURCES[i].forEach((id) => expect(SOURCES[id].url).toMatch(/^https:\/\//));
    });
  });

  it("follows its own rules in the improved example", () => {
    expect(words(g.example.afterBody)).toBeGreaterThanOrEqual(50);
    expect(words(g.example.afterBody)).toBeLessThanOrEqual(125);
    expect(words(g.example.afterSubject)).toBeGreaterThanOrEqual(3);
    expect(words(g.example.afterSubject)).toBeLessThanOrEqual(6);
    expect(g.example.afterBody.match(/[?؟]/g)).toHaveLength(1);
  });

  it("uses only variables that Rasd fills in", () => {
    for (const item of g.templates.items) {
      const used = [...`${item.subject} ${item.body}`.matchAll(/\{\{(.*?)\}\}/g)].map((m) => m[1]);
      expect(used.length).toBeGreaterThan(0);
      // A field takes its direction from its first letter: Arabic text that starts with a variable reads backwards.
      if (locale === "ar") [item.subject, item.body].forEach((x) => expect(x).toMatch(/^[\u0600-\u06ff]/));
      used.forEach((v) => expect(VARIABLES).toContain(v));
    }
  });
});

describe("the writing guide tab", () => {
  const item = dictionaries.en.outreachHub.guide.templates.items[0];
  const useLabel = `Use the template "${item.name}"`;

  it("opens a ready-made template in the editor and saves it as a new one", async () => {
    const spy = open("owner");
    await userEvent.click(await screen.findByText(item.name));
    await userEvent.click(await screen.findByRole("button", { name: useLabel }));
    expect(await screen.findByLabelText("Template name")).toHaveValue(item.name);
    expect(screen.getByLabelText("Text")).toHaveValue(item.body);
    const posts = () => spy.mock.calls.filter(([, i]) => (i as RequestInit | undefined)?.method === "POST");
    expect(posts()).toHaveLength(0);
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(String(posts()[0][0])).toMatch(/\/outreach\/templates$/);
    expect(JSON.parse(String((posts()[0][1] as RequestInit).body))).toEqual({
      name: item.name, mode: "guided", subject: item.subject, body: item.body,
    });
    await waitFor(() => expect(screen.queryByLabelText("Template name")).not.toBeInTheDocument());
  });

  it("lets other members read the templates but not add them", async () => {
    open("viewer");
    await userEvent.click(await screen.findByText(item.name));
    expect(screen.getByText("Only an admin can add templates.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: useLabel })).not.toBeInTheDocument();
  });

  it("is linked from the templates tab", async () => {
    open("owner");
    await userEvent.click(await screen.findByRole("tab", { name: "Templates" }));
    await userEvent.click(await screen.findByRole("button", { name: "Read the writing guide" }));
    expect(await screen.findByText(dictionaries.en.outreachHub.guide.title)).toBeInTheDocument();
  });
});
