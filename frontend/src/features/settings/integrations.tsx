"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, KeyRound, Plus, RotateCcw, Send, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { useConfirm } from "@/components/ui/confirm";
import { Badge, Card, CardContent, Checkbox, Field, Input, Switch } from "@/components/ui/primitives";
import { ErrorState, LoadingState, Spinner } from "@/components/ui/states";
import type { Dictionary } from "@/i18n/dictionaries";
import { useI18n } from "@/i18n/provider";
import { api, ApiError } from "@/lib/api";
import { formatDate } from "@/lib/utils";
import type { WebhookDelivery, WebhookEndpoint } from "@/types/api";

export const WEBHOOK_EVENTS = ["lead.qualified", "lead.status_changed", "outreach.sent", "campaign.finished"] as const;
const KEY = ["webhooks"];

function integrationError(t: Dictionary, e: unknown): string {
  if (e instanceof ApiError && t.integrations.errors[e.code]) return t.integrations.errors[e.code];
  return e instanceof Error ? e.message : String(e);
}

function CopyField({ label, value, hint }: { label: string; value: string; hint?: string }) {
  const { t } = useI18n();
  return (
    <Field label={label} hint={hint}>
      <div className="flex gap-2">
        <Input readOnly dir="ltr" value={value} className="min-w-0 flex-1 font-mono text-xs" onFocus={(e) => e.target.select()} />
        <Button type="button" variant="outline" size="sm" aria-label={t.integrations.copy}
          onClick={() => navigator.clipboard.writeText(value).then(() => toast.success(t.common.copied))}>
          <Copy />
        </Button>
      </div>
    </Field>
  );
}

