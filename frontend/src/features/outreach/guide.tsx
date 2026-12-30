"use client";

import { Check, ExternalLink, FileText, Scale } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/primitives";
import { useI18n } from "@/i18n/provider";

/** Everything the guide cites. A rule may only be added with a source listed here. */
export const SOURCES = {
  busyReaders: {
    name: "Rogers & Lasky-Fink, Writing for Busy Readers (2023)",
    url: "https://behavioralscientist.org/when-writing-for-busy-readers-less-is-more/",
  },
  busyReadersPrinciples: {
    name: "Writing for Busy Readers: Six Principles",
    url: "https://www.mma.org/wp-content/uploads/2026/01/Writing-for-Busy-Readers-6-Principles.pdf",
  },
  blount: {
    name: "Jeb Blount, Fanatical Prospecting (2015), summary",
    url: "https://jsilva.blog/2019/02/27/fanatical-prospecting-summary/",
  },
  blountSteps: {
    name: "Fanatical Prospecting: the four email steps (Shortform)",
    url: "https://www.shortform.com/blog/email-prospecting/",
  },
  gong2026: {
    name: "Gong Labs (2026)",
    url: "https://www.gong.io/blog/do-execs-really-reply-to-cold-email-here-s-what-the-data-says",
  },
  gong2025: {
    name: "Gong Labs (2025)",
    url: "https://www.gong.io/blog/does-cold-email-even-work-any-more-heres-what-the-data-says",
  },
  gong2021: {
    name: "Gong Labs (2021)",
    url: "https://www.gong.io/blog/7-tips-for-writing-the-perfect-follow-up-sales-email-according-to-science",
  },
  gong2020: {
    name: "Gong Labs (2020)",
    url: "https://www.gong.io/blog/this-surprising-cold-email-cta-will-help-you-book-a-lot-more-meetings",
  },
  boomerang: {
    name: "Boomerang (2016)",
    url: "https://blog.boomerangapp.com/2016/02/7-tips-for-getting-more-responses-to-your-emails-with-data/",
  },
  backlinko: { name: "Backlinko & Pitchbox (2019)", url: "https://backlinko.com/email-outreach-study" },
  google: { name: "Google: Email sender guidelines", url: "https://support.google.com/a/answer/81126" },
  ftc: {
    name: "FTC: CAN-SPAM compliance guide",
    url: "https://www.ftc.gov/business-guidance/resources/can-spam-act-compliance-guide-business",
  },
  egypt: {
    name: "Egypt: Law No. 151 of 2020",
    url: "https://eg.andersen.com/wp-content/uploads/2025/06/Law-No.-151-OF-2020.pdf",
  },
} as const;
export type SourceKey = keyof typeof SOURCES;

/** The sources of each rule, in the order of `outreachHub.guide.rules`. */
export const RULE_SOURCES: readonly (readonly SourceKey[])[] = [
  ["blount", "boomerang", "gong2026", "gong2025"],
  ["blountSteps", "backlinko"],
  ["busyReadersPrinciples"],
  ["blount", "blountSteps", "gong2025"],
  ["busyReaders", "boomerang", "gong2026"],
  ["busyReadersPrinciples", "boomerang"],
  ["busyReadersPrinciples", "gong2020"],
  ["blount"],
  ["backlinko", "gong2021"],
  ["google", "ftc", "egypt"],
];

export type TemplatePreset = { name: string; subject: string; body: string };

function SourceLink({ id }: { id: SourceKey }) {
  const { name, url } = SOURCES[id];
  return (
    <a href={url} target="_blank" rel="noreferrer" className="inline-flex max-w-full items-center gap-1 underline underline-offset-2 hover:text-foreground">
      <bdi className="min-w-0 break-words">{name}</bdi> <ExternalLink aria-hidden className="size-3 shrink-0" />
    </a>
  );
}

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
          {g.templates.items.map((item) => (
            <details key={item.name} className="rounded-md border p-3 text-sm">
              <summary className="cursor-pointer">
                <span className="font-medium">{item.name}</span>
                <span className="block text-xs text-muted-foreground">{item.basis}</span>
              </summary>
              <p className="mb-2 mt-3 font-medium" dir="auto">{item.subject}</p>
              <p className="whitespace-pre-wrap break-words text-muted-foreground" dir="auto">{item.body}</p>
              {canEdit ? (
                <Button size="sm" variant="outline" className="mt-3"
                        onClick={() => onUse({ name: item.name, subject: item.subject, body: item.body })}>
                  <FileText /> {g.templates.use.replace("{name}", item.name)}
                </Button>
              ) : null}
            </details>
          ))}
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
