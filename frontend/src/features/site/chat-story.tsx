"use client";

import gsap from "gsap";
import { ArrowUp, Check, MessageCircle, Pause, Phone, Play, Sparkles } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { useI18n } from "@/i18n/provider";
import { cn } from "@/lib/utils";

import { ScoreBadge } from "./mockups";
import { Ping, RadarBackdrop } from "./motion";

const FOUND = 148;
const READY = 63;
const SCORES = [92, 88, 81];
/** The chapter (index into `story.chapters`) each message belongs to, in the order the messages are drawn. */
const CHAPTER_OF_BEAT = [0, 0, 0, 0, 1, 1, 2, 2, 3, 3];
const END_HOLD = 4;

interface Typing {
  start: number;
  end: number;
  sent: number;
  text: string;
}
interface Story {
  tl: gsap.core.Timeline;
  /** Start time of each chapter, then the end of the story. */
  marks: number[];
}

/** Lays the whole conversation on one timeline. Every value is a function of its time, so it can be paused or
 * jumped to any chapter. */
function buildStory(root: HTMLElement): Story {
  const one = (sel: string, from: Element = root) => from.querySelector<HTMLElement>(sel)!;
  const stage = one("[data-stage]");
  const track = one("[data-track]");
  const composer = one("[data-composer]");
  const placeholder = one("[data-placeholder]");
  const send = one("[data-send]");
  const found = one("[data-found]");
  const ready = one("[data-ready]");
  const bars = [...root.querySelectorAll<HTMLElement>("[data-bar]")];
  const chapters = [...root.querySelectorAll<HTMLElement>("[data-chapter]")];
  const beats = [...root.querySelectorAll<HTMLElement>("[data-beat]")];

  const typing: Typing[] = [];
  const marks: number[] = [];
  let scan = { start: 0, end: 1 };
  let t = 0.5;

  const paint = () => {
    const now = tl.time();
    const line = typing.find((x) => now >= x.start && now < x.sent);
    const text = line ? line.text.slice(0, Math.ceil(line.text.length * Math.min(1, (now - line.start) / (line.end - line.start)))) : "";
    if (composer.textContent !== text) composer.textContent = text;
    placeholder.style.display = line ? "none" : "";
    send.dataset.on = String(!!line);
    const p = gsap.parseEase("power2.out")(gsap.utils.clamp(0, 1, (now - scan.start) / (scan.end - scan.start)));
    found.textContent = String(Math.round(FOUND * p));
    ready.textContent = String(Math.round(READY * p));
    chapters.forEach((el, i) => {
      const done = gsap.utils.clamp(0, 1, (now - marks[i]) / (marks[i + 1] - marks[i]));
      bars[i].style.transform = `scaleX(${done})`;
      el.dataset.active = String(now >= marks[i] && now < marks[i + 1]);
    });
  };
  const tl = gsap.timeline({ paused: true, repeat: -1, onUpdate: paint });

  /** Scrolls the conversation so that `bottom` (px from its top) is the last thing in view. */
  const follow = (bottom: number, at: number) =>
    tl.to(track, { y: Math.min(0, stage.clientHeight - bottom - 20), duration: 0.6, ease: "power3.out" }, at);

  beats.forEach((el, i) => {
    if (CHAPTER_OF_BEAT[i] !== CHAPTER_OF_BEAT[i - 1]) marks.push(i ? t : 0);
    const body = one("[data-body]", el);
    const bottom = el.offsetTop + el.offsetHeight;
    tl.set(el, { visibility: "visible" }, 0);

    if (el.dataset.beat === "me") {
      const text = body.textContent ?? "";
      const duration = gsap.utils.clamp(0.8, 1.7, text.length * 0.05);
      typing.push({ start: t, end: t + duration, sent: t + duration + 0.35, text });
      t += duration + 0.35;
      follow(bottom, t);
      tl.fromTo(body, { autoAlpha: 0, y: 28, scale: 0.94 }, { autoAlpha: 1, y: 0, scale: 1, duration: 0.45, ease: "back.out(1.5)" }, t);
      t += 0.75;
      return;
    }

    const dots = one("[data-dots]", el);
    follow(el.offsetTop + dots.offsetHeight, t);
    tl.fromTo(dots, { autoAlpha: 0, scale: 0.8 }, { autoAlpha: 1, scale: 1, duration: 0.25 }, t);
    t += 0.95;
    tl.to(dots, { autoAlpha: 0, duration: 0.12 }, t);
    follow(bottom, t);
    tl.fromTo(body, { autoAlpha: 0, y: 14 }, { autoAlpha: 1, y: 0, duration: 0.45, ease: "power3.out" }, t + 0.08);

    const parts = body.querySelectorAll("[data-part]");
    const words = body.querySelectorAll("[data-word]");
    if (parts.length) {
      tl.fromTo(parts, { autoAlpha: 0, y: 12 }, { autoAlpha: 1, y: 0, duration: 0.45, stagger: 0.28, ease: "power3.out" }, t + 0.35);
    }
    if (words.length) {
      tl.fromTo(words, { opacity: 0 }, { opacity: 1, duration: 0.2, stagger: 0.07 }, t + 0.3);
      const button = one("[data-cta]", body);
      const at = t + 0.5 + words.length * 0.07;
      tl.fromTo(button, { autoAlpha: 0, scale: 0.8 }, { autoAlpha: 1, scale: 1, duration: 0.5, ease: "back.out(2)" }, at);
      t = at;
    }
    if (el.dataset.scan !== undefined) {
      scan = { start: t + 0.2, end: t + 2.6 };
      tl.fromTo(one("[data-progress]", el), { scaleX: 0 }, { scaleX: 1, duration: 2.4, ease: "power2.out" }, t + 0.2);
      t += 2.4;
    }
    t += 0.7 + parts.length * 0.5;
  });

  marks.push(t);
  tl.to({}, { duration: 0.01 }, t + END_HOLD);
  return { tl, marks };
}

