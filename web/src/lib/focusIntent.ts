// Whether the focus that is happening now came from keyboard navigation (Tab / Shift+Tab).
// Tooltips open on hover and on Tab focus only: never on focus moved by script (a dialog opening,
// autofocus, focus returning after Esc) nor on click.

let lastKey: string | null = null;
let lastAt = 0;

function onKeyDown(event: KeyboardEvent) {
  lastKey = event.key;
  lastAt = Date.now();
}

function onPointerDown() {
  lastKey = null;
}

if (typeof document !== "undefined") {
  document.addEventListener("keydown", onKeyDown, true);
  document.addEventListener("pointerdown", onPointerDown, true);
  document.addEventListener("mousedown", onPointerDown, true);
}

/** True right after Tab / Shift+Tab (the focus is the person moving through the page). */
export function focusFromTab(): boolean {
  return lastKey === "Tab" && Date.now() - lastAt < 1500;
}
