"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, ExternalLink, Send } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Badge, Card, CardContent, Field, Input, Select } from "@/components/ui/primitives";
import { ErrorState, LoadingState, Spinner } from "@/components/ui/states";
import { outreachError, useMailbox } from "@/features/leads/outreach";
import { useMe } from "@/hooks/queries";
import { useI18n } from "@/i18n/provider";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { Mailbox } from "@/types/api";

const DEFAULT_PORT: Record<Mailbox["security"], number> = { ssl: 465, starttls: 587, none: 25 };

/** Ready-made settings for the common providers: the customer only types their address and an app password. */
export const MAILBOX_PRESETS = [
  { key: "gmail", host: "smtp.gmail.com", port: 587, security: "starttls", link: "https://myaccount.google.com/apppasswords" },
  { key: "workspace", host: "smtp.gmail.com", port: 587, security: "starttls", link: "https://myaccount.google.com/apppasswords" },
  { key: "outlook", host: "smtp.office365.com", port: 587, security: "starttls", link: "https://account.microsoft.com/security" },
  { key: "zoho", host: "smtp.zoho.com", port: 465, security: "ssl", link: "https://accounts.zoho.com/home#security/app_password" },
  { key: "hostinger", host: "smtp.hostinger.com", port: 465, security: "ssl", link: null },
  { key: "other", host: "", port: 587, security: "starttls", link: null },
] as const satisfies readonly { key: string; host: string; port: number; security: Mailbox["security"]; link: string | null }[];

type PresetKey = (typeof MAILBOX_PRESETS)[number]["key"];

function presetOf(host: string): PresetKey | null {
  if (!host) return null;
  return MAILBOX_PRESETS.find((p) => p.host && p.host === host.trim().toLowerCase())?.key ?? "other";
}

/** The customer's own SMTP mailbox. The password is write-only (the API never returns it). */
export function MailboxTab({ canEdit }: { canEdit: boolean }) {
  const q = useMailbox();
  if (q.isLoading) return <LoadingState rows={3} />;
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const { sent_today, daily_limit, hours, ...settings } = q.data;
  return (
    <div className="space-y-4">
      {/* Keyed by the settings alone: an email sent meanwhile or a change of hours must not clear what is being typed. */}
      <MailboxForm key={JSON.stringify(settings)} data={q.data} canEdit={canEdit} />
      <SendingHours hours={hours} sentToday={sent_today} limit={daily_limit} canEdit={canEdit} />
    </div>
  );
}

/** When the emails in the queue may leave, and how fast. */
function SendingHours({ hours, sentToday, limit, canEdit }: { hours: Mailbox["hours"]; sentToday: number; limit: number; canEdit: boolean }) {
  const { t } = useI18n();
  const s = t.mailboxSetup;
  const qc = useQueryClient();
  const save = useMutation({
    mutationFn: (value: Mailbox["hours"]) => api<Mailbox>("/outreach/hours", { method: "PUT", body: { hours: value } }),
    onSuccess: (box) => {
      qc.setQueryData(["mailbox"], box);
      void qc.invalidateQueries({ queryKey: ["drafts"] }); // the expected times
      toast.success(t.common.saved);
    },
    onError: (e) => toast.error(outreachError(t, e)),
  });
  return (
    <Card>
      <CardContent className="space-y-4 p-6">
        <div className="max-w-2xl space-y-1">
          <p className="text-sm font-semibold">{s.hoursTitle}</p>
          <p className="text-xs text-muted-foreground">{s.hoursHint}</p>
        </div>
        <div role="radiogroup" aria-label={s.hoursTitle} className="grid gap-2 sm:grid-cols-2">
          {(["business", "any"] as const).map((k) => (
            <button key={k} type="button" role="radio" aria-checked={hours === k} disabled={!canEdit || save.isPending}
                    onClick={() => { if (hours !== k) save.mutate(k); }}
                    className={cn("rounded-md border p-3 text-start transition-colors hover:bg-muted disabled:opacity-60",
                      hours === k && "border-primary bg-primary/5")}>
              <span className="block text-sm font-medium">{s.hours[k]}</span>
              <span className="mt-1 block text-xs text-muted-foreground">{s.hoursNote[k]}</span>
            </button>
          ))}
        </div>
        <p className="text-xs text-muted-foreground">{s.today.replace("{n}", String(sentToday)).replace("{max}", String(limit))}</p>
      </CardContent>
    </Card>
  );
}

