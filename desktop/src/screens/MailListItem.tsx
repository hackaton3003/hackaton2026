import { Paperclip } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { PersonLabel } from "@/components/PersonLabel";
import { TriggerTags } from "@/components/TriggerTags";
import { cn, firstLine, formatDateTime } from "@/lib/utils";
import { he } from "@/strings.he";
import type { MailRow } from "@/types";

/** One Inbox row (APP-1): name or email, subject, date, summary line, tags, burned badge. */
export function MailListItem({ row, selected, onSelect }: { row: MailRow; selected: boolean; onSelect: () => void }) {
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-current={selected ? "true" : undefined}
      className={cn(
        "flex w-full cursor-pointer flex-col gap-1 border-b border-border px-4 py-3 text-start transition-colors duration-150 hover:bg-muted/60",
        selected && "bg-muted",
        row.important && !row.handled_at && "border-s-4 border-s-threat",
      )}
    >
      <div className="flex items-center gap-2 text-sm">
        <PersonLabel name={row.person_name} email={row.person_email} className="min-w-0 truncate font-semibold" />
        <bdi className="ms-auto shrink-0 text-xs text-muted-foreground tabular-nums">{formatDateTime(row.original_sent_at)}</bdi>
      </div>
      <div dir="auto" className="truncate font-semibold">
        {row.subject || he.common.none}
      </div>
      {row.summary_he && (
        <div dir="auto" className="truncate text-sm text-muted-foreground">
          {firstLine(row.summary_he)}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-1">
        {row.analysis_state === "pending_analysis" && <Badge variant="warn">{he.tags.pending}</Badge>}
        {row.analysis_state === "failed" && <Badge variant="threat">{he.tags.failed}</Badge>}
        {row.important && <TriggerTags mailId={row.gmail_id} triggers={row.triggers} />}
        {row.important && row.handled_at && <Badge variant="ok">{he.tags.handled}</Badge>}
        {row.burned && <Badge variant="ok">{he.tags.burned}</Badge>}
        {row.attachment_count > 0 && (
          <Badge variant="outline">
            <Paperclip className="size-3" aria-hidden />
            {he.tags.attachments(row.attachment_count)}
          </Badge>
        )}
      </div>
    </button>
  );
}
