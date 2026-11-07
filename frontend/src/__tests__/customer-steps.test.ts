import { describe, expect, it } from "vitest";

import { customerStep, formatEta } from "@/features/campaigns/customer-steps";

describe("customerStep", () => {
  it("groups the eight pipeline stages into four customer steps", () => {
    expect(customerStep("discovery")).toBe(0);
    expect(customerStep("normalization")).toBe(1);
    expect(customerStep("deduplication")).toBe(1);
    expect(customerStep("company_enrichment")).toBe(2);
    expect(customerStep("contact_enrichment")).toBe(2);
    expect(customerStep("ai_analysis")).toBe(3);
    expect(customerStep("lead_scoring")).toBe(3);
    expect(customerStep("persist")).toBe(3);
    expect(customerStep("notify")).toBe(3);
    expect(customerStep("done")).toBe(4);
  });

  it("treats unknown or empty stages as not started", () => {
    expect(customerStep(null)).toBe(-1);
    expect(customerStep(undefined)).toBe(-1);
    expect(customerStep("queued")).toBe(-1);
  });
});

describe("formatEta", () => {
  it("rounds to what an estimate can honestly promise", () => {
    expect(formatEta(30, "en")).toBe("Less than a minute");
    expect(formatEta(61, "en")).toBe("About 2 minutes");
    expect(formatEta(22 * 60, "en")).toBe("About 25 minutes");
    expect(formatEta(3 * 3600, "en")).toBe("About 3 hours");
  });

  it("uses correct Arabic number forms", () => {
    expect(formatEta(60, "ar")).toBe("حوالي دقيقة");
    expect(formatEta(120, "ar")).toBe("حوالي دقيقتين");
    expect(formatEta(7 * 60, "ar")).toBe("حوالي 7 دقائق");
    expect(formatEta(15 * 60, "ar")).toBe("حوالي 15 دقيقة");
    expect(formatEta(2 * 3600, "ar")).toBe("حوالي ساعتين");
  });
});
