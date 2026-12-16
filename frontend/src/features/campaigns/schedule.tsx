"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CalendarClock, Pause, Play, Repeat, Trash2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { StatusBadge } from "@/components/badges";
import { Button } from "@/components/ui/button";
import { useConfirm } from "@/components/ui/confirm";
import { Badge, Card, CardContent, CardHeader, CardTitle, Select } from "@/components/ui/primitives";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";
import { useMe } from "@/hooks/queries";
import { useI18n } from "@/i18n/provider";
import { api, ApiError } from "@/lib/api";
import { formatDate } from "@/lib/utils";
import type { Campaign, CampaignSchedule, ScheduleFrequency } from "@/types/api";

/** Same rule as the server (services/schedules.ensure_schedulable): no demo data, no customer's own list. */
const OWN_LIST_SOURCES = ["import", "manual", "facebook"];
export const canRepeat = (c: Campaign) =>
  !c.is_demo && !c.schedule_id && !c.sources.some((s) => OWN_LIST_SOURCES.includes(s.provider_key));

/** Paused for money reasons: the customer can fix it by topping up. */
const BILLING_REASONS = ["credits", "trial"];

function useCanEdit() {
  const { data: me } = useMe();
  return !!me && me.role !== "viewer";
}

function useErrorText() {
  const { t } = useI18n();
  return (e: unknown) =>
    e instanceof ApiError && t.schedules.errors[e.code] ? t.schedules.errors[e.code] : e instanceof Error ? e.message : String(e);
}

export function putSchedule(campaignId: string, frequency: ScheduleFrequency, active = true) {
  return api<CampaignSchedule>(`/campaigns/${campaignId}/schedule`, { method: "PUT", body: { frequency, active } });
}

function useScheduleActions(campaignId: string) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const errorText = useErrorText();
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["schedule", campaignId] });
    qc.invalidateQueries({ queryKey: ["schedules"] });
  };
  const onError = (e: unknown) => toast.error(errorText(e));
  return {
    save: useMutation({
      mutationFn: ({ frequency, active }: { frequency: ScheduleFrequency; active: boolean }) =>
        putSchedule(campaignId, frequency, active),
      onSuccess: () => { refresh(); toast.success(t.schedules.saved); },
      onError,
    }),
    resume: useMutation({
      mutationFn: (id: string) => api<CampaignSchedule>(`/schedules/${id}/resume`, { method: "POST" }),
      onSuccess: () => { refresh(); toast.success(t.schedules.resumed); },
      onError,
    }),
    remove: useMutation({
      mutationFn: () => api(`/campaigns/${campaignId}/schedule`, { method: "DELETE" }),
      onSuccess: () => { refresh(); toast.success(t.schedules.removed); },
      onError,
    }),
  };
}

/** Wizard review step: repeat the search weekly or monthly from the start. */
export function RepeatPicker({ value, onChange }: { value: "" | ScheduleFrequency; onChange: (v: "" | ScheduleFrequency) => void }) {
  const { t } = useI18n();
  return (
    <div className="rounded-lg border p-4">
      <label htmlFor="repeat" className="flex items-center gap-2 text-sm font-medium">
        <Repeat className="size-4 text-primary" aria-hidden /> {t.schedules.toggle}
      </label>
      <Select id="repeat" className="mt-2 w-full sm:w-56" value={value} onChange={(e) => onChange(e.target.value as "" | ScheduleFrequency)}>
        <option value="">{t.schedules.off}</option>
        <option value="weekly">{t.schedules.weekly}</option>
        <option value="monthly">{t.schedules.monthly}</option>
      </Select>
      <p className="mt-2 text-xs text-muted-foreground">{t.schedules.toggleHint}</p>
    </div>
  );
}

/** Why the schedule stopped; with a way to the billing page when credits or the trial are the reason. */
export function PausedBanner({ s }: { s: CampaignSchedule }) {
  const { t } = useI18n();
  if (s.active || !s.paused_reason) return null;
  const billing = BILLING_REASONS.includes(s.paused_reason);
  return (
    <div
      role="status"
      className={billing ? "flex flex-wrap items-start gap-3 rounded-lg border border-sun-500/40 bg-sun-100/60 p-3 text-sm dark:bg-sun-500/10"
        : "rounded-lg bg-muted p-3 text-sm text-muted-foreground"}
    >
      {billing ? <AlertTriangle className="mt-0.5 size-4 shrink-0 text-[#7a5700] dark:text-sun-400" aria-hidden /> : null}
      <div className="min-w-0 flex-1">
        <p className="font-medium">{t.schedules.reasons[s.paused_reason] ?? t.schedules.paused}</p>
        {billing ? <p className="mt-0.5 text-xs text-muted-foreground">{t.schedules.bannerHint}</p> : null}
      </div>
      {billing ? (
        <Button asChild size="sm" variant="accent">
          <Link href="/app/billing">{t.schedules.topUp}</Link>
        </Button>
      ) : null}
    </div>
  );
}

