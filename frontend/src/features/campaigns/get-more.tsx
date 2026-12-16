"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { PlusCircle } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle, Input } from "@/components/ui/primitives";
import { useBillingSummary, useMe } from "@/hooks/queries";
import { useI18n } from "@/i18n/provider";
import { api } from "@/lib/api";
import { cn, formatNumber } from "@/lib/utils";
import type { Campaign } from "@/types/api";

const PRESETS = [10, 20, 50];
const MAX = 200;
export const MORE_STATUSES = ["completed", "partially_completed", "cancelled"];

/**
 * "Get more": the client picks how many more leads they want from a finished campaign. Each one delivered costs
 * the usual per-lead credits; nothing here says how they are found.
 */
export function GetMore({ c }: { c: Campaign }) {
  const { t, locale } = useI18n();
  const g = t.getMore;
  const qc = useQueryClient();
  const { data: me } = useMe();
  const { data: billing } = useBillingSummary();
  const [preset, setPreset] = useState<number | null>(PRESETS[0]);
  const [custom, setCustom] = useState("");
  const count = preset ?? Number.parseInt(custom, 10);
  const valid = Number.isInteger(count) && count >= 1 && count <= MAX;

  const more = useMutation({
    mutationFn: (n: number) => api<Campaign>(`/campaigns/${c.id}/more`, { method: "POST", body: { count: n } }),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["campaigns"] });
      qc.invalidateQueries({ queryKey: ["campaign", c.id] });
      qc.invalidateQueries({ queryKey: ["campaign-events", c.id] });
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["billing-summary"] });
      toast.success(res.status === "queued" ? g.started : g.delivered.replace("{n}", formatNumber(count, locale)));
    },
    onError: (e: Error) => toast.error(e.message),
  });

  if (!MORE_STATUSES.includes(c.status) || me?.role === "viewer") return null;
  const metered = !!billing && !billing.billing_exempt && !c.is_demo;
  const cost = valid && billing ? count * billing.credits_per_contact : 0;
  const short = metered && valid && cost > (billing?.balance ?? 0);

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center gap-2">
          <PlusCircle className="size-5 text-rasd-600 dark:text-rasd-300" aria-hidden />
          <CardTitle>{g.title}</CardTitle>
        </div>
        <CardDescription>{g.subtitle}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-center gap-2" role="radiogroup" aria-label={g.howMany}>
          {PRESETS.map((n) => (
            <Button
              key={n}
              type="button"
              size="sm"
              role="radio"
              aria-checked={preset === n}
              variant={preset === n ? "accent" : "outline"}
              onClick={() => setPreset(n)}
            >
              +{formatNumber(n, locale)}
            </Button>
          ))}
          <Input
            type="number"
            inputMode="numeric"
            min={1}
            max={MAX}
            placeholder={g.custom}
            aria-label={g.custom}
            className={cn("h-9 w-32", preset === null && "ring-2 ring-rasd-500")}
            value={custom}
            onFocus={() => setPreset(null)}
            onChange={(e) => {
              setPreset(null);
              setCustom(e.target.value);
            }}
          />
        </div>
        {metered && valid ? (
          <p className="text-sm text-muted-foreground">
            {g.cost.replace("{n}", formatNumber(cost, locale))} · {g.balance.replace("{n}", formatNumber(billing?.balance ?? 0, locale))}
          </p>
        ) : null}
        {!valid && preset === null && custom ? <p className="text-sm text-destructive">{g.invalid.replace("{max}", String(MAX))}</p> : null}
        {short ? (
          <p className="text-sm text-warning">
            {g.notEnough}{" "}
            <Link href="/app/billing" className="font-medium text-primary hover:underline">
              {g.topUp}
            </Link>
          </p>
        ) : null}
        <Button variant="accent" disabled={!valid || short || more.isPending} onClick={() => more.mutate(count)}>
          <PlusCircle aria-hidden /> {g.submit.replace("{n}", valid ? formatNumber(count, locale) : "")}
        </Button>
      </CardContent>
    </Card>
  );
}
