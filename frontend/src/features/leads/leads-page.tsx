"use client";

import { useQuery } from "@tanstack/react-query";
import { Radar, X } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";

import { PageHeader } from "@/components/layout/app-shell";
import { useI18n } from "@/i18n/provider";
import { api } from "@/lib/api";
import type { Campaign } from "@/types/api";

import { LeadsTable } from "./leads-table";

/** "From campaign: X ×": the campaign filter from /app/leads?campaign_id= is visible and removable. */
function CampaignChip({ id }: { id: string }) {
  const { t } = useI18n();
  const q = useQuery({ queryKey: ["campaign", id], queryFn: () => api<Campaign>(`/campaigns/${id}`) });
  return (
    <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
      <span className="inline-flex items-center gap-1.5 rounded-full border bg-muted/50 py-1 pe-1 ps-3">
        <Radar className="size-3.5 text-muted-foreground" aria-hidden />
        <Link href={`/app/campaigns/${id}`} className="hover:underline">
          {t.leads.fromCampaign.replace("{name}", q.data?.name ?? "…")}
        </Link>
        <Link href="/app/leads" aria-label={t.leads.showAll} title={t.leads.showAll} className="rounded-full p-1 hover:bg-muted">
          <X className="size-3.5" />
        </Link>
      </span>
    </div>
  );
}

export function LeadsPage() {
  const { t } = useI18n();
  const params = useSearchParams();
  const campaignId = params.get("campaign_id") ?? undefined;
  const crmStatus = params.get("crm_status") ?? "";
  const followUpDue = params.get("follow_up") === "due";
  return (
    <div>
      <PageHeader title={t.leads.title} subtitle={t.leads.subtitle} />
      {campaignId ? <CampaignChip id={campaignId} /> : null}
      <LeadsTable key={`${campaignId ?? "all"}:${crmStatus}:${followUpDue}`} campaignId={campaignId} crmStatus={crmStatus} followUpDue={followUpDue} />
    </div>
  );
}
