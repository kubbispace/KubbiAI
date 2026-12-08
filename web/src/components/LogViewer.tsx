import { ArrowDown } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";

/**
 * Run output as a monospace log. Follows new output while the reader is at the bottom and
 * stops following once they scroll up (pattern from Paperclip's run-log LogViewer, MIT).
 */
export function LogViewer({ text, className, emptyText }: { text: string | null | undefined; className?: string; emptyText?: string }) {
  const { tr } = useI18n();
  const ref = useRef<HTMLPreElement>(null);
  const [follow, setFollow] = useState(true);

  // biome-ignore lint/correctness/useExhaustiveDependencies: re-run when the text grows.
  useEffect(() => {
    const node = ref.current;
    if (node && follow) node.scrollTop = node.scrollHeight;
  }, [text, follow]);

  if (!text) return <p className="text-[13px] text-subtle">{emptyText ?? tr("No output.", "Sem saída.")}</p>;

  return (
    <div className="relative">
      <pre
        ref={ref}
        onScroll={(event) => {
          const node = event.currentTarget;
          setFollow(node.scrollHeight - node.scrollTop - node.clientHeight < 24);
        }}
        className={cn(
          "max-h-80 overflow-auto rounded-md border border-border-soft bg-surface-2 px-3 py-2 font-mono text-xs leading-relaxed whitespace-pre-wrap break-words",
          className,
        )}
      >
        {text}
      </pre>
      {!follow && (
        <button
          type="button"
          onClick={() => setFollow(true)}
          className="absolute right-2 bottom-2 inline-flex h-6 items-center gap-1 rounded-md border border-border-soft bg-surface px-2 text-xs font-bold text-muted shadow-card"
        >
          <ArrowDown className="size-3" aria-hidden="true" /> {tr("Follow", "Acompanhar")}
        </button>
      )}
    </div>
  );
}
