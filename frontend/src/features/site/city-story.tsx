"use client";

import gsap from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";
import { ArrowDown, Check, MessageCircle, UserRound } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef } from "react";

import SplitText from "@/components/react-bits/split-text";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/i18n/provider";
import { cn } from "@/lib/utils";

import { buildCity, drawCity, FOUND, initialState, READY, type View } from "./city-map";
import { ScoreBadge } from "./mockups";
import { Eyebrow, ForwardArrow, TrialNote } from "./parts";

/** Same condition as the `cinema` variant in globals.css. */
const CINEMA = "(prefers-reduced-motion: no-preference) and (min-height: 620px)";
/** Where each reason floats around the building on wide screens, for text on the left (mirrored in Arabic). */
const PINS = [
  { x: -120, y: -180 },
  { x: 215, y: -10 },
  { x: -100, y: 185 },
];

/** Plays the story: scroll position drives one timeline, a ticker redraws the map while it is on screen. */
function play(root: HTMLElement) {
  const q = gsap.utils.selector(root);
  const canvas = q("canvas")[0] as HTMLCanvasElement;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const frame = canvas.parentElement!;
  const scenes = q<HTMLElement>("[data-scene]");
  const holders = q<HTMLElement>("[data-pin]");
  const [found, ready] = [q<HTMLElement>("[data-found]")[0], q<HTMLElement>("[data-ready]")[0]];
  const lots = buildCity();
  const state = initialState();
  const view: View = { width: 0, height: 0, ox: 0, oy: 0, scale: 1, pointer: null, pins: [] };

  const measure = () => {
    const width = frame.clientWidth;
    const height = frame.clientHeight;
    const rtl = getComputedStyle(root).direction === "rtl";
    const wide = width >= 1024;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = width * dpr;
    canvas.height = height * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const ox = wide ? width * (rtl ? 0.29 : 0.71) : width / 2;
    const oy = height * (wide ? 0.5 : 0.72);
    const scale = Math.max(0.62, Math.hypot(Math.max(ox, width - ox), Math.max(oy, height - oy)) / 1000);
    const shrink = Math.min(1, width / 1366);
    const pins = wide ? PINS.map((p) => ({ x: p.x * shrink * (rtl ? -1 : 1), y: p.y })) : [];
    Object.assign(view, { width, height, ox, oy, scale, pins });
    root.style.setProperty("--ox", `${ox}px`);
    root.style.setProperty("--oy", `${oy}px`);
    holders.forEach((el, i) => {
      el.style.left = pins[i] ? `${ox + pins[i].x}px` : "";
      el.style.top = pins[i] ? `${oy + pins[i].y}px` : "";
    });
  };
  measure();

  const tl = gsap.timeline({
    defaults: { ease: "power1.inOut" },
    scrollTrigger: { trigger: root, start: () => `top ${headerHeight()}`, end: "bottom bottom", scrub: 0.7 },
  });
  scenes.forEach((el, i) => {
    if (i > 0) tl.fromTo(el, { autoAlpha: 0, y: 36 }, { autoAlpha: 1, y: 0, duration: 0.22, ease: "power2.out" }, i);
    if (i < scenes.length - 1) tl.to(el, { autoAlpha: 0, y: -36, duration: 0.18, ease: "power2.in" }, i + 0.8);
  });
  tl.to(state, { lights: 1, duration: 0.6 }, 0.75)
    .to(state, { find: 1, duration: 0.6 }, 2.05)
    .to(state, { ready: 1, duration: 0.55 }, 3.05)
    .to(state, { focus: 1, duration: 0.6, ease: "power2.inOut" }, 3.8)
    .to(state, { pins: 1, duration: 0.35 }, 4.35)
    .fromTo(q("[data-tag]"), { autoAlpha: 0, scale: 0.85 }, { autoAlpha: 1, scale: 1, duration: 0.12, stagger: 0.12 }, 4.42)
    .to(state, { dim: 1, duration: 0.25 }, 4.9)
    .fromTo(q("[data-card]"), { scale: 0.4, rotation: -5 }, { scale: 1, rotation: 0, duration: 0.35, ease: "back.out(1.4)" }, 5)
    .to(state, { dim: 0, pins: 0, duration: 0.2 }, 5.75)
    .to(state, { focus: 0, duration: 0.5, ease: "power2.inOut" }, 5.8)
    .to(state, { links: 1, duration: 0.5 }, 6.2)
    .fromTo(q("[data-progress]"), { scaleX: 0 }, { scaleX: 1, duration: 7, ease: "none" }, 0)
    .to(q("[data-hint]"), { autoAlpha: 0, duration: 0.15 }, 0.15);

  const draw = (time: number) => {
    drawCity(ctx, lots, state, view, time);
    const f = String(Math.round(FOUND * state.find));
    const r = String(Math.round(READY * state.ready));
    if (found.textContent !== f) found.textContent = f;
    if (ready.textContent !== r) ready.textContent = r;
  };
  let visible = false;
  const io = new IntersectionObserver(([entry]) => {
    if (entry.isIntersecting === visible) return;
    visible = entry.isIntersecting;
    if (visible) gsap.ticker.add(draw);
    else gsap.ticker.remove(draw);
  });
  io.observe(frame);
  const ro = new ResizeObserver(measure);
  ro.observe(frame);
  const move = (e: PointerEvent) => {
    if (e.pointerType !== "mouse") return;
    const box = frame.getBoundingClientRect();
    view.pointer = { x: e.clientX - box.left, y: e.clientY - box.top };
  };
  const leave = () => {
    view.pointer = null;
  };
  root.addEventListener("pointermove", move);
  root.addEventListener("pointerleave", leave);

  return () => {
    gsap.ticker.remove(draw);
    io.disconnect();
    ro.disconnect();
    root.removeEventListener("pointermove", move);
    root.removeEventListener("pointerleave", leave);
    found.textContent = String(FOUND);
    ready.textContent = String(READY);
    holders.forEach((el) => el.removeAttribute("style"));
  };
}

