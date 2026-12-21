// Track D: the "writing pattern change" tag with its top signals in plain Hebrew (IMP-1b, STY-4).
// The distress tag and its reason are drawn by B's <TriggerTags> from the `distress` trigger,
// so they are not repeated here.
//
// Pass `triggers` (the row's triggers) when you have them: the tag is then drawn from the
// `style` trigger's signals_json with no extra IPC call, so an Important mail whose only
// trigger is the style flag always shows why. Without `triggers` the tag fetches get_style.
// Markup is phrasing content only (<span>), so it is valid inside a row <button>.
import { PenLine } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { useAsync } from "@/hooks/useAsync";
import type { Trigger } from "@/types";
import { styApi } from "./api";
import { describeSignal, parseSignals, topSignals } from "./signals";
import { styHe } from "./strings.he";
import type { StyleSignal } from "./types";
import { useIngestTick } from "./useIngestTick";

type Props = { mailId: string; compact?: boolean; triggers?: Trigger[] };

export function StyleTag({ mailId, compact = false, triggers }: Props) {
  if (triggers) {
    const style = triggers.find((t) => t.type === "style");
    return style ? <StyleTagView signals={parseSignals(style.signals_json)} compact={compact} /> : null;
  }
  return <StyleTagFetched mailId={mailId} compact={compact} />;
}

function StyleTagFetched({ mailId, compact }: { mailId: string; compact: boolean }) {
  const tick = useIngestTick();
  const { data } = useAsync(() => styApi.getStyle(mailId), [mailId, tick]);
  if (!data?.flagged) return null;
  return <StyleTagView signals={data.signals} compact={compact} />;
}

function StyleTagView({ signals, compact }: { signals: StyleSignal[]; compact: boolean }) {
  const all = topSignals(signals, 99);
  const lines = all.map(describeSignal);
  const shown = lines.slice(0, compact ? 1 : 3);
  const badge = (
    <Badge variant="style" title={lines.join("\n") || undefined}>
      <PenLine className="size-3" aria-hidden />
      {styHe.styleTag}
      {compact && shown.length > 0 && <span className="sr-only">: {shown[0]}</span>}
    </Badge>
  );
  if (compact) return badge;
  return (
    <span className="inline-flex flex-wrap items-baseline gap-2">
      {badge}
      {shown.length > 0 && (
        <span className="text-sm text-muted-foreground">
          {shown.join(" · ")}
          {lines.length > shown.length && ` · ${styHe.moreSignals(lines.length - shown.length)}`}
        </span>
      )}
    </span>
  );
}
