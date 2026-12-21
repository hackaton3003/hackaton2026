// Track D: the "writing pattern change" tag with its top signals in plain Hebrew (IMP-1b, STY-4).
// The distress tag and its reason are drawn by B's <TriggerTags> from the `distress` trigger,
// so they are not repeated here. Renders nothing for an unflagged mail.
import { Badge } from "@/components/ui/badge";
import { useAsync } from "@/hooks/useAsync";
import { styApi } from "./api";
import { describeSignal, topSignals } from "./signals";
import { styHe } from "./strings.he";
import { useIngestTick } from "./useIngestTick";

export function StyleTag({ mailId, compact = false }: { mailId: string; compact?: boolean }) {
  const tick = useIngestTick();
  const { data } = useAsync(() => styApi.getStyle(mailId), [mailId, tick]);
  if (!data?.flagged) return null;

  const all = topSignals(data.signals, 99);
  const top = all.slice(0, compact ? 1 : 3);
  const lines = top.map(describeSignal);
  const title = all.map(describeSignal).join("\n");

  if (compact) {
    return (
      <Badge variant="style" title={title}>
        {styHe.styleTag}
      </Badge>
    );
  }
  return (
    <div className="flex flex-wrap items-baseline gap-2">
      <Badge variant="style" title={title}>
        {styHe.styleTag}
      </Badge>
      {lines.length > 0 && (
        <span className="text-sm text-muted-foreground">
          {lines.join(" · ")}
          {all.length > top.length && ` · ${styHe.moreSignals(all.length - top.length)}`}
        </span>
      )}
    </div>
  );
}
