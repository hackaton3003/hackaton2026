// Track C: incident cards at the top of the Important view (INC-2). Several people reported danger in
// the same area within a few hours: one card with who, when, how bad, and what each of them wrote.
// The grouping is done by the app (src-tauri/src/incident), never by the model (INC-3).
import { CheckCircle2, Siren } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { ErrorState } from "@/components/ui/states";
import { PersonLabel } from "@/components/PersonLabel";
import { useAppStatus } from "@/hooks/useAppStatus";
import { useAsync } from "@/hooks/useAsync";
import { cn, formatDateTime } from "@/lib/utils";
import { incidentApi } from "./api";
import { incidentHe } from "./strings.he";
import type { Incident } from "./types";

/** `onOpenMail`: the Important screen can open a member mail in its detail pane. */
export function IncidentCards({ onOpenMail }: { onOpenMail?: (gmailId: string) => void }) {
  const { dataVersion } = useAppStatus();
  const { data, error } = useAsync(() => incidentApi.listIncidents(), [dataVersion]);
  if (error) return <ErrorState className="m-3" message={`${incidentHe.loadFailed}: ${error}`} />;
  if (!data?.length) return null;
  return (
    <section aria-label={incidentHe.title} className="flex flex-col gap-3 border-b border-border p-3">
      <h2 className="flex items-center gap-2 text-sm font-bold">
        <Siren className="size-4 text-threat" aria-hidden />
        {incidentHe.title}
        <span className="text-xs font-normal text-muted-foreground">{incidentHe.explain}</span>
      </h2>
      {data.map((inc) => (
        <IncidentCard key={inc.id} incident={inc} onOpenMail={onOpenMail} />
      ))}
    </section>
  );
}

function IncidentCard({ incident: inc, onOpenMail }: { incident: Incident; onOpenMail?: (id: string) => void }) {
  return (
    <article
      aria-label={incidentHe.incident(inc.area_name)}
      className={cn(
        "flex flex-col gap-2 rounded-md border border-s-4 p-3",
        inc.all_handled ? "border-border border-s-ok bg-muted/40 opacity-80" : "border-threat/40 border-s-threat bg-threat/5",
      )}
    >
      <header className="flex flex-wrap items-center gap-2">
        <h3 dir="auto" className="font-semibold">{incidentHe.incident(inc.area_name)}</h3>
        <Badge variant="threat">{incidentHe.maxThreat(inc.max_threat)}</Badge>
        <Badge variant="outline">{incidentHe.people(inc.person_count)}</Badge>
        {inc.all_handled && (
          <Badge variant="ok">
            <CheckCircle2 className="size-3" aria-hidden />
            {incidentHe.handled}
          </Badge>
        )}
        <span className="ms-auto text-xs tabular-nums text-muted-foreground">
          <span className="sr-only">{incidentHe.span}: </span>
          <bdi>{formatDateTime(inc.started_at)}</bdi>
          {inc.ended_at !== inc.started_at && (
            <>
              {" – "}
              <bdi>{formatDateTime(inc.ended_at)}</bdi>
            </>
          )}
        </span>
      </header>
      <ul className="flex flex-col gap-2">
        {inc.mails.map((m) => (
          <li key={m.gmail_id} className="flex flex-col gap-0.5 border-t border-border/60 pt-2 first:border-t-0 first:pt-0">
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <PersonLabel name={m.person_name} email={m.person_email} className="min-w-0 truncate font-semibold" />
              <bdi className="text-xs tabular-nums text-muted-foreground">{formatDateTime(m.sent_at)}</bdi>
              <Badge variant="threat">{m.threat}</Badge>
              {m.handled && <Badge variant="ok">{incidentHe.handled}</Badge>}
              {onOpenMail && (
                <button
                  type="button"
                  className="ms-auto cursor-pointer text-xs text-primary underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-ring"
                  onClick={() => onOpenMail(m.gmail_id)}
                >
                  {incidentHe.open}
                </button>
              )}
            </div>
            <p dir="auto" className="text-sm text-muted-foreground">
              {m.summary_he?.trim() || incidentHe.noSummary}
            </p>
          </li>
        ))}
      </ul>
    </article>
  );
}
