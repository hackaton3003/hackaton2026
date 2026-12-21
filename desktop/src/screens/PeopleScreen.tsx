import { Users } from "lucide-react";
import { useEffect, useState } from "react";
import { api, errText } from "@/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";
import { Textarea } from "@/components/ui/textarea";
import { PersonLabel } from "@/components/PersonLabel";
import { BurnPanel, DiscHistory } from "@/features/burn";
import { PersonStylePanel } from "@/features/sty";
import { useAsync } from "@/hooks/useAsync";
import { useAppStatus } from "@/hooks/useAppStatus";
import { cn, formatDateTime } from "@/lib/utils";
import { he } from "@/strings.he";
import type { PersonRow } from "@/types";

const NOTES_MAX = 500;
// Same rule as people.rs: file-name characters, controls, invisible bidi/format characters, leading dot.
const FORBIDDEN = /[/\\:*?"<>|\p{Cc}\u00AD\u061C\u180E\u200B-\u200F\u202A-\u202E\u2060-\u2069\uFEFF]|^\s*\./u;

function NameForm({ person }: { person: PersonRow }) {
  const { bump } = useAppStatus();
  const [name, setName] = useState(person.name ?? "");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setName(person.name ?? "");
    setMsg(null);
  }, [person.email, person.name]);

  const invalid = FORBIDDEN.test(name) || name.trim().length > 64;
  async function save() {
    setBusy(true);
    try {
      await api.setPersonName(person.email, name.trim() || null);
      setMsg({ ok: true, text: he.common.saved });
      bump();
    } catch (e) {
      setMsg({ ok: false, text: `${he.errors.save}: ${errText(e)}` });
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="flex flex-col gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
    >
      <Label htmlFor="person-name">{he.people.name}</Label>
      <div className="flex gap-2">
        <Input
          id="person-name"
          dir="auto"
          value={name}
          maxLength={64}
          onChange={(e) => setName(e.target.value)}
          placeholder={he.people.namePlaceholder}
          aria-invalid={invalid}
          aria-describedby="person-name-hint"
        />
        <Button type="submit" disabled={busy || invalid || name.trim() === (person.name ?? "")}>
          {he.people.saveName}
        </Button>
      </div>
      <p id="person-name-hint" className={cn("text-xs", invalid ? "text-threat" : "text-muted-foreground")}>
        {he.people.nameHint}
      </p>
      {!person.name && <p className="text-sm text-urgency">{he.people.needsNameNote}</p>}
      {msg && (
        <p role="status" className={cn("text-sm", msg.ok ? "text-ok" : "text-threat")}>
          {msg.text}
        </p>
      )}
    </form>
  );
}

/** Profile form (PROF-1, PROF-2): current area from list_areas() and notes up to 500 characters. */
function ProfileForm({ person }: { person: PersonRow }) {
  const { bump } = useAppStatus();
  const areas = useAsync(() => api.listAreas(), []);
  const [area, setArea] = useState(person.current_area_id ?? "");
  const [notes, setNotes] = useState(person.notes_he ?? "");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setArea(person.current_area_id ?? "");
    setNotes(person.notes_he ?? "");
    setMsg(null);
  }, [person.email, person.current_area_id, person.notes_he]);

  const len = [...notes].length;
  const tooLong = len > NOTES_MAX;
  const dirty = area !== (person.current_area_id ?? "") || notes !== (person.notes_he ?? "");
  const areaList = areas.data ?? [];

  async function save() {
    setBusy(true);
    try {
      await api.setPersonProfile(person.email, area || null, notes.trim() || null);
      setMsg({ ok: true, text: he.common.saved });
      bump();
    } catch (e) {
      setMsg({ ok: false, text: `${he.errors.save}: ${errText(e)}` });
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
    >
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="person-area">{he.people.currentArea}</Label>
        <Select id="person-area" value={area} onChange={(e) => setArea(e.target.value)} disabled={areaList.length === 0 && !area}>
          <option value="">{he.people.noArea}</option>
          {areaList.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name}
            </option>
          ))}
          {area && !areaList.some((a) => a.id === area) && <option value={area}>{area}</option>}
        </Select>
        {areaList.length === 0 && !areas.loading && <p className="text-xs text-muted-foreground">{he.people.areasUnavailable}</p>}
      </div>
      <div className="flex flex-col gap-1.5">
        <div className="flex items-baseline justify-between">
          <Label htmlFor="person-notes">{he.people.notes}</Label>
          <span className={cn("text-xs tabular-nums", tooLong ? "text-threat" : "text-muted-foreground")} aria-live="polite">
            <bdi>{he.people.notesCount(len, NOTES_MAX)}</bdi>
          </span>
        </div>
        <Textarea
          id="person-notes"
          dir="auto"
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          aria-invalid={tooLong}
          aria-describedby="person-notes-hint"
          rows={4}
        />
        <p id="person-notes-hint" className="text-xs text-muted-foreground">
          {he.people.notesHint}
        </p>
        {tooLong && <p className="text-xs text-threat">{he.people.notesTooLong(NOTES_MAX)}</p>}
      </div>
      <div className="flex items-center gap-3">
        <Button type="submit" disabled={busy || tooLong || !dirty}>
          {he.people.saveProfile}
        </Button>
        {msg && (
          <p role="status" className={cn("text-sm", msg.ok ? "text-ok" : "text-threat")}>
            {msg.text}
          </p>
        )}
      </div>
    </form>
  );
}

