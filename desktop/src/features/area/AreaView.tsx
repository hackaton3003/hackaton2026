// Track D: the Areas view, route /areas (AREA-3/4). Areas sorted by level, coloured in bands
// 0-4, 5-7 and 8-10; an area opens its mails (area hits, else the sender's current area), and a
// mail opens B's mail detail. Mail text is shown as plain text only.
import { ArrowRight, MapPin, Users } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";
import { MailDetailView } from "@/components/MailDetailView";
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
  low: { badge: "ok", bar: "bg-ok" },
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
  return (
    <li>
      <button
        type="button"
        onClick={onOpen}
        aria-current={selected ? "true" : undefined}
        aria-label={`${t.open(a.name)}: ${t.level(a.level)}, ${t.mails(a.mail_count)}, ${t.people(a.people_count)}`}
        className={cn(
          "flex w-full cursor-pointer items-stretch gap-3 rounded-lg border border-border p-3 text-start transition-colors duration-150 hover:bg-muted",
          selected && "border-primary bg-muted",
        )}
      >
        <span className={cn("w-1.5 shrink-0 rounded-full", bandClass[b].bar)} aria-hidden />
        <span className="flex min-w-0 flex-1 flex-col gap-1.5">
          <span className="flex items-center justify-between gap-2">
            <span className="min-w-0 font-semibold [overflow-wrap:anywhere]">
              <bdi>{a.name}</bdi>
            </span>
            <LevelBadge level={a.level} />
          </span>
          <span className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted-foreground">
            <span className="inline-flex items-center gap-1">
              <MapPin className="size-3.5" aria-hidden />
              {t.mails(a.mail_count)}
            </span>
            <span className="inline-flex items-center gap-1">
              <Users className="size-3.5" aria-hidden />
              {t.people(a.people_count)}
            </span>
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
        onClick={onOpen}
        className={cn("flex w-full cursor-pointer flex-col gap-1 rounded-lg border border-border p-3 text-start hover:bg-muted", !m.in_window && "opacity-70")}
      >
        <span className="flex flex-wrap items-center gap-2 text-sm">
          <span className="font-semibold">
            <bdi>{m.person_name ?? m.person_email}</bdi>
          </span>
          <span className="text-muted-foreground tabular-nums">{formatDateTime(m.original_sent_at)}</span>
          {m.threat !== null && <Badge variant={bandClass[band(m.threat)].badge}>{t.threat(m.threat)}</Badge>}
          <Badge variant="outline">{m.source === "mail" ? t.fromMail : t.fromProfile}</Badge>
          {!m.in_window && <Badge variant="outline">{t.outsideWindow}</Badge>}
        </span>
        <span className="text-sm [overflow-wrap:anywhere]">
          <bdi>{m.subject}</bdi>
        </span>
        {m.summary_he && <span className="line-clamp-2 text-sm text-muted-foreground">{m.summary_he}</span>}
      </button>
    </li>
  );
}

function AreaMails({ area }: { area: AreaLevel }) {
  const { dataVersion } = useAppStatus();
  const { data, error, loading } = useAsync(() => areaApi.areaMails(area.id), [area.id, dataVersion]);
  const [mail, setMail] = useState<string | null>(null);

  if (mail) {
    return (
      <div className="flex min-h-0 flex-col">
        <div className="border-b border-border p-2">
          <Button variant="ghost" size="sm" onClick={() => setMail(null)}>
            <ArrowRight aria-hidden />
            {t.back}
          </Button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto">
          <MailDetailView id={mail} />
        </div>
      </div>
    );
  }
  return (
    <div className="flex min-h-0 flex-col gap-3 overflow-y-auto p-4">
      <h2 className="text-lg font-bold [overflow-wrap:anywhere]">
        {t.mailsTitle("")}
        <bdi>{area.name}</bdi>
      </h2>
      {loading && !data && <LoadingState label={he.common.loading} />}
      {error && <ErrorState message={`${he.errors.load}: ${error}`} />}
      {data && data.length === 0 && <EmptyState title={t.noMails} />}
      {data && data.length > 0 && (
        <ul className="flex flex-col gap-2">
          {data.map((m) => (
            <MailItem key={m.gmail_id} m={m} onOpen={() => setMail(m.gmail_id)} />
          ))}
        </ul>
      )}
    </div>
  );
}

export function AreaView() {
  const { dataVersion } = useAppStatus();
  const { data, error, loading } = useAsync(() => areaApi.areaLevels(), [dataVersion]);
  const [selected, setSelected] = useState<string | null>(null);
  const area = data?.find((a) => a.id === selected) ?? null;

  return (
    <div className="grid h-full min-h-0 grid-cols-[minmax(320px,420px)_1fr]">
      <section aria-labelledby="areas-title" className="flex min-h-0 flex-col gap-3 overflow-y-auto border-e border-border p-4">
        <div>
          <h1 id="areas-title" className="text-xl font-bold">
            {t.title}
          </h1>
          {data && data[0] && <p className="text-sm text-muted-foreground">{t.hint(data[0].window_h)}</p>}
        </div>
        {loading && !data && <LoadingState label={he.common.loading} />}
        {error && <ErrorState message={`${he.errors.load}: ${error}`} />}
        {data && data.length === 0 && <EmptyState title={t.empty} />}
        {data && data.length > 0 && (
          <ul className="flex flex-col gap-2">
            {data.map((a) => (
              <AreaItem key={a.id} a={a} selected={a.id === selected} onOpen={() => setSelected(a.id)} />
            ))}
          </ul>
        )}
      </section>
      <section aria-label={area ? t.mailsTitle(area.name) : t.pick} className="flex min-h-0 flex-col">
        {area ? <AreaMails key={area.id} area={area} /> : <EmptyState title={t.pick} />}
      </section>
    </div>
  );
}