function Dots() {
  return (
    <span data-dots className="invisible absolute start-0 top-0 inline-flex h-10 items-center gap-1 rounded-2xl rounded-ss-sm bg-white/[0.07] px-4">
      {[0, 1, 2].map((i) => (
        <span key={i} className="size-1.5 animate-bounce rounded-full bg-mist-300" style={{ animationDelay: `${i * 140}ms` }} />
      ))}
    </span>
  );
}

function Bot({ children, wide = false, scan }: { children: React.ReactNode; wide?: boolean; scan?: boolean }) {
  return (
    <li data-beat="bot" data-scan={scan ? "" : undefined} className="relative min-h-10">
      <Dots />
      <div data-body className={cn("w-fit max-w-[88%] rounded-2xl rounded-ss-sm bg-white/[0.07] px-4 py-2.5", wide && "w-full max-w-full p-3.5 sm:max-w-[92%]")}>
        {children}
      </div>
    </li>
  );
}

function Me({ children }: { children: string }) {
  return (
    <li data-beat="me" className="flex justify-end">
      <p data-body className="w-fit max-w-[85%] rounded-2xl rounded-ee-sm bg-rasd-600 px-4 py-2.5 text-white">
        {children}
      </p>
    </li>
  );
}

/**
 * The product explained as a conversation that plays like a video: the visitor says what they sell, Rasd searches,
 * shows the businesses, says why one of them needs the visitor, and writes the first message.
 * All of it is an example, labelled as such. With reduced motion it is a plain, scrollable conversation.
 */