function EventPicker({ value, onChange }: { value: string[]; onChange: (v: string[]) => void }) {
  const { t } = useI18n();
  return (
    <fieldset className="space-y-2">
      <legend className="mb-1 text-sm font-medium">{t.integrations.events}</legend>
      <div className="grid gap-2 sm:grid-cols-2">
        {WEBHOOK_EVENTS.map((ev) => (
          <label key={ev} className="flex items-center gap-2 text-sm">
            <Checkbox checked={value.includes(ev)} aria-label={t.integrations.eventNames[ev]}
              onCheckedChange={(on) => onChange(on ? [...value, ev] : value.filter((x) => x !== ev))} />
            <span>{t.integrations.eventNames[ev]}</span>
            <code dir="ltr" className="hidden text-xs text-muted-foreground md:inline">{ev}</code>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

/** Settings → Integrations: the workspace's signed webhook endpoints (owners and admins only). */
export function IntegrationsTab({ canEdit }: { canEdit: boolean }) {
  const { t } = useI18n();
  const q = useQuery({ queryKey: KEY, queryFn: () => api<WebhookEndpoint[]>("/webhooks"), enabled: canEdit });
  // A secret is shown once, right after it was created or regenerated; kept only in this page's memory.
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const reveal = (e: WebhookEndpoint) => e.secret && setSecrets((s) => ({ ...s, [e.id]: e.secret as string }));
  if (!canEdit) {
    return <Card><CardContent className="p-6 text-sm text-muted-foreground">{t.integrations.adminOnly}</CardContent></Card>;
  }
  return (
    <div className="space-y-4">
      <Card>
        <CardContent className="space-y-1 p-6">
          <p className="text-sm font-semibold">{t.integrations.title}</p>
          <p className="max-w-3xl text-xs text-muted-foreground">{t.integrations.hint}</p>
        </CardContent>
      </Card>
      <AddEndpoint onCreated={reveal} />
      {q.isLoading ? <LoadingState rows={2} /> : q.error ? <ErrorState error={q.error} onRetry={() => q.refetch()} /> : null}
      {q.data?.length === 0 ? <p className="text-sm text-muted-foreground">{t.integrations.empty}</p> : null}
      {q.data?.map((e) => <EndpointCard key={e.id} endpoint={e} secret={secrets[e.id]} onSecret={reveal} />)}
    </div>
  );
}

function AddEndpoint({ onCreated }: { onCreated: (e: WebhookEndpoint) => void }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const [url, setUrl] = useState("");
  const [events, setEvents] = useState<string[]>(["lead.qualified", "lead.status_changed"]);
  const add = useMutation({
    mutationFn: () => api<WebhookEndpoint>("/webhooks", { method: "POST", body: { url: url.trim(), events } }),
    onSuccess: (e) => {
      toast.success(t.integrations.created);
      onCreated(e);
      setUrl("");
      void qc.invalidateQueries({ queryKey: KEY });
    },
    onError: (e) => toast.error(integrationError(t, e)),
  });
  return (
    <Card>
      <CardContent className="space-y-4 p-6">
        <Field label={t.integrations.url} htmlFor="wh_url" hint={t.integrations.urlHint}>
          <Input id="wh_url" dir="ltr" type="url" placeholder="https://" value={url} onChange={(e) => setUrl(e.target.value)} />
        </Field>
        <EventPicker value={events} onChange={setEvents} />
        <Button disabled={!/^https?:\/\/.+/.test(url.trim()) || events.length === 0 || add.isPending} onClick={() => add.mutate()}>
          {add.isPending ? <Spinner /> : <Plus />} {t.integrations.add}
        </Button>
      </CardContent>
    </Card>
  );
}

function statusBadge(t: Dictionary, e: WebhookEndpoint) {
  if (!e.active) {
    return <Badge tone={e.disabled_at ? "red" : "neutral"}>{e.disabled_at ? t.integrations.disabled : t.integrations.paused}</Badge>;
  }
  if (!e.last_status) return <Badge tone="blue">{t.integrations.active}</Badge>;
  return <Badge tone={e.last_status === "ok" ? "green" : "yellow"}>{t.integrations.status[e.last_status]}</Badge>;
}

function EndpointCard({ endpoint: e, secret, onSecret }: {
  endpoint: WebhookEndpoint;
  secret?: string;
  onSecret: (e: WebhookEndpoint) => void;
}) {
  const { t, locale } = useI18n();
  const confirm = useConfirm();
  const qc = useQueryClient();
  const [events, setEvents] = useState<string[]>(e.events);
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: KEY });
    void qc.invalidateQueries({ queryKey: [...KEY, e.id, "deliveries"] });
  };
  const patch = useMutation({
    mutationFn: (body: Partial<Pick<WebhookEndpoint, "active" | "events">>) =>
      api<WebhookEndpoint>(`/webhooks/${e.id}`, { method: "PATCH", body }),
    onSuccess: () => { toast.success(t.common.saved); refresh(); },
    onError: (err) => toast.error(integrationError(t, err)),
  });
  const rotate = useMutation({
    mutationFn: () => api<WebhookEndpoint>(`/webhooks/${e.id}/secret`, { method: "POST" }),
    onSuccess: (x) => onSecret(x),
    onError: (err) => toast.error(integrationError(t, err)),
  });
  const test = useMutation({
    mutationFn: () => api<WebhookDelivery>(`/webhooks/${e.id}/test`, { method: "POST" }),
    onSuccess: (d) => {
      if (d.status === "sent") toast.success(t.integrations.testSent.replace("{code}", String(d.response_code ?? "")));
      else toast.error(t.integrations.testFailed.replace("{error}", d.last_error ?? ""));
      refresh();
    },
    onError: (err) => toast.error(integrationError(t, err)),
  });
  const remove = useMutation({
    mutationFn: () => api(`/webhooks/${e.id}`, { method: "DELETE" }),
    onSuccess: refresh,
    onError: (err) => toast.error(integrationError(t, err)),
  });
  const changed = events.length > 0 && [...events].sort().join() !== [...e.events].sort().join();
  return (
    <Card>
      <CardContent className="space-y-4 p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p dir="ltr" className="min-w-0 break-all font-mono text-sm">{e.url}</p>
          <div className="flex items-center gap-3">
            {statusBadge(t, e)}
            <Switch aria-label={t.integrations.active} checked={e.active} disabled={patch.isPending}
              onCheckedChange={(v) => patch.mutate({ active: v })} />
          </div>
        </div>
        {e.last_error && e.last_status !== "ok" ? <p dir="ltr" className="text-xs text-rose-700 dark:text-rose-300">{e.last_error}</p> : null}
        {secret ? (
          <div className="space-y-1 rounded-md border border-dashed p-3">
            <CopyField label={t.integrations.secret} value={secret} hint={t.integrations.secretOnce} />
          </div>
        ) : null}
        <CopyField label={t.integrations.inbound} value={e.inbound_url} hint={t.integrations.inboundHint} />
        <EventPicker value={events} onChange={setEvents} />
        <div className="flex flex-wrap gap-2">
          {changed ? <Button size="sm" disabled={patch.isPending} onClick={() => patch.mutate({ events })}>{t.integrations.save}</Button> : null}
          <Button size="sm" variant="outline" disabled={!e.active || test.isPending} onClick={() => test.mutate()}>
            {test.isPending ? <Spinner /> : <Send />} {t.integrations.test}
          </Button>
          <Button size="sm" variant="outline" disabled={rotate.isPending}
            onClick={async () => (await confirm({ description: t.integrations.regenerateConfirm, destructive: true })) && rotate.mutate()}>
            <KeyRound /> {t.integrations.regenerate}
          </Button>
          <Button size="sm" variant="ghost" disabled={remove.isPending}
            onClick={async () => (await confirm({ description: t.integrations.removeConfirm, destructive: true })) && remove.mutate()}>
            <Trash2 /> {t.integrations.remove}
          </Button>
        </div>
        <Deliveries endpointId={e.id} active={e.active} locale={locale} />
      </CardContent>
    </Card>
  );
}

function Deliveries({ endpointId, active, locale }: { endpointId: string; active: boolean; locale: string }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: [...KEY, endpointId, "deliveries"],
    queryFn: () => api<WebhookDelivery[]>(`/webhooks/${endpointId}/deliveries`, { query: { limit: 10 } }),
  });
  const retry = useMutation({
    mutationFn: (id: string) => api(`/webhooks/${endpointId}/deliveries/${id}/retry`, { method: "POST" }),
    onSuccess: () => { toast.success(t.integrations.retried); void qc.invalidateQueries({ queryKey: [...KEY, endpointId, "deliveries"] }); },
    onError: (err) => toast.error(integrationError(t, err)),
  });
  const tone = { sent: "green", failed: "red", pending: "yellow" } as const;
  return (
    <div className="space-y-2">
      <p className="text-sm font-medium">{t.integrations.deliveries}</p>
      {q.isLoading ? <Spinner /> : !q.data?.length ? (
        <p className="text-xs text-muted-foreground">{t.integrations.noDeliveries}</p>
      ) : (
        <ul className="divide-y rounded-md border text-sm">
          {q.data.map((d) => (
            <li key={d.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2">
              <Badge tone={tone[d.status]}>{t.integrations.deliveryStatus[d.status]}</Badge>
              <span className="min-w-0 flex-1">{t.integrations.eventNames[d.event] ?? d.event}</span>
              <span className="text-xs text-muted-foreground">
                {t.integrations.code}: <span dir="ltr">{d.response_code ?? d.last_error ?? "—"}</span>
              </span>
              <span className="text-xs text-muted-foreground">{t.integrations.attempts}: {d.attempts}</span>
              <span className="text-xs text-muted-foreground">{formatDate(d.created_at, locale)}</span>
              {d.status === "failed" && d.event !== "webhook.test" && active ? (
                <Button size="sm" variant="ghost" disabled={retry.isPending} onClick={() => retry.mutate(d.id)}>
                  <RotateCcw /> {t.integrations.retry}
                </Button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
