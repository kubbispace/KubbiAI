// Adapted from shadcn/ui (MIT, see web/THIRD_PARTY_NOTICES.md): Radix Tabs with an underline indicator.
import * as TabsPrimitive from "@radix-ui/react-tabs";
import type { ComponentProps } from "react";
import { cn } from "../../lib/cn";

export const Tabs = TabsPrimitive.Root;

export function TabsList({ className, ...props }: ComponentProps<typeof TabsPrimitive.List>) {
  return (
    // Scrolls sideways on narrow screens without triggering a vertical scrollbar.
    <TabsPrimitive.List className={cn("flex max-w-full min-w-0 items-center gap-1 overflow-x-auto overflow-y-hidden border-b border-border-soft", className)} {...props} />
  );
}

export function TabsTrigger({ className, ...props }: ComponentProps<typeof TabsPrimitive.Trigger>) {
  return (
    <TabsPrimitive.Trigger
      className={cn(
        "relative inline-flex h-9 shrink-0 items-center gap-1.5 rounded-t-sm whitespace-nowrap border-b-2 border-transparent px-2.5 text-[13px] font-bold text-muted transition-colors hover:text-fg focus-visible:outline-offset-[-2px] data-[state=active]:border-primary data-[state=active]:text-fg",
        className,
      )}
      {...props}
    />
  );
}

export function TabsContent({ className, ...props }: ComponentProps<typeof TabsPrimitive.Content>) {
  return <TabsPrimitive.Content className={cn("outline-none", className)} {...props} />;
}
