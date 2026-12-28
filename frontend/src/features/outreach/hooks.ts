"use client";

import { useQuery } from "@tanstack/react-query";

import { outreachError } from "@/features/leads/outreach";
import type { Dictionary } from "@/i18n/dictionaries";
import { api, ApiError } from "@/lib/api";
import type { DraftCounts, OutreachTemplate, WritingStyle } from "@/types/api";

export const OUTREACH = "/app/outreach";
export const OUTREACH_SETTINGS = "/app/outreach/settings";

export function useDraftCounts(campaignId?: string) {
  return useQuery({
    queryKey: ["draft-counts", campaignId ?? "all"],
    queryFn: () => api<DraftCounts>("/outreach/drafts/counts", { query: campaignId ? { campaign_id: campaignId } : undefined }),
    refetchInterval: 60_000,
  });
}

export function useWritingStyle() {
  return useQuery({ queryKey: ["writing-style"], queryFn: () => api<WritingStyle>("/outreach/style") });
}

export function useTemplates() {
  return useQuery({ queryKey: ["outreach-templates"], queryFn: () => api<OutreachTemplate[]>("/outreach/templates") });
}

/** An outreach-hub error in the customer's words, falling back to the sending errors, then the server's message. */
export function hubError(t: Dictionary, e: unknown): string {
  if (e instanceof ApiError && t.outreachHub.errors[e.code]) return t.outreachHub.errors[e.code];
  return outreachError(t, e);
}
