import gsap from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";
import { useEffect, type RefObject } from "react";

// What every scroll-driven scene of the home page shares.

/** Same condition as the `cinema` variant in globals.css. */
const CINEMA = "(prefers-reduced-motion: no-preference) and (min-height: 620px)";

/** The part of a scene that stays on screen under the header while its section scrolls by. */
export const STAGE =
  "relative cinema:sticky cinema:top-[4.5rem] cinema:h-[calc(100svh-4.5rem)] cinema:overflow-hidden cinema:md:top-20 cinema:md:h-[calc(100svh-5rem)]";

const headerHeight = () => document.querySelector("header")?.offsetHeight ?? 0;

/**
 * Ties a timeline to the scroll distance during which a section's stage is held. Distances that depend on the screen
 * are not tweened directly: `place` reads them live, on every update and after a resize. (GSAP's own way,
 * invalidateOnRefresh, would show every light that has not come on yet.)
 */
export const scrollStory = (root: HTMLElement, place?: () => void): ScrollTrigger.Vars => ({
  trigger: root,
  start: () => `top ${headerHeight()}`,
  end: "bottom bottom",
  scrub: 0.7,
  onRefresh: place,
});

/** Runs `play` while the visitor's screen and settings allow motion; everything it animates is undone after. */
export function useStory(ref: RefObject<HTMLElement | null>, play: (root: HTMLElement) => void | (() => void)) {
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof window.matchMedia !== "function") return;
    gsap.registerPlugin(ScrollTrigger);
    const mm = gsap.matchMedia(el);
    mm.add(CINEMA, () => play(el));
    return () => mm.revert();
  }, [ref, play]);
}
