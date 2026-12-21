// Track D: area editor on the Rules screen (AREA-1). Every change saves the whole list
// (set_areas writes the tables and config/areas.json together), like B's keyword editor, so
// nothing can be saved until the current list has loaded.
import { AlertTriangle, Check, Loader2, Lock, Pencil, Plus, Trash2, X } from "lucide-react";
import { useId, useState, type KeyboardEvent, type ReactNode } from "react";
import { errText } from "@/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { useAsync } from "@/hooks/useAsync";
import { cn } from "@/lib/utils";
import { he } from "@/strings.he";
import { areaApi } from "./api";
import { areaHe } from "./strings.he";
import type { Area } from "./types";

const t = areaHe.editor;
/** Close to the backend's match form (NFKC, marks and format characters dropped, case):
 *  only for hints; the server decides. */
const norm = (s: string) =>
  s.normalize("NFKC").replace(/[\p{Mn}\p{Me}\p{Cf}\u0640]/gu, "").replace(/\s+/g, " ").trim().toLowerCase();
const same = (a: string, b: string) => norm(a) === norm(b);
/** The other area that already has this text as its name or an alias. */
const ownerOf = (text: string, others: Area[]) => (norm(text) ? others.find((o) => o.aliases.some((x) => same(x, text)) || same(o.name, text)) : undefined);
const focusLater = (id: string) => requestAnimationFrame(() => document.getElementById(id)?.focus());

/** null = saved; otherwise the error text to show where the operator acted. */
type SaveResult = string | null;
type Msg = { ok: boolean; text: string } | null;

function StatusLine({ msg, busy }: { msg: Msg; busy?: boolean }) {
  return (
    <p role={msg && !msg.ok ? "alert" : "status"} className={cn("min-h-5 text-sm", msg && !msg.ok ? "text-threat" : "text-ok")}>
      {busy ? (
        <span className="inline-flex items-center gap-1.5 text-muted-foreground">
          <Loader2 className="size-4 animate-spin" aria-hidden />
          {t.saving}
        </span>
      ) : (
        msg?.text
      )}
    </p>
  );
}

function DupHint({ id, text }: { id: string; text: ReactNode }) {
  return text ? (
    <p id={id} className="text-xs text-urgency">
      {text}
    </p>
  ) : null;
}

/** "Already exists" (here, or as another area's name), or which other area has it as an alias. */
function dupText(text: string, inThisArea: boolean, owner: Area | undefined): ReactNode {
  if (owner && !same(owner.name, text)) {
    return (
      <>
        {t.belongsTo} <bdi>{owner.name}</bdi>
      </>
    );
  }
  return owner || inThisArea ? t.exists : null;
}

