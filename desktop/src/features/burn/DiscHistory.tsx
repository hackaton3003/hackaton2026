// Track C: disc history on the People detail (APP-3, BRN-7/8; spec §6.2).
import { CheckCircle2, History, XCircle } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";
import { useAppStatus } from "@/hooks/useAppStatus";
import { useAsync } from "@/hooks/useAsync";
import { formatDateTime } from "@/lib/utils";
import { he } from "@/strings.he";
import { burnApi } from "./api";
import { errorText, weekRange } from "./format";
import { useBurnState } from "./store";
import { burnHe } from "./strings.he";

/** Keyed by person, so one person's list never shows under another's name. */
export function DiscHistory({ email }: { email: string }) {
  return <PersonDiscHistory key={email} email={email} />;
}

function PersonDiscHistory({ email }: { email: string }) {
  const { dataVersion } = useAppStatus();
  const { finished } = useBurnState();
  // Reloads once per finished burn as well as on ingest: a bad disc is history too (BRN-7).
  const discs = useAsync(() => burnApi.listDiscs(email), [email, dataVersion, finished]);
  const h = burnHe.history;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <History className="size-5" aria-hidden />
          {h.title}
        </CardTitle>
      </CardHeader>
      <CardContent>
        {discs.loading && !discs.data ? (
          <LoadingState label={h.loading} />
        ) : discs.error ? (
          <ErrorState message={`${he.errors.load}: ${errorText(discs.error)}`} />
        ) : !discs.data?.length ? (
          <EmptyState title={h.empty} className="p-4" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-muted-foreground">
                  <th scope="col" className="py-2 pe-3 text-start font-medium">{h.label}</th>
                  <th scope="col" className="py-2 pe-3 text-start font-medium">{h.week}</th>
                  <th scope="col" className="py-2 pe-3 text-start font-medium">{h.burnedAt}</th>
                  <th scope="col" className="py-2 pe-3 text-start font-medium">{h.mails}</th>
                  <th scope="col" className="py-2 text-start font-medium">{h.status}</th>
                </tr>
              </thead>
              <tbody>
                {discs.data.map((d) => (
                  <tr key={d.id} className="border-b border-border/60 align-top last:border-0">
                    <td className="py-2 pe-3"><bdi className="font-mono">{d.label}</bdi></td>
                    <td className="py-2 pe-3"><bdi className="tabular-nums">{weekRange(d.week_start)}</bdi></td>
                    <td className="py-2 pe-3"><bdi className="tabular-nums">{formatDateTime(d.burned_at)}</bdi></td>
                    <td className="py-2 pe-3 tabular-nums">{d.mail_count}</td>
                    <td className="py-2">
                      {d.status === "ok" ? (
                        <Badge variant="ok" title={d.iso_sha256 ?? undefined}>
                          <CheckCircle2 className="size-3" aria-hidden />
                          {h.ok}
                        </Badge>
                      ) : (
                        <div className="flex flex-col items-start gap-1">
                          <Badge variant="threat">
                            <XCircle className="size-3" aria-hidden />
                            {h.bad}
                          </Badge>
                          {d.error && <span className="text-xs text-muted-foreground">{errorText(d.error)}</span>}
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
