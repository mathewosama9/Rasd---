"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarClock, Mail, MessageSquareReply, PhoneCall, Send } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle, Dialog, Field, Input, Select, Textarea } from "@/components/ui/primitives";
import { Spinner } from "@/components/ui/states";
import type { Dictionary } from "@/i18n/dictionaries";
import { useI18n } from "@/i18n/provider";
import { api, ApiError } from "@/lib/api";
import { formatDate } from "@/lib/utils";
import type { Contact, LeadDetail, LeadRow, Mailbox, Page, QueuedEmail } from "@/types/api";

export const MAILBOX_SETTINGS = "/app/settings?tab=mailbox";

/** An outreach error in the customer's words (limits, suppression, the mailbox's own refusal). */
export function outreachError(t: Dictionary, e: unknown): string {
  if (e instanceof ApiError) {
    const text = t.outreach.errors[e.code];
    if (text) {
      const reason = (e.details as { reason?: string } | undefined)?.reason;
      return text.replace("{reason}", (reason && t.outreach.reasons[reason]) || t.outreach.reasons.rejected);
    }
  }
  return e instanceof Error ? e.message : String(e);
}

export function useMailbox() {
  return useQuery({ queryKey: ["mailbox"], queryFn: () => api<Mailbox>("/outreach/mailbox") });
}

/**
 * Logging a WhatsApp message: fired on click and never awaited, so the wa.me tab opens at once even when the
 * request fails (the link itself does the opening; this only records it).
 */
export function useWhatsappLogger() {
  const qc = useQueryClient();
  return (leadId: string, contactId?: string | null, draftId?: string | null) => {
    api(`/leads/${leadId}/outreach/log`, {
      method: "POST",
      body: { type: "sent_whatsapp", contact_id: contactId ?? null, draft_id: draftId ?? null },
    })
      .then(() => {
        void qc.invalidateQueries({ queryKey: ["lead", leadId] });
        void qc.invalidateQueries({ queryKey: ["leads"] });
        void qc.invalidateQueries({ queryKey: ["dashboard"] });
        void qc.invalidateQueries({ queryKey: ["follow-ups"] });
      })
      .catch(() => undefined);
  };
}

export function useFollowUps() {
  return useQuery({
    queryKey: ["follow-ups"],
    queryFn: () => api<Page<LeadRow>>("/outreach/follow-ups", { query: { page_size: 5 } }),
  });
}

/** Email addresses this lead can be written to: not suppressed, not marked invalid. */
export function emailContacts(lead: LeadDetail): Contact[] {
  return lead.contacts.filter(
    (c) =>
      (c.type === "email" || (c.type === "person" && c.value.includes("@"))) &&
      !c.is_suppressed &&
      c.verification_status !== "invalid",
  );
}

function toDateInput(iso: string | null | undefined): string {
  return iso ? iso.slice(0, 10) : "";
}

export function EmailDialog({ lead, open, onOpenChange }: { lead: LeadDetail; open: boolean; onOpenChange: (v: boolean) => void }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const mailbox = useMailbox();
  const options = emailContacts(lead);
  const draft = lead.drafts[0];
  const [contactId, setContactId] = useState(options[0]?.id ?? "");
  const [subject, setSubject] = useState(draft?.email_subject ?? "");
  const [body, setBody] = useState(draft?.email_body ?? "");
  const send = useMutation({
    mutationFn: () =>
      api<QueuedEmail>(`/leads/${lead.business.id}/outreach/email`, {
        method: "POST",
        body: { contact_id: contactId, subject, body, draft_id: draft?.id ?? null },
      }),
    onSuccess: (r) => {
      toast.success(r.status === "sent" ? t.outreach.sent : t.outreach.queued);
      onOpenChange(false);
      void qc.invalidateQueries({ queryKey: ["lead", lead.business.id] });
      void qc.invalidateQueries({ queryKey: ["leads"] });
      void qc.invalidateQueries({ queryKey: ["dashboard"] });
      void qc.invalidateQueries({ queryKey: ["drafts"] });
      void qc.invalidateQueries({ queryKey: ["draft-counts"] });
    },
    onError: (e) => {
      toast.error(outreachError(t, e));
      void qc.invalidateQueries({ queryKey: ["lead", lead.business.id] }); // a failed send is in the timeline too
    },
  });
  const ready = mailbox.data?.connected && options.length > 0;
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={t.outreach.sendEmailTitle.replace("{name}", lead.business.name)}
      footer={
        ready ? (
          <>
            <Button variant="ghost" onClick={() => onOpenChange(false)}>{t.common.cancel}</Button>
            <Button disabled={!contactId || !subject.trim() || !body.trim() || send.isPending} onClick={() => send.mutate()}>
              {send.isPending ? <Spinner /> : <Send />} {t.outreach.send}
            </Button>
          </>
        ) : undefined
      }
    >
      {mailbox.isLoading ? (
        <Spinner />
      ) : !mailbox.data?.connected ? (
        <div className="space-y-3 text-sm">
          <p>{t.outreach.noMailbox}</p>
          <Button asChild variant="outline"><Link href={MAILBOX_SETTINGS}>{t.outreach.openSettings}</Link></Button>
        </div>
      ) : options.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t.outreach.noEmail}</p>
      ) : (
        <div className="space-y-3">
          <Field label={t.outreach.to} htmlFor="em_to">
            <Select id="em_to" dir="ltr" value={contactId} onChange={(e) => setContactId(e.target.value)}>
              {options.map((c) => (
                <option key={c.id} value={c.id}>{c.person_name ? `${c.person_name} <${c.value}>` : c.value}</option>
              ))}
            </Select>
          </Field>
          <Field label={t.outreach.subject} htmlFor="em_subject">
            <Input id="em_subject" maxLength={300} value={subject} onChange={(e) => setSubject(e.target.value)} />
          </Field>
          <Field label={t.outreach.body} htmlFor="em_body" hint={t.outreach.optOutNote}>
            <Textarea id="em_body" rows={10} dir={draft?.language === "ar" ? "rtl" : "auto"} value={body} onChange={(e) => setBody(e.target.value)} />
          </Field>
          <p className="text-xs text-muted-foreground">{mailbox.data.from_name ? `${mailbox.data.from_name} · ` : ""}<span dir="ltr">{mailbox.data.from_email}</span></p>
        </div>
      )}
    </Dialog>
  );
}

