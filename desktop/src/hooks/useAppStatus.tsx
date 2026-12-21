import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, events } from "@/api";
import type { RunErrorEvent, RunStatus } from "@/types";

interface AppStatusCtx {
  status: RunStatus | null;
  /** Bumped on every ingest, so screens reload their data (APP-5). */
  dataVersion: number;
  lastRunError: RunErrorEvent | null;
  refresh: () => Promise<void>;
  /** Call after a local change (mark handled, rename) so every screen reloads. */
  bump: () => void;
}

const Ctx = createContext<AppStatusCtx | null>(null);

export function AppStatusProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<RunStatus | null>(null);
  const [dataVersion, setDataVersion] = useState(0);
  const [lastRunError, setLastRunError] = useState<RunErrorEvent | null>(null);

  const refresh = useCallback(async () => {
    try {
      setStatus(await api.runStatus());
    } catch {
      /* the banner simply stays as it was */
    }
  }, []);
  const bump = useCallback(() => {
    setDataVersion((v) => v + 1);
    void refresh();
  }, [refresh]);

  useEffect(() => {
    void refresh();
    const un = [
      events.onIngested(() => bump()),
      events.onRunError((e) => {
        setLastRunError(e);
        void refresh();
      }),
      events.onPushResult(() => void refresh()),
      // SCHED-5: the host's scheduler.json changed (run started or ended, request taken).
      events.onSchedulerChanged(() => void refresh()),
    ];
    // Run status also shows time-based info; refresh it now and then.
    const t = window.setInterval(() => void refresh(), 30_000);
    return () => {
      window.clearInterval(t);
      un.forEach((p) => void p.then((f) => f()));
    };
  }, [refresh, bump]);

  return <Ctx.Provider value={{ status, dataVersion, lastRunError, refresh, bump }}>{children}</Ctx.Provider>;
}

export function useAppStatus(): AppStatusCtx {
  const c = useContext(Ctx);
  if (!c) throw new Error("useAppStatus outside AppStatusProvider");
  return c;
}
