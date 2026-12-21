// Track D: a person's writing baseline (STY-3/4): baseline size or "אין עדיין בסיס", the
// feature table and recent flags. Signals only; no score or label about the person.
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { useAsync } from "@/hooks/useAsync";
import { styApi } from "./api";
import { describeSignal, topSignals, valueText } from "./signals";
import { styHe } from "./strings.he";
import { useIngestTick } from "./useIngestTick";

function fmtDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(d.getDate())}/${p(d.getMonth() + 1)}/${d.getFullYear()} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function rangeText(feature: string, std: number): string {
  if (feature === "send_hour") return `±${Math.round(std * 10) / 10} ${styHe.hoursShort}`;
  return `±${valueText(feature, std)}`;
}

export function PersonStylePanel({ email }: { email: string }) {
  const tick = useIngestTick();
  const { data, error, loading } = useAsync(() => styApi.getPersonStyle(email), [email, tick]);

  return (
    <Card>
      <CardHeader>
        <CardTitle>{styHe.panelTitle}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        {loading && !data && <LoadingState label={styHe.loading} />}
        {error && <ErrorState message={styHe.loadError} />}
        {data && !data.has_baseline && (
          <div>
            <p className="font-semibold">{styHe.noBaseline}</p>
            <p className="text-sm text-muted-foreground">{styHe.noBaselineHint(data.analyzed_n, data.min_baseline)}</p>
          </div>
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
          </>
        )}
        {data && (
          <div>
            <h4 className="mb-1 text-sm font-semibold">{styHe.recentFlags}</h4>
            {data.recent_flags.length === 0 ? (
              <p className="text-sm text-muted-foreground">{styHe.noFlags}</p>
            ) : (
              <ul className="space-y-1 text-sm">
                {data.recent_flags.map((f) => (
                  <li key={f.mail_id}>
                    <span className="font-medium tabular-nums">
                      <bdi>{fmtDate(f.sent_at)}</bdi>
                    </span>
                    <span className="ms-2 text-muted-foreground">{topSignals(f.signals, 2).map(describeSignal).join(" · ")}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
