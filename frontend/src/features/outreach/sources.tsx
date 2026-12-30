"use client";

import { ExternalLink } from "lucide-react";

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

/** The sources of each ready-made template, in the order of `outreachHub.guide.templates.items`. */
export const TEMPLATE_SOURCES: readonly (readonly SourceKey[])[] = [
  ["blount", "blountSteps"],
  ["gong2026"],
  ["blountSteps", "gong2025", "busyReadersPrinciples"],
  ["busyReaders", "busyReadersPrinciples"],
];

/** The sources of each line of the recommended style, in the order of `outreachHub.guide.style.lines`. */
export const STYLE_SOURCES: readonly (readonly SourceKey[])[] = [
  ["blountSteps", "backlinko"],
  ["busyReadersPrinciples"],
  ["blountSteps", "gong2025"],
  ["busyReadersPrinciples", "boomerang"],
  ["boomerang"],
  ["busyReadersPrinciples", "gong2020"],
  ["blount"],
  ["blount", "boomerang", "gong2026", "gong2025"],
  ["google", "ftc"],
];

export function SourceLink({ id }: { id: SourceKey }) {
  const { name, url } = SOURCES[id];
  return (
    <a href={url} target="_blank" rel="noreferrer" className="inline-flex max-w-full items-center gap-1 underline underline-offset-2 hover:text-foreground">
      <bdi className="min-w-0 break-words">{name}</bdi> <ExternalLink aria-hidden className="size-3 shrink-0" />
    </a>
  );
}
