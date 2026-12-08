import { ChevronDown, Lock } from "lucide-react";
import { useState } from "react";
import type { AvailableTransition, WorkItem } from "../../api/work";
import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Textarea } from "../../components/ui/field";
import { Popover, PopoverContent, PopoverTrigger } from "../../components/ui/popover";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { StatusPill } from "./fields";
import type { SchemaIndex } from "./model";
import { moveItem, reasonText, refusalText } from "./save";

/** Status pill that opens the transitions of the item, with the reason when the flow or a gate refuses. */
export function StatusMenu({
  item,
  index,
  transitions,
  onMoved,
  size = "sm",
  disabled,
}: {
  item: WorkItem;
  index: SchemaIndex;
  /** From the detail endpoint (includes gate reasons); otherwise derived from the workflow. */
  transitions?: AvailableTransition[];
  onMoved?: () => void;
  size?: "sm" | "md";
  disabled?: boolean;
}) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState<AvailableTransition | null>(null);
  const [comment, setComment] = useState("");
  const current = index.status(item.status);
  const options: AvailableTransition[] = transitions?.length
    ? transitions.filter((trItem) => trItem.to !== item.status)
    : index.statuses
        .filter((s) => s.key !== item.status)
        .map((s) => {
          const allowed = index.canMove(item.status, s.key);
          return { to: s.key, name: s.name, allowed, reason: allowed ? null : "transition_not_allowed", require_comment: index.needsComment(item.status, s.key) };
        });

  const go = async (to: string, text?: string) => {
    setBusy(true);
    try {
      await moveItem(item, to, text);
      const target = index.status(to)?.name ?? tr("the new status", "o novo status");
      toast.success(tr(`${item.key} moved to ${target}.`, `${item.key} foi para ${target}.`));
      onMoved?.();
    } catch (error) {
      toast.error(tr(`${item.key} did not change status: ${refusalText(error)}`, `${item.key} não mudou de status: ${refusalText(error)}`));
    } finally {
      setBusy(false);
    }
  };

  const currentName = current?.name ?? item.status_name ?? item.status;

  return (
    <>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger
          disabled={disabled || busy}
          aria-label={tr(`Status: ${currentName}. Change status`, `Status: ${currentName}. Mudar status`)}
          className={cn("inline-flex max-w-full items-center gap-1 rounded disabled:opacity-60", size === "md" && "h-7")}
        >
          <StatusPill status={current} fallback={item.status_name} className={size === "md" ? "h-6 text-xs" : undefined} />
          <ChevronDown className="size-3 shrink-0 text-subtle" aria-hidden="true" />
        </PopoverTrigger>
        <PopoverContent className="max-h-96 w-72 overflow-y-auto">
          {!options.length && <p className="px-2 py-2 text-xs text-muted">{tr("No transitions from this status.", "Nenhuma transição a partir deste status.")}</p>}
          {options.map((transition) => {
            const status = index.status(transition.to);
            const reason = transition.allowed ? null : (transition.reason_text ?? reasonText(transition.reason));
            return (
              <button
                key={transition.to}
                type="button"
                disabled={!transition.allowed}
                title={reason ?? undefined}
                onClick={() => {
                  setOpen(false);
                  if (transition.require_comment || transition.reject || index.needsComment(item.status, transition.to)) {
                    setComment("");
                    setAsking(transition);
                  } else void go(transition.to);
                }}
                className="flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left text-[13px] hover:bg-hover disabled:cursor-not-allowed disabled:hover:bg-transparent"
              >
                <span className={cn("min-w-0 flex-1", !transition.allowed && "opacity-60")}>
                  <StatusPill status={status} fallback={transition.name} />
                  {reason && (
                    <span className="mt-0.5 flex items-start gap-1 text-xs text-muted">
                      <Lock className="mt-0.5 size-3 shrink-0" aria-hidden="true" />
                      {reason}
                    </span>
                  )}
                </span>
              </button>
            );
          })}
        </PopoverContent>
      </Popover>
      {asking && (
        <Dialog
          open
          size="sm"
          title={tr(`Move to ${index.status(asking.to)?.name ?? asking.name ?? "the new status"}`, `Mover para ${index.status(asking.to)?.name ?? asking.name ?? "o novo status"}`)}
          onClose={() => setAsking(null)}
          onSubmit={() => {
            if (!comment.trim()) return;
            const to = asking.to;
            setAsking(null);
            void go(to, comment.trim());
          }}
          footer={
            <>
              <Button onClick={() => setAsking(null)}>{t("common.cancel")}</Button>
              <Button type="submit" variant={asking.reject ? "danger" : "solid"} disabled={!comment.trim()}>
                {asking.reject ? tr("Reject and move", "Recusar e mover") : tr("Move", "Mover")}
              </Button>
            </>
          }
        >
          <Field
            label={tr("Comment", "Comentário")}
            hint={asking.reject ? tr("Cancels the item in the pipeline: explain why.", "Cancela o item na esteira: explique o motivo.") : tr("The team workflow requires a comment.", "O fluxo do time pede um comentário.")}
          >
            {(control) => <Textarea {...control} rows={3} autoFocus value={comment} onChange={(e) => setComment(e.target.value)} />}
          </Field>
        </Dialog>
      )}
    </>
  );
}
