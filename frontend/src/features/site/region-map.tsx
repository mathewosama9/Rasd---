"use client";

import gsap from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";
import { useRef } from "react";

import { useI18n } from "@/i18n/provider";

import { scrollStory, STAGE, useStory } from "./story";

type Code = keyof ReturnType<typeof useI18n>["t"]["site"]["region"]["countries"];

const K = 15;
const WIDTH = 1070;
const HEIGHT = 400;
const project = (lon: number, lat: number) => ({ x: (lon + 18) * K * 0.906, y: (38.5 - lat) * K });

/** Capitals from west to east, and where each name sits beside its light. */
const CAPITALS: { code: Code; lon: number; lat: number; dx: number; dy: number; anchor?: "start" | "end" }[] = [
  { code: "MA", lon: -6.8, lat: 34, dx: 0, dy: 26 },
  { code: "DZ", lon: 3.1, lat: 36.7, dx: 0, dy: 26 },
  { code: "TN", lon: 10.2, lat: 36.8, dx: 0, dy: -14 },
  { code: "LY", lon: 13.2, lat: 32.9, dx: 0, dy: 26 },
  { code: "EG", lon: 31.2, lat: 30, dx: -12, dy: 20, anchor: "end" },
  { code: "SD", lon: 32.5, lat: 15.5, dx: 0, dy: 26 },
  { code: "PS", lon: 35.2, lat: 31.9, dx: -12, dy: 0, anchor: "end" },
  { code: "LB", lon: 35.5, lat: 33.9, dx: -12, dy: -4, anchor: "end" },
  { code: "JO", lon: 35.9, lat: 31.9, dx: 12, dy: 14, anchor: "start" },
  { code: "SA", lon: 46.7, lat: 24.7, dx: -12, dy: 6, anchor: "end" },
  { code: "IQ", lon: 44.4, lat: 33.3, dx: 0, dy: -14 },
  { code: "KW", lon: 48, lat: 29.4, dx: -12, dy: 2, anchor: "end" },
  { code: "BH", lon: 50.6, lat: 26.2, dx: 6, dy: -14, anchor: "start" },
  { code: "QA", lon: 51.5, lat: 25.3, dx: -6, dy: 26 },
  { code: "AE", lon: 54.4, lat: 24.5, dx: 8, dy: -12, anchor: "start" },
  { code: "OM", lon: 58.4, lat: 23.6, dx: 0, dy: 26 },
];

/** A rough coastline, only to know where the land's dim lights go. No borders are drawn. */
const COAST: [number, number][] = [
  [-17, 13],
  [-17, 21],
  [-16, 24],
  [-13, 27.7],
  [-10, 29.5],
  [-9.8, 31.5],
  [-6.9, 34],
  [-5.9, 35.8],
  [-2, 35.1],
  [0, 35.9],
  [3, 36.8],
  [7, 37],
  [10, 37.3],
  [11, 37],
  [10.6, 35.8],
  [10.1, 34.3],
  [11.2, 33.2],
  [13.2, 32.9],
  [15.3, 32.3],
  [15.7, 31.4],
  [18, 30.5],
  [20, 31],
  [20.1, 32.3],
  [21.7, 32.9],
  [23.2, 32.3],
  [25, 31.7],
  [29, 30.9],
  [31, 31.5],
  [32.3, 31.2],
  [34.2, 31.3],
  [35, 32.8],
  [35.9, 34.6],
  [35.8, 36],
  [36.2, 36.8],
  [42, 37.2],
  [44.8, 37.2],
  [46, 35.5],
  [45.5, 34],
  [47.7, 31],
  [48.5, 30],
  [48, 29.5],
  [48.2, 28.5],
  [50, 26.8],
  [50.2, 25.7],
  [50.8, 24.8],
  [51.2, 26.1],
  [51.6, 25.2],
  [51.5, 24.3],
  [54, 24.2],
  [56.1, 26],
  [56.4, 24.6],
  [58.6, 23.6],
  [59.8, 22.4],
  [58, 20.4],
  [57.7, 18.9],
  [55.2, 17.5],
  [52.2, 15.6],
  [48.7, 14],
  [45, 12.8],
  [43.5, 12.7],
  [42.8, 15],
  [42.6, 16.5],
  [40.9, 19.2],
  [39.1, 21.3],
  [38.4, 23.7],
  [36.5, 26],
  [35, 28],
  [34.9, 29.5],
  [34.3, 27.9],
  [32.6, 29.9],
  [33.6, 27.8],
  [34.2, 26],
  [35.5, 24],
  [35.6, 22.5],
  [37.2, 21],
  [37.3, 19],
  [38.6, 18],
  [39.5, 15.5],
  [40, 13],
];

