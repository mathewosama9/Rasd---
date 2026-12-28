"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, ExternalLink, RefreshCw, Send, Settings2, Undo2, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { PageHeader } from "@/components/layout/app-shell";
import { Button } from "@/components/ui/button";
import { useConfirm } from "@/components/ui/confirm";
import { Badge, Card, CardContent, Checkbox, Field, Input, Select, Tabs, TabsList, TabsTrigger, Textarea } from "@/components/ui/primitives";
import { EmptyState, ErrorState, LoadingState, Spinner } from "@/components/ui/states";
import { outreachError, useMailbox } from "@/features/leads/outreach";
import { useCampaigns, useMe } from "@/hooks/queries";
import { useUrlParam } from "@/hooks/use-url-param";
import { useI18n } from "@/i18n/provider";
import { api } from "@/lib/api";
import type { Campaign, Page, QueueItem, QueueStatus } from "@/types/api";

import { hubError, OUTREACH_SETTINGS, useDraftCounts } from "./hooks";

/** Date and time: a scheduled email goes out within minutes, so the day alone says too little. */
function formatTime(iso: string, locale: string) {
  return new Intl.DateTimeFormat(locale === "ar" ? "ar" : "en-GB", { dateStyle: "medium", timeStyle: "short" }).format(new Date(iso));
}

const STATUSES = ["pending_review", "approved", "sent", "failed", "skipped"] as const satisfies readonly QueueStatus[];

function useRefresh() {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: ["drafts"] });
    void qc.invalidateQueries({ queryKey: ["draft-counts"] });
    void qc.invalidateQueries({ queryKey: ["mailbox"] });
  };
}

/** Where the sending stands: connected (and tested), or what to do about it. */
function MailboxBar() {
  const { t } = useI18n();
  const h = t.outreachHub;
  const { data } = useMailbox();
  if (!data) return null;
  const link = (text: string) => (
    <Button asChild size="sm" variant="outline"><Link href={`${OUTREACH_SETTINGS}?tab=mailbox`}>{text}</Link></Button>
  );
  if (!data.connected) {
    return (
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-sun-500/40 bg-sun-500/10 p-3 text-sm">
        <span className="flex items-center gap-2"><AlertTriangle className="size-4 text-sun-500" /> {h.mailboxMissing}</span>
        {link(h.connectNow)}
      </div>
    );
  }
  if (data.paused) {
    return (
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-destructive/10 p-3 text-sm text-destructive">
        <span className="flex items-center gap-2"><AlertTriangle className="size-4" /> {h.mailboxPaused}</span>
        {link(h.fixNow)}
      </div>
    );
  }
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3 text-sm">
      <span className="flex items-center gap-2">
        <CheckCircle2 className="size-4 text-success" />
        <span>{h.mailboxConnected.replace("{email}", "")}<span dir="ltr">{data.from_email}</span></span>
        <span className="text-xs text-muted-foreground">
          · {t.mailboxSetup.usage.replace("{n}", String(data.sent_today)).replace("{max}", String(data.daily_limit))}
        </span>
      </span>
      {!data.verified ? <span className="text-xs text-muted-foreground">{h.mailboxUntested}</span> : null}
    </div>
  );
}