function Step({ n, title, done, children }: { n: number; title: string; done?: boolean; children: React.ReactNode }) {
  return (
    <li className="flex gap-3">
      <span className={cn("flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-bold",
        done ? "bg-success text-white" : "bg-muted text-foreground")}>
        {done ? <CheckCircle2 className="size-3.5" /> : n}
      </span>
      <div className="min-w-0 flex-1 space-y-3">
        <p className="text-sm font-semibold">{title}</p>
        {children}
      </div>
    </li>
  );
}

function MailboxForm({ data, canEdit }: { data: Mailbox; canEdit: boolean }) {
  const { t } = useI18n();
  const s = t.mailboxSetup;
  const qc = useQueryClient();
  const { data: me } = useMe();
  const [f, setF] = useState({ ...data, port: String(data.port), password: "" });
  const [preset, setPreset] = useState<PresetKey | null>(presetOf(data.host));
  const set = <K extends keyof typeof f>(k: K, v: (typeof f)[K]) => setF((x) => ({ ...x, [k]: v }));
  const done = () => void qc.invalidateQueries({ queryKey: ["mailbox"] });
  const choose = (key: PresetKey) => {
    const p = MAILBOX_PRESETS.find((x) => x.key === key)!;
    setPreset(key);
    if (key !== "other") setF((x) => ({ ...x, host: p.host, port: String(p.port), security: p.security }));
  };
  const save = useMutation({
    mutationFn: () =>
      api<Mailbox>("/outreach/mailbox", {
        method: "PUT",
        body: {
          host: f.host.trim(), port: Number(f.port), security: f.security,
          // The common providers log in with the address itself.
          username: (f.username.trim() || (preset && preset !== "other" ? f.from_email.trim() : "")),
          password: f.password, from_name: f.from_name.trim(), from_email: f.from_email.trim(),
        },
      }),
    onSuccess: () => { toast.success(s.savedTestNext); done(); },
    onError: (e) => toast.error(outreachError(t, e)),
  });
  const test = useMutation({
    mutationFn: () => api("/outreach/mailbox/test", { method: "POST" }),
    onSuccess: () => { toast.success(t.outreach.testSent.replace("{email}", me?.user.email ?? "")); done(); },
    onError: (e) => toast.error(outreachError(t, e)),
  });
  const remove = useMutation({
    mutationFn: () => api("/outreach/mailbox", { method: "DELETE" }),
    onSuccess: done,
    onError: (e) => toast.error(outreachError(t, e)),
  });
  const chosen = MAILBOX_PRESETS.find((p) => p.key === preset);
  const advanced = preset === "other";
  const valid = f.host.trim().length > 2 && /^\d+$/.test(f.port) && /.+@.+\..+/.test(f.from_email.trim()) &&
    (data.password_set || f.password.length > 0 || (advanced && !f.username.trim()));
  const status = data.paused ? (
    <Badge tone="red"><AlertTriangle className="size-3" /> {s.paused}</Badge>
  ) : data.verified ? (
    <Badge tone="green"><CheckCircle2 className="size-3" /> {s.verified}</Badge>
  ) : data.connected ? (
    <Badge tone="yellow">{s.notTested}</Badge>
  ) : (
    <Badge tone="neutral">{t.outreach.notConnected}</Badge>
  );

  return (
    <Card>
      <CardContent className="space-y-6 p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-2xl space-y-1">
            <p className="text-sm font-semibold">{t.outreach.mailboxTitle}</p>
            <p className="text-xs text-muted-foreground">{t.outreach.mailboxHint}</p>
          </div>
          <div className="flex flex-col items-end gap-1">
            {status}
            {data.connected ? (
              <span className="text-[11px] text-muted-foreground">
                {s.usage.replace("{n}", String(data.sent_today)).replace("{max}", String(data.daily_limit))}
              </span>
            ) : null}
          </div>
        </div>
        {data.paused ? <p className="rounded-md bg-destructive/10 p-3 text-xs text-destructive">{s.pausedHint}</p> : null}
        {!canEdit ? <p className="text-xs text-muted-foreground">{t.outreach.adminOnly}</p> : null}

        <ol className="space-y-6">
          <Step n={1} title={s.step1} done={!!preset}>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {MAILBOX_PRESETS.map((p) => (
                <button key={p.key} type="button" disabled={!canEdit} onClick={() => choose(p.key)}
                        className={cn("rounded-md border px-3 py-2 text-start text-sm transition-colors hover:bg-muted disabled:opacity-60",
                          preset === p.key && "border-primary bg-primary/5 font-medium")}>
                  {s.presets[p.key]}
                </button>
              ))}
            </div>
          </Step>

          {preset ? (
            <Step n={2} title={s.step2} done={data.connected}>
              {chosen && chosen.key !== "other" ? (
                <div className="space-y-2 rounded-md bg-muted/50 p-3 text-xs">
                  <p className="font-medium">{s.howTo}</p>
                  <ol className="list-decimal space-y-1 ps-5">
                    {s.instructions[chosen.key].map((line, i) => <li key={i}>{line}</li>)}
                  </ol>
                  {chosen.link ? (
                    <a href={chosen.link} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-primary hover:underline">
                      {s.openProviderPage} <ExternalLink className="size-3" />
                    </a>
                  ) : null}
                </div>
              ) : null}
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label={t.outreach.fromEmail} htmlFor="mb_from">
                  <Input id="mb_from" type="email" dir="ltr" disabled={!canEdit} value={f.from_email} onChange={(e) => set("from_email", e.target.value)} />
                </Field>
                <Field label={t.outreach.fromName} htmlFor="mb_name">
                  <Input id="mb_name" disabled={!canEdit} value={f.from_name} onChange={(e) => set("from_name", e.target.value)} />
                </Field>
                <Field label={advanced ? t.outreach.password : s.appPassword} htmlFor="mb_pass"
                       hint={data.password_set ? t.outreach.passwordKeep : undefined} className="sm:col-span-2">
                  <Input id="mb_pass" type="password" dir="ltr" autoComplete="new-password" disabled={!canEdit}
                         placeholder={data.password_set ? "••••••••" : ""} value={f.password} onChange={(e) => set("password", e.target.value)} />
                </Field>
              </div>
              <details open={advanced} className="rounded-md border p-3 text-sm">
                <summary className="cursor-pointer text-xs font-medium text-muted-foreground">{s.advanced}</summary>
                <div className="mt-3 grid gap-4 sm:grid-cols-3">
                  <Field label={t.outreach.host} htmlFor="mb_host" className="sm:col-span-2">
                    <Input id="mb_host" dir="ltr" placeholder="smtp.example.com" disabled={!canEdit} value={f.host} onChange={(e) => set("host", e.target.value)} />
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
                  <Field label={t.outreach.username} htmlFor="mb_user" hint={s.usernameHint} className="sm:col-span-2">
                    <Input id="mb_user" dir="ltr" autoComplete="off" disabled={!canEdit} value={f.username} onChange={(e) => set("username", e.target.value)} />
                  </Field>
                </div>
              </details>
              {canEdit ? (
                <div className="flex flex-wrap gap-2">
                  <Button disabled={!valid || save.isPending} onClick={() => save.mutate()}>
                    {save.isPending ? <Spinner /> : null} {t.common.save}
                  </Button>
                  {data.connected ? (
                    <Button variant="ghost" disabled={remove.isPending} onClick={() => remove.mutate()}>{t.outreach.disconnect}</Button>
                  ) : null}
                </div>
              ) : null}
            </Step>
          ) : null}

          {data.connected ? (
            <Step n={3} title={s.step3} done={data.verified && !data.paused}>
              <p className="text-xs text-muted-foreground">{s.step3Hint.replace("{email}", me?.user.email ?? "")}</p>
              {canEdit ? (
                <Button variant={data.verified ? "outline" : "default"} disabled={test.isPending} onClick={() => test.mutate()}>
                  {test.isPending ? <Spinner /> : <Send />} {t.outreach.sendTest}
                </Button>
              ) : null}
            </Step>
          ) : null}
        </ol>
      </CardContent>
    </Card>
  );
}