export function ChatStory() {
  const { t } = useI18n();
  const s = t.site.story;
  const m = t.site.mockup;
  const root = useRef<HTMLDivElement>(null);
  const story = useRef<Story | null>(null);
  const [mode, setMode] = useState<"pending" | "live" | "static">("pending");
  const [playing, setPlaying] = useState(true);
  const [inView, setInView] = useState(false);
  const running = playing && inView;
  const runningRef = useRef(running);

  useEffect(() => {
    runningRef.current = running;
    story.current?.tl.paused(!running);
  }, [running]);

  useEffect(() => {
    const el = root.current;
    if (!el) return;
    const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches !== false;
    if (reduce || typeof ResizeObserver === "undefined") {
      const id = requestAnimationFrame(() => setMode("static"));
      return () => cancelAnimationFrame(id);
    }
    // The messages' positions are measured, so a new width or a late font needs a new timeline at the same moment.
    let ctx: gsap.Context | null = null;
    const build = () => {
      const time = story.current?.tl.time() ?? 0;
      ctx?.revert();
      ctx = gsap.context(() => {
        story.current = buildStory(el);
      }, el);
      story.current!.tl.time(time).paused(!runningRef.current);
      setMode("live");
    };
    const resize = new ResizeObserver(build);
    resize.observe(el.querySelector("[data-track]")!);
    const view = new IntersectionObserver(([entry]) => setInView(entry.isIntersecting), { threshold: 0.25 });
    view.observe(el);
    return () => {
      resize.disconnect();
      view.disconnect();
      ctx?.revert();
      story.current = null;
    };
  }, []);

  const jump = (i: number) => {
    const st = story.current;
    if (!st) return;
    st.tl.time(st.marks[i]);
    setPlaying(true);
  };

  return (
    <div ref={root} data-story={mode} className="relative mx-auto w-full max-w-xl">
      <p className="sr-only">{s.summary}</p>
      <div aria-hidden className="overflow-hidden rounded-3xl border border-white/10 bg-ink-900 text-sm text-paper shadow-2xl shadow-ink-900/40">
        <div className="flex items-center gap-3 border-b border-white/10 px-5 py-3.5">
          <span className="relative flex size-9 items-center justify-center overflow-hidden rounded-full bg-ink-700">
            <RadarBackdrop onDark className="inset-0" />
            <Ping className="size-2.5" />
          </span>
          <div>
            <p className="font-display font-semibold leading-tight">{s.title}</p>
            <p className="text-[11px] text-mist-300">{s.status}</p>
          </div>
          <span className="ms-auto rounded-full bg-white/5 px-2.5 py-1 text-[11px] text-mist-300">{t.site.example}</span>
        </div>

        <div
          data-stage
          className={cn("relative h-[25rem] md:h-[27rem]", mode === "static" ? "overflow-y-auto" : "overflow-hidden")}
          data-lenis-prevent={mode === "static" ? "" : undefined}
        >
          <ul data-track className="relative space-y-3 p-5 leading-relaxed">
            <Bot>{s.ask}</Bot>
            <Me>{s.sell}</Me>
            <Bot>{s.askWho}</Bot>
            <Me>{s.who}</Me>

            <Bot wide scan>
              <div className="flex items-center gap-4">
                <span className="relative flex size-20 shrink-0 items-center justify-center overflow-hidden rounded-full bg-ink-950">
                  <RadarBackdrop onDark className="inset-0" />
                  <Ping className="absolute start-[24%] top-[30%]" />
                  <Ping className="absolute start-[62%] top-[56%]" />
                </span>
                <div className="min-w-0 flex-1">
                  <p className="text-mist-300">{s.scanning}</p>
                  <div className="mt-2 flex gap-6">
                    <p>
                      <span data-found className="block font-display text-2xl font-bold leading-tight tabular-nums">{FOUND}</span>
                      <span className="text-[11px] text-mist-300">{m.found}</span>
                    </p>
                    <p>
                      <span data-ready className="block font-display text-2xl font-bold leading-tight tabular-nums text-signal-400">{READY}</span>
                      <span className="text-[11px] text-mist-300">{m.ready}</span>
                    </p>
                  </div>
                </div>
              </div>
              <div className="mt-3 h-1 overflow-hidden rounded-full bg-white/10">
                <div data-progress className="h-full origin-left rounded-full bg-signal-400 rtl:origin-right" />
              </div>
            </Bot>

            <Bot wide>
              <p>{s.results}</p>
              <ul className="mt-3 space-y-1.5">
                {m.rows.slice(0, SCORES.length).map((r, i) => {
                  const Icon = i === 1 ? Phone : MessageCircle;
                  return (
                    <li
                      key={r.name}
                      data-part
                      className={cn("flex items-center gap-3 rounded-xl px-3 py-2", i === 0 ? "bg-white/10 ring-1 ring-signal-400/40" : "bg-white/[0.04]")}
                    >
                      <div className="min-w-0 flex-1">
                        <p className="truncate font-medium">{r.name}</p>
                        <p className="truncate text-[11px] text-mist-300">{r.city}</p>
                      </div>
                      <span className="inline-flex items-center gap-1 text-[11px] text-rasd-300">
                        <Icon className="size-3.5" /> <span className="hidden sm:inline">{r.contact}</span>
                      </span>
                      <ScoreBadge score={SCORES[i]} />
                    </li>
                  );
                })}
              </ul>
            </Bot>

            <Me>{s.askWhy}</Me>
            <Bot wide>
              <p className="flex items-center gap-1.5 font-semibold text-rasd-300">
                <Sparkles className="size-4" /> {m.whyTitle}
              </p>
              <ul className="mt-2.5 space-y-2">
                {m.why.map((w) => (
                  <li key={w} data-part className="flex gap-2.5">
                    <span className="mt-1 flex size-4 shrink-0 items-center justify-center rounded-full bg-rasd-500 text-white">
                      <Check className="size-2.5" />
                    </span>
                    {w}
                  </li>
                ))}
              </ul>
            </Bot>

            <Me>{s.askMessage}</Me>
            <Bot wide>
              <p className="text-xs font-semibold text-mist-300">{m.messageTitle}</p>
              <p className="mt-2 rounded-2xl rounded-ss-sm bg-[#dcf8c6] p-3.5 text-ink-900">
                {m.message.split(" ").map((w, i) => (
                  <span key={i} data-word>
                    {w}{" "}
                  </span>
                ))}
              </p>
              <span data-cta className="mt-3 inline-flex items-center gap-1.5 rounded-full bg-[#25d366] px-3.5 py-2 text-xs font-semibold text-ink-900">
                <MessageCircle className="size-4" /> {m.openWhatsapp}
              </span>
            </Bot>
          </ul>
        </div>

        <div className="flex items-center gap-3 border-t border-white/10 p-3">
          <p className="flex h-10 min-w-0 flex-1 items-center overflow-hidden whitespace-nowrap rounded-full bg-white/[0.06] px-4">
            <span data-composer />
            <span className="mx-0.5 h-4 w-px shrink-0 animate-pulse bg-signal-400" />
            <span data-placeholder className="truncate text-mist-500">{s.composer}</span>
          </p>
          <span
            data-send
            className="flex size-10 shrink-0 items-center justify-center rounded-full bg-white/10 text-mist-300 transition-colors data-[on=true]:bg-signal-400 data-[on=true]:text-ink-900"
          >
            <ArrowUp className="size-4" />
          </span>
        </div>
      </div>

      {mode === "static" ? null : (
        <div className="mt-4 flex items-start gap-3">
          <button
            type="button"
            onClick={() => setPlaying(!playing)}
            aria-label={playing ? s.pause : s.play}
            className="flex size-9 shrink-0 items-center justify-center rounded-full border bg-card text-foreground hover:bg-muted"
          >
            {playing ? <Pause className="size-4" aria-hidden /> : <Play className="size-4" aria-hidden />}
          </button>
          <ol className="grid flex-1 grid-cols-4 gap-2">
            {s.chapters.map((c, i) => (
              <li key={c}>
                <button
                  type="button"
                  data-chapter
                  onClick={() => jump(i)}
                  className="w-full py-1 text-start text-xs leading-snug text-muted-foreground transition-colors hover:text-foreground data-[active=true]:font-semibold data-[active=true]:text-foreground"
                >
                  <span className="mb-2 block h-1 overflow-hidden rounded-full bg-foreground/15">
                    <span data-bar className="block h-full origin-left rounded-full bg-signal-400 rtl:origin-right" style={{ transform: "scaleX(0)" }} />
                  </span>
                  {c}
                </button>
              </li>
            ))}
          </ol>
        </div>
      )}
    </div>
  );
}
