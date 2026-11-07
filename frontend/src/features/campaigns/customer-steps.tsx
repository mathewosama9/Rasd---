"use client";

import { Check } from "lucide-react";

import { Ping } from "@/features/site/motion";
import { useI18n } from "@/i18n/provider";
import { cn } from "@/lib/utils";

export const CUSTOMER_STEPS = ["find", "fit", "decider", "why"] as const;
export type CustomerStep = (typeof CUSTOMER_STEPS)[number];

const STAGE_TO_STEP: Record<string, number> = {
  discovery: 0,
  normalization: 1,
  deduplication: 1,
  company_enrichment: 2,
  contact_enrichment: 2,
  ai_analysis: 3,
  lead_scoring: 3,
  persist: 3,
  notify: 3,
  done: 4,
};

/**
 * Maps a pipeline stage to the customer-facing step index (0–3), or 4 when everything is done.
 * Unknown/empty stages (queued, draft) are treated as "not started" (-1).
 */
export function customerStep(stage: string | null | undefined): number {
  if (!stage) return -1;
  return STAGE_TO_STEP[stage] ?? -1;
}

/** "About 7 minutes": rounded, because this is an estimate and false precision would read as a promise. */
export function formatEta(seconds: number, locale: string): string {
  const ar = locale === "ar";
  if (seconds < 60) return ar ? "أقل من دقيقة" : "Less than a minute";
  const exact = Math.ceil(seconds / 60);
  const minutes = exact > 20 ? Math.ceil(exact / 5) * 5 : exact;
  if (minutes >= 90) {
    const hours = Math.round(minutes / 60);
    if (!ar) return `About ${hours} hours`;
    return hours === 2 ? "حوالي ساعتين" : hours <= 10 ? `حوالي ${hours} ساعات` : `حوالي ${hours} ساعة`;
  }
  if (!ar) return minutes === 1 ? "About 1 minute" : `About ${minutes} minutes`;
  if (minutes === 1) return "حوالي دقيقة";
  if (minutes === 2) return "حوالي دقيقتين";
  return minutes <= 10 ? `حوالي ${minutes} دقائق` : `حوالي ${minutes} دقيقة`;
}

/** Four plain-language steps that replace the eight technical stage chips for customers. */
export function CustomerSteps({ stage, finished }: { stage: string | null | undefined; finished: boolean }) {
  const { t } = useI18n();
  const current = finished ? 4 : customerStep(stage);
  return (
    <ol aria-label={t.monitor.stepsLabel} className="grid gap-3 sm:grid-cols-4">
      {CUSTOMER_STEPS.map((key, i) => {
        const done = i < current;
        const active = i === current;
        return (
          <li
            key={key}
            aria-current={active ? "step" : undefined}
            className={cn(
              "relative flex items-center gap-2.5 rounded-lg border p-3 text-sm transition-colors",
              done && "border-rasd-500/30 bg-rasd-50 dark:bg-rasd-500/10",
              active && "border-rasd-500 bg-card shadow-sm",
              !done && !active && "text-muted-foreground",
            )}
          >
            <span
              className={cn(
                "flex size-7 shrink-0 items-center justify-center rounded-full border text-xs font-semibold tabular-nums",
                done && "border-rasd-500 bg-rasd-500 text-white",
                active && "border-rasd-500 text-rasd-600 dark:text-rasd-300",
              )}
            >
              {done ? <Check className="size-4" aria-hidden /> : active ? <Ping /> : i + 1}
            </span>
            <span className={cn("leading-snug", active && "font-medium")}>{t.monitor.steps[key]}</span>
          </li>
        );
      })}
    </ol>
  );
}
