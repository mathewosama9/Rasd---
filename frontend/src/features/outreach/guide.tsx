"use client";

import { Check, Scale } from "lucide-react";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/primitives";
import { useI18n } from "@/i18n/provider";

import { ReadyTemplates, type TemplatePreset } from "./presets";
import { RULE_SOURCES, SourceLink, SOURCES, type SourceKey } from "./sources";

function SampleEmail({ label, subject, body }: { label: string; subject: string; body: string }) {
  return (
    <div className="min-w-0 rounded-md border bg-muted/40 p-3 text-sm">
      <p className="mb-2 text-xs font-medium text-muted-foreground">{label}</p>
      <p className="mb-2 font-medium" dir="auto">{subject}</p>
      <p className="whitespace-pre-wrap" dir="auto">{body}</p>
    </div>
  );
}

/** How to write a marketing email: cited rules, an example, a checklist and templates to start from. */
export function GuideTab({ canEdit, onUse }: { canEdit: boolean; onUse: (preset: TemplatePreset) => void }) {
  const { t } = useI18n();
  const g = t.outreachHub.guide;
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>{g.title}</CardTitle>
          <p className="text-xs text-muted-foreground">{g.hint}</p>
        </CardHeader>
        <CardContent>
          <ol className="divide-y">
            {g.rules.map((rule, i) => (
              <li key={rule.title} className="flex gap-3 py-4 first:pt-1 last:pb-0">
                <span aria-hidden className="flex size-6 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-semibold">{i + 1}</span>
                <div className="min-w-0 space-y-1">
                  <p className="text-sm font-medium">{rule.title}</p>
                  <p className="text-sm">{rule.body}</p>
                  <p className="text-xs text-muted-foreground">{rule.evidence}</p>
                  <p className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
                    <span>{g.source}</span>
                    {(RULE_SOURCES[i] ?? []).map((id) => <SourceLink key={id} id={id} />)}
                  </p>
                </div>
              </li>
            ))}
          </ol>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{g.example.title}</CardTitle>
          <p className="text-xs text-muted-foreground">{g.example.hint}</p>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-3 md:grid-cols-2">
            <SampleEmail label={g.example.before} subject={g.example.beforeSubject} body={g.example.beforeBody} />
            <SampleEmail label={g.example.after} subject={g.example.afterSubject} body={g.example.afterBody} />
          </div>
          <div>
            <p className="mb-1 text-sm font-medium">{g.example.changesTitle}</p>
            <ul className="list-disc space-y-1 ps-5 text-sm">
              {g.example.changes.map((x) => <li key={x}>{x}</li>)}
            </ul>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{g.templates.title}</CardTitle>
          <p className="text-xs text-muted-foreground">{g.templates.hint}</p>
        </CardHeader>
        <CardContent className="space-y-3">
          <ReadyTemplates canEdit={canEdit} onUse={onUse} />
          {canEdit ? null : <p className="text-xs text-muted-foreground">{g.templates.adminOnly}</p>}
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle>{g.checklist.title}</CardTitle></CardHeader>
        <CardContent>
          <ul className="space-y-2 text-sm">
            {g.checklist.items.map((x) => (
              <li key={x} className="flex gap-2"><Check aria-hidden className="mt-0.5 size-4 shrink-0 text-success" /> {x}</li>
            ))}
          </ul>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><Scale aria-hidden className="size-4" /> {g.legal.title}</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm">
          <p>{g.legal.body}</p>
          <p className="text-xs text-muted-foreground"><SourceLink id="egypt" /></p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{g.references.title}</CardTitle>
          <p className="text-xs text-muted-foreground">{g.references.limits}</p>
        </CardHeader>
        <CardContent>
          <ul className="space-y-1.5 text-xs text-muted-foreground">
            {(Object.keys(SOURCES) as SourceKey[]).map((id) => <li key={id}><SourceLink id={id} /></li>)}
          </ul>
        </CardContent>
      </Card>
    </div>
  );
}