function PersonDetail({ person }: { person: PersonRow }) {
  return (
    <div className="flex flex-col gap-4 p-5">
      <header className="flex flex-col gap-1">
        <h2 className="text-xl font-bold">
          <PersonLabel name={person.name} email={person.email} />
        </h2>
        <p className="text-sm text-muted-foreground">
          <span dir="ltr">{person.email}</span> · {he.people.mails(person.mail_count)}
          {person.last_mail_at && (
            <>
              {" "}
              · {he.people.lastMail}: <bdi>{formatDateTime(person.last_mail_at)}</bdi>
            </>
          )}
        </p>
        {person.display_name_hint && (
          <p className="text-xs text-muted-foreground">
            {he.people.hint}: <bdi>{person.display_name_hint}</bdi>
          </p>
        )}
      </header>
      <Card>
        <CardContent className="pt-4">
          <NameForm person={person} />
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>{he.people.profile}</CardTitle>
        </CardHeader>
        <CardContent>
          <ProfileForm person={person} />
        </CardContent>
      </Card>
      <PersonStylePanel email={person.email} />
      <BurnPanel email={person.email} />
      <DiscHistory email={person.email} />
    </div>
  );
}

/** People (PER-3/4, PROF-1/2, APP-3). Unnamed people come first. */
export function PeopleScreen() {
  const { dataVersion } = useAppStatus();
  const { data, error, loading } = useAsync(() => api.listPeople(), [dataVersion]);
  const [selected, setSelected] = useState<string | null>(null);
  const person = data?.find((p) => p.email === selected) ?? null;
  const unnamed = data?.filter((p) => !p.name).length ?? 0;

  return (
    <div className="grid h-full min-h-0 grid-cols-[minmax(300px,380px)_1fr]">
      <section aria-label={he.people.title} className="flex min-h-0 flex-col border-e border-border">
        <div className="flex items-center gap-2 border-b border-border px-4 py-3">
          <h1 className="text-lg font-bold">{he.people.title}</h1>
          {unnamed > 0 && (
            <Badge variant="warn" className="ms-auto">
              {unnamed} {he.tags.needsName}
            </Badge>
          )}
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto">
          {loading && !data && <LoadingState label={he.common.loading} />}
          {error && <ErrorState className="m-3" message={`${he.errors.load}: ${error}`} />}
          {data && data.length === 0 && <EmptyState icon={<Users className="size-8" aria-hidden />} title={he.people.empty} hint={he.people.emptyHint} />}
          {data?.map((p) => (
            <button
              key={p.email}
              type="button"
              onClick={() => setSelected(p.email)}
              aria-current={p.email === selected ? "true" : undefined}
              className={cn(
                "flex w-full cursor-pointer flex-col gap-0.5 border-b border-border px-4 py-3 text-start hover:bg-muted/60",
                p.email === selected && "bg-muted",
              )}
            >
              <PersonLabel name={p.name} email={p.email} className="font-semibold" />
              <span className="text-xs text-muted-foreground">
                {p.name && (
                  <>
                    <span dir="ltr">{p.email}</span> ·{" "}
                  </>
                )}
                {he.people.mails(p.mail_count)}
              </span>
            </button>
          ))}
        </div>
      </section>
      <section className="min-h-0 overflow-y-auto">
        {person ? <PersonDetail person={person} /> : <EmptyState title={he.people.selectHint} />}
      </section>
    </div>
  );
}
