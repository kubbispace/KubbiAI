// Adapted from shadcn/ui (MIT, see web/THIRD_PARTY_NOTICES.md). Non-modal only: the modal
// variant locks scroll through react-remove-scroll, which injects a <style> the CSP blocks.
import * as PopoverPrimitive from "@radix-ui/react-popover";
import type { ComponentProps } from "react";
import { cn } from "../../lib/cn";
import { usePortalContainer } from "./portal";

export function Popover(props: Omit<ComponentProps<typeof PopoverPrimitive.Root>, "modal">) {
  return <PopoverPrimitive.Root {...props} modal={false} />;
}

export const PopoverTrigger = PopoverPrimitive.Trigger;
export const PopoverClose = PopoverPrimitive.Close;

export function PopoverContent({
  className,
  align = "start",
  sideOffset = 6,
  ...props
}: ComponentProps<typeof PopoverPrimitive.Content>) {
  const container = usePortalContainer();
  return (
    <PopoverPrimitive.Portal container={container}>
      <PopoverPrimitive.Content
        align={align}
        sideOffset={sideOffset}
        className={cn(
          "z-50 w-64 rounded-lg border border-border-soft bg-surface p-1 text-fg shadow-pop outline-none",
          className,
        )}
        {...props}
      />
    </PopoverPrimitive.Portal>
  );
}
