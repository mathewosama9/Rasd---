// The city seen from above at night, drawn on a canvas: every lot is a business. Pure drawing, no React.

export const FOUND = 148;
export const READY = 63;

/** Everything the scroll timeline moves. Each value goes from 0 to 1 unless noted. */
export interface CityState {
  /** City lights coming on. */
  lights: number;
  /** Wave that keeps only the matching businesses. */
  find: number;
  /** Wave that keeps only the ones you can contact. */
  ready: number;
  /** Camera flight from the whole city to one building. */
  focus: number;
  /** Lines from that building to its reasons. */
  pins: number;
  /** Darkens the map behind the message. */
  dim: number;
  /** Lines from you to every business you can contact. */
  links: number;
}

export const initialState = (): CityState => ({ lights: 0, find: 0, ready: 0, focus: 0, pins: 0, dim: 0, links: 0 });

export interface View {
  width: number;
  height: number;
  /** Where the radar's centre sits on screen. */
  ox: number;
  oy: number;
  /** World units to pixels. */
  scale: number;
  pointer: { x: number; y: number } | null;
  /** Screen offsets from the building to each reason; empty when they are listed in the text instead. */
  pins: { x: number; y: number }[];
}

interface Lot {
  x: number;
  y: number;
  w: number;
  h: number;
  /** Distance to the centre, 0..1. */
  d: number;
  angle: number;
  tone: number;
  kind: 0 | 1 | 2 | 3; // other, found, reachable, the one we visit
}

const RADIUS = 1000;
const PITCH = 25;
const TILT = -0.3;
const ZOOM = 6.5;
const LAVENDER = "185,169,217";
const SAND = "246,241,234";
const EMBER = "240,74,29";

const clamp = (v: number) => Math.min(1, Math.max(0, v));
const mix = (a: number, b: number, t: number) => a + (b - a) * t;

