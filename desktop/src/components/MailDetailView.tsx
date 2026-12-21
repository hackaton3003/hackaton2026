import { CheckCircle2, Clock, FileText, Film, Image as ImageIcon, Paperclip, XCircle } from "lucide-react";
import { api, errText } from "@/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";
import { PersonLabel } from "@/components/PersonLabel";
import { TriggerTags } from "@/components/TriggerTags";
import { useAsync } from "@/hooks/useAsync";
import { useAppStatus } from "@/hooks/useAppStatus";
import { formatBytes, formatDate, formatDateTime } from "@/lib/utils";
import { he } from "@/strings.he";
import type { AttachmentMeta } from "@/types";
import { useState } from "react";

function ScoreBlock({ label, score, reason, tone }: { label: string; score: number; reason: string; tone: string }) {
  return (
    <div className="rounded-md border border-border bg-background/40 p-3">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-sm text-muted-foreground">{label}</span>
        <span className={`text-xl font-bold tabular-nums ${tone}`}>
          <bdi>{score}/10</bdi>
        </span>
      </div>
      <p dir="auto" className="mt-1 text-sm">
        {reason}
      </p>
    </div>
  );
}

function AttIcon({ g }: { g: AttachmentMeta["type_group"] }) {
  const cls = "size-4 shrink-0 text-muted-foreground";
  if (g === "Image") return <ImageIcon className={cls} aria-hidden />;
  if (g === "Video") return <Film className={cls} aria-hidden />;
  if (g === "PDF") return <FileText className={cls} aria-hidden />;
  return <Paperclip className={cls} aria-hidden />;
}

