"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Mail, MailCheck, MailX } from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle, Select } from "@/components/ui/primitives";
import { useMailbox } from "@/features/leads/outreach";
import { useI18n } from "@/i18n/provider";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { Campaign, OutreachMode } from "@/types/api";

import { hubError, OUTREACH, OUTREACH_SETTINGS, useDraftCounts, useTemplates } from "./hooks";

export interface OutreachValue {
  mode: OutreachMode;
  template_id: string | null;
}

const MODES: { mode: OutreachMode; icon: React.ComponentType<{ className?: string }> }[] = [
  { mode: "off", icon: MailX },
  { mode: "review", icon: Mail },
  { mode: "auto", icon: MailCheck },
];

/** Three choices for what happens to each client a search finds: nothing, a draft to review, or an email sent. */
export function OutreachModePicker({ value, onChange, disabled = false }: { value: OutreachValue; onChange: (v: OutreachValue) => void; disabled?: boolean }) {
  const { t } = useI18n();
  const m = t.outreachHub.mode;
  const mailbox = useMailbox();
  const templates = useTemplates();
  const autoReady = !!mailbox.data?.verified && !mailbox.data?.paused;
  const label = { off: m.off, review: m.review, auto: m.auto };
  const hint = { off: m.offHint, review: m.reviewHint, auto: m.autoHint };
  return (
    <div className="space-y-3 rounded-lg border p-4">
      <p className="flex items-center gap-2 text-sm font-medium"><Mail className="size-4 text-primary" aria-hidden /> {m.title}</p>
      <div role="radiogroup" aria-label={m.title} className="grid gap-2 sm:grid-cols-3">
        {MODES.map(({ mode, icon: Icon }) => {
          const blocked = disabled || (mode === "auto" && !autoReady);
          const active = value.mode === mode;
          return (
            <button
              key={mode}
              type="button"
              role="radio"
              aria-checked={active}
              disabled={blocked}
              onClick={() => onChange({ ...value, mode })}
              className={cn(
                "flex flex-col items-start gap-1 rounded-md border p-3 text-start text-sm transition-colors hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50",
                active && "border-primary bg-primary/5",
              )}
            >
              <span className="flex items-center gap-1.5 font-medium"><Icon className="size-4" /> {label[mode]}</span>
              <span className="text-xs text-muted-foreground">{hint[mode]}</span>
            </button>
          );
        })}
      </div>
      {!autoReady ? (
        <p className="text-xs text-muted-foreground">
          {m.needsMailbox}{" "}
          <Link href={`${OUTREACH_SETTINGS}?tab=mailbox`} className="text-primary hover:underline">{t.outreachHub.connectNow}</Link>
        </p>
      ) : null}
      {value.mode !== "off" && templates.data?.length ? (
        <label className="flex flex-wrap items-center gap-2 text-sm">
          {m.template}
          <Select className="w-56" value={value.template_id ?? ""} disabled={disabled}
                  onChange={(e) => onChange({ ...value, template_id: e.target.value || null })}>
            <option value="">{m.templateDefault}</option>
            {templates.data.map((tp) => <option key={tp.id} value={tp.id}>{tp.name}</option>)}
          </Select>
        </label>
      ) : null}
    </div>
  );
}

/** On a campaign page: change its outreach mode, and see how its emails are doing. */
export function CampaignOutreachCard({ c, canEdit }: { c: Campaign; canEdit: boolean }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const counts = useDraftCounts(c.id);
  const value: OutreachValue = { mode: c.outreach?.mode ?? "off", template_id: c.outreach?.template_id ?? null };
  const save = useMutation({
    mutationFn: (v: OutreachValue) => api<Campaign>(`/campaigns/${c.id}/outreach`, { method: "PUT", body: v }),
    onSuccess: (saved) => {
      qc.setQueryData(["campaign", c.id], saved);
      void qc.invalidateQueries({ queryKey: ["campaign", c.id] });
      void qc.invalidateQueries({ queryKey: ["draft-counts"] });
      toast.success(t.outreachHub.mode.saved);
    },
    onError: (e) => toast.error(hubError(t, e)),
  });
  const n = counts.data;
  const card = t.outreachHub.card;
  const stats = n
    ? [
        [card.waiting, n.pending_review],
        [card.scheduled, n.approved],
        [card.sent, n.sent],
        [card.failed, n.failed],
      ].filter(([, v]) => (v as number) > 0) as [string, number][]
    : [];
  return (
    <Card>
      <CardHeader className="flex-row items-center justify-between gap-2">
        <CardTitle>{card.title}</CardTitle>
        {stats.length ? (
          <Button asChild size="sm" variant="outline"><Link href={`${OUTREACH}?campaign_id=${c.id}`}>{card.open}</Link></Button>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-3">
        {stats.length ? (
          <div className="flex flex-wrap gap-3 text-sm">
            {stats.map(([text, v]) => <span key={text} className="rounded-md bg-muted px-2.5 py-1">{text.replace("{n}", String(v))}</span>)}
          </div>
        ) : null}
        <OutreachModePicker value={value} onChange={(v) => save.mutate(v)} disabled={!canEdit || save.isPending || c.is_demo} />
        <p className="text-xs text-muted-foreground">{t.outreachHub.mode.applies}</p>
      </CardContent>
    </Card>
  );
}
