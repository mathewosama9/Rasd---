"use client";

import { Bell, BellOff, BellRing, Mail } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/i18n/provider";

type Perm = NotificationPermission | "unsupported";

function readPermission(): Perm {
  if (typeof window === "undefined" || !("Notification" in window)) return "unsupported";
  return Notification.permission;
}

/** Tells the customer the campaign keeps running without them and offers a browser notification on completion. */
export function WaitCard() {
  const { t } = useI18n();
  // Rendered only after the campaign has loaded on the client, so reading the browser API here is safe.
  const [perm, setPerm] = useState<Perm>(readPermission);

  const ask = async () => {
    try {
      setPerm(await Notification.requestPermission());
    } catch {
      setPerm(readPermission());
    }
  };

  return (
    <div className="flex flex-col gap-3 rounded-lg border border-rasd-500/30 bg-rasd-50 p-4 sm:flex-row sm:items-center dark:bg-rasd-500/10">
      <Mail className="hidden size-5 shrink-0 text-rasd-600 sm:block dark:text-rasd-300" aria-hidden />
      <div className="min-w-0 flex-1">
        <p className="font-medium">{t.monitor.waitTitle}</p>
        <p className="text-sm text-muted-foreground">{t.monitor.waitBody}</p>
      </div>
      <div className="flex flex-wrap gap-2">
        {perm === "default" ? (
          <Button size="sm" onClick={ask}>
            <Bell aria-hidden /> {t.monitor.enableNotify}
          </Button>
        ) : perm === "granted" ? (
          <span className="inline-flex items-center gap-1.5 text-xs text-rasd-700 dark:text-rasd-300">
            <BellRing className="size-3.5" aria-hidden /> {t.monitor.notifyOn}
          </span>
        ) : perm === "denied" ? (
          <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
            <BellOff className="size-3.5" aria-hidden /> {t.monitor.notifyBlocked}
          </span>
        ) : null}
        <Button size="sm" variant="outline" asChild>
          <Link href="/app">{t.monitor.backToDashboard}</Link>
        </Button>
      </div>
    </div>
  );
}

/** Fires a browser notification (and marks the tab title) when a campaign finishes while the tab is in the background. */
export function notifyCampaignDone(title: string, body: string, tabTitle: string, url: string) {
  if (typeof document === "undefined") return;
  if (document.visibilityState === "visible") return;
  const original = document.title;
  document.title = tabTitle;
  const restore = () => {
    if (document.visibilityState === "visible") {
      document.title = original;
      document.removeEventListener("visibilitychange", restore);
    }
  };
  document.addEventListener("visibilitychange", restore);
  try {
    if ("Notification" in window && Notification.permission === "granted") {
      const n = new Notification(title, { body, icon: "/logo.svg", tag: url });
      n.onclick = () => {
        window.focus();
        n.close();
      };
    }
  } catch {
    /* some browsers (Android Chrome) only allow notifications from a service worker */
  }
}
