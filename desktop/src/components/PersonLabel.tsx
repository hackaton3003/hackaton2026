import { Badge } from "@/components/ui/badge";
import { he } from "@/strings.he";

/** The operator-set name, or the email with a "needs a name" badge (PER-3). */
export function PersonLabel({ name, email, className }: { name: string | null; email: string; className?: string }) {
  if (name) {
    return (
      <span dir="auto" className={className}>
        {name}
      </span>
    );
  }
  return (
    <span className={`inline-flex flex-wrap items-center gap-1.5 ${className ?? ""}`}>
      <span dir="ltr" className="truncate">
        {email}
      </span>
      <Badge variant="warn">{he.tags.needsName}</Badge>
    </span>
  );
}
