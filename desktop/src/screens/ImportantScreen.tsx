import { CheckCircle2, ShieldAlert } from "lucide-react";
import { useState } from "react";
import { api, errText } from "@/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";
import { MailDetailView } from "@/components/MailDetailView";
import { PersonLabel } from "@/components/PersonLabel";
import { TriggerTags } from "@/components/TriggerTags";
import { IncidentCards } from "@/features/incident";
import { useAsync } from "@/hooks/useAsync";
import { useAppStatus } from "@/hooks/useAppStatus";
import { cn, firstLine, formatDateTime } from "@/lib/utils";
import { he } from "@/strings.he";

/** Important view (APP-2, IMP-6, IMP-7): all important mail, handled ones stay with a tag. */
export function ImportantScreen() {
  const { dataVersion, bump, status } = useAppStatus();
  const { data, error, loading } = useAsync(() => api.listImportant(), [dataVersion]);
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  async function markHandled(id: string) {
    setBusy(id);
    setActionError(null);
    try {
      await api.markHandled(id);
      bump();
    } catch (e) {
      setActionError(errText(e));
    } finally {
      setBusy(null);
    }
  }

  const unhandled = status?.unhandled_important ?? 0;

  return (
    <div className="grid h-full min-h-0 grid-cols-[minmax(380px,520px)_1fr]">
      <section aria-label={he.important.title} className="flex min-h-0 flex-col border-e border-border">
        <div className="flex items-center gap-2 border-b border-border px-4 py-3">
          <h1 className="text-lg font-bold">{he.important.title}</h1>
          <span className="ms-auto">
            {unhandled > 0 ? <Badge variant="threat">{he.important.unhandledCount(unhandled)}</Badge> : <Badge variant="ok">{he.important.allHandled}</Badge>}
          </span>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto">
          <IncidentCards onOpenMail={setSelected} />
          {actionError && <ErrorState className="m-3" message={`${he.errors.save}: ${actionError}`} />}
          {loading && !data && <LoadingState label={he.common.loading} />}
          {error && <ErrorState className="m-3" message={`${he.errors.load}: ${error}`} />}
          {data && data.length === 0 && <EmptyState icon={<ShieldAlert className="size-8" aria-hidden />} title={he.important.empty} hint={he.important.emptyHint} />}
          {data?.map((row) => (
            <div
              key={row.gmail_id}
              className={cn(
                "flex flex-col gap-2 border-b border-border px-4 py-3",
                row.gmail_id === selected && "bg-muted",
                !row.handled_at && "border-s-4 border-s-threat",
              )}
            >
              <button type="button" onClick={() => setSelected(row.gmail_id)} className="flex cursor-pointer flex-col gap-1 text-start">
                <div className="flex items-center gap-2 text-sm">
                  <PersonLabel name={row.person_name} email={row.person_email} className="min-w-0 truncate font-semibold" />
                  <bdi className="ms-auto shrink-0 text-xs text-muted-foreground tabular-nums">{formatDateTime(row.original_sent_at)}</bdi>
                </div>
                <div dir="auto" className="truncate font-semibold">
                  {row.subject || he.common.none}
                </div>
                {row.summary_he && (
                  <div dir="auto" className="line-clamp-2 text-sm text-muted-foreground">
                    {firstLine(row.summary_he)}
                  </div>
                )}
              </button>
              <TriggerTags mailId={row.gmail_id} triggers={row.triggers} withReasons />
              <div className="flex items-center gap-2">
                {row.handled_at ? (
                  <Badge variant="ok">
                    {he.tags.handled} · <bdi>{formatDateTime(row.handled_at)}</bdi>
                  </Badge>
                ) : (
                  <Button size="sm" variant="success" disabled={busy === row.gmail_id} onClick={() => markHandled(row.gmail_id)}>
                    <CheckCircle2 aria-hidden />
                    {he.important.markHandled}
                  </Button>
                )}
                {row.burned && <Badge variant="ok">{he.tags.burned}</Badge>}
              </div>
            </div>
          ))}
        </div>
      </section>
      <section className="min-h-0 overflow-y-auto">
        {selected ? <MailDetailView id={selected} /> : <EmptyState title={he.inbox.selectHint} />}
      </section>
    </div>
  );
}
