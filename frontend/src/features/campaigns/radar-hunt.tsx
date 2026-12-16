"use client";

import { CheckCircle2, Sparkles, Trophy } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/i18n/provider";

/**
 * "Radar Hunt": an original mini-game shown while a campaign runs. Dots appear on the brand radar; Ember (orange) ones are
 * good-fit clients (tap them), grey ones are poor fits (avoid them). 30-second rounds that speed up gradually.
 */

const ROUND_MS = 30_000;
const BEST_KEY = "rasd.radarHunt.best";
const GOOD_RATIO = 0.65;

type Dot = { id: number; x: number; y: number; good: boolean; born: number; life: number };
type Phase = "idle" | "playing" | "over";

function readBest(): number {
  try {
    return Number(localStorage.getItem(BEST_KEY)) || 0;
  } catch {
    return 0;
  }
}
function writeBest(v: number) {
  try {
    localStorage.setItem(BEST_KEY, String(v));
  } catch {
    /* storage unavailable: best score just isn't remembered */
  }
}

/** A random point inside the radar circle (center 100,100, radius ~78 so dots stay inside the rings). */
function randomPoint(): { x: number; y: number } {
  const r = 18 + Math.sqrt(Math.random()) * 60;
  const a = Math.random() * Math.PI * 2;
  return { x: 100 + r * Math.cos(a), y: 100 + r * Math.sin(a) };
}

type Round = { dots: Dot[]; hits: number; mistakes: number; score: number; now: number; start: number };
const EMPTY_ROUND: Round = { dots: [], hits: 0, mistakes: 0, score: 0, now: 0, start: 0 };