/** The lead's outreach status: last contact, the follow-up date, and the next actions (email, reply, call). */
export function OutreachPanel({ lead }: { lead: LeadDetail }) {
  const { t, locale } = useI18n();
  const qc = useQueryClient();
  const b = lead.business;
  const [emailing, setEmailing] = useState(false);
  const [days, setDays] = useState("3");
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["lead", b.id] });
    void qc.invalidateQueries({ queryKey: ["leads"] });
    void qc.invalidateQueries({ queryKey: ["dashboard"] });
    void qc.invalidateQueries({ queryKey: ["follow-ups"] });
  };
  const log = useMutation({
    mutationFn: (type: "replied" | "call") =>
      api(`/leads/${b.id}/outreach/log`, {
        method: "POST",
        body: { type, ...(type === "call" ? { follow_up_days: Number(days) || 0 } : {}) },
      }),
    onSuccess: () => { toast.success(t.outreach.logged); refresh(); },
    onError: (e) => toast.error(outreachError(t, e)),
  });
  const setFollowUp = useMutation({
    mutationFn: (value: string | null) =>
      api(`/leads/${b.id}`, { method: "PATCH", body: { follow_up_at: value ? new Date(`${value}T09:00:00`).toISOString() : null } }),
    onSuccess: () => { toast.success(t.common.saved); refresh(); },
    onError: (e) => toast.error(outreachError(t, e)),
  });
  const due = b.follow_up_at && new Date(b.follow_up_at) <= new Date();
  return (
    <Card>
      <CardHeader className="flex-row items-center justify-between gap-2">
        <CardTitle>{t.outreach.followUp}</CardTitle>
        {due ? <span className="rounded-full bg-sun-500/15 px-2 py-0.5 text-xs font-medium text-sun-500">{t.outreach.followUpsDue}</span> : null}
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        <p className="text-xs text-muted-foreground">
          {t.outreach.lastContacted}: {b.last_contacted_at ? formatDate(b.last_contacted_at, locale) : t.outreach.notContacted}
        </p>
        <Field label={t.outreach.followUpOn} htmlFor="fu_date">
          <div className="flex gap-2">
            <Input id="fu_date" type="date" dir="ltr" className="w-44" defaultValue={toDateInput(b.follow_up_at)} key={b.follow_up_at ?? "none"}
                   onChange={(e) => setFollowUp.mutate(e.target.value || null)} disabled={lead.suppressed} />
            {b.follow_up_at ? (
              <Button variant="ghost" size="sm" onClick={() => setFollowUp.mutate(null)}>{t.outreach.clearFollowUp}</Button>
            ) : null}
          </div>
        </Field>
        {!lead.suppressed ? (
          <>
            {/* The "follow up after" days are used by the buttons below, so they come first. */}
            <Field label={t.outreach.followUpDays} htmlFor="fu_days">
              <Input id="fu_days" type="number" min={0} max={365} dir="ltr" className="w-24" value={days} onChange={(e) => setDays(e.target.value)} />
            </Field>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" onClick={() => setEmailing(true)}><Mail /> {t.outreach.sendEmail}</Button>
              <Button size="sm" variant="outline" disabled={log.isPending} onClick={() => log.mutate("call")}><PhoneCall /> {t.outreach.called}</Button>
              <Button size="sm" variant="outline" disabled={log.isPending} onClick={() => log.mutate("replied")}><MessageSquareReply /> {t.outreach.replied}</Button>
            </div>
          </>
        ) : null}
      </CardContent>
      {emailing ? <EmailDialog lead={lead} open={emailing} onOpenChange={setEmailing} /> : null}
    </Card>
  );
}

/** One outreach event in the lead's timeline, with who it went to and the follow-up it set. */
export function ActivityLine({ type, payload, at }: { type: string; payload: Record<string, unknown>; at: string }) {
  const { t, locale, label } = useI18n();
  const to = typeof payload.to === "string" ? payload.to : null;
  const subject = typeof payload.subject === "string" ? payload.subject : null;
  const reason = typeof payload.reason === "string" ? t.outreach.reasons[payload.reason] : null;
  const failed = type === "email_failed";
  return (
    <span className={failed ? "text-destructive" : undefined}>
      {type === "replied" ? t.outreach.replied : label(type)}
      {to ? <> · <span dir="ltr">{to}</span></> : null}
      {subject ? <> · “{subject}”</> : null}
      {reason ? <> · {reason}</> : null} — {formatDate(at, locale)}
    </span>
  );
}

export const OUTREACH_TYPES = new Set(["sent_whatsapp", "sent_email", "email_failed", "replied", "call"]);

export function FollowUpBadge({ at }: { at: string }) {
  const { t, locale } = useI18n();
  return (
    <span className="inline-flex items-center gap-1 text-xs text-sun-500">
      <CalendarClock className="size-3" /> {t.outreach.dueOn.replace("{date}", formatDate(at, locale))}
    </span>
  );
}
