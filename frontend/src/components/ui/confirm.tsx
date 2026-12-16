"use client";

import { createContext, useCallback, useContext, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/primitives";
import { useI18n } from "@/i18n/provider";

export interface ConfirmOptions {
  title?: string;
  description?: string;
  confirmLabel?: string;
  /** Red confirm button for actions that delete, cancel, or cost money. */
  destructive?: boolean;
}

type Ask = (opts: ConfirmOptions | string) => Promise<boolean>;

const ConfirmContext = createContext<Ask | null>(null);

/**
 * In-app replacement for `window.confirm`:
 *   const confirm = useConfirm();
 *   if (await confirm({ description: "…", destructive: true })) doIt();
 */
export function ConfirmProvider({ children }: { children: React.ReactNode }) {
  const { t } = useI18n();
  const [opts, setOpts] = useState<ConfirmOptions | null>(null);
  const resolver = useRef<((v: boolean) => void) | null>(null);

  const ask = useCallback<Ask>((o) => {
    resolver.current?.(false);
    setOpts(typeof o === "string" ? { description: o } : o);
    return new Promise<boolean>((resolve) => {
      resolver.current = resolve;
    });
  }, []);

  const close = (v: boolean) => {
    resolver.current?.(v);
    resolver.current = null;
    setOpts(null);
  };

  return (
    <ConfirmContext.Provider value={ask}>
      {children}
      <Dialog
        open={!!opts}
        onOpenChange={(o) => !o && close(false)}
        title={opts?.title ?? t.common.areYouSure}
        description={opts?.description}
        footer={
          <>
            <Button variant="outline" onClick={() => close(false)}>
              {t.common.cancel}
            </Button>
            <Button variant={opts?.destructive ? "destructive" : "default"} onClick={() => close(true)} autoFocus>
              {opts?.confirmLabel ?? t.common.confirm}
            </Button>
          </>
        }
      >
        {null}
      </Dialog>
    </ConfirmContext.Provider>
  );
}

export function useConfirm(): Ask {
  const ask = useContext(ConfirmContext);
  // Outside the provider (tests, isolated renders) fall back to the browser dialog.
  return ask ?? (async (o) => window.confirm(typeof o === "string" ? o : (o.description ?? o.title ?? "")));
}
