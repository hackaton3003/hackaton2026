// Track D: the Areas view, route /areas (AREA-3/4). Areas sorted by level, coloured in bands
// 0-4, 5-7 and 8-10; an area opens its mails (area hits, else the sender's current area), and a
// mail opens B's mail detail. Mail text is shown as plain text only.
import { ArrowRight, Mail, Map as MapIcon, Users } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";
import { MailDetailView } from "@/components/MailDetailView";
import { PersonLabel } from "@/components/PersonLabel";
import { useAppStatus } from "@/hooks/useAppStatus";
import { useAsync } from "@/hooks/useAsync";
import { cn, formatDateTime } from "@/lib/utils";
import { he } from "@/strings.he";
import { areaApi } from "./api";
import { areaHe } from "./strings.he";
import type { AreaLevel, AreaMail } from "./types";

const t = areaHe.view;

/** AREA-4 bands: 0-4 low, 5-7 mid, 8-10 high. */
export function band(level: number): "low" | "mid" | "high" {
  return level >= 8 ? "high" : level >= 5 ? "mid" : "low";
}
const bandClass = {
  low: { badge: "outline", bar: "bg-muted-foreground" }, // neutral: green means handled/burned elsewhere
  mid: { badge: "urgency", bar: "bg-urgency" },
  high: { badge: "threat", bar: "bg-threat" },
} as const;

function LevelBadge({ level }: { level: number }) {
  const b = band(level);
  return (
    <Badge variant={bandClass[b].badge} className="shrink-0 tabular-nums">
      {t.level(level)} · {t.band[b]}
    </Badge>
  );
}

function AreaItem({ a, selected, onOpen }: { a: AreaLevel; selected: boolean; onOpen: () => void }) {
  const b = band(a.level);
  const none = a.mail_count === 0;
  return (
    <li>
      <button
        type="button"
        onClick={onOpen}
        aria-current={selected ? "true" : undefined}
        aria-describedby={`area-${a.id}-d`}
        className={cn(
          "flex w-full cursor-pointer items-stretch gap-3 rounded-lg border border-border p-3 text-start transition-colors duration-150 hover:bg-muted",
          selected && "border-primary bg-muted",
        )}
      >
        <span className={cn("w-1.5 shrink-0 rounded-full", none ? "bg-border" : bandClass[b].bar)} aria-hidden />
        <span className="flex min-w-0 flex-1 flex-col gap-1.5">
          <span className="flex items-center justify-between gap-2">
            <span className="min-w-0 font-semibold [overflow-wrap:anywhere]">
              <bdi>{a.name}</bdi>
            </span>
            {!none && <LevelBadge level={a.level} />}
          </span>
          <span id={`area-${a.id}-d`} className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted-foreground">
            {none ? (
              <span>{t.noRecent(a.window_h)}</span>
            ) : (
              <>
                <span className="sr-only">{`${t.level(a.level)} · ${t.band[b]}, `}</span>
                <span className="inline-flex items-center gap-1">
                  <Mail className="size-3.5" aria-hidden />
                  {t.mails(a.mail_count)}
                </span>
                <span className="inline-flex items-center gap-1">
                  <Users className="size-3.5" aria-hidden />
                  {t.people(a.people_count)}
                </span>
              </>
            )}
          </span>
        </span>
      </button>
    </li>
  );
}

function MailItem({ m, onOpen }: { m: AreaMail; onOpen: () => void }) {
  return (
    <li>
      <button
        type="button"
        id={`area-mail-${m.gmail_id}`}
        onClick={onOpen}
        className={cn("flex w-full cursor-pointer flex-col gap-1 rounded-lg border border-border p-3 text-start hover:bg-muted", !m.in_window && "border-dashed")}
      >
        <span className="flex flex-wrap items-center gap-2 text-sm">
          <PersonLabel name={m.person_name} email={m.person_email} className="min-w-0 font-semibold" />
          <span className="ms-auto text-xs text-muted-foreground tabular-nums">{formatDateTime(m.original_sent_at)}</span>
        </span>
        <span className="flex flex-wrap items-center gap-2 text-sm">
          {m.threat !== null ? <Badge variant={bandClass[band(m.threat)].badge}>{t.threat(m.threat)}</Badge> : <Badge variant="warn">{he.tags.pending}</Badge>}
          <Badge variant="outline">{m.source === "mail" ? t.fromMail : t.fromProfile}</Badge>
          {!m.in_window && <Badge variant="outline">{t.outsideWindow}</Badge>}
        </span>
        <span dir="auto" className="text-sm [overflow-wrap:anywhere]">
          {m.subject || he.common.none}
        </span>
        {m.summary_he && (
          <span dir="auto" className="line-clamp-2 text-sm text-muted-foreground">
            {m.summary_he}
          </span>
        )}
      </button>
    </li>
  );
}