function AreaRow({ area, others, busy, onSave, afterRemove }: {
  area: Area;
  others: Area[];
  busy: boolean;
  onSave: (next: Area | null) => Promise<SaveResult>;
  /** Where focus goes after this row is removed (the row itself is gone). */
  afterRemove: () => void;
}) {
  const uid = useId();
  const [mode, setMode] = useState<"view" | "rename" | "alias" | "confirm">("view");
  const [name, setName] = useState(area.name);
  const [alias, setAlias] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const nm = name.trim();
  const al = alias.trim();
  const nameOwner = ownerOf(nm, others);
  const dupName = !!nameOwner;
  const aliasOwner = ownerOf(al, others);
  const dupAlias = !!aliasOwner || area.aliases.some((x) => same(x, al));

  async function run(next: Area | null, done: () => void) {
    setErr(null);
    const r = await onSave(next);
    if (r === null) done();
    else setErr(r);
  }
  /** Back to view mode; focus returns to the control that opened the mode it leaves. */
  function close() {
    const back = { rename: "ren", alias: "add", confirm: "trash", view: null }[mode];
    setMode("view");
    setErr(null);
    setAlias("");
    if (back) focusLater(`${uid}-${back}`);
  }
  function startRename() {
    setName(area.name); // the current name, also after an earlier rename
    setMode("rename");
  }
  const onEsc = (e: KeyboardEvent) => {
    if (e.key === "Escape") {
      e.preventDefault();
      close();
    }
  };

  return (
    <li className="flex flex-col gap-2 rounded-lg border border-border p-3" onKeyDown={onEsc}>
      <div className="flex items-center gap-2">
        {mode === "rename" ? (
          <form
            className="flex min-w-0 flex-1 flex-col gap-1"
            onSubmit={(e) => {
              e.preventDefault();
              // The old name stops matching: it was the name, not an alias the operator added.
              if (nm && !dupName && nm !== area.name)
                void run({ ...area, name: nm, aliases: area.aliases.filter((x) => !same(x, area.name)) }, () => {
                  close();
                  focusLater(`${uid}-ren`);
                });
            }}
          >
            <div className="flex gap-2">
              <Input dir="auto" value={name} onChange={(e) => setName(e.target.value)} aria-label={t.nameLabel} aria-describedby={`${uid}-dn`} maxLength={100} autoFocus />
              <Button type="submit" size="icon" variant="outline" disabled={busy || !nm || dupName || nm === area.name} aria-label={he.common.save}>
                <Check aria-hidden />
              </Button>
              <Button size="icon" variant="ghost" aria-label={he.common.cancel} onClick={close}>
                <X aria-hidden />
              </Button>
            </div>
            <DupHint id={`${uid}-dn`} text={dupText(nm, false, nameOwner)} />
          </form>
        ) : (
          <>
            <h4 className="min-w-0 flex-1 text-sm font-semibold [overflow-wrap:anywhere]">
              <bdi>{area.name}</bdi>
            </h4>
            <Button id={`${uid}-add`} size="sm" variant="ghost" disabled={busy} onClick={() => setMode("alias")} aria-expanded={mode === "alias"}>
              <Plus aria-hidden />
              {t.addAlias}
            </Button>
            <Button id={`${uid}-ren`} size="icon" variant="ghost" disabled={busy} aria-label={t.rename(area.name)} onClick={startRename}>
              <Pencil aria-hidden />
            </Button>
            <Button id={`${uid}-trash`} size="icon" variant="ghost" disabled={busy} aria-label={t.remove(area.name)} onClick={() => setMode("confirm")}>
              <Trash2 aria-hidden />
            </Button>
          </>
        )}
      </div>
      {mode === "confirm" && (
        <div role="group" aria-labelledby={`${uid}-cf`} className="flex flex-wrap items-center gap-2 rounded-md border border-destructive/50 bg-destructive/10 p-2 text-sm">
          <AlertTriangle className="size-4 shrink-0 text-threat" aria-hidden />
          <span id={`${uid}-cf`} className="min-w-0 flex-1 [overflow-wrap:anywhere]">
            {t.confirmRemoveBefore} <bdi className="font-semibold">{area.name}</bdi>? {t.confirmRemoveHint}
          </span>
          <Button size="sm" variant="destructive" disabled={busy} onClick={() => void run(null, afterRemove)}>
            {t.confirmYes}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            autoFocus
            onClick={close}
          >
            {he.common.cancel}
          </Button>
        </div>
      )}
      <ul className="flex flex-wrap gap-2" aria-label={t.aliasesLabel(area.name)}>
        {area.aliases.map((x, i) => {
          const isName = same(x, area.name);
          return (
            <li key={x} className="max-w-full">
              <Badge variant={isName ? "default" : "outline"} className={cn("max-w-full whitespace-normal py-1 text-sm [overflow-wrap:anywhere]", isName ? "px-3" : "ps-3 pe-1")}>
                {isName && <Lock className="size-3 shrink-0" aria-hidden />}
                <bdi>{x}</bdi>
                {isName ? (
                  <span className="sr-only">{t.nameIsAlias}</span>
                ) : (
                  <button
                    type="button"
                    id={`${uid}-rm-${i}`}
                    disabled={busy}
                    onClick={() =>
                      // Focus moves to the next alias's remove button, else the previous, else "add alias".
                      void run({ ...area, aliases: area.aliases.filter((y) => y !== x) }, () =>
                        requestAnimationFrame(() =>
                          (document.getElementById(`${uid}-rm-${i}`) ?? document.getElementById(`${uid}-rm-${i - 1}`) ?? document.getElementById(`${uid}-add`))?.focus(),
                        ),
                      )
                    }
                    aria-label={t.removeAlias(x)}
                    className="inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-full hover:bg-muted"
                  >
                    <X className="size-3.5" aria-hidden />
                  </button>
                )}
              </Badge>
            </li>
          );
        })}
      </ul>
      {mode === "alias" && (
        <form
          className="flex flex-col gap-1"
          onSubmit={(e) => {
            e.preventDefault();
            if (al && !dupAlias) void run({ ...area, aliases: [...area.aliases, al] }, () => setAlias(""));
          }}
        >
          <div className="flex gap-2">
            <Input dir="auto" value={alias} onChange={(e) => setAlias(e.target.value)} placeholder={t.aliasPlaceholder} aria-label={t.addAliasFor(area.name)} aria-describedby={`${uid}-da`} maxLength={100} className="h-8" autoFocus />
            <Button type="submit" size="sm" variant="outline" disabled={busy || !al || dupAlias}>
              <Plus aria-hidden />
              {t.addAlias}
            </Button>
            <Button size="sm" variant="ghost" onClick={close}>
              {he.common.cancel}
            </Button>
          </div>
          <DupHint id={`${uid}-da`} text={al ? dupText(al, dupAlias, aliasOwner) : null} />
        </form>
      )}
      {err && (
        <p role="alert" className="text-sm text-threat">
          {`${he.errors.save}: ${err}`}
        </p>
      )}
    </li>
  );
}

