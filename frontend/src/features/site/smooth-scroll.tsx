"use client";

import gsap from "gsap";
import Lenis from "lenis";
import "lenis/dist/lenis.css";
import { usePathname } from "next/navigation";
import { useEffect, useRef } from "react";

/** Smooth wheel scrolling on the public site, on GSAP's clock. Off for visitors who prefer reduced motion. */
export function SmoothScroll() {
  const lenis = useRef<Lenis | null>(null);
  const pathname = usePathname();

  useEffect(() => {
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches !== false) return;
    const instance = new Lenis({ anchors: true });
    lenis.current = instance;
    const tick = (time: number) => instance.raf(time * 1000);
    gsap.ticker.add(tick);
    return () => {
      gsap.ticker.remove(tick);
      instance.destroy();
      lenis.current = null;
    };
  }, []);

  // Drop leftover momentum on navigation, so it cannot pull the new page away from where Next.js put it.
  useEffect(() => {
    lenis.current?.stop();
    lenis.current?.start();
  }, [pathname]);

  return null;
}
