import type { Metadata, Viewport } from "next";
import { IBM_Plex_Mono, Readex_Pro, Sora } from "next/font/google";

import { Providers } from "@/components/providers";
import { SITE_URL } from "@/lib/site";

import "./globals.css";

// Rasd brand fonts (Rasd-Brand-Kit): Readex Pro for Arabic headings and text, Sora for English, IBM Plex Mono for numbers.
const readex = Readex_Pro({ variable: "--font-readex", subsets: ["arabic", "latin"], weight: ["300", "400", "500", "600", "700"], display: "swap" });
const sora = Sora({ variable: "--font-sora", subsets: ["latin"], weight: ["400", "500", "600", "700"], display: "swap" });
const plexMono = IBM_Plex_Mono({ variable: "--font-plex-mono", subsets: ["latin"], weight: ["400", "500", "600"], display: "swap" });

export const metadata: Metadata = {
  metadataBase: new URL(SITE_URL),
  title: { default: "رصد · رادار العملاء", template: "%s · رصد" },
  description: "رصد يجد الشركات التي تحتاج إلى خدمتك، ويجمع أرقامها وواتسابها، ويوضح لك لماذا تحتاجك كل واحدة منها.",
  applicationName: "Rasd",
};

export const viewport: Viewport = {
  // Dark is the default theme, so the browser chrome matches it.
  themeColor: "#100619",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="ar" dir="rtl" suppressHydrationWarning className={`${readex.variable} ${sora.variable} ${plexMono.variable} h-full antialiased`}>
      <body className="min-h-full">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
