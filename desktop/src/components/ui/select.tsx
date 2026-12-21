import * as React from "react";
import { cn } from "@/lib/utils";

/** Native select: correct RTL behaviour and keyboard support without a popover library. */
export function Select({ className, ...props }: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select
      className={cn(
        "flex h-10 w-full cursor-pointer rounded-md border border-input bg-background px-3 py-2 text-sm disabled:opacity-50",
        className,
      )}
      {...props}
    />
  );
}
