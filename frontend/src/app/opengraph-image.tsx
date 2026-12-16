import { ImageResponse } from "next/og";

import { EMBER } from "@/components/brand/logo";
import { WordmarkEnDescriptor } from "@/components/brand/wordmarks";

export const alt = "رصد · رادار العملاء — Rasd · Client Radar: your next clients, on the radar";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

// The OG renderer has no Arabic font by default, so the card uses the English lockup (outlined, no font needed)
// on Aubergine with the brand radar grid. Colours: Rasd-Brand-Kit/02_Colors.
const DISC = "M0 0 V-100 A100 100 0 0 1 100 0 Z";

export default function OpengraphImage() {
  const tiles: { x: number; y: number }[] = [];
  for (let y = 0; y < 8; y++) for (let x = 0; x < 15; x++) tiles.push({ x: x * 84 + 12, y: y * 84 + 72 });
  return new ImageResponse(
    (
      <div style={{ width: "100%", height: "100%", display: "flex", background: "#1A0B2E", position: "relative" }}>
        <svg width="1200" height="630" viewBox="0 0 1200 630" style={{ position: "absolute", inset: 0 }}>
          {tiles.map((t, i) => (
            <path key={i} d={DISC} transform={`translate(${t.x},${t.y}) scale(0.5)`} fill="#24113F" />
          ))}
        </svg>
        <div style={{ display: "flex", flexDirection: "column", justifyContent: "center", padding: "0 96px" }}>
          <WordmarkEnDescriptor signal={EMBER} ink="#F6F1EA" descriptorFill="#B9A9D9" width={560} height={154} />
          <div style={{ marginTop: 64, fontSize: 60, fontWeight: 700, color: "#F6F1EA", maxWidth: 900 }}>
            Your next clients, on the radar.
          </div>
          <div style={{ marginTop: 20, fontSize: 30, color: "#B9A9D9", maxWidth: 860 }}>
            Businesses that need what you sell, with their phone, WhatsApp and a reason to reach out.
          </div>
        </div>
      </div>
    ),
    size,
  );
}
