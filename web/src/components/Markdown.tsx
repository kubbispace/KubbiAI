import DOMPurify, { type Config } from "dompurify";
import { Marked } from "marked";
import { useEffect, useRef } from "react";
import { cn } from "../lib/cn";

const marked = new Marked({ gfm: true, breaks: false });

// AI output and API payloads are untrusted. Only plain document markup survives: no images
// (they would leak the viewer's address), no inline styles (blocked by the CSP anyway),
// no forms or embeds, and links limited to http(s)/mailto.
const SANITIZE: Config & { RETURN_DOM_FRAGMENT: true } = {
  USE_PROFILES: { html: true },
  FORBID_TAGS: ["style", "img", "picture", "video", "audio", "iframe", "form", "input", "button", "svg", "math"],
  FORBID_ATTR: ["style", "class", "id", "srcset"],
  ALLOWED_URI_REGEXP: /^(?:https?:|mailto:|#)/i,
  RETURN_DOM_FRAGMENT: true,
};

let hooked = false;
function ensureHooks(): void {
  if (hooked) return;
  hooked = true;
  DOMPurify.addHook("afterSanitizeAttributes", (node) => {
    if (node.tagName === "A" && node.getAttribute("href")) {
      node.setAttribute("target", "_blank");
      node.setAttribute("rel", "noopener noreferrer");
    }
  });
}

export function renderMarkdown(source: string): DocumentFragment {
  ensureHooks();
  // DOMPurify 3.5 types the fragment as nullable (no DOM to sanitize with): show nothing then.
  return DOMPurify.sanitize(marked.parse(source, { async: false }), SANITIZE) ?? document.createDocumentFragment();
}

/** Sanitized Markdown appended as DOM nodes (no innerHTML from React). */
export function Markdown({ source, className, onRender }: { source: string | null | undefined; className?: string; onRender?: (root: HTMLElement) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const onRenderRef = useRef(onRender);
  onRenderRef.current = onRender;
  useEffect(() => {
    const root = ref.current;
    if (!root) return;
    root.replaceChildren(renderMarkdown(source ?? ""));
    onRenderRef.current?.(root);
  }, [source]);
  return <div ref={ref} className={cn("markdown", className)} />;
}