function AreaMails({ area }: { area: AreaLevel }) {
  const { dataVersion } = useAppStatus();
  const { data, error, loading } = useAsync(() => areaApi.areaMails(area.id), [area.id, dataVersion]);
  const [mail, setMail] = useState<string | null>(null);

  return (
    <>
      {mail && (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="border-b border-border p-2">
            <Button
              variant="ghost"
              size="sm"
              autoFocus
              onClick={() => {
                const back = mail;
                setMail(null);
                requestAnimationFrame(() => document.getElementById(`area-mail-${back}`)?.focus());
              }}
            >
              <ArrowRight aria-hidden />
              {t.back}
            </Button>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto">
            <MailDetailView id={mail} />
          </div>
        </div>
      )}
      {/* Kept mounted while a mail is open, so its scroll position survives "back". */}
      <div hidden={!!mail} className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4">
      <h2 className="text-lg font-bold [overflow-wrap:anywhere]">
        {t.mailsTitle("")}
        <bdi>{area.name}</bdi>
      </h2>
      {loading && !data && <LoadingState label={he.common.loading} />}
      {error && <ErrorState message={`${he.errors.load}: ${error}`} />}
      {data && data.length === 0 && <EmptyState title={t.noMails} />}
      {data && data.length >= AREA_MAILS_LIMIT && <p className="text-sm text-muted-foreground">{t.capped(data.length)}</p>}
      {data && data.length > 0 && (
        <ul className="flex flex-col gap-2">
          {data.map((m) => (
            <MailItem key={m.gmail_id} m={m} onOpen={() => setMail(m.gmail_id)} />
          ))}
        </ul>
      )}
      </div>
    </>
  );
}

/** Same as AREA_MAILS_LIMIT in src-tauri/src/area. */
const AREA_MAILS_LIMIT = 200;

export function AreaView() {
  const { dataVersion } = useAppStatus();
  const { data, error, loading } = useAsync(() => areaApi.areaLevels(), [dataVersion]);
  const [selected, setSelected] = useState<string | null>(null);
  const area = data?.find((a) => a.id === selected) ?? null;
  useEffect(() => {
    if (data && selected && !area) setSelected(null); // the area was removed
  }, [data, selected, area]);

  return (
    <div className="grid h-full min-h-0 grid-cols-[minmax(340px,440px)_1fr]">
      <section aria-labelledby="areas-title" className="flex min-h-0 flex-col gap-3 overflow-y-auto border-e border-border p-4">
        <div>
          <h1 id="areas-title" className="text-lg font-bold">
            {t.title}
          </h1>
          {data && data[0] && <p className="text-sm text-muted-foreground">{t.hint(data[0].window_h)}</p>}
        </div>
        {loading && !data && <LoadingState label={he.common.loading} />}
        {error && <ErrorState message={`${he.errors.load}: ${error}`} />}
        {data && data.length === 0 && (
          <div className="flex flex-col items-center gap-3">
            <EmptyState title={t.empty} hint={t.emptyHint} icon={<MapIcon className="size-8" aria-hidden />} />
            <Link to="/rules" className="inline-flex h-10 items-center rounded-md border border-input px-4 text-sm font-semibold hover:bg-muted">
              {t.toRules}
            </Link>
          </div>
        )}
        {data && data.length > 0 && (
          <ul className="flex flex-col gap-2">
            {data.map((a) => (
              <AreaItem key={a.id} a={a} selected={a.id === selected} onOpen={() => setSelected(a.id)} />
            ))}
          </ul>
        )}
      </section>
      <section aria-label={area ? t.mailsTitle(area.name) : t.pick} className="flex min-h-0 flex-col">
        {area ? <AreaMails key={area.id} area={area} /> : <EmptyState title={t.pick} icon={<MapIcon className="size-8" aria-hidden />} />}
      </section>
    </div>
  );
}
