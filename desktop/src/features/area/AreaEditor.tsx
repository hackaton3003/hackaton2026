// Track D: area editor on the Rules screen (AREA-1). Every change saves the whole list
// (set_areas writes the tables and config/areas.json together), like B's keyword editor.
import { Check, Pencil, Plus, Trash2, X } from "lucide-react";
import { useState } from "react";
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
const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

type Msg = { ok: boolean; text: string } | null;

function AreaRow({ area, busy, onSave }: { area: Area; busy: boolean; onSave: (next: Area | null) => Promise<boolean> }) {
  const [alias, setAlias] = useState("");
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(area.name);
  const [confirming, setConfirming] = useState(false);
  const al = alias.trim();
  const dupAlias = area.aliases.some((x) => same(x, al));
  const nm = name.trim();

  return (
    <li className="flex flex-col gap-2 rounded-lg border border-border p-3">
      <div className="flex items-center gap-2">
        {editing ? (
          <form
            className="flex flex-1 gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (!nm) return;
              void onSave({ ...area, name: nm }).then((ok) => ok && setEditing(false));
            }}
          >
            <Input dir="auto" value={name} onChange={(e) => setName(e.target.value)} aria-label={t.nameLabel} maxLength={100} autoFocus />
            <Button type="submit" size="icon" variant="outline" disabled={busy || !nm} aria-label={he.common.save}>
              <Check aria-hidden />
            </Button>
            <Button
              size="icon"
              variant="ghost"
              aria-label={he.common.cancel}
              onClick={() => {
                setName(area.name);
                setEditing(false);
              }}
            >
              <X aria-hidden />
            </Button>
          </form>
        ) : (
          <>
            <h3 className="flex-1 font-semibold">
              <bdi>{area.name}</bdi>
            </h3>
            <Button size="icon" variant="ghost" disabled={busy} aria-label={t.rename(area.name)} onClick={() => setEditing(true)}>
              <Pencil aria-hidden />
            </Button>
            <Button size="icon" variant="ghost" disabled={busy} aria-label={t.remove(area.name)} onClick={() => setConfirming(true)}>
              <Trash2 aria-hidden />
            </Button>
          </>
        )}
      </div>
      {confirming && (
        <div role="alert" className="flex flex-wrap items-center gap-2 rounded-md bg-threat/10 p-2 text-sm">
          <span className="flex-1">{t.confirmRemove}</span>
          <Button size="sm" variant="destructive" disabled={busy} onClick={() => void onSave(null).then((ok) => ok || setConfirming(false))}>
            {t.confirmYes}
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setConfirming(false)}>
            {he.common.cancel}
          </Button>
        </div>
      )}
      <ul className="flex flex-wrap gap-2" aria-label={t.aliasesLabel(area.name)}>
        {area.aliases.map((x) => {
          const isName = same(x, area.name);
          return (
            <li key={x}>
              <Badge variant="outline" className={cn("py-1 text-sm", isName ? "px-3" : "ps-3 pe-1")} title={isName ? t.nameIsAlias : undefined}>
                <bdi>{x}</bdi>
                {!isName && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void onSave({ ...area, aliases: area.aliases.filter((y) => y !== x) })}
                    aria-label={t.removeAlias(x)}
                    className="cursor-pointer rounded-full p-1 hover:bg-muted"
                  >
                    <X className="size-3.5" aria-hidden />
                  </button>
                )}
              </Badge>
            </li>
          );
        })}
      </ul>
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (!al || dupAlias) return;
          void onSave({ ...area, aliases: [...area.aliases, al] }).then((ok) => ok && setAlias(""));
        }}
      >
        <Input dir="auto" value={alias} onChange={(e) => setAlias(e.target.value)} placeholder={t.aliasPlaceholder} aria-label={`${t.addAlias}: ${area.name}`} maxLength={100} className="h-8" />
        <Button type="submit" size="sm" variant="outline" disabled={busy || !al || dupAlias}>
          <Plus aria-hidden />
          {t.addAlias}
        </Button>
      </form>
    </li>
  );
}

export function AreaEditor() {
  const { data, error, loading, setData, reload } = useAsync(() => areaApi.listAreas(), []);
  const [input, setInput] = useState("");
  const [msg, setMsg] = useState<Msg>(null);
  const [busy, setBusy] = useState(false);
  const list = data ?? [];
  const n = input.trim();
  const dupName = list.some((a) => same(a.name, n));

  async function save(next: Area[]): Promise<boolean> {
    setBusy(true);
    setMsg(null);
    try {
      setData(await areaApi.setAreas(next));
      setMsg({ ok: true, text: he.common.saved });
      return true;
    } catch (e) {
      setMsg({ ok: false, text: `${he.errors.save}: ${errText(e)}` });
      void reload(); // show what is really saved
      return false;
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
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (n && !dupName) void save([...list, { id: "", name: n, aliases: [] }]).then((ok) => ok && setInput(""));
          }}
        >
          <Input dir="auto" value={input} onChange={(e) => setInput(e.target.value)} placeholder={t.newPlaceholder} aria-label={t.newPlaceholder} maxLength={100} />
          <Button type="submit" disabled={busy || !n || dupName}>
            <Plus aria-hidden />
            {t.addArea}
          </Button>
        </form>
        {loading && !data && <LoadingState label={he.common.loading} className="p-2" />}
        {error && !data && <ErrorState message={`${he.errors.load}: ${error}`} />}
        {data && list.length === 0 && <p className="text-sm text-muted-foreground">{t.empty}</p>}
        <ul className="flex flex-col gap-2">
          {list.map((a) => (
            <AreaRow
              key={`${a.id}:${a.name}`}
              area={a}
              busy={busy}
              onSave={(next) => save(next ? list.map((x) => (x.id === a.id ? next : x)) : list.filter((x) => x.id !== a.id))}
            />
          ))}
        </ul>
        {msg && (
          <p role="status" className={cn("text-sm", msg.ok ? "text-ok" : "text-threat")}>
            {msg.text}
          </p>
        )}
      </CardContent>
    </Card>
  );
}
