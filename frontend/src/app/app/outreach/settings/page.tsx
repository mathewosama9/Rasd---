import type { Metadata } from "next";

import { OutreachSettingsPage } from "@/features/outreach/settings-page";
import { dictionaries } from "@/i18n/dictionaries";

export const metadata: Metadata = { title: dictionaries.ar.outreachHub.settings.title };

export default function Page() {
  return <OutreachSettingsPage />;
}
