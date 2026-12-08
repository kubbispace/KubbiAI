// Adapted from shadcn/ui (MIT, see web/THIRD_PARTY_NOTICES.md). Always modal={false}: the modal
// menu uses react-remove-scroll, whose injected <style> is blocked by the gateway CSP.
import * as Menu from "@radix-ui/react-dropdown-menu";
import type { ComponentProps } from "react";
import { cn } from "../../lib/cn";
import { usePortalContainer } from "./portal";

export function DropdownMenu(props: Omit<ComponentProps<typeof Menu.Root>, "modal">) {
  return <Menu.Root {...props} modal={false} />;
}

export const DropdownMenuTrigger = Menu.Trigger;

export function DropdownMenuContent({ className, align = "end", sideOffset = 6, ...props }: ComponentProps<typeof Menu.Content>) {
  const container = usePortalContainer();
  return (
    <Menu.Portal container={container}>
      <Menu.Content
        align={align}
        sideOffset={sideOffset}
        className={cn("z-50 min-w-44 rounded-lg border border-border-soft bg-surface p-1 text-fg shadow-pop", className)}
        {...props}
      />
    </Menu.Portal>
  );
}

export function DropdownMenuItem({ className, ...props }: ComponentProps<typeof Menu.Item>) {
  return (
    <Menu.Item
      className={cn(
        "flex h-8 cursor-pointer select-none items-center gap-2 rounded-md px-2 text-[13px] outline-none data-[disabled]:pointer-events-none data-[highlighted]:bg-hover data-[disabled]:opacity-50",
        className,
      )}
      {...props}
    />
  );
}

export function DropdownMenuLabel({ className, ...props }: ComponentProps<typeof Menu.Label>) {
  return (
    <Menu.Label
      className={cn("px-2 pt-1.5 pb-1 text-xs font-bold text-muted", className)}
      {...props}
    />
  );
}

export function DropdownMenuSeparator({ className, ...props }: ComponentProps<typeof Menu.Separator>) {
  return <Menu.Separator className={cn("my-1 h-px bg-border-soft", className)} {...props} />;
}