export function RadarHunt({
  readyCount,
  finished,
  onViewResults,
}: {
  readyCount: number;
  finished: boolean;
  onViewResults: () => void;
}) {
  const { t } = useI18n();
  const [phase, setPhase] = useState<Phase>("idle");
  const [st, setRound] = useState<Round>(EMPTY_ROUND); // what is drawn: a copy of the loop's state per frame
  const [best, setBest] = useState(readBest); // client-only component (ssr: false), so storage is available
  const [reduced, setReduced] = useState(() => window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  // "N new clients are ready" banner: counts leads that became ready since the player last looked.
  const [baseline, setBaseline] = useState(readyCount);
  const newReady = Math.max(0, readyCount - baseline);

  const game = useRef({ round: EMPTY_ROUND, nextSpawn: 0, nextId: 1 });

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const on = (e: MediaQueryListEvent) => setReduced(e.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);

  useEffect(() => {
    if (phase !== "playing") return;
    let frame = 0;
    const loop = (now: number) => {
      const g = game.current;
      const r = g.round;
      const elapsed = now - r.start;
      // Round over, or the campaign finished: stop and switch to the results call-to-action.
      if (elapsed >= ROUND_MS || finished) {
        setBest((b) => {
          if (r.score <= b) return b;
          writeBest(r.score);
          return r.score;
        });
        setPhase("over");
        return;
      }
      const progress = elapsed / ROUND_MS; // 0 → 1: spawn faster, dots live shorter
      // Expired dots: a missed good-fit client counts as a mistake.
      r.dots = r.dots.filter((d) => {
        if (now - d.born < d.life) return true;
        if (d.good) r.mistakes += 1;
        return false;
      });
      if (now >= g.nextSpawn && r.dots.length < 6) {
        r.dots.push({ id: g.nextId++, ...randomPoint(), good: Math.random() < GOOD_RATIO, born: now, life: 1700 - 700 * progress });
        g.nextSpawn = now + (900 - 450 * progress) * (0.7 + Math.random() * 0.6);
      }
      r.now = now;
      setRound({ ...r });
      frame = requestAnimationFrame(loop);
    };
    frame = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(frame);
  }, [phase, finished]);

  const start = () => {
    const now = performance.now();
    const round: Round = { ...EMPTY_ROUND, dots: [], now, start: now };
    game.current = { round, nextSpawn: now + 400, nextId: 1 };
    setRound(round);
    setPhase("playing");
  };

  const hit = (id: number) => {
    const r = game.current.round;
    const d = r.dots.find((x) => x.id === id);
    if (!d) return;
    r.dots = r.dots.filter((x) => x.id !== id);
    if (d.good) {
      r.hits += 1;
      r.score += 1;
    } else {
      r.mistakes += 1;
      r.score = Math.max(0, r.score - 1);
    }
    setRound({ ...r });
  };

  const remaining = phase === "playing" ? Math.max(0, Math.ceil((ROUND_MS - (st.now - st.start)) / 1000)) : 30;
  const total = st.hits + st.mistakes;
  const accuracy = total ? Math.round((st.hits / total) * 100) : 100;

  return (
    <div className="space-y-3">
      {newReady > 0 && !finished ? (
        <div className="flex items-center justify-between gap-3 rounded-md border border-signal-500/40 bg-signal-100 px-3 py-2 text-sm text-ink-900" role="status">
          <span className="inline-flex items-center gap-1.5">
            <Sparkles className="size-4" aria-hidden /> {t.game.newReady.replace("{n}", String(newReady))}
          </span>
          <Button
            size="sm"
            variant="ink"
            onClick={() => {
              setBaseline(readyCount);
              onViewResults();
            }}
          >
            {t.game.view}
          </Button>
        </div>
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs tabular-nums text-muted-foreground">
        <span>
          {t.game.score}: <b className="text-foreground">{st.score}</b>
        </span>
        <span>
          {t.game.accuracy}: <b className="text-foreground">{accuracy}%</b>
        </span>
        <span>
          {t.game.time}: <b className="text-foreground">{remaining}</b>
        </span>
        <span className="inline-flex items-center gap-1">
          <Trophy className="size-3.5" aria-hidden /> {t.game.best}: <b className="text-foreground">{best}</b>
        </span>
      </div>

      <div className="relative mx-auto aspect-square w-full max-w-[320px] select-none touch-manipulation">
        <svg viewBox="0 0 200 200" className="size-full" role="group" aria-label={t.game.title}>
          <defs>
            <radialGradient id="rh-bg" cx="50%" cy="50%" r="50%">
              <stop offset="0%" stopColor="#4a2380" />
              <stop offset="100%" stopColor="#1a0b2e" />
            </radialGradient>
            <linearGradient id="rh-sweep" x1="0" y1="0" x2="1" y2="0">
              <stop offset="0%" stopColor="#f04a1d" stopOpacity="0" />
              <stop offset="100%" stopColor="#f04a1d" stopOpacity="0.35" />
            </linearGradient>
          </defs>
          <circle cx="100" cy="100" r="96" fill="url(#rh-bg)" />
          {[24, 48, 72, 96].map((r) => (
            <circle key={r} cx="100" cy="100" r={r} fill="none" stroke="#b9a9d9" strokeOpacity="0.25" />
          ))}
          <line x1="4" y1="100" x2="196" y2="100" stroke="#b9a9d9" strokeOpacity="0.15" />
          <line x1="100" y1="4" x2="100" y2="196" stroke="#b9a9d9" strokeOpacity="0.15" />
          {!reduced ? (
            <g className="animate-sweep" style={{ transformBox: "view-box", transformOrigin: "100px 100px" }}>
              <path d="M100 100 L196 100 A96 96 0 0 0 183 52 Z" fill="url(#rh-sweep)" />
            </g>
          ) : null}

          {phase === "playing"
            ? st.dots.map((d) => {
                const age = (st.now - d.born) / d.life;
                const opacity = reduced ? 1 : Math.max(0.25, 1 - age * 0.75);
                return (
                  <g
                    key={d.id}
                    role="button"
                    tabIndex={0}
                    aria-label={d.good ? t.game.good : t.game.bad}
                    className="cursor-pointer outline-none [&:focus-visible>circle:last-child]:stroke-white"
                    onPointerDown={(e) => {
                      e.preventDefault();
                      hit(d.id);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        hit(d.id);
                      }
                    }}
                    style={{ opacity }}
                  >
                    {/* generous invisible hit area for fingers */}
                    <circle cx={d.x} cy={d.y} r="14" fill="transparent" />
                    {d.good ? <circle cx={d.x} cy={d.y} r={reduced ? 8 : 6 + 4 * age} fill="#f04a1d" fillOpacity={0.25} /> : null}
                    <circle
                      cx={d.x}
                      cy={d.y}
                      r="6"
                      fill={d.good ? "#f04a1d" : "#9ca3af"}
                      stroke={d.good ? "#f7845f" : "#6b7280"}
                      strokeWidth="1.5"
                    />
                  </g>
                );
              })
            : null}
        </svg>

        {phase !== "playing" ? (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 rounded-full bg-black/45 p-6 text-center text-white backdrop-blur-[1px]">
            {finished ? (
              <>
                <CheckCircle2 className="size-8 text-signal-400" aria-hidden />
                <p className="font-semibold">{t.game.campaignDone}</p>
                <Button size="sm" variant="accent" onClick={onViewResults}>
                  {t.game.viewResults}
                </Button>
              </>
            ) : phase === "over" ? (
              <>
                <p className="text-sm text-white/80">{t.game.over}</p>
                <p className="text-3xl font-bold tabular-nums">{st.score}</p>
                <p className="text-xs text-white/80">
                  {t.game.accuracy}: {accuracy}%
                </p>
                <Button size="sm" variant="accent" onClick={start}>
                  {t.game.again}
                </Button>
              </>
            ) : (
              <>
                <div className="flex items-center gap-4 text-xs">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="size-3 rounded-full bg-signal-400" aria-hidden /> {t.game.good}
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="size-3 rounded-full bg-gray-400" aria-hidden /> {t.game.bad}
                  </span>
                </div>
                <Button size="sm" variant="accent" onClick={start}>
                  {t.game.start}
                </Button>
              </>
            )}
          </div>
        ) : null}
      </div>
      <p className="text-center text-xs text-muted-foreground">{t.game.subtitle}</p>
    </div>
  );
}

export default RadarHunt;
