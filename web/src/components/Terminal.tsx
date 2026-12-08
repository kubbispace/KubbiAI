import { ArrowDown } from "lucide-react";
import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";

interface Span {
  text: string;
  classes: string[];
  /** Offset in the source text: a stable React key for append-only output. */
  start: number;
}

const FG: Record<number, string> = {
  30: "ansi-black", 31: "ansi-red", 32: "ansi-green", 33: "ansi-yellow", 34: "ansi-blue", 35: "ansi-magenta", 36: "ansi-cyan", 37: "ansi-white",
  90: "ansi-bright-black", 91: "ansi-red", 92: "ansi-green", 93: "ansi-yellow", 94: "ansi-blue", 95: "ansi-magenta", 96: "ansi-cyan", 97: "ansi-white",
};

/**
 * SGR escape codes to CSS classes (colours, bold, dim, italic, underline). Everything else
 * (cursor movement, OSC titles) is dropped. No inline styles: the CSP forbids them as attributes.
 */
export function parseAnsi(input: string): Span[] {
  const spans: Span[] = [];
  let fg: string | null = null;
  const flags = new Set<string>();
  // biome-ignore lint/suspicious/noControlCharactersInRegex: ANSI escapes start with ESC (0x1b).
  const pattern = /\u001b\[([0-9;]*)m|\u001b\[[0-9;?]*[A-Za-z]|\u001b\][^\u0007]*\u0007/g;
  let last = 0;
  const push = (text: string, start: number) => {
    if (text) spans.push({ text, classes: [...(fg ? [fg] : []), ...flags], start });
  };
  for (let match = pattern.exec(input); match; match = pattern.exec(input)) {
    push(input.slice(last, match.index), last);
    last = match.index + match[0].length;
    if (match[1] === undefined) continue;
    const codes = match[1] === "" ? [0] : match[1].split(";").map(Number);
    for (const code of codes) {
      if (code === 0) {
        fg = null;
        flags.clear();
      } else if (code === 1) flags.add("ansi-bold");
      else if (code === 2) flags.add("ansi-dim");
      else if (code === 3) flags.add("ansi-italic");
      else if (code === 4) flags.add("ansi-underline");
      else if (code === 22) {
        flags.delete("ansi-bold");
        flags.delete("ansi-dim");
      }
      else if (code === 23) flags.delete("ansi-italic");
      else if (code === 24) flags.delete("ansi-underline");
      else if (code === 39) fg = null;
      else if (FG[code]) fg = FG[code] ?? null;
    }
  }
  push(input.slice(last), last);
  return spans;
}

/**
 * Read-only terminal: monospace, ANSI colours as classes, follows new output and lets go when
 * the reader scrolls up (not xterm.js, which injects <style> elements the CSP blocks).
 */
export function Terminal({ text, title, empty, className, footer }: { text: string; title?: string; empty?: ReactNode; className?: string; footer?: ReactNode }) {
  const { tr } = useI18n();
  const ref = useRef<HTMLPreElement>(null);
  const [follow, setFollow] = useState(true);
  const spans = useMemo(() => parseAnsi(text), [text]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: scroll again whenever the text grows.
  useEffect(() => {
    const node = ref.current;
    if (node && follow) node.scrollTop = node.scrollHeight;
  }, [text, follow]);

  return (
    <section aria-label={title ?? tr("Output", "Saída")} className={cn("relative overflow-hidden rounded-lg border border-[#2a3440] bg-[#0f141a] text-[#d6dde4]", className)}>
      {title && (
        <div className="flex h-7 items-center gap-1.5 border-b border-[#2a3440] px-3 font-mono text-xs text-[#8a96a3]">
          <span className="size-2 rounded-full bg-[#3a4654]" aria-hidden="true" />
          {title}
        </div>
      )}
      <pre
        ref={ref}
        onScroll={(event) => {
          const node = event.currentTarget;
          setFollow(node.scrollHeight - node.scrollTop - node.clientHeight < 24);
        }}
        className="max-h-72 min-h-16 overflow-auto px-3 py-2 font-mono text-xs leading-relaxed whitespace-pre-wrap break-words outline-none focus-visible:ring-2 focus-visible:ring-primary focus-visible:ring-inset"
      >
        {text ? spans.map((span) => <span key={span.start} className={span.classes.join(" ") || undefined}>{span.text}</span>) : <span className="text-[#8a96a3]">{empty ?? tr("No output.", "Sem saída.")}</span>}
      </pre>
      {!follow && (
        <button
          type="button"
          onClick={() => setFollow(true)}
          className="absolute right-2 bottom-2 inline-flex h-6 items-center gap-1 rounded-md border border-[#2a3440] bg-[#18202a] px-2 text-xs font-bold text-[#d6dde4]"
        >
          <ArrowDown className="size-3" aria-hidden="true" /> {tr("Follow", "Acompanhar")}
        </button>
      )}
      {footer && <div className="border-t border-[#2a3440] px-3 py-1.5 text-xs text-[#8a96a3]">{footer}</div>}
    </section>
  );
}