const headerHeight = () => document.querySelector("header")?.offsetHeight ?? 0;

/** One scene: an ordinary block, or a layer over the map when the story plays. */
function Scene({ children, first = false, className }: { children: React.ReactNode; first?: boolean; className?: string }) {
  return (
    <div data-scene className={cn("relative py-10 cinema:absolute cinema:inset-0 cinema:py-0", !first && "cinema:invisible", className)}>
      <div className="mx-auto flex h-full max-w-6xl flex-col px-4 cinema:pt-10 md:px-6 lg:justify-center cinema:lg:pt-0">
        <div className="lg:max-w-[33rem]">{children}</div>
      </div>
    </div>
  );
}

const TITLE = "text-3xl font-bold leading-[1.35] text-balance ltr:leading-[1.15] md:text-5xl md:leading-[1.35]";

function Count({ value, label, ember, ...rest }: { value: number; label: string; ember?: boolean } & React.HTMLAttributes<HTMLSpanElement>) {
  return (
    <p className="mt-6 flex items-end gap-4">
      <span {...rest} className={cn("font-display text-7xl font-bold leading-none tabular-nums md:text-8xl", ember && "text-signal-400")}>
        {value}
      </span>
      <span className="pb-1.5 text-lg text-mist-300">{label}</span>
    </p>
  );
}

/**
 * The home page's opening: the visitor's city at night, where every light is a business. Scrolling runs the radar:
 * the city goes dark except for the businesses that match, then the reachable ones; the camera drops to one of them
 * to show why it needs the visitor and whom to talk to, and rises again with a line to every open door.
 */