function onLand(lon: number, lat: number) {
  let inside = false;
  for (let i = 0, j = COAST.length - 1; i < COAST.length; j = i++) {
    const [xi, yi] = COAST[i];
    const [xj, yj] = COAST[j];
    if (yi > lat !== yj > lat && lon < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

const LAND = (() => {
  let d = "";
  for (let lat = 13; lat < 37.4; lat += 0.8) {
    for (let lon = -17; lon < 60; lon += 0.9) {
      if (!onLand(lon, lat)) continue;
      const { x, y } = project(lon, lat);
      d += `M${x.toFixed(1)} ${y.toFixed(1)}h2.6v2.6h-2.6z`;
    }
  }
  return d;
})();

function play(root: HTMLElement) {
  const q = gsap.utils.selector(root);
  const map = q<SVGSVGElement>("[data-map]")[0];
  const count = q<HTMLElement>("[data-count]")[0];
  const lights = q<SVGGElement>("[data-capital]");
  const total = lights.length;
  const seen = { n: 0 };
  const flight = { p: 0 };
  // On narrow screens the map is wider than the window: fly from Morocco to Oman.
  const spare = () => Math.max(0, map.getBoundingClientRect().width - map.parentElement!.clientWidth);
  const place = () => {
    gsap.set(map, { x: -spare() * flight.p });
  };
  const write = () => {
    count.textContent = String(Math.round(seen.n));
    // Each light follows the count itself, so the two can never disagree.
    lights.forEach((light, i) => {
      const on = gsap.utils.clamp(0, 1, (seen.n - i - 0.25) * 2);
      gsap.set(light, { opacity: on, scale: on, transformOrigin: "0px 0px" });
    });
  };
  gsap
    .timeline({ defaults: { ease: "none" }, scrollTrigger: scrollStory(root, place) })
    .fromTo(map, { opacity: 0.4 }, { opacity: 1, duration: 0.4 }, 0)
    .to(flight, { p: 1, duration: 3, onUpdate: place }, 0.4)
    .fromTo(seen, { n: 0 }, { n: total, duration: 3, onUpdate: write }, 0.4)
    .to({}, { duration: 0.6 });
  write();
  // Sections above change height (data arriving, a tab opened), which moves this one: measure again.
  let height = document.body.offsetHeight;
  const measure = gsap.delayedCall(0.2, () => ScrollTrigger.refresh()).pause();
  const ro = new ResizeObserver(() => {
    if (document.body.offsetHeight === height) return;
    height = document.body.offsetHeight;
    measure.restart(true);
  });
  ro.observe(document.body);
  return () => {
    ro.disconnect();
    measure.kill();
    count.textContent = String(total);
    gsap.set([map, ...lights], { clearProps: "all" });
  };
}

/** From one city to the whole region: a light for every country Rasd searches. */
export function RegionMap() {
  const { t, dir } = useI18n();
  const r = t.site.region;
  const root = useRef<HTMLElement>(null);
  useStory(root, play);

  return (
    <section ref={root} className="relative bg-ink-950 text-paper cinema:h-[330svh]">
      <div className={STAGE}>
        <div className="mx-auto flex h-full max-w-6xl flex-col px-4 py-16 md:px-6 cinema:justify-center cinema:py-6">
          <div className="flex flex-wrap items-end justify-between gap-x-10 gap-y-4">
            <div className="max-w-2xl">
              <h2 className="text-3xl font-bold leading-[1.35] text-balance ltr:leading-tight md:text-5xl md:leading-[1.35]">{r.title}</h2>
            </div>
            <p className="flex items-end gap-3">
              <span data-count className="font-display text-7xl font-bold leading-none text-signal-400 tabular-nums">
                {CAPITALS.length}
              </span>
              <span className="max-w-36 pb-1 text-mist-300">{r.count}</span>
            </p>
          </div>
          <div className="mt-8 overflow-hidden" dir="ltr">
            <svg
              data-map
              viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
              className="block w-full overflow-visible cinema:w-[max(100%,56rem)] cinema:max-w-none"
              aria-hidden
            >
              <path d={LAND} className="fill-mist-300/30" />
              {CAPITALS.map((c) => {
                const { x, y } = project(c.lon, c.lat);
                return (
                  <g key={c.code} transform={`translate(${x} ${y})`}>
                    <g data-capital>
                      <circle r="15" className="fill-signal-400/25" />
                      <circle r="5" className="fill-signal-400 stroke-paper" strokeWidth="1.5" />
                      <text
                        x={c.dx}
                        y={c.dy}
                        textAnchor={c.anchor ? ((c.anchor === "start") === (dir === "ltr") ? "start" : "end") : "middle"}
                        direction={dir}
                        className="hidden fill-paper font-display text-[15px] font-semibold md:block cinema:block"
                        stroke="#100619"
                        strokeWidth="4"
                        paintOrder="stroke"
                      >
                        {r.countries[c.code]}
                      </text>
                    </g>
                  </g>
                );
              })}
            </svg>
          </div>
          <ul className="mt-6 flex flex-wrap gap-2 text-sm text-mist-100 md:sr-only cinema:sr-only">
            {CAPITALS.map((c) => (
              <li key={c.code} className="rounded-full border border-white/15 px-3 py-1">
                {r.countries[c.code]}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}
