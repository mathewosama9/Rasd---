"use client";

import { FileText, Wand2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/primitives";
import { useI18n } from "@/i18n/provider";

import { SourceLink, type SourceKey, STYLE_SOURCES, TEMPLATE_SOURCES } from "./sources";

export type TemplatePreset = { name: string; subject: string; body: string };

function Sources({ ids }: { ids: readonly SourceKey[] }) {
  const { t } = useI18n();
  return (
    <span className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
      <span>{t.outreachHub.guide.source}</span>
      {ids.map((id) => <SourceLink key={id} id={id} />)}
    </span>
  );
}

/** The guide's templates. `skip` leaves out the names the workspace already has. */
export function ReadyTemplates({ canEdit, onUse, skip }: { canEdit: boolean; onUse: (preset: TemplatePreset) => void; skip?: ReadonlySet<string> }) {
  const { t } = useI18n();
  const r = t.outreachHub.guide.templates;
  return r.items.map((item, i) => skip?.has(item.name) ? null : (
    <details key={item.name} className="rounded-md border p-3 text-sm">
      <summary className="cursor-pointer">
        <span className="font-medium">{item.name}</span>
        <span className="block text-xs text-muted-foreground">{item.basis}</span>
      </summary>
      <p className="mb-2 mt-3 font-medium" dir="auto">{item.subject}</p>
      <p className="mb-3 whitespace-pre-wrap break-words text-muted-foreground" dir="auto">{item.body}</p>
      <Sources ids={TEMPLATE_SOURCES[i] ?? []} />
      {canEdit ? (
        <Button size="sm" variant="outline" className="mt-3"
                onClick={() => onUse({ name: item.name, subject: item.subject, body: item.body })}>
          <FileText /> {r.use.replace("{name}", item.name)}
        </Button>
      ) : null}
    </details>
  ));
}

/** A writing style made of the guide's rules. Using it only fills in the form; the customer saves it. */
export function RecommendedStyle({ onUse }: { onUse: (instructions: string) => void }) {
  const { t } = useI18n();
  const s = t.outreachHub.guide.style;
  return (
    <Card>
      <CardHeader>
        <CardTitle>{s.title}</CardTitle>
        <p className="text-xs text-muted-foreground">{s.hint}</p>
      </CardHeader>
      <CardContent className="space-y-3">
        <details className="rounded-md border p-3 text-sm">
          <summary className="cursor-pointer font-medium">{s.show}</summary>
          <ul className="mt-3 space-y-3">
            {s.lines.map((line, i) => (
              <li key={line} className="space-y-1"><p>{line}</p><Sources ids={STYLE_SOURCES[i] ?? []} /></li>
            ))}
          </ul>
        </details>
        <Button size="sm" onClick={() => onUse(s.lines.join("\n"))}><Wand2 /> {s.use}</Button>
      </CardContent>
    </Card>
  );
}
