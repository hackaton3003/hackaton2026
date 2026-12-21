// Track D: a person's writing baseline (STY-3/4): baseline size or "אין עדיין בסיס", the
// feature table and recent flags. Signals only; no score or label about the person.
import { PenLine } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";
import { useAsync } from "@/hooks/useAsync";
import { formatDateTime } from "@/lib/utils";
import { styApi } from "./api";
import { BOOL_FEATURES, describeSignal, topSignals, valueText } from "./signals";
import { styHe } from "./strings.he";
import { useIngestTick } from "./useIngestTick";

function rangeText(feature: string, std: number): string {
  if (BOOL_FEATURES.has(feature)) return "—";
  if (feature === "send_hour") return `±${Math.round(std * 10) / 10} ${styHe.hoursShort}`;
  return `±${valueText(feature, std)}`;
}

export function PersonStylePanel({ email }: { email: string }) {
  const tick = useIngestTick();
  const { data, error, loading, reload } = useAsync(() => styApi.getPersonStyle(email), [email, tick]);

  return (
    <Card>
      <CardHeader>
        <CardTitle>{styHe.panelTitle}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        {loading && !data && <LoadingState label={styHe.loading} />}
        {error && (
          <div className="space-y-2">
            <ErrorState message={styHe.loadError} />
            <Button variant="outline" size="sm" onClick={() => void reload()}>
              {styHe.retry}
            </Button>
          </div>
        )}
        {data && !data.has_baseline && (
          <EmptyState
            className="p-4"
            icon={<PenLine className="size-6" aria-hidden />}
            title={styHe.noBaseline}
            hint={styHe.noBaselineHint(data.analyzed_n, data.min_baseline)}
          />
        )}
        {data && data.has_baseline && (
          <>
            <p className="text-sm text-muted-foreground">{styHe.baselineN(data.baseline_n)}</p>
            <table className="w-full text-sm">
              <caption className="sr-only">{styHe.panelTitle}</caption>
              <thead>
                <tr className="border-b text-muted-foreground">
                  <th scope="col" className="py-1 text-start font-medium">{styHe.colFeature}</th>
                  <th scope="col" className="py-1 text-start font-medium">{styHe.colMean}</th>
                  <th scope="col" className="py-1 text-start font-medium">{styHe.colStd}</th>
                </tr>
              </thead>
              <tbody>
                {data.features.map((f) => (
                  <tr key={f.feature} className="border-b border-border/50">
                    <td className="py-1">{styHe.features[f.feature] ?? f.feature}</td>
                    <td className="py-1 text-start tabular-nums">
                      <bdi>{valueText(f.feature, f.mean)}</bdi>
                    </td>
                    <td className="py-1 text-start tabular-nums text-muted-foreground">
                      <bdi>{rangeText(f.feature, f.std)}</bdi>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div>
              <h4 className="mb-1 text-sm font-semibold">{styHe.recentFlags}</h4>
              {data.recent_flags.length === 0 ? (
                <p className="text-sm text-muted-foreground">{styHe.noFlags}</p>
              ) : (
                <ul className="space-y-1 text-sm">
                  {data.recent_flags.map((f) => (
                    <li key={f.mail_id}>
                      <span className="font-medium tabular-nums">
                        <bdi>{formatDateTime(f.sent_at)}</bdi>
                      </span>
                      <span className="ms-2 text-muted-foreground">{topSignals(f.signals, 2).map(describeSignal).join(" · ")}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}
