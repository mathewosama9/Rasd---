import type { Metadata } from "next";

import { OutreachQueuePage } from "@/features/outreach/queue";
import { dictionaries } from "@/i18n/dictionaries";

export const metadata: Metadata = { title: dictionaries.ar.nav.outreach };

export default function Page() {
  return <OutreachQueuePage />;
}
