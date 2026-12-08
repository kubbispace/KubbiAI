import { useMemo } from "react";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";

type Op = { kind: "same" | "add" | "del"; text: string; a?: number; b?: number };

const MAX_CELLS = 4_000_000;

/** Line diff by longest common subsequence; very large inputs fall back to removed-then-added. */
export function diffLines(before: string, after: string): Op[] {
  const a = before.split("\n");
  const b = after.split("\n");
  if (a.length * b.length > MAX_CELLS) {
    return [...a.map((text, i) => ({ kind: "del" as const, text, a: i + 1 })), ...b.map((text, i) => ({ kind: "add" as const, text, b: i + 1 }))];
  }
  // lcs[i][j] = LCS length of a[i:] and b[j:], in one flat array.
  const width = b.length + 1;
  const lcs = new Uint32Array((a.length + 1) * width);
  for (let i = a.length - 1; i >= 0; i--)
    for (let j = b.length - 1; j >= 0; j--)
      lcs[i * width + j] = a[i] === b[j] ? (lcs[(i + 1) * width + j + 1] ?? 0) + 1 : Math.max(lcs[(i + 1) * width + j] ?? 0, lcs[i * width + j + 1] ?? 0);
  const ops: Op[] = [];
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      ops.push({ kind: "same", text: a[i] ?? "", a: i + 1, b: j + 1 });
      i++;
      j++;
    } else if ((lcs[(i + 1) * width + j] ?? 0) >= (lcs[i * width + j + 1] ?? 0)) {
      ops.push({ kind: "del", text: a[i] ?? "", a: i + 1 });
      i++;
    } else {
      ops.push({ kind: "add", text: b[j] ?? "", b: j + 1 });
      j++;
    }
  }
  while (i < a.length) ops.push({ kind: "del", text: a[i] ?? "", a: ++i });
  while (j < b.length) ops.push({ kind: "add", text: b[j] ?? "", b: ++j });
  return ops;
}

const CONTEXT = 3;

/** Unified line diff with line numbers; long unchanged runs collapse to a marker. */
export function LineDiff({ before, after, className }: { before: string; after: string; className?: string }) {
  const { tr } = useI18n();
  const ops = useMemo(() => diffLines(before, after), [before, after]);
  const added = ops.filter((op) => op.kind === "add").length;
  const removed = ops.filter((op) => op.kind === "del").length;
  const rows = useMemo(() => {
    const near = new Set<number>();
    ops.forEach((op, index) => {
      if (op.kind === "same") return;
      for (let k = Math.max(0, index - CONTEXT); k <= Math.min(ops.length - 1, index + CONTEXT); k++) near.add(k);
    });
    const out: Array<{ op: Op; index: number } | { gap: number; index: number }> = [];
    let skipped = 0;
    ops.forEach((op, index) => {
      if (op.kind === "same" && !near.has(index)) {
        skipped++;
        return;
      }
      if (skipped) out.push({ gap: skipped, index });
      skipped = 0;
      out.push({ op, index });
    });
    if (skipped) out.push({ gap: skipped, index: ops.length });
    return out;
  }, [ops]);

  if (!added && !removed) return <p className="text-[13px] text-subtle">{tr("No content differences.", "Sem diferenças de conteúdo.")}</p>;
  return (
    <div className={cn("overflow-hidden rounded-lg border border-border-soft", className)}>
      <div className="flex gap-3 border-b border-border-soft bg-surface-2 px-3 py-1.5 font-mono text-xs">
        <span className="text-green-fg">+{added}</span>
        <span className="text-critical-fg">−{removed}</span>
      </div>
      <div className="max-h-[60vh] overflow-auto font-mono text-xs leading-[1.55]">
        {rows.map((row) =>
          "gap" in row ? (
            <div key={`g${row.index}`} className="bg-surface-2 px-3 py-0.5 text-xs text-subtle">
              ⋯ {tr(`${row.gap} unchanged lines`, `${row.gap} linhas iguais`)}
            </div>
          ) : (
            <div
              key={row.index}
              className={cn(
                "grid grid-cols-[40px_40px_16px_minmax(0,1fr)] whitespace-pre-wrap break-words",
                row.op.kind === "add" && "bg-green-soft",
                row.op.kind === "del" && "bg-critical-soft",
              )}
            >
              <span className="pr-2 text-right text-subtle select-none">{row.op.a ?? ""}</span>
              <span className="pr-2 text-right text-subtle select-none">{row.op.b ?? ""}</span>
              <span className={cn("select-none", row.op.kind === "add" ? "text-green-fg" : row.op.kind === "del" ? "text-critical-fg" : "text-subtle")}>
                {row.op.kind === "add" ? "+" : row.op.kind === "del" ? "−" : " "}
              </span>
              <span className="pr-3">{row.op.text || " "}</span>
            </div>
          ),
        )}
      </div>
    </div>
  );
}