export function AreaEditor() {
  const { data, error, loading, setData, reload } = useAsync(() => areaApi.listAreas(), []);
  const [input, setInput] = useState("");
  const [msg, setMsg] = useState<Msg>(null);
  const [busy, setBusy] = useState(false);
  const uid = useId();
  // set_areas replaces the whole list: saving before it loaded would delete every area.
  const ready = data !== undefined;
  const list = data ?? [];
  const n = input.trim();
  const newOwner = ownerOf(n, list);
  const dupName = !!newOwner;

  async function save(next: Area[]): Promise<SaveResult> {
    if (!ready) return he.errors.load;
    setBusy(true);
    setMsg(null);
    try {
      setData(await areaApi.setAreas(next));
      setMsg({ ok: true, text: he.common.saved });
      return null;
    } catch (e) {
      void reload(); // show what is really saved
      return errText(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>{t.title}</CardTitle>
        <CardDescription>{t.hint}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <form
          className="flex flex-col gap-1"
          onSubmit={(e) => {
            e.preventDefault();
            if (!ready || !n || dupName) return;
            void save([...list, { id: "", name: n, aliases: [] }]).then((r) => {
              if (r === null) setInput("");
              else setMsg({ ok: false, text: `${he.errors.save}: ${r}` });
            });
          }}
        >
          <div className="flex gap-2">
            <Input
              id={`${uid}-new`}
              dir="auto"
              value={input}
              onChange={(e) => {
                setInput(e.target.value);
                setMsg(null);
              }}
              placeholder={t.newPlaceholder}
              aria-label={t.newPlaceholder}
              aria-describedby={`${uid}-dup`}
              maxLength={100}
              disabled={!ready}
            />
            <Button type="submit" disabled={!ready || busy || !n || dupName}>
              <Plus aria-hidden />
              {t.addArea}
            </Button>
          </div>
          <DupHint id={`${uid}-dup`} text={dupText(n, false, newOwner)} />
        </form>
        <StatusLine msg={msg} busy={busy} />
        {loading && !data && <LoadingState label={he.common.loading} className="p-2" />}
        {error && <ErrorState message={`${he.errors.load}: ${error}`} />}
        {data && list.length === 0 && <p className="text-sm text-muted-foreground">{t.empty}</p>}
        <ul className="flex flex-col gap-2">
          {list.map((a) => (
            <AreaRow
              key={a.id}
              area={a}
              others={list.filter((x) => x.id !== a.id)}
              busy={busy}
              afterRemove={() => document.getElementById(`${uid}-new`)?.focus()}
              onSave={(next) => save(next ? list.map((x) => (x.id === a.id ? next : x)) : list.filter((x) => x.id !== a.id))}
            />
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}
