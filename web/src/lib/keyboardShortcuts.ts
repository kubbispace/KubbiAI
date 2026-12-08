// Adapted from Paperclip — ui/src/lib/keyboardShortcuts.ts (commit fb66325).
// Copyright (c) 2025 Paperclip AI. MIT License: see web/THIRD_PARTY_NOTICES.md.
// Changes: only the helpers used here; blocking dialog = native modal <dialog>.
export const KEYBOARD_SHORTCUT_TEXT_INPUT_SELECTOR = [
  "input",
  "textarea",
  "select",
  "[contenteditable='true']",
  "[contenteditable='plaintext-only']",
  "[role='textbox']",
  "[role='combobox']",
].join(", ");

const PAGE_SEARCH_SHORTCUT_SELECTOR = "[data-page-search-target='true']";

export function isKeyboardShortcutTextInputTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  return !!target.closest(KEYBOARD_SHORTCUT_TEXT_INPUT_SELECTOR);
}

/** A modal native dialog owns the keyboard until it closes. The peek panel is not modal. */
export function hasBlockingShortcutDialog(root: ParentNode = document): boolean {
  return !!root.querySelector("dialog[open][data-variant='modal'], dialog[open][data-variant='drawer']");
}

export function hasModifier(event: KeyboardEvent): boolean {
  return event.metaKey || event.ctrlKey || event.altKey;
}

/** Whether a page-level shortcut should run for this key event. */
export function shouldHandlePageShortcut(event: KeyboardEvent): boolean {
  return !event.defaultPrevented && !hasModifier(event) && !isKeyboardShortcutTextInputTarget(event.target) && !hasBlockingShortcutDialog();
}

export function focusPageSearchShortcutTarget(root: ParentNode = document): boolean {
  const target = Array.from(root.querySelectorAll<HTMLElement>(PAGE_SEARCH_SHORTCUT_SELECTOR)).find(
    (candidate) => candidate.isConnected && candidate.getClientRects().length > 0,
  );
  if (!target) return false;
  // A search behind a button (e.g. "Buscar pessoa" in the org chart) opens it.
  if (target instanceof HTMLButtonElement) {
    target.click();
    return true;
  }
  target.focus();
  if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) target.select();
  return true;
}
