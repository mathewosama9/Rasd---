"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, BookOpen, Plus, Sparkles, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { PageHeader } from "@/components/layout/app-shell";
import { Button } from "@/components/ui/button";
import { useConfirm } from "@/components/ui/confirm";
import { Card, CardContent, CardHeader, CardTitle, Field, Input, Select, Tabs, TabsContent, TabsList, TabsTrigger, Textarea } from "@/components/ui/primitives";
import { ErrorState, LoadingState, Spinner } from "@/components/ui/states";
import { MailboxTab } from "@/features/settings/mailbox";
import { useLeads, useMe } from "@/hooks/queries";
import { useUrlParam } from "@/hooks/use-url-param";
import { useI18n } from "@/i18n/provider";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { LeadRow, OutreachTemplate, WritingStyle } from "@/types/api";

import { GuideTab } from "./guide";
import { hubError, OUTREACH, useTemplates, useWritingStyle } from "./hooks";
import { ReadyTemplates, RecommendedStyle, type TemplatePreset } from "./presets";

const TABS = ["mailbox", "style", "templates", "guide"] as const;
type Tab = (typeof TABS)[number];
export const VARIABLES = ["company_name", "decision_maker_name", "decision_maker_role", "city", "service", "sender_name", "website"] as const;

function useIsAdmin() {
  const { data: me } = useMe();
  return me?.role === "admin" || me?.role === "owner";
}

function GuideLink({ onOpen }: { onOpen: () => void }) {
  const { t } = useI18n();
  return <Button size="sm" variant="ghost" onClick={onOpen}><BookOpen /> {t.outreachHub.guide.open}</Button>;
}

// ---------------------------------------------------------------- writing style

function StyleTab({ onGuide }: { onGuide: () => void }) {
  const q = useWritingStyle();
  if (q.isLoading) return <LoadingState rows={4} />;
  if (q.error || !q.data) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  return <StyleForm key={JSON.stringify(q.data)} data={q.data} onGuide={onGuide} />;
}