/** Mail detail (APP-1): text only, every mail-derived block with dir="auto". */
export function MailDetailView({ id }: { id: string }) {
  const { dataVersion, bump } = useAppStatus();
  const { data, error, loading } = useAsync(() => api.getMail(id), [id, dataVersion]);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  if (loading && !data) return <LoadingState label={he.common.loading} />;
  if (error) return <ErrorState className="m-4" message={`${he.errors.load}: ${error}`} />;
  if (!data) return <EmptyState title={he.detail.notFound} />;

  const { row, analysis } = data;
  const tone = (s: number, hi: number) => (s >= hi ? "text-threat" : "text-foreground");

  async function markHandled() {
    setBusy(true);
    setActionError(null);
    try {
      await api.markHandled(row.gmail_id);
      bump();
    } catch (e) {
      setActionError(errText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <article className="flex flex-col gap-4 p-5">
      <header className="flex flex-col gap-2">
        <h2 dir="auto" className="text-xl font-bold leading-snug">
          {row.subject || he.common.none}
        </h2>
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
          <dt className="text-muted-foreground">{he.detail.from}</dt>
          <dd>
            <PersonLabel name={row.person_name} email={row.person_email} />
            {row.person_name && (
              <span dir="ltr" className="ms-2 text-muted-foreground">
                {row.person_email}
              </span>
            )}
          </dd>
          <dt className="text-muted-foreground">{he.detail.sentAt}</dt>
          <dd>
            <bdi>{formatDateTime(row.original_sent_at)}</bdi>
            <span className="ms-2 text-muted-foreground">({he.detail.dateSource[data.date_source] ?? data.date_source})</span>
          </dd>
          <dt className="text-muted-foreground">{he.detail.week}</dt>
          <dd>
            <bdi>{formatDate(row.week_start)}</bdi>
          </dd>
          <dt className="text-muted-foreground">{he.detail.attribution}</dt>
          <dd>
            {he.detail.attributionMethod[data.attribution_method] ?? data.attribution_method}
            {data.via_account && (
              <span className="ms-2 text-muted-foreground">
                {he.detail.via} <span dir="ltr">{data.via_account}</span>
              </span>
            )}
          </dd>
        </dl>
        <div className="flex flex-wrap items-center gap-2">
          {row.burned && <Badge variant="ok">{he.tags.burned}</Badge>}
          {row.important && row.handled_at && <Badge variant="ok">{he.tags.handled}</Badge>}
          {row.important && !row.handled_at && (
            <Button size="sm" variant="success" onClick={markHandled} disabled={busy}>
              <CheckCircle2 aria-hidden />
              {he.detail.markHandled}
            </Button>
          )}
        </div>
        {actionError && <ErrorState message={`${he.errors.save}: ${actionError}`} />}
      </header>

      {row.analysis_state === "pending_analysis" && (
        <div role="status" className="flex items-start gap-3 rounded-md border border-urgency/40 bg-urgency/10 p-3">
          <Clock className="mt-0.5 size-5 shrink-0 text-urgency" aria-hidden />
          <div>
            <p className="font-semibold">{he.detail.pendingTitle}</p>
            <p className="text-sm text-muted-foreground">{he.detail.pendingHint}</p>
          </div>
        </div>
      )}
      {row.analysis_state === "failed" && (
        <div role="status" className="flex items-center gap-3 rounded-md border border-threat/40 bg-threat/10 p-3">
          <XCircle className="size-5 shrink-0 text-threat" aria-hidden />
          <p className="font-semibold">{he.detail.failedTitle}</p>
        </div>
      )}

      {row.important && (
        <Card>
          <CardHeader>
            <CardTitle>{he.detail.triggers}</CardTitle>
          </CardHeader>
          <CardContent>
            <TriggerTags mailId={row.gmail_id} triggers={row.triggers} withReasons />
          </CardContent>
        </Card>
      )}

      {analysis && (
        <Card>
          <CardHeader>
            <CardTitle>{he.detail.summary}</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            <p dir="auto" className="mail-text">
              {analysis.summary_he}
            </p>
            <div className="grid gap-2 md:grid-cols-3">
              <ScoreBlock label={he.detail.threat} score={analysis.threat} reason={analysis.threat_reason_he} tone={tone(analysis.threat, 5)} />
              <ScoreBlock label={he.detail.urgency} score={analysis.urgency} reason={analysis.urgency_reason_he} tone={tone(analysis.urgency, 7)} />
              <ScoreBlock label={he.detail.distress} score={analysis.distress} reason={analysis.distress_reason_he} tone={tone(analysis.distress, 6)} />
            </div>
            <p className="text-xs text-muted-foreground">
              {he.detail.model}: <span dir="ltr">{analysis.model}</span>
            </p>
          </CardContent>
        </Card>
      )}

      {data.keyword_hits.length > 0 && (
        <section className="flex flex-wrap items-center gap-2">
          <h3 className="text-sm font-semibold">{he.detail.keywordHits}:</h3>
          {data.keyword_hits.map((k) => (
            <Badge key={k} variant="keyword">
              <bdi>{k}</bdi>
            </Badge>
          ))}
        </section>
      )}

      <Card>
        <CardHeader>
          <CardTitle>{he.detail.body}</CardTitle>
        </CardHeader>
        <CardContent>
          {/* Plain text only: React escapes it; never rendered as HTML (§6.1). */}
          <div dir="auto" className="mail-text max-h-[28rem] overflow-auto rounded-md bg-background/50 p-3 text-sm leading-relaxed">
            {data.body_text}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>{he.detail.attachments}</CardTitle>
          <p className="text-xs text-muted-foreground">{he.detail.attachmentsNote}</p>
        </CardHeader>
        <CardContent>
          {data.attachments.length === 0 ? (
            <p className="text-sm text-muted-foreground">{he.detail.noAttachments}</p>
          ) : (
            <ul className="flex flex-col divide-y divide-border">
              {data.attachments.map((a) => (
                <li key={a.idx} className="flex items-center gap-3 py-2 text-sm">
                  <AttIcon g={a.type_group} />
                  <span dir="auto" className="min-w-0 flex-1 truncate" title={a.original_name}>
                    {a.original_name}
                  </span>
                  <span dir="ltr" className="text-muted-foreground">
                    {a.mime_sniffed ?? a.mime_declared ?? ""}
                  </span>
                  <span dir="ltr" className="w-20 text-end tabular-nums text-muted-foreground">
                    {formatBytes(a.size)}
                  </span>
                  <Badge variant="outline">{he.detail.textStatus[a.text_status] ?? a.text_status}</Badge>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </article>
  );
}
