import { useEffect, useState } from "react";
import { events } from "@/api";

/** Changes on every `mail://ingested`, so a component refetches after a run. */
export function useIngestTick(): number {
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let off: (() => void) | undefined;
    let alive = true;
    void events.onIngested(() => setTick((t) => t + 1)).then((u) => {
      if (alive) off = u;
      else u();
    });
    return () => {
      alive = false;
      off?.();
    };
  }, []);
  return tick;
}