function ScheduleFacts({ s }: { s: CampaignSchedule }) {
  const { t, locale } = useI18n();
  const last = s.last_cycle;
  return (
    <dl className="grid gap-x-6 gap-y-3 text-sm sm:grid-cols-3">
      <div className="flex flex-col gap-0.5">
        <dt className="text-xs text-muted-foreground">{t.schedules.frequency}</dt>
        <dd>{s.frequency === "weekly" ? t.schedules.weekly : t.schedules.monthly}</dd>
      </div>
      <div className="flex flex-col gap-0.5">
        <dt className="text-xs text-muted-foreground">{t.schedules.nextCycle}</dt>
        <dd>{s.active ? formatDate(s.next_run_at, locale) : "—"}</dd>
      </div>
      <div className="flex min-w-0 flex-col gap-0.5">
        <dt className="text-xs text-muted-foreground">{t.schedules.lastCycle}</dt>
        <dd className="min-w-0">
          {last ? (
            <span className="flex flex-wrap items-center gap-2">
              <Link href={`/app/campaigns/${last.id}`} className="hover:text-primary hover:underline">{formatDate(last.created_at, locale)}</Link>
              <StatusBadge status={last.status} />
              <span className="text-xs text-muted-foreground">
                {t.schedules.cycleResult.replace("{n}", String(last.new_clients)).replace("{c}", String(last.credits_used))}
              </span>
            </span>
          ) : (
            t.schedules.noCycleYet
          )}
        </dd>
      </div>
    </dl>
  );
}

/** Campaign page: the search's schedule, or a way to start one. */
export function ScheduleCard({ c }: { c: Campaign }) {
  const { t } = useI18n();
  const canEdit = useCanEdit();
  const confirm = useConfirm();
  const q = useQuery({
    queryKey: ["schedule", c.id],
    queryFn: () => api<CampaignSchedule | null>(`/campaigns/${c.id}/schedule`),
    enabled: canRepeat(c),
  });
  const { save, resume, remove } = useScheduleActions(c.id);
  const [frequency, setFrequency] = useState<ScheduleFrequency>("weekly");
  if (!canRepeat(c) || q.isLoading || q.error) return null;
  const s = q.data;
  if (!s && !canEdit) return null;
  const busy = save.isPending || resume.isPending || remove.isPending;

  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-center justify-between gap-2">
        <CardTitle className="flex items-center gap-2 text-base">
          <CalendarClock className="size-4 text-primary" aria-hidden /> {t.schedules.title}
        </CardTitle>
        {s ? <Badge tone={s.active ? "green" : "yellow"}>{s.active ? t.schedules.active : t.schedules.paused}</Badge> : null}
      </CardHeader>
      <CardContent className="space-y-4">
        {s ? (
          <>
            <PausedBanner s={s} />
            <ScheduleFacts s={s} />
            <p className="text-xs text-muted-foreground">{t.schedules.toggleHint}</p>
            {canEdit ? (
              <div className="flex flex-wrap gap-2">
                {s.active ? (
                  <Button size="sm" variant="outline" disabled={busy} onClick={() => save.mutate({ frequency: s.frequency, active: false })}>
                    <Pause /> {t.schedules.pause}
                  </Button>
                ) : (
                  <Button size="sm" disabled={busy} onClick={() => resume.mutate(s.id)}>
                    <Play className="rtl:rotate-180" /> {t.schedules.resume}
                  </Button>
                )}
                <Button size="sm" variant="ghost" disabled={busy} onClick={async () => (await confirm({ description: t.confirm.stopRepeating, destructive: true, confirmLabel: t.schedules.remove })) && remove.mutate()}>
                  <Trash2 /> {t.schedules.remove}
                </Button>
              </div>
            ) : null}
          </>
        ) : (
          <div className="space-y-3">
            <p className="text-sm text-muted-foreground">{t.schedules.notScheduled}</p>
            <div className="flex flex-wrap items-center gap-2">
              <Select aria-label={t.schedules.frequency} className="w-full sm:w-44" value={frequency}
                      onChange={(e) => setFrequency(e.target.value as ScheduleFrequency)}>
                <option value="weekly">{t.schedules.weekly}</option>
                <option value="monthly">{t.schedules.monthly}</option>
              </Select>
              <Button size="sm" disabled={busy} onClick={() => save.mutate({ frequency, active: true })}>
                <Repeat /> {t.schedules.enable}
              </Button>
            </div>
            <p className="text-xs text-muted-foreground">{t.schedules.toggleHint}</p>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function ScheduleRow({ s }: { s: CampaignSchedule }) {
  const { t } = useI18n();
  const canEdit = useCanEdit();
  const { resume } = useScheduleActions(s.campaign_id);
  return (
    <li className="space-y-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link href={`/app/campaigns/${s.campaign_id}`} className="min-w-0 break-words font-medium hover:text-primary hover:underline">
          {s.campaign_name}
        </Link>
        <div className="flex items-center gap-2">
          <Badge tone={s.active ? "green" : "yellow"}>{s.active ? t.schedules.active : t.schedules.paused}</Badge>
          {!s.active && canEdit ? (
            <Button size="sm" disabled={resume.isPending} onClick={() => resume.mutate(s.id)}>
              <Play className="rtl:rotate-180" /> {t.schedules.resume}
            </Button>
          ) : null}
        </div>
      </div>
      <PausedBanner s={s} />
      <ScheduleFacts s={s} />
    </li>
  );
}

/** Campaigns page → "Scheduled": every repeating search of the workspace. */
export function ScheduledList() {
  const { t } = useI18n();
  const q = useQuery({ queryKey: ["schedules"], queryFn: () => api<CampaignSchedule[]>("/schedules") });
  if (q.isLoading) return <LoadingState />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  if (!q.data?.length) return <EmptyState title={t.schedules.noSchedules} />;
  return (
    <Card>
      <ul className="divide-y">
        {q.data.map((s) => (
          <ScheduleRow key={s.id} s={s} />
        ))}
      </ul>
    </Card>
  );
}
