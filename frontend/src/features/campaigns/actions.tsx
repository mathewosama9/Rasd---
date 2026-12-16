"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Copy, Download, MoreHorizontal, Pause, Play, RotateCcw, Square, Trash2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { DropdownMenu as RMenu } from "radix-ui";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { useConfirm } from "@/components/ui/confirm";
import { Tip } from "@/components/ui/primitives";
import { ACTIVE } from "@/hooks/queries";
import { useI18n } from "@/i18n/provider";
import { api, download } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { Campaign } from "@/types/api";

type Action = "start" | "pause" | "resume" | "cancel" | "retry" | "duplicate" | "delete";

const ITEM =
  "flex cursor-pointer select-none items-center gap-2.5 rounded-md px-2.5 py-2 text-sm outline-none data-[highlighted]:bg-muted data-[disabled]:pointer-events-none data-[disabled]:opacity-50 [&_svg]:size-4";

/**
 * One clear next step for the campaign's state (start, pause, resume or retry) and everything else
 * (cancel, duplicate, export, delete) under a "⋯" menu, so the header never shows a row of seven buttons.
 */
export function CampaignActions({ c, compact = false }: { c: Campaign; compact?: boolean }) {
  const { t, locale } = useI18n();
  const qc = useQueryClient();
  const router = useRouter();
  const confirm = useConfirm();
  const labels: Record<Action, string> = {
    start: t.campaigns.start,
    pause: t.campaigns.pause,
    resume: t.campaigns.resume,
    cancel: t.campaigns.cancelRun,
    retry: t.campaigns.retry,
    duplicate: t.campaigns.duplicate,
    delete: t.campaigns.delete,
  };
  const act = useMutation({
    mutationFn: (action: Action) =>
      action === "delete"
        ? api(`/campaigns/${c.id}`, { method: "DELETE" })
        : api<Campaign>(`/campaigns/${c.id}/${action}`, { method: "POST" }),
    onSuccess: (res, action) => {
      qc.invalidateQueries({ queryKey: ["campaigns"] });
      qc.invalidateQueries({ queryKey: ["campaign", c.id] });
      qc.invalidateQueries({ queryKey: ["campaign-events", c.id] });
      if (action === "duplicate" && res && typeof res === "object" && "id" in res) router.push(`/app/campaigns/${(res as Campaign).id}`);
      if (action === "delete") router.push("/app/campaigns");
      toast.success(`${labels[action]} ✓`);
    },
    onError: (e: Error) => toast.error(e.message),
  });
  // Cancel and delete can't be undone: ask first.
  const run = async (action: Action) => {
    if (action === "cancel" && !(await confirm({ description: t.confirm.cancelCampaign.replace("{name}", c.name), destructive: true, confirmLabel: labels.cancel }))) return;
    if (action === "delete" && !(await confirm({ description: t.confirm.deleteCampaign.replace("{name}", c.name), destructive: true, confirmLabel: labels.delete }))) return;
    act.mutate(action);
  };
  const exportAs = (format: "csv" | "xlsx") =>
    download(`/exports/campaigns/${c.id}`, { format }).catch((e: Error) => toast.error(e.message));

  const running = ACTIVE.includes(c.status);
  const primary: { key: Action; icon: React.ReactNode; accent?: boolean } | null =
    c.status === "draft"
      ? { key: "start", icon: <Play className="rtl:rotate-180" />, accent: true }
      : c.status === "paused"
        ? { key: "resume", icon: <Play className="rtl:rotate-180" />, accent: true }
        : running
          ? { key: "pause", icon: <Pause /> }
          : ["failed", "partially_completed", "cancelled"].includes(c.status)
            ? { key: "retry", icon: <RotateCcw /> }
            : null;
  const canCancel = running || c.status === "paused" || c.status === "draft";

  return (
    <div className="flex items-center gap-1.5">
      {primary ? (
        compact ? (
          <Tip content={labels[primary.key]}>
            <Button size="icon" variant="ghost" aria-label={labels[primary.key]} disabled={act.isPending} onClick={() => run(primary.key)}>
              {primary.icon}
            </Button>
          </Tip>
        ) : (
          <Button size="sm" variant={primary.accent ? "accent" : "outline"} disabled={act.isPending} onClick={() => run(primary.key)}>
            {primary.icon} {labels[primary.key]}
          </Button>
        )
      ) : null}
      {compact ? null : (
        <Button size="sm" variant="outline" onClick={() => exportAs("xlsx")}>
          <Download /> {t.campaigns.exportResults}
        </Button>
      )}
      <RMenu.Root dir={locale === "ar" ? "rtl" : "ltr"}>
        <RMenu.Trigger asChild>
          <Button size="icon" variant="ghost" aria-label={t.nav.more} disabled={act.isPending}>
            <MoreHorizontal />
          </Button>
        </RMenu.Trigger>
        <RMenu.Portal>
          <RMenu.Content align="end" sideOffset={6} className="z-50 min-w-52 rounded-xl border bg-card p-1.5 text-card-foreground shadow-xl">
            <RMenu.Item className={ITEM} onSelect={() => exportAs("xlsx")}>
              <Download /> {t.monitor.xlsxReport}
            </RMenu.Item>
            <RMenu.Item className={ITEM} onSelect={() => exportAs("csv")}>
              <Download /> CSV
            </RMenu.Item>
            <RMenu.Item className={ITEM} onSelect={() => run("duplicate")}>
              <Copy /> {labels.duplicate}
            </RMenu.Item>
            <RMenu.Separator className="my-1 h-px bg-border" />
            {canCancel ? (
              <RMenu.Item className={cn(ITEM, "text-destructive")} onSelect={() => void run("cancel")}>
                <Square /> {labels.cancel}
              </RMenu.Item>
            ) : null}
            {!running ? (
              <RMenu.Item className={cn(ITEM, "text-destructive")} onSelect={() => void run("delete")}>
                <Trash2 /> {labels.delete}
              </RMenu.Item>
            ) : null}
          </RMenu.Content>
        </RMenu.Portal>
      </RMenu.Root>
    </div>
  );
}
