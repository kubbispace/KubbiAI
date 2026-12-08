// ADR 0010: changes to tools (block an IP, a commit…) asked by a person or by their agent wait here
// for a person's decision: the requester (or an admin) approves or refuses. No model path can approve.
import { useQuery } from "@tanstack/react-query";
import { Bot, ShieldAlert } from "lucide-react";
import { useState } from "react";
import { type PendingWrite, toolsApi } from "../../api/toolLimits";
import { RelativeTime } from "../../components/RelativeTime";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { messageOf } from "../../lib/errors";
import { queryClient } from "../../lib/queries";

export const PENDING_KEY = ["integrations", "tool-writes"] as const;

function Row({ call }: { call: PendingWrite }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [busy, setBusy] = useState<"approve" | "reject" | null>(null);
  const decide = async (what: "approve" | "reject") => {
    setBusy(what);
    try {
      if (what === "approve") {
        await toolsApi.approve(call.id);
        toast.success(tr(`${call.label}: done.`, `${call.label}: feito.`));
      } else {
        await toolsApi.reject(call.id);
        toast.success(tr("Change rejected.", "Alteração recusada."));
      }
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(null);
      void queryClient.invalidateQueries({ queryKey: PENDING_KEY });
    }
  };
  return (
    <li className="flex flex-wrap items-center gap-2 rounded-lg border border-yellow/40 bg-surface px-3 py-2 text-[13px]">
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-1.5">
          <span className="font-bold">{call.label}</span>
          <span className="text-muted">
            {call.connector}
            {call.connection && call.connection !== call.connector ? ` · ${call.connection}` : ""}
          </span>
          {call.by_agent && (
            <Badge tone="violet">
              <Bot className="size-3" aria-hidden="true" /> {tr("requested by agent", "pedido pelo agente")}
            </Badge>
          )}
        </span>
        <span className="block truncate font-mono text-[11px] text-muted" title={JSON.stringify(call.params)}>
          {Object.entries(call.params)
            .map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`)
            .join(" · ") || tr("no parameters", "sem parâmetros")}
        </span>
        <span className="block text-xs text-subtle">
          {call.person?.display_name ?? call.subject} · <RelativeTime value={call.created_at} />
        </span>
      </span>
      <Button size="sm" variant="ghost" busy={busy === "reject"} disabled={busy !== null} onClick={() => void decide("reject")}>
        {t("common.reject")}
      </Button>
      <Button size="sm" variant="primary" busy={busy === "approve"} disabled={busy !== null} onClick={() => void decide("approve")}>
        {tr("Approve & run", "Aprovar e executar")}
      </Button>
    </li>
  );
}

export function PendingWrites() {
  const { tr } = useI18n();
  const pending = useQuery({ queryKey: PENDING_KEY, queryFn: ({ signal }) => toolsApi.pending(signal), refetchInterval: 10_000 });
  const calls = pending.data?.data ?? [];
  if (!calls.length) return null;
  return (
    <section aria-label={tr("Changes awaiting approval", "Alterações aguardando aprovação")} className="space-y-2 rounded-xl border border-yellow/40 bg-yellow-soft/30 p-3">
      <p className="flex items-center gap-2 text-[13px] font-bold">
        <ShieldAlert className="size-4 text-yellow-fg" aria-hidden="true" /> {tr("Changes awaiting approval", "Alterações aguardando aprovação")} ({calls.length})
      </p>
      <p className="text-xs text-muted">{tr("Runs only after you approve.", "Só rodam depois que você aprova.")}</p>
      <ul className="space-y-1.5">
        {calls.map((call) => (
          <Row key={call.id} call={call} />
        ))}
      </ul>
    </section>
  );
}
