"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Send } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Badge, Card, CardContent, Field, Input, Select } from "@/components/ui/primitives";
import { ErrorState, LoadingState, Spinner } from "@/components/ui/states";
import { outreachError, useMailbox } from "@/features/leads/outreach";
import { useMe } from "@/hooks/queries";
import { useI18n } from "@/i18n/provider";
import { api } from "@/lib/api";
import type { Mailbox } from "@/types/api";

const DEFAULT_PORT: Record<Mailbox["security"], number> = { ssl: 465, starttls: 587, none: 25 };

/** Settings → Sending mailbox: the customer's own SMTP. The password is write-only (the API never returns it). */
export function MailboxTab({ canEdit }: { canEdit: boolean }) {
  const q = useMailbox();
  if (q.isLoading) return <LoadingState rows={3} />;
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  return <MailboxForm key={JSON.stringify(q.data)} data={q.data} canEdit={canEdit} />;
}

function MailboxForm({ data, canEdit }: { data: Mailbox; canEdit: boolean }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const { data: me } = useMe();
  const [f, setF] = useState({ ...data, port: String(data.port), password: "" });
  const set = <K extends keyof typeof f>(k: K, v: (typeof f)[K]) => setF((x) => ({ ...x, [k]: v }));
  const done = () => void qc.invalidateQueries({ queryKey: ["mailbox"] });
  const save = useMutation({
    mutationFn: () =>
      api<Mailbox>("/outreach/mailbox", {
        method: "PUT",
        body: {
          host: f.host.trim(), port: Number(f.port), security: f.security, username: f.username.trim(),
          password: f.password, from_name: f.from_name.trim(), from_email: f.from_email.trim(),
        },
      }),
    onSuccess: () => { toast.success(t.common.saved); done(); },
    onError: (e) => toast.error(outreachError(t, e)),
  });
  const test = useMutation({
    mutationFn: () => api("/outreach/mailbox/test", { method: "POST" }),
    onSuccess: () => toast.success(t.outreach.testSent.replace("{email}", me?.user.email ?? "")),
    onError: (e) => toast.error(outreachError(t, e)),
  });
  const remove = useMutation({
    mutationFn: () => api("/outreach/mailbox", { method: "DELETE" }),
    onSuccess: done,
    onError: (e) => toast.error(outreachError(t, e)),
  });
  const valid = f.host.trim().length > 2 && /^\d+$/.test(f.port) && /.+@.+\..+/.test(f.from_email.trim()) &&
    (data.password_set || !f.username.trim() || f.password.length > 0);
  return (
    <Card>
      <CardContent className="space-y-5 p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-2xl space-y-1">
            <p className="text-sm font-semibold">{t.outreach.mailboxTitle}</p>
            <p className="text-xs text-muted-foreground">{t.outreach.mailboxHint}</p>
          </div>
          <Badge tone={data.connected ? "green" : "neutral"}>
            {data.connected ? <CheckCircle2 className="size-3" /> : null} {data.connected ? t.outreach.connected : t.outreach.notConnected}
          </Badge>
        </div>
        {!canEdit ? <p className="text-xs text-muted-foreground">{t.outreach.adminOnly}</p> : null}
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label={t.outreach.host} htmlFor="mb_host" className="sm:col-span-2">
            <Input id="mb_host" dir="ltr" placeholder="smtp.gmail.com" disabled={!canEdit} value={f.host} onChange={(e) => set("host", e.target.value)} />
          </Field>
          <Field label={t.outreach.security} htmlFor="mb_sec">
            <Select id="mb_sec" disabled={!canEdit} value={f.security}
                    onChange={(e) => { const v = e.target.value as Mailbox["security"]; setF((x) => ({ ...x, security: v, port: String(DEFAULT_PORT[v]) })); }}>
              {(["starttls", "ssl", "none"] as const).map((k) => <option key={k} value={k}>{t.outreach.securityOptions[k]}</option>)}
            </Select>
          </Field>
          <Field label={t.outreach.port} htmlFor="mb_port" hint={t.outreach.portHint}>
            <Input id="mb_port" dir="ltr" inputMode="numeric" disabled={!canEdit} value={f.port} onChange={(e) => set("port", e.target.value)} />
          </Field>
          <Field label={t.outreach.username} htmlFor="mb_user">
            <Input id="mb_user" dir="ltr" autoComplete="off" disabled={!canEdit} value={f.username} onChange={(e) => set("username", e.target.value)} />
          </Field>
          <Field label={t.outreach.password} htmlFor="mb_pass" hint={data.password_set ? t.outreach.passwordKeep : undefined}>
            <Input id="mb_pass" type="password" dir="ltr" autoComplete="new-password" disabled={!canEdit}
                   placeholder={data.password_set ? "••••••••" : ""} value={f.password} onChange={(e) => set("password", e.target.value)} />
          </Field>
          <Field label={t.outreach.fromName} htmlFor="mb_name">
            <Input id="mb_name" disabled={!canEdit} value={f.from_name} onChange={(e) => set("from_name", e.target.value)} />
          </Field>
          <Field label={t.outreach.fromEmail} htmlFor="mb_from" className="sm:col-span-2">
            <Input id="mb_from" type="email" dir="ltr" disabled={!canEdit} value={f.from_email} onChange={(e) => set("from_email", e.target.value)} />
          </Field>
        </div>
        {canEdit ? (
          <div className="flex flex-wrap gap-2">
            <Button disabled={!valid || save.isPending} onClick={() => save.mutate()}>
              {save.isPending ? <Spinner /> : null} {t.common.save}
            </Button>
            {data.connected ? (
              <>
                <Button variant="outline" disabled={test.isPending} onClick={() => test.mutate()}>
                  {test.isPending ? <Spinner /> : <Send />} {t.outreach.sendTest}
                </Button>
                <Button variant="ghost" disabled={remove.isPending} onClick={() => remove.mutate()}>{t.outreach.disconnect}</Button>
              </>
            ) : null}
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
