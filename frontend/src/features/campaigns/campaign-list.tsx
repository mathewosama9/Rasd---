"use client";

import { Plus, Search } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { DemoBadge, StatusBadge } from "@/components/badges";
import { PageHeader } from "@/components/layout/app-shell";
import { Button } from "@/components/ui/button";
import { Card, Input, Progress, Select, Table, Tabs, TabsContent, TabsList, TabsTrigger, Td, Th } from "@/components/ui/primitives";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";
import { ACTIVE, useCampaigns, useMeta, usePlatformAdmin } from "@/hooks/queries";
import { useI18n } from "@/i18n/provider";
import { formatDate, formatMoney } from "@/lib/utils";
import { useUrlParam } from "@/hooks/use-url-param";

import { CampaignActions } from "./actions";
import { ScheduledList } from "./schedule";

const LIST_TABS = ["all", "scheduled"] as const;

export function CampaignList() {
  const { t, locale, label } = useI18n();
  const platformAdmin = usePlatformAdmin();
  const { data: meta } = useMeta();
  const industryName = (k: string) => {
    const i = meta?.industries.find((x) => x.key === k);
    return i ? (locale === "ar" ? i.ar : i.en) : label(k);
  };
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  // /app/campaigns?tab=scheduled (linked from the schedule_paused notification) opens the repeating campaigns.
  const [tab, setTab] = useUrlParam<"all" | "scheduled">("tab", LIST_TABS, "all");
  const { data, isLoading, error, refetch } = useCampaigns({ q: q || undefined, status: status || undefined, page, page_size: 20 });

  return (
    <div>
      <PageHeader
        title={t.campaigns.title}
        subtitle={t.campaigns.subtitle}
        actions={
          <Button asChild variant="accent">
            <Link href="/app/campaigns/new">
              <Plus /> {t.campaigns.new}
            </Link>
          </Button>
        }
      />
      <Tabs value={tab} onValueChange={(v) => setTab(v as "all" | "scheduled")} dir={locale === "ar" ? "rtl" : "ltr"}>
      <TabsList className="mb-4">
        <TabsTrigger value="all">{t.schedules.tabAll}</TabsTrigger>
        <TabsTrigger value="scheduled">{t.schedules.tabScheduled}</TabsTrigger>
      </TabsList>
      <TabsContent value="scheduled"><ScheduledList /></TabsContent>
      <TabsContent value="all">
      <div className="mb-4 flex flex-wrap gap-2">
        <div className="relative min-w-56 flex-1">
          <Search className="absolute start-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input type="search" name="q" autoComplete="off" aria-label={t.common.search} placeholder={t.common.search} className="ps-9" value={q}
                 onChange={(e) => { setQ(e.target.value); setPage(1); }} />
        </div>
        <Select aria-label={t.campaigns.status} className="w-48" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
          <option value="">{t.common.all}</option>
          {/* Five states a customer cares about; the pipeline's internal stages are folded into "Running". */}
          <option value={ACTIVE.join(",")}>{t.campaigns.statusGroups.running}</option>
          <option value="paused">{t.status.paused}</option>
          <option value="completed,partially_completed">{t.campaigns.statusGroups.done}</option>
          <option value="failed,cancelled">{t.campaigns.statusGroups.stopped}</option>
          <option value="draft">{t.status.draft}</option>
        </Select>
      </div>
      {isLoading ? (
        <LoadingState />
      ) : error ? (
        <ErrorState error={error} onRetry={() => refetch()} />
      ) : !data || data.items.length === 0 ? (
        <EmptyState title={t.campaigns.noCampaigns} action={<Button asChild><Link href="/app/campaigns/new">{t.campaigns.new}</Link></Button>} />
      ) : (
        <Card>
          {/* Phones: one card per campaign. */}
          <ul className="divide-y md:hidden">
            {data.items.map((c) => (
              <li key={c.id} className="flex items-start gap-3 p-4">
                <div className="min-w-0 flex-1 space-y-1.5">
                  <Link href={`/app/campaigns/${c.id}`} className="block truncate font-medium hover:text-primary hover:underline">{c.name}</Link>
                  <p className="truncate text-xs text-muted-foreground">{c.country}{c.city ? ` · ${c.city}` : ""} · {industryName(c.industry)}</p>
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge status={c.status} />
                    {c.is_demo ? <DemoBadge /> : null}
                    <span className="text-xs tabular-nums text-muted-foreground">{t.campaigns.qualified}: {c.stats?.qualified ?? 0} / {c.stats?.unique_leads ?? 0}</span>
                  </div>
                  {ACTIVE.includes(c.status) ? <Progress value={c.stats?.progress?.percent ?? null} label={c.name} /> : null}
                </div>
                <CampaignActions c={c} compact />
              </li>
            ))}
          </ul>
          <Table className="hidden md:table">
            <thead className="border-b">
              <tr>
                <Th>{t.campaigns.name}</Th>
                <Th>{t.campaigns.status}</Th>
                <Th className="w-36">{t.campaigns.progress}</Th>
                <Th className="text-end">{t.campaigns.discovered}</Th>
                <Th className="text-end">{t.campaigns.qualified}</Th>
                {platformAdmin ? <Th className="text-end">{t.campaigns.cost}</Th> : null}
                <Th>{t.campaigns.created}</Th>
                <Th><span className="sr-only">{t.common.actions}</span></Th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((c) => (
                <tr key={c.id} className="border-b last:border-0 hover:bg-muted/40">
                  <Td>
                    <Link href={`/app/campaigns/${c.id}`} className="font-medium hover:text-primary hover:underline">{c.name}</Link>
                    <p className="text-xs text-muted-foreground">{c.country}{c.city ? ` · ${c.city}` : ""} · {industryName(c.industry)}</p>
                    {c.is_demo ? <div className="mt-1"><DemoBadge /></div> : null}
                  </Td>
                  <Td><StatusBadge status={c.status} /></Td>
                  <Td><Progress value={c.status === "draft" ? 0 : c.stats?.progress?.percent ?? null} label={c.name} /></Td>
                  <Td className="text-end tabular-nums">
                    {c.stats?.unique_leads ?? 0}
                    <span className="text-xs text-muted-foreground"> / {c.stats?.target ?? c.settings.target_count}</span>
                  </Td>
                  <Td className="text-end tabular-nums">{c.stats?.qualified ?? 0}</Td>
                  {platformAdmin ? <Td className="text-end tabular-nums">{formatMoney(c.cost_discovery + c.cost_ai)}</Td> : null}
                  <Td className="whitespace-nowrap text-xs text-muted-foreground">{formatDate(c.created_at, locale)}</Td>
                  <Td><CampaignActions c={c} compact /></Td>
                </tr>
              ))}
            </tbody>
          </Table>
          <div className="flex items-center justify-between border-t p-3 text-xs text-muted-foreground">
            <span>{t.common.total}: {data.total}</span>
            <div className="flex gap-1">
              <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>{t.common.back}</Button>
              <Button size="sm" variant="outline" disabled={page * data.page_size >= data.total} onClick={() => setPage(page + 1)}>{t.common.next}</Button>
            </div>
          </div>
        </Card>
      )}
      </TabsContent>
      </Tabs>
    </div>
  );
}