function StyleForm({ data, onGuide }: { data: WritingStyle; onGuide: () => void }) {
  const { t, label } = useI18n();
  const s = t.outreachHub.style;
  const qc = useQueryClient();
  const canEdit = useIsAdmin();
  const templates = useTemplates();
  const confirm = useConfirm();
  const [f, setF] = useState({
    instructions: data.instructions, signature: data.signature, tone: data.tone, length: data.length,
    default_template_id: data.default_template_id ?? "",
    samples: data.samples.length ? data.samples : [],
  });
  const set = <K extends keyof typeof f>(k: K, v: (typeof f)[K]) => setF((x) => ({ ...x, [k]: v }));
  const setSample = (i: number, k: "subject" | "body", v: string) =>
    setF((x) => ({ ...x, samples: x.samples.map((smp, j) => (j === i ? { ...smp, [k]: v } : smp)) }));
  const done = (saved: WritingStyle) => { qc.setQueryData(["writing-style"], saved); void qc.invalidateQueries({ queryKey: ["dashboard"] }); };
  const applyRecommended = async (instructions: string) => {
    const mine = f.instructions.trim();
    if (mine && mine !== instructions && !(await confirm(t.outreachHub.guide.style.replaceConfirm))) return;
    setF((x) => ({ ...x, instructions, length: "short" }));
    toast.success(t.outreachHub.guide.style.filled);
  };
  const save = useMutation({
    mutationFn: () => api<WritingStyle>("/outreach/style", {
      method: "PUT",
      body: { ...f, default_template_id: f.default_template_id || null, samples: f.samples.filter((x) => x.body.trim()) },
    }),
    onSuccess: (saved) => { toast.success(t.common.saved); done(saved); },
    onError: (e) => toast.error(hubError(t, e)),
  });
  const forget = useMutation({
    mutationFn: (i: number) => api<WritingStyle>(`/outreach/style/examples/${i}`, { method: "DELETE" }),
    onSuccess: done,
    onError: (e) => toast.error(hubError(t, e)),
  });

  return (
    <div className="space-y-4">
      {canEdit ? <RecommendedStyle onUse={applyRecommended} /> : null}
      <Card>
        <CardHeader className="flex-row flex-wrap items-start justify-between gap-2">
          <div>
            <CardTitle>{s.title}</CardTitle>
            <p className="text-xs text-muted-foreground">{s.hint}</p>
          </div>
          <GuideLink onOpen={onGuide} />
        </CardHeader>
        <CardContent className="space-y-4">
          <Field label={s.instructions} htmlFor="st_ins">
            <Textarea id="st_ins" rows={4} maxLength={2000} disabled={!canEdit} placeholder={s.instructionsPlaceholder}
                      value={f.instructions} onChange={(e) => set("instructions", e.target.value)} />
          </Field>
          <div className="grid gap-4 sm:grid-cols-3">
            <Field label={s.tone} htmlFor="st_tone">
              <Select id="st_tone" disabled={!canEdit} value={f.tone} onChange={(e) => set("tone", e.target.value)}>
                {["professional", "friendly", "concise", "consultative"].map((x) => <option key={x} value={x}>{label(x)}</option>)}
              </Select>
            </Field>
            <Field label={s.length} htmlFor="st_len">
              <Select id="st_len" disabled={!canEdit} value={f.length} onChange={(e) => set("length", e.target.value)}>
                {["short", "medium", "long"].map((x) => <option key={x} value={x}>{label(x)}</option>)}
              </Select>
            </Field>
            <Field label={s.defaultTemplate} htmlFor="st_tpl">
              <Select id="st_tpl" disabled={!canEdit} value={f.default_template_id} onChange={(e) => set("default_template_id", e.target.value)}>
                <option value="">{s.none}</option>
                {(templates.data ?? []).map((tp) => <option key={tp.id} value={tp.id}>{tp.name}</option>)}
              </Select>
            </Field>
          </div>
          <Field label={s.signature} htmlFor="st_sig">
            <Textarea id="st_sig" rows={3} maxLength={500} disabled={!canEdit} placeholder={s.signaturePlaceholder}
                      value={f.signature} onChange={(e) => set("signature", e.target.value)} />
          </Field>

          <div className="space-y-3">
            <div>
              <p className="text-sm font-medium">{s.samples}</p>
              <p className="text-xs text-muted-foreground">{s.samplesHint}</p>
            </div>
            {f.samples.map((smp, i) => (
              <div key={i} className="space-y-2 rounded-md border p-3">
                <Input aria-label={s.sampleSubject} placeholder={s.sampleSubject} maxLength={300} disabled={!canEdit}
                       value={smp.subject} onChange={(e) => setSample(i, "subject", e.target.value)} />
                <Textarea aria-label={s.sampleBody} placeholder={s.sampleBody} rows={6} maxLength={5000} disabled={!canEdit}
                          value={smp.body} onChange={(e) => setSample(i, "body", e.target.value)} />
                {canEdit ? (
                  <Button size="sm" variant="ghost" onClick={() => set("samples", f.samples.filter((_, j) => j !== i))}>
                    <Trash2 /> {s.remove}
                  </Button>
                ) : null}
              </div>
            ))}
            {canEdit && f.samples.length < 3 ? (
              <Button size="sm" variant="outline" onClick={() => set("samples", [...f.samples, { subject: "", body: "" }])}>
                <Plus /> {s.addSample}
              </Button>
            ) : null}
          </div>
          {canEdit ? (
            <Button disabled={save.isPending} onClick={() => save.mutate()}>{save.isPending ? <Spinner /> : null} {t.common.save}</Button>
          ) : <p className="text-xs text-muted-foreground">{t.outreach.adminOnly}</p>}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{s.learned}</CardTitle>
          <p className="text-xs text-muted-foreground">{s.learnedHint}</p>
        </CardHeader>
        <CardContent className="space-y-2">
          {data.examples.length === 0 ? <p className="text-sm text-muted-foreground">{s.learnedEmpty}</p> : null}
          {data.examples.map((ex, i) => (
            <details key={i} className="rounded-md border p-3 text-sm">
              <summary className="flex cursor-pointer items-center justify-between gap-2">
                <span className="truncate">{ex.subject || ex.business}</span>
                {canEdit ? (
                  <Button size="sm" variant="ghost" disabled={forget.isPending} onClick={(e) => { e.preventDefault(); forget.mutate(i); }}>
                    {s.forget}
                  </Button>
                ) : null}
              </summary>
              <p className="mt-2 whitespace-pre-wrap text-muted-foreground">{ex.body}</p>
            </details>
          ))}
        </CardContent>
      </Card>

      <PreviewCard />
    </div>
  );
}

