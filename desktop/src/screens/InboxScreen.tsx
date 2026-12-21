import { Bell, ChevronLeft, ChevronRight, Inbox, Search } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Segmented } from "@/components/ui/segmented";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";
import { MailDetailView } from "@/components/MailDetailView";
import { useAsync } from "@/hooks/useAsync";
import { useAppStatus } from "@/hooks/useAppStatus";
import { he } from "@/strings.he";
import { MailListItem } from "./MailListItem";

export function InboxScreen() {
  const { dataVersion } = useAppStatus();
  const [page, setPage] = useState(0);
  const [query, setQuery] = useState("");
  const [debounced, setDebounced] = useState("");
  const [importantOnly, setImportantOnly] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);

  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(query), 250);
    return () => window.clearTimeout(t);
  }, [query]);
  useEffect(() => setPage(0), [debounced, importantOnly]);

  const { data, error, loading } = useAsync(
    () => api.listMails(page, { query: debounced || null, important_only: importantOnly }),
    [page, debounced, importantOnly, dataVersion],
  );
  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;
  const filtering = debounced !== "" || importantOnly;

  return (
    <div className="grid h-full min-h-0 grid-cols-[minmax(340px,440px)_1fr]">
      <section aria-label={he.inbox.title} className="flex min-h-0 flex-col border-e border-border">
        <div className="flex flex-col gap-2 border-b border-border p-3">
          <div className="relative">
            <Search className="pointer-events-none absolute start-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
            <Input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={he.inbox.searchPlaceholder}
              aria-label={he.common.search}
              className="ps-9"
            />
          </div>
          <div className="flex items-center justify-between text-sm">
            <Segmented
              label={he.inbox.filterLabel}
              value={importantOnly ? "important" : "all"}
              onChange={(v) => setImportantOnly(v === "important")}
              options={[
                { value: "all", label: he.inbox.filterAll, icon: <Inbox aria-hidden /> },
                { value: "important", label: he.inbox.filterImportant, icon: <Bell aria-hidden /> },
              ]}
            />
            {data && <span className="text-muted-foreground">{he.inbox.total(data.total)}</span>}
          </div>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto">
          {loading && !data && <LoadingState label={he.common.loading} />}
          {error && <ErrorState className="m-3" message={`${he.errors.load}: ${error}`} />}
          {data && data.items.length === 0 && (
            <EmptyState title={filtering ? he.inbox.noResults : he.inbox.empty} hint={filtering ? undefined : he.inbox.emptyHint} />
          )}
          {data?.items.map((row) => (
            <MailListItem key={row.gmail_id} row={row} selected={row.gmail_id === selected} onSelect={() => setSelected(row.gmail_id)} />
          ))}
        </div>
        {data && pages > 1 && (
          <nav className="flex items-center justify-between border-t border-border p-2 text-sm" aria-label={he.common.pageOf(page + 1, pages)}>
            <Button variant="ghost" size="sm" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>
              <ChevronRight aria-hidden />
              {he.common.prev}
            </Button>
            <span className="text-muted-foreground">{he.common.pageOf(page + 1, pages)}</span>
            <Button variant="ghost" size="sm" disabled={page + 1 >= pages} onClick={() => setPage((p) => p + 1)}>
              {he.common.next}
              <ChevronLeft aria-hidden />
            </Button>
          </nav>
        )}
      </section>
      <section className="min-h-0 overflow-y-auto">
        {selected ? <MailDetailView id={selected} /> : <EmptyState title={he.inbox.selectHint} />}
      </section>
    </div>
  );
}
