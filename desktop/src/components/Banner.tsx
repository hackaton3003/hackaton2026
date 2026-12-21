import { AlertTriangle, BellRing } from "lucide-react";
import { Link } from "react-router-dom";
import { useAppStatus } from "@/hooks/useAppStatus";
import { he, runErrorText } from "@/strings.he";

/**
 * Top banner (IMP-4): shown while any important mail is unhandled. Also shows the last run
 * error (APP-4, IN-9 "re-authorize Gmail").
 */
export function Banner() {
  const { status } = useAppStatus();
  const n = status?.unhandled_important ?? 0;
  const err = status?.last_error;
  return (
    <div aria-live="polite">
      {n > 0 && (
        <div role="alert" className="flex items-center gap-3 border-b border-threat/40 bg-threat/15 px-5 py-2.5">
          <BellRing className="size-5 shrink-0 text-threat" aria-hidden />
          <span className="font-semibold">{he.banner.text(n)}</span>
          <Link
            to="/important"
            className="ms-auto rounded-md bg-destructive px-3 py-1.5 text-sm font-semibold text-destructive-foreground hover:bg-destructive/85"
          >
            {he.banner.open}
          </Link>
        </div>
      )}
      {err && (
        <div role="alert" className="flex items-center gap-3 border-b border-urgency/40 bg-urgency/10 px-5 py-2">
          <AlertTriangle className="size-4 shrink-0 text-urgency" aria-hidden />
          <span className="font-semibold">{he.runError.title as string}:</span>
          <span>{runErrorText(err.error_code)}</span>
          <Link to="/rules" className="ms-auto text-sm underline underline-offset-4">
            {he.rules.runStatus}
          </Link>
        </div>
      )}
    </div>
  );
}