/** Deterministic, so every visit shows the same city. */
function random(seed: number) {
  let a = seed;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function buildCity(): Lot[] {
  const rnd = random(7);
  const lots: Lot[] = [];
  const n = Math.floor(RADIUS / PITCH);
  for (let i = -n; i <= n; i++) {
    for (let j = -n; j <= n; j++) {
      // Streets every few lots, one wide avenue each way, and a dry valley winding through.
      if (i % 5 === 0 || j % 4 === 0 || Math.abs(i - 11) < 2 || Math.abs(j + 9) < 1) continue;
      const x = i * PITCH + (rnd() - 0.5) * 4;
      const y = j * PITCH + (rnd() - 0.5) * 4;
      const r = Math.hypot(x, y);
      const valley = Math.abs(x + 330 + Math.sin(y / 190) * 90);
      if (r > RADIUS || r < 45 || valley < 34 || rnd() < 0.14) continue;
      lots.push({ x, y, w: 11 + rnd() * 10, h: 11 + rnd() * 10, d: r / RADIUS, angle: Math.atan2(y, x), tone: rnd(), kind: 0 });
    }
  }
  // Matches are spread over the part of the city every screen can see, closer ones first.
  const near = lots.filter((l) => l.d > 0.08 && l.d < 0.55);
  for (let i = near.length - 1; i > 0; i--) {
    const j = Math.floor(rnd() * (i + 1));
    [near[i], near[j]] = [near[j], near[i]];
  }
  const found = near.slice(0, FOUND).sort((a, b) => a.d - b.d);
  found.forEach((l, i) => (l.kind = i < READY ? 2 : 1));
  // The two kinds should not split into an inner and an outer ring.
  for (let i = 0; i < READY; i += 2) {
    const k = READY + Math.floor(rnd() * (FOUND - READY));
    if (found[k].kind === 1) {
      found[k].kind = 2;
      found[i].kind = 1;
    }
  }
  const visit = found.find((l) => l.kind === 2 && l.d > 0.14)!;
  visit.kind = 3;
  visit.w = visit.h = 18;
  return lots;
}

export function drawCity(ctx: CanvasRenderingContext2D, lots: Lot[], s: CityState, v: View, time: number) {
  const target = lots.find((l) => l.kind === 3)!;
  const zoom = mix(1, ZOOM, s.focus * s.focus);
  const k = v.scale * zoom;
  const cx = target.x * s.focus;
  const cy = target.y * s.focus;
  const cos = Math.cos(TILT);
  const sin = Math.sin(TILT);
  const toScreen = (x: number, y: number) => ({
    x: v.ox + ((x - cx) * cos - (y - cy) * sin) * k,
    y: v.oy + ((x - cx) * sin + (y - cy) * cos) * k,
  });
  const you = toScreen(0, 0);
  const wide = 1 - s.focus;
  const sweep = (time * 0.75) % (Math.PI * 2);

  ctx.clearRect(0, 0, v.width, v.height);

  // Radar: rings and the sweeping beam around you.
  if (wide > 0.01) {
    ctx.lineWidth = 1;
    for (const r of [0.14, 0.28, 0.42, 0.58, 0.76]) {
      ctx.strokeStyle = `rgba(${LAVENDER},${0.16 * wide})`;
      ctx.beginPath();
      ctx.arc(you.x, you.y, r * RADIUS * k, 0, Math.PI * 2);
      ctx.stroke();
    }
    const beam = ctx.createConicGradient(sweep + TILT, you.x, you.y);
    beam.addColorStop(0, `rgba(${EMBER},0)`);
    beam.addColorStop(0.84, `rgba(${EMBER},0)`);
    beam.addColorStop(1, `rgba(${EMBER},${0.24 * wide})`);
    ctx.fillStyle = beam;
    ctx.beginPath();
    ctx.arc(you.x, you.y, 0.76 * RADIUS * k, 0, Math.PI * 2);
    ctx.fill();
  }

  // Lines from you to everyone you can contact, each carrying a spark.
  if (s.links > 0) {
    for (const l of lots) {
      if (l.kind < 2) continue;
      const p = toScreen(l.x, l.y);
      const t = clamp(s.links * 1.6 - l.d);
      if (!t) continue;
      const bend = { x: (you.x + p.x) / 2 - (p.y - you.y) * 0.18, y: (you.y + p.y) / 2 + (p.x - you.x) * 0.18 };
      const at = (u: number) => ({
        x: (1 - u) ** 2 * you.x + 2 * u * (1 - u) * bend.x + u * u * p.x,
        y: (1 - u) ** 2 * you.y + 2 * u * (1 - u) * bend.y + u * u * p.y,
      });
      ctx.strokeStyle = `rgba(${EMBER},0.34)`;
      ctx.beginPath();
      ctx.moveTo(you.x, you.y);
      for (let u = 0.08; u < t; u += 0.08) {
        const q = at(u);
        ctx.lineTo(q.x, q.y);
      }
      const end = at(t);
      ctx.lineTo(end.x, end.y);
      ctx.stroke();
      if (t === 1) {
        const q = at((time * 0.35 + l.tone) % 1);
        ctx.fillStyle = `rgba(${SAND},0.9)`;
        ctx.fillRect(q.x - 1.25, q.y - 1.25, 2.5, 2.5);
      }
    }
  }

  // The buildings.
  const reach = 40 * k;
  for (const l of lots) {
    const p = toScreen(l.x, l.y);
    if (p.x < -reach || p.x > v.width + reach || p.y < -reach || p.y > v.height + reach) continue;
    const found = clamp((s.find * 1.2 - l.d) / 0.14);
    const ready = clamp((s.ready * 0.8 - l.d) / 0.12);

    const base = 0.1 + l.tone * 0.14 + s.lights * (l.tone > 0.45 ? 0.5 * l.tone : 0.08);
    let behind = (sweep - l.angle) % (Math.PI * 2);
    if (behind < 0) behind += Math.PI * 2;
    let alpha = base + Math.exp(-behind * 2.2) * 0.45 * wide;
    if (v.pointer) alpha += Math.exp(-((p.x - v.pointer.x) ** 2 + (p.y - v.pointer.y) ** 2) / 9000) * 0.6 * wide;
    let color = l.tone > 0.8 ? SAND : LAVENDER;
    let grow = 1;

    if (l.kind === 0) alpha = mix(alpha, 0.07, found);
    else {
      alpha = mix(alpha, 0.95, found);
      if (found > 0.5) color = SAND;
      grow += found * 0.15 + Math.sin(found * Math.PI) * 0.8;
      if (l.kind === 1) {
        alpha = mix(alpha, 0.12, ready);
        grow = mix(grow, 0.9, ready);
      } else {
        if (ready > 0.3) color = EMBER;
        grow += Math.sin(ready * Math.PI) * 1.1 + ready * 0.15;
        if (ready > 0) {
          const halo = (l.kind === 3 ? 26 : 17) * k * (1 + Math.sin(time * 2 + l.tone * 9) * 0.12);
          const glow = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, halo);
          glow.addColorStop(0, `rgba(${EMBER},${0.42 * ready * (l.kind === 3 ? 1 : wide * 0.8 + 0.2) * (1 - s.dim * 0.7)})`);
          glow.addColorStop(1, `rgba(${EMBER},0)`);
          ctx.fillStyle = glow;
          ctx.fillRect(p.x - halo, p.y - halo, halo * 2, halo * 2);
        }
      }
    }
    if (l.kind !== 3) alpha *= 1 - s.focus * 0.45;
    alpha *= 1 - s.dim * (l.kind === 3 ? 0.6 : 0.75);

    const w = l.w * k * grow;
    const h = l.h * k * grow;
    ctx.save();
    ctx.translate(p.x, p.y);
    ctx.rotate(TILT);
    ctx.fillStyle = `rgba(${color},${clamp(alpha)})`;
    if (zoom > 1.6) {
      ctx.beginPath();
      ctx.roundRect(-w / 2, -h / 2, w, h, 1.6 * k);
      ctx.fill();
      // Close up, roofs show an inner edge.
      ctx.strokeStyle = `rgba(16,6,25,${0.35 * s.focus})`;
      ctx.lineWidth = 0.7 * k;
      ctx.strokeRect(-w / 2 + 2.4 * k, -h / 2 + 2.4 * k, w - 4.8 * k, h - 4.8 * k);
    } else ctx.fillRect(-w / 2, -h / 2, w, h);
    ctx.restore();
  }

  // Rings and reason lines around the building we visit.
  if (s.focus > 0.6) {
    const p = toScreen(target.x, target.y);
    const near = (s.focus - 0.6) / 0.4;
    for (let i = 0; i < 2; i++) {
      const u = (time * 0.32 + i / 2) % 1;
      ctx.strokeStyle = `rgba(${EMBER},${(1 - u) * 0.5 * near * (1 - s.dim)})`;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(p.x, p.y, (12 + u * 24) * k, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.strokeStyle = `rgba(${SAND},${0.55 * (1 - s.dim)})`;
    ctx.lineWidth = 1.25;
    v.pins.forEach((pin, i) => {
      const t = clamp(s.pins * v.pins.length - i);
      if (!t) return;
      ctx.beginPath();
      ctx.moveTo(p.x, p.y);
      ctx.lineTo(p.x + pin.x * t, p.y + pin.y * t);
      ctx.stroke();
    });
  }

  // You.
  if (wide > 0.01) {
    ctx.fillStyle = `rgba(${EMBER},${wide})`;
    ctx.beginPath();
    ctx.arc(you.x, you.y, 6 + s.links * 3, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = `rgba(${SAND},${0.9 * wide})`;
    ctx.lineWidth = 2;
    ctx.stroke();
  }
}
