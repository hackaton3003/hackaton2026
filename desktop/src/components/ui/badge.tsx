import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-semibold whitespace-nowrap",
  {
    variants: {
      variant: {
        default: "border-transparent bg-secondary text-secondary-foreground",
        outline: "border-border text-muted-foreground",
        threat: "border-threat/40 bg-threat/15 text-threat",
        urgency: "border-urgency/40 bg-urgency/15 text-urgency",
        keyword: "border-keyword/40 bg-keyword/15 text-keyword",
        distress: "border-distress/40 bg-distress/15 text-distress",
        style: "border-style/40 bg-style/15 text-style",
        injection: "border-injection/40 bg-injection/15 text-injection",
        ok: "border-ok/40 bg-ok/15 text-ok",
        warn: "border-urgency/40 bg-urgency/10 text-urgency",
      },
    },
    defaultVariants: { variant: "default" },
  },
);

export interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement>, VariantProps<typeof badgeVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ variant }), className)} {...props} />;
}