export function CityStory() {
  const { t } = useI18n();
  const h = t.site.home;
  const c = t.site.city;
  const m = t.site.mockup;
  const root = useRef<HTMLElement>(null);

  useEffect(() => {
    const el = root.current;
    if (!el || typeof window.matchMedia !== "function") return;
    gsap.registerPlugin(ScrollTrigger);
    const mm = gsap.matchMedia(el);
    mm.add(CINEMA, () => play(el));
    return () => mm.revert();
  }, []);

  return (
    <>
      <section ref={root} className="relative bg-ink-950 text-paper cinema:h-[720svh]">
        <p className="sr-only">{c.summary}</p>
        <div className="relative cinema:sticky cinema:top-[4.5rem] cinema:h-[calc(100svh-4.5rem)] cinema:overflow-hidden cinema:md:top-20 cinema:md:h-[calc(100svh-5rem)]">
          <canvas aria-hidden className="absolute inset-0 hidden size-full cinema:block" />
          <div
            aria-hidden
            className="pointer-events-none absolute inset-0 hidden bg-linear-to-b from-ink-950 via-ink-950/75 via-45% to-transparent to-75% cinema:block lg:bg-linear-to-r lg:via-ink-950/90 lg:via-40% lg:to-62% lg:rtl:bg-linear-to-l"
          />

          <Scene first>
            <Eyebrow onDark>{h.eyebrow}</Eyebrow>
            <h1 className="mt-6 text-[2.1rem] font-bold leading-[1.4] text-balance ltr:leading-[1.15] md:text-[min(3.4rem,7.2svh)] md:leading-[1.35]">
              <SplitText tag="span" text={h.title} effect="blur" trigger="load" delay={70} duration={0.8} textAlign="start" className="!block" />{" "}
              <SplitText
                tag="span"
                text={h.titleHighlight}
                effect="blur"
                trigger="load"
                delay={90}
                duration={0.9}
                textAlign="start"
                className="!block text-signal-400"
              />
            </h1>
            <p className="mt-5 max-w-xl leading-relaxed text-mist-100 text-pretty md:text-lg">{h.subtitle}</p>
            <div className="mt-7 flex flex-wrap items-center gap-3">
              <Button asChild variant="accent" size="xl">
                <Link href="/register">
                  {h.ctaPrimary} <ForwardArrow />
                </Link>
              </Button>
              <TrialNote className="text-sm text-mist-300" />
            </div>
          </Scene>

          <Scene>
            <h2 className={TITLE}>{c.scenes.city.title}</h2>
            <p className="mt-5 text-xl leading-relaxed text-mist-100">{c.scenes.city.body}</p>
          </Scene>

          <Scene>
            <h2 className={TITLE}>{c.scenes.find.title}</h2>
            <Count data-found value={FOUND} label={c.scenes.find.count} />
            <p className="mt-5 text-sm text-mist-300">{c.example}</p>
          </Scene>

          <Scene>
            <h2 className={TITLE}>{c.scenes.ready.title}</h2>
            <Count data-ready value={READY} label={c.scenes.ready.count} ember />
            <p className="mt-5 text-sm text-mist-300">{c.example}</p>
          </Scene>

          <Scene>
            <h2 className={TITLE}>{c.scenes.why.title}</h2>
            <div className="mt-6 flex items-center gap-4">
              <ScoreBadge score={92} className="h-11 min-w-14 rounded-xl text-lg" />
              <div>
                <p className="font-display text-lg font-semibold">{m.rows[0].name}</p>
                <p className="text-sm text-mist-300">
                  {m.rows[0].city} · {c.scenes.why.score}
                </p>
              </div>
            </div>
            <ul className="mt-6 space-y-2.5 cinema:lg:mt-0 cinema:lg:space-y-0">
              {m.why.map((w) => (
                <li key={w} data-pin className="w-fit cinema:lg:fixed-pin cinema:lg:w-max">
                  <span
                    data-tag
                    className="flex items-center lg:max-w-60 gap-2.5 rounded-2xl border border-white/15 bg-ink-900/95 px-4 py-3 text-sm font-medium shadow-xl shadow-ink-950/60"
                  >
                    <span className="flex size-5 shrink-0 items-center justify-center rounded-full bg-signal-400 text-ink-900">
                      <Check className="size-3" aria-hidden />
                    </span>
                    {w}
                  </span>
                </li>
              ))}
            </ul>
          </Scene>

          <Scene>
            <h2 className={TITLE}>{c.scenes.talk.title}</h2>
            <div className="mt-6 cinema:lg:fixed-pin cinema:lg:left-(--ox) cinema:lg:top-(--oy) cinema:lg:mt-0">
              <div data-card className="w-full max-w-sm rounded-3xl bg-paper p-5 text-ink-900 shadow-2xl shadow-ink-950/70 lg:w-[23rem]">
                <div className="flex items-center gap-3">
                  <span className="flex size-11 shrink-0 items-center justify-center rounded-full bg-ink-900 text-signal-400">
                    <UserRound className="size-5" aria-hidden />
                  </span>
                  <div className="min-w-0">
                    <p className="font-display font-semibold">{m.dmName}</p>
                    <p className="text-sm text-[#5a4d6e]">
                      {m.dmRole} · {m.rows[0].name}
                    </p>
                  </div>
                </div>
                <p className="mt-4 border-t border-ink-900/10 pt-4 leading-relaxed">{m.message}</p>
                <p className="mt-4 inline-flex items-center gap-2 rounded-full bg-[#25d366] px-4 py-2 text-sm font-semibold">
                  <MessageCircle className="size-4" aria-hidden /> {m.openWhatsapp}
                </p>
              </div>
            </div>
          </Scene>

          <Scene>
            <h2 className={TITLE}>{c.scenes.end.title}</h2>
            <p className="mt-5 text-xl leading-relaxed text-mist-100">{c.scenes.end.body}</p>
            <Button asChild variant="accent" size="xl" className="mt-8">
              <Link href="/register">
                {h.ctaPrimary} <ForwardArrow />
              </Link>
            </Button>
          </Scene>

          <div className="absolute inset-x-0 bottom-0 hidden cinema:block">
            <div className="mx-auto flex max-w-6xl items-center justify-end gap-3 whitespace-nowrap px-4 pb-4 text-xs sm:gap-5 sm:text-sm text-mist-300 md:px-6">
              <span data-hint className="inline-flex items-center gap-2 rounded-full bg-ink-950/85 px-3 py-1.5" aria-hidden>
                <ArrowDown className="size-4 animate-bounce text-signal-400" /> {c.hint}
              </span>
              <a href="#after-story" className="rounded-full bg-ink-950/85 px-3 py-1.5 underline-offset-4 hover:text-paper hover:underline">
                {c.skip}
              </a>
            </div>
            <div className="h-1 bg-white/10" aria-hidden>
              <div data-progress className="h-full origin-left bg-signal-400 rtl:origin-right" style={{ transform: "scaleX(0)" }} />
            </div>
          </div>
        </div>
      </section>
      <div id="after-story" className="scroll-mt-20" />
    </>
  );
}