function DraftCard({ item, selected, onSelect, canEdit }: { item: QueueItem; selected: boolean; onSelect: (v: boolean) => void; canEdit: boolean }) {
  const { t, locale } = useI18n();
  const h = t.outreachHub;
  const refresh = useRefresh();
  const [subject, setSubject] = useState(item.email_subject);
  const [body, setBody] = useState(item.email_body);
  const [contactId, setContactId] = useState(item.contact_id ?? item.recipients[0]?.id ?? "");
  const dirty = subject !== item.email_subject || body !== item.email_body || contactId !== (item.contact_id ?? "");
  const editable = ["pending_review", "approved", "failed"].includes(item.status) && canEdit;

  const call = (path: string, init: Parameters<typeof api>[1] = { method: "POST" }) => api<QueueItem>(`/outreach/drafts/${item.id}${path}`, init);
  const save = () => call("", { method: "PATCH", body: { email_subject: subject, email_body: body, contact_id: contactId || null } });
  const saveM = useMutation({ mutationFn: save, onSuccess: () => { toast.success(h.saved); refresh(); }, onError: (e) => toast.error(hubError(t, e)) });
  const send = useMutation({
    mutationFn: async () => {
      if (dirty) await save();
      return call("/approve");
    },
    onSuccess: () => { toast.success(h.sent); refresh(); },
    onError: (e) => { toast.error(outreachError(t, e) || hubError(t, e)); refresh(); },
  });
  const action = useMutation({
    mutationFn: (path: string) => call(path),
    onSuccess: (d) => {
      setSubject(d.email_subject);
      setBody(d.email_body);
      refresh();
    },
    onError: (e) => toast.error(hubError(t, e)),
  });
  const busy = saveM.isPending || send.isPending || action.isPending;
  const dir = item.language === "ar" ? "rtl" : "auto";

  return (
    <Card>
      <CardContent className="space-y-3 p-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="flex items-start gap-3">
            {item.status === "pending_review" || item.status === "failed" ? (
              <span className="mt-1"><Checkbox aria-label={item.business_name} checked={selected} onCheckedChange={(v) => onSelect(v === true)} /></span>
            ) : null}
            <div>
              <Link href={`/app/leads/${item.business_id}`} className="inline-flex items-center gap-1 font-semibold hover:underline">
                {item.business_name} <ExternalLink className="size-3" />
              </Link>
              <p className="text-xs text-muted-foreground">{[item.city, item.campaign_name].filter(Boolean).join(" · ")}</p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {item.edited ? <Badge tone="indigo">{h.edited}</Badge> : null}
            {item.status === "approved" && item.send_after ? <Badge tone="yellow">{h.scheduledFor.replace("{time}", formatTime(item.send_after, locale))}</Badge> : null}
            {item.status === "sending" ? <Badge tone="yellow">{h.sending}</Badge> : null}
            {item.status === "sent" && item.sent_at ? <Badge tone="green">{h.sentAt.replace("{time}", formatTime(item.sent_at, locale))}</Badge> : null}
            {item.status === "failed" ? <Badge tone="red">{h.failedReason.replace("{reason}", t.outreach.reasons[item.error ?? ""] ?? item.error ?? "")}</Badge> : null}
          </div>
        </div>

        <Field label={h.to} htmlFor={`to_${item.id}`}>
          <Select id={`to_${item.id}`} dir="ltr" value={contactId} disabled={!editable} onChange={(e) => setContactId(e.target.value)}>
            {item.recipients.map((r) => <option key={r.id} value={r.id}>{r.person_name ? `${r.person_name} <${r.value}>` : r.value}</option>)}
          </Select>
        </Field>
        <Field label={h.subject} htmlFor={`sub_${item.id}`}>
          <Input id={`sub_${item.id}`} dir={dir} maxLength={300} value={subject} disabled={!editable} onChange={(e) => setSubject(e.target.value)} />
        </Field>
        <Field label={h.body} htmlFor={`body_${item.id}`} hint={editable ? h.learnHint : undefined}>
          <Textarea id={`body_${item.id}`} dir={dir} rows={9} value={body} disabled={!editable} onChange={(e) => setBody(e.target.value)} />
        </Field>

        {canEdit ? (
          <div className="flex flex-wrap gap-2">
            {item.status === "pending_review" || item.status === "failed" ? (
              <>
                <Button size="sm" disabled={busy || !contactId || !subject.trim() || !body.trim()} onClick={() => send.mutate()}>
                  {send.isPending ? <Spinner /> : <Send />} {h.approveSend}
                </Button>
                {dirty ? <Button size="sm" variant="outline" disabled={busy} onClick={() => saveM.mutate()}>{h.saveChanges}</Button> : null}
                <Button size="sm" variant="outline" disabled={busy} onClick={() => action.mutate("/regenerate")}>
                  {action.isPending ? <Spinner /> : <RefreshCw />} {h.regenerate}
                </Button>
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => action.mutate("/skip")}><X /> {h.skip}</Button>
              </>
            ) : null}
            {item.status === "approved" ? (
              <>
                {dirty ? <Button size="sm" variant="outline" disabled={busy} onClick={() => saveM.mutate()}>{h.saveChanges}</Button> : null}
                <Button size="sm" variant="outline" disabled={busy} onClick={() => action.mutate("/cancel")}><Undo2 /> {h.cancelSend}</Button>
              </>
            ) : null}
            {item.status === "skipped" ? (
              <Button size="sm" variant="outline" disabled={busy} onClick={() => action.mutate("/restore")}><Undo2 /> {h.restore}</Button>
            ) : null}
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

export function OutreachQueuePage() {
  const { t } = useI18n();
  const h = t.outreachHub;
  const { data: me } = useMe();
  const canEdit = !!me && me.role !== "viewer";
  const confirm = useConfirm();
  const refresh = useRefresh();
  const [status, setStatus] = useUrlParam<QueueStatus>("status", STATUSES, "pending_review");
  const [campaignId, setCampaignId] = useState(() =>
    typeof window === "undefined" ? "" : new URLSearchParams(window.location.search).get("campaign_id") ?? "",
  );
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const counts = useDraftCounts(campaignId || undefined);
  const campaigns = useCampaigns({ page_size: 100 });
  const list = useQuery({
    queryKey: ["drafts", status, campaignId],
    queryFn: () => api<Page<QueueItem>>("/outreach/drafts", { query: { status, campaign_id: campaignId || undefined, page_size: 50 } }),
  });
  const bulk = useMutation({
    mutationFn: (action: "approve" | "skip") => api<{ changed: number }>("/outreach/drafts/bulk", { method: "POST", body: { ids: [...selected], action } }),
    onSuccess: (r) => { toast.success(h.bulkDone.replace("{n}", String(r.changed))); setSelected(new Set()); refresh(); },
    onError: (e) => toast.error(hubError(t, e)),
  });
  const all = useMutation({
    mutationFn: () => api<{ changed: number }>("/outreach/drafts/approve-all", { method: "POST", query: { campaign_id: campaignId || undefined } }),
    onSuccess: (r) => { toast.success(h.bulkDone.replace("{n}", String(r.changed))); refresh(); },
    onError: (e) => toast.error(hubError(t, e)),
  });
  const pending = counts.data?.pending_review ?? 0;
  const items = list.data?.items ?? [];
  const selectable = items.filter((i) => i.status === "pending_review" || i.status === "failed");
  const toggle = (id: string, v: boolean) => setSelected((s) => { const n = new Set(s); if (v) n.add(id); else n.delete(id); return n; });
  const changeCampaign = (v: string) => {
    setCampaignId(v);
    setSelected(new Set());
    const url = new URL(window.location.href);
    if (v) url.searchParams.set("campaign_id", v); else url.searchParams.delete("campaign_id");
    window.history.replaceState(null, "", url.pathname + url.search);
  };

  return (
    <div className="space-y-4">
      <PageHeader
        title={h.title}
        subtitle={h.subtitle}
        actions={<Button asChild variant="outline" size="sm"><Link href={OUTREACH_SETTINGS}><Settings2 /> {h.settingsLink}</Link></Button>}
      />
      <MailboxBar />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Tabs value={status} onValueChange={(v) => { setStatus(v as QueueStatus); setSelected(new Set()); }}>
          <TabsList>
            {STATUSES.map((s) => (
              <TabsTrigger key={s} value={s}>
                {h.tabs[s]}{counts.data?.[s] ? ` (${counts.data[s]})` : ""}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>
        <Select aria-label={h.allCampaigns} className="w-60" value={campaignId} onChange={(e) => changeCampaign(e.target.value)}>
          <option value="">{h.allCampaigns}</option>
          {(campaigns.data?.items ?? []).map((c: Campaign) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </Select>
      </div>

      {canEdit && selectable.length ? (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <label className="flex items-center gap-2">
            <Checkbox checked={selected.size === selectable.length}
                      onCheckedChange={(v) => setSelected(v === true ? new Set(selectable.map((i) => i.id)) : new Set())} />
            {h.selectAll}
          </label>
          {selected.size ? (
            <>
              <Button size="sm" disabled={bulk.isPending} onClick={() => bulk.mutate("approve")}>{h.approveSelected.replace("{n}", String(selected.size))}</Button>
              <Button size="sm" variant="ghost" disabled={bulk.isPending} onClick={() => bulk.mutate("skip")}>{h.skipSelected.replace("{n}", String(selected.size))}</Button>
            </>
          ) : status === "pending_review" && pending > 1 ? (
            <Button size="sm" variant="outline" disabled={all.isPending}
                    onClick={async () => { if (await confirm(h.approveAllConfirm.replace("{n}", String(pending)))) all.mutate(); }}>
              {h.approveAll.replace("{n}", String(pending))}
            </Button>
          ) : null}
        </div>
      ) : null}

      {list.isLoading ? (
        <LoadingState rows={4} />
      ) : list.error ? (
        <ErrorState error={list.error} onRetry={() => list.refetch()} />
      ) : items.length === 0 ? (
        <EmptyState title={h.empty[status]} />
      ) : (
        <div className="space-y-3">
          {items.map((i) => (
            <DraftCard key={`${i.id}-${i.status}-${i.email_body.length}`} item={i} canEdit={canEdit}
                       selected={selected.has(i.id)} onSelect={(v) => toggle(i.id, v)} />
          ))}
        </div>
      )}
    </div>
  );
}
