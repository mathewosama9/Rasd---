// Rasd (رصد) — رادار العملاء. Marks come from Rasd-Brand-Kit/01_Logo: a radar screen (quarter disc) with the
// Ember sweep line on the left and the Ember dot of the found client. Brand rules kept here:
// never mirror or rotate the mark (even in RTL), no shadows, gradients or outlines, no letter beside «رصد»,
// and the sweep line and dot stay Ember except in one-colour (mono) use.

import { cn } from "@/lib/utils";

import { WordmarkAr, WordmarkEn } from "./wordmarks";

export const EMBER = "#F04A1D";

/** The radar mark alone. The disc follows `currentColor`; `mono` paints the sweep and dot in it too. */
export function RadarGlyph({ className, mono = false, title }: { className?: string; mono?: boolean; title?: string }) {
  const signal = mono ? "currentColor" : EMBER;
  return (
    <svg
      viewBox="-8 -108 116 116"
      className={className}
      role={title ? "img" : undefined}
      aria-label={title}
      aria-hidden={title ? undefined : true}
    >
      <path d="M0 0 V-100 A100 100 0 0 1 100 0 Z" fill="currentColor" />
      <rect x="0" y="-100" width="13" height="100" fill={signal} />
      <circle cx="62" cy="-38" r="16" fill={signal} />
    </svg>
  );
}

/** The app icon: Sand radar on an Aubergine tile (Rasd-Brand-Kit/01_Logo/App-Icon). */
export function LogoMark({ className = "size-8" }: { className?: string }) {
  return (
    <svg viewBox="0 0 1024 1024" className={cn("shrink-0", className)} aria-hidden>
      <rect width="1024" height="1024" rx="236" fill="#1A0B2E" />
      <g transform="translate(256,768) scale(5.12)">
        <path d="M0 0 V-100 A100 100 0 0 1 100 0 Z" fill="#F6F1EA" />
        <rect x="0" y="-100" width="13" height="100" fill={EMBER} />
        <circle cx="62" cy="-38" r="16" fill={EMBER} />
      </g>
    </svg>
  );
}

/**
 * The official wordmark for the reading language: «رصد» in Arabic, the mark + RASD in English.
 * Letters follow `currentColor` (set it with `className`, e.g. `text-paper` on dark). Height comes from `className`
 * (default `h-8`); width follows the artwork. `descriptor` adds «رادار العملاء» / CLIENT RADAR under the name.
 */
export function Lockup({
  locale,
  className,
  descriptor = false,
  mono = false,
  onDark = false,
}: {
  locale: "ar" | "en";
  className?: string;
  descriptor?: boolean;
  mono?: boolean;
  /** Always on a dark surface (footer, sidebar): the descriptor goes Lavender in both themes. */
  onDark?: boolean;
}) {
  const signal = mono ? "currentColor" : EMBER;
  const props = {
    signal,
    title: descriptor ? undefined : locale === "ar" ? "رصد · رادار العملاء" : "Rasd · Client Radar",
    className: cn("block w-auto shrink-0", locale === "ar" ? "h-8" : "h-6", className),
  };
  const mark = locale === "ar" ? <WordmarkAr {...props} /> : <WordmarkEn {...props} />;
  if (!descriptor) return mark;
  // The kit's outlined descriptor is drawn for print sizes and is unreadable at UI heights, so on screen the
  // descriptor is live text under the wordmark (only «رصد» itself must never be typed).
  return (
    <span className="inline-flex flex-col items-center gap-1" role="img" aria-label={locale === "ar" ? "رصد · رادار العملاء" : "Rasd · Client Radar"}>
      {mark}
      <span
        aria-hidden
        className={cn(
          "font-display font-medium leading-none",
          locale === "ar" ? "text-[0.6875rem]" : "text-[0.625rem] uppercase tracking-[0.28em]",
          mono ? "text-current" : onDark ? "text-mist-300" : "text-rasd-700 dark:text-mist-300",
        )}
      >
        {locale === "ar" ? "رادار العملاء" : "Client Radar"}
      </span>
    </span>
  );
}