function PreviewCard() {
  const { t } = useI18n();
  const s = t.outreachHub.style;
  const leads = useLeads({ page_size: 20, sort: "score", order: "desc" });
  const [leadId, setLeadId] = useState("");
  const run = useMutation({
    mutationFn: () => api<{ email_subject: string; email_body: string }>("/outreach/style/preview", { method: "POST", body: { lead_id: leadId } }),
    onError: (e) => toast.error(hubError(t, e)),
  });
  const rows: LeadRow[] = leads.data?.items ?? [];
  if (!rows.length) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle>{s.preview}</CardTitle>
        <p className="text-xs text-muted-foreground">{s.previewNote}</p>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap gap-2">
          <Select aria-label={s.previewPick} className="w-72" value={leadId} onChange={(e) => setLeadId(e.target.value)}>
            <option value="">{s.previewPick}</option>
            {rows.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          </Select>
          <Button variant="outline" disabled={!leadId || run.isPending} onClick={() => run.mutate()}>
            {run.isPending ? <Spinner /> : <Sparkles />} {s.previewRun}
          </Button>
        </div>
        {run.data ? (
          <div className="rounded-md border bg-muted/40 p-3 text-sm" dir="auto">
            <p className="mb-2 font-medium">{run.data.email_subject}</p>
            <p className="whitespace-pre-wrap">{run.data.email_body}</p>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

// ---------------------------------------------------------------- templates

/** `initial` is a saved template being changed; `preset` is starting text for a new one. */
function TemplateEditor({ initial, preset, onDone }: { initial?: OutreachTemplate; preset?: TemplatePreset | null; onDone: () => void }) {
  const { t } = useI18n();
  const tp = t.outreachHub.templates;
  const qc = useQueryClient();
  const [f, setF] = useState({
    name: initial?.name ?? preset?.name ?? "", mode: initial?.mode ?? "guided",
    subject: initial?.subject ?? preset?.subject ?? "", body: initial?.body ?? preset?.body ?? "",
  });
  const bodyRef = useRef<HTMLTextAreaElement>(null);
  const insert = (v: string) => {
    const el = bodyRef.current;
    const token = `{{${v}}}`;
    if (!el) return setF((x) => ({ ...x, body: x.body + token }));
    const start = el.selectionStart ?? f.body.length;
    const end = el.selectionEnd ?? start;
    setF((x) => ({ ...x, body: x.body.slice(0, start) + token + x.body.slice(end) }));
    requestAnimationFrame(() => { el.focus(); el.setSelectionRange(start + token.length, start + token.length); });
  };
  const save = useMutation({
    mutationFn: () => api<OutreachTemplate>(initial ? `/outreach/templates/${initial.id}` : "/outreach/templates", {
      method: initial ? "PUT" : "POST", body: f,
    }),
    onSuccess: () => { toast.success(t.common.saved); void qc.invalidateQueries({ queryKey: ["outreach-templates"] }); onDone(); },
    onError: (e) => toast.error(hubError(t, e)),
  });
  const valid = f.name.trim() && f.subject.trim() && f.body.trim();
  return (
    <div className="space-y-3 rounded-md border p-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label={tp.name} htmlFor="tp_name">
          <Input id="tp_name" maxLength={120} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
        </Field>
        <Field label={tp.mode} htmlFor="tp_mode" hint={f.mode === "fixed" ? tp.fixedHint : tp.guidedHint}>
          <Select id="tp_mode" value={f.mode} onChange={(e) => setF({ ...f, mode: e.target.value as "fixed" | "guided" })}>
            <option value="guided">{tp.guided}</option>
            <option value="fixed">{tp.fixed}</option>
          </Select>
        </Field>
      </div>
      <Field label={tp.subject} htmlFor="tp_sub">
        <Input id="tp_sub" maxLength={300} dir="auto" value={f.subject} onChange={(e) => setF({ ...f, subject: e.target.value })} />
      </Field>
      <div className="flex flex-wrap items-center gap-1.5 text-xs">
        <span className="text-muted-foreground">{tp.insert}</span>
        {VARIABLES.map((v) => (
          <button key={v} type="button" onClick={() => insert(v)} className="rounded-full border px-2 py-0.5 hover:bg-muted">{tp.vars[v]}</button>
        ))}
      </div>
      <Field label={tp.body} htmlFor="tp_body" hint={tp.missingHint}>
        <Textarea id="tp_body" ref={bodyRef} rows={9} dir="auto" maxLength={10000} value={f.body} onChange={(e) => setF({ ...f, body: e.target.value })} />
      </Field>
      <div className="flex gap-2">
        <Button disabled={!valid || save.isPending} onClick={() => save.mutate()}>{save.isPending ? <Spinner /> : null} {t.common.save}</Button>
        <Button variant="ghost" onClick={onDone}>{t.common.cancel}</Button>
      </div>
    </div>
  );
}

function TemplatesTab({ preset, setPreset, onGuide }: { preset: TemplatePreset | null; setPreset: (p: TemplatePreset | null) => void; onGuide: () => void }) {
  const { t } = useI18n();
  const tp = t.outreachHub.templates;
  const qc = useQueryClient();
  const confirm = useConfirm();
  const canEdit = useIsAdmin();
  const q = useTemplates();
  const [editing, setEditing] = useState<string | "new" | null>(preset ? "new" : null);
  const remove = useMutation({
    mutationFn: (id: string) => api(`/outreach/templates/${id}`, { method: "DELETE" }),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["outreach-templates"] }); void qc.invalidateQueries({ queryKey: ["writing-style"] }); },
    onError: (e) => toast.error(hubError(t, e)),
  });
  const ready = t.outreachHub.guide.templates;
  const names = new Set((q.data ?? []).map((x) => x.name));
  const missing = ready.items.filter((x) => !names.has(x.name));
  const addAll = useMutation({
    mutationFn: async () => {
      for (const { name, subject, body } of missing) {
        await api<OutreachTemplate>("/outreach/templates", { method: "POST", body: { name, mode: "guided", subject, body } });
      }
    },
    onSuccess: () => toast.success(ready.added),
    onError: (e) => toast.error(hubError(t, e)),
    onSettled: () => qc.invalidateQueries({ queryKey: ["outreach-templates"] }),
  });
  const close = () => { setEditing(null); setPreset(null); };
  if (q.isLoading) return <LoadingState rows={3} />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const rows = q.data ?? [];
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex-row flex-wrap items-start justify-between gap-2">
          <div>
            <CardTitle>{tp.title}</CardTitle>
            <p className="text-xs text-muted-foreground">{tp.hint}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <GuideLink onOpen={onGuide} />
            {canEdit && editing === null ? <Button size="sm" onClick={() => setEditing("new")}><Plus /> {tp.add}</Button> : null}
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          {editing === "new" ? <TemplateEditor preset={preset} onDone={close} /> : null}
          {rows.length === 0 && editing === null ? <p className="text-sm text-muted-foreground">{tp.empty}</p> : null}
          {rows.map((row) =>
            editing === row.id ? (
              <TemplateEditor key={row.id} initial={row} onDone={() => setEditing(null)} />
            ) : (
              <div key={row.id} className="flex flex-wrap items-start justify-between gap-2 rounded-md border p-3">
                <div className="min-w-0">
                  <p className="font-medium">{row.name} <span className="text-xs text-muted-foreground">· {row.mode === "fixed" ? tp.fixed : tp.guided}</span></p>
                  <p className="truncate text-xs text-muted-foreground" dir="auto">{row.subject}</p>
                </div>
                {canEdit ? (
                  <div className="flex gap-1">
                    <Button size="sm" variant="outline" onClick={() => setEditing(row.id)}>{t.outreachHub.templates.editAction}</Button>
                    <Button size="sm" variant="ghost" disabled={remove.isPending}
                            onClick={async () => { if (await confirm(tp.deleteConfirm.replace("{name}", row.name))) remove.mutate(row.id); }}>
                      <Trash2 />
                    </Button>
                  </div>
                ) : null}
              </div>
            ),
          )}
        </CardContent>
      </Card>
      {editing === null && missing.length ? (
        <Card>
          <CardHeader className="flex-row flex-wrap items-start justify-between gap-2">
            <div>
              <CardTitle>{ready.title}</CardTitle>
              <p className="text-xs text-muted-foreground">{ready.hint}</p>
            </div>
            {canEdit ? (
              <Button size="sm" disabled={addAll.isPending} onClick={() => addAll.mutate()}>
                {addAll.isPending ? <Spinner /> : <Plus />} {ready.addAll.replace("{n}", String(missing.length))}
              </Button>
            ) : null}
          </CardHeader>
          <CardContent className="space-y-3">
            <ReadyTemplates canEdit={canEdit} skip={names} onUse={(x) => { setPreset(x); setEditing("new"); }} />
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------- the page

export function OutreachSettingsPage() {
  const { t, locale } = useI18n();
  const h = t.outreachHub;
  const isAdmin = useIsAdmin();
  const [tab, setTab] = useUrlParam<Tab>("tab", TABS, "mailbox");
  const [preset, setPreset] = useState<TemplatePreset | null>(null);
  const openGuide = () => setTab("guide");
  return (
    <div>
      <PageHeader
        title={h.settings.title}
        back={[{ href: OUTREACH, label: h.title }]}
        actions={<Button asChild variant="outline" size="sm"><Link href={OUTREACH}>{h.title} <ArrowRight className="rtl:rotate-180" /></Link></Button>}
      />
      <Tabs value={tab} onValueChange={(v) => setTab(v as Tab)} dir={locale === "ar" ? "rtl" : "ltr"}>
        <TabsList>
          {TABS.map((k) => <TabsTrigger key={k} value={k} className={cn()}>{h.settings[k]}</TabsTrigger>)}
        </TabsList>
        <TabsContent value="mailbox"><MailboxTab canEdit={isAdmin} /></TabsContent>
        <TabsContent value="style"><StyleTab onGuide={openGuide} /></TabsContent>
        <TabsContent value="templates"><TemplatesTab preset={preset} setPreset={setPreset} onGuide={openGuide} /></TabsContent>
        <TabsContent value="guide"><GuideTab canEdit={isAdmin} onUse={(p) => { setPreset(p); setTab("templates"); }} /></TabsContent>
      </Tabs>
    </div>
  );
}
