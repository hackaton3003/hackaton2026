import { ShieldAlert } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { he } from "@/strings.he";
import type { Trigger } from "@/types";
import { StyleTag } from "@/features/sty";

export function triggerLabel(t: Trigger): string {
  switch (t.type) {
    case "threat":
      return he.tags.threat(t.score);
    case "urgency":
      return he.tags.urgency(t.score);
    case "keyword":
      return he.tags.keyword(t.keyword);
    case "distress":
      return he.tags.distress(t.score);
    case "injection":
      return he.tags.injection;
    default:
      return "";
  }
}

/**
 * Trigger tags (IMP-6). The `style` tag is drawn by track D's <StyleTag>.
 * With `withReasons`, each tag is followed by its reason (Important view, detail); without it
 * (Inbox rows) the style tag is compact. `triggers` is passed on so <StyleTag> needs no IPC call.
 */
export function TriggerTags({ mailId, triggers, withReasons = false }: { mailId: string; triggers: Trigger[]; withReasons?: boolean }) {
  const own = triggers.filter((t) => t.type !== "style");
  if (withReasons) {
    return (
      <div className="flex flex-col gap-1.5">
        {own.map((t, i) => (
          <div key={i} className="flex flex-wrap items-baseline gap-2">
            <Badge variant={t.type}>
              {t.type === "injection" && <ShieldAlert className="size-3" aria-hidden />}
              {triggerLabel(t)}
            </Badge>
            {t.reason_he && (
              <span dir="auto" className="text-sm text-muted-foreground">
                {t.reason_he}
              </span>
            )}
          </div>
        ))}
        <StyleTag mailId={mailId} triggers={triggers} />
      </div>
    );
  }
  return (
    <div className="flex flex-wrap items-center gap-1">
      {own.map((t, i) => (
        <Badge key={i} variant={t.type} title={t.reason_he ?? undefined}>
          {t.type === "injection" && <ShieldAlert className="size-3" aria-hidden />}
          {triggerLabel(t)}
        </Badge>
      ))}
      <StyleTag mailId={mailId} triggers={triggers} compact />
    </div>
  );
}
