import { createContext, useContext } from "react";

/**
 * Radix portals render into document.body, which sits below an open native <dialog>
 * (the top layer). Dialogs provide themselves here so popovers inside them stay visible.
 */
export const PortalContainer = createContext<HTMLElement | null>(null);

export function usePortalContainer(): HTMLElement | undefined {
  return useContext(PortalContainer) ?? undefined;
}
