import { useQuery } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";
import type { Id } from "../../api/types";
import { type WorkItem, work } from "../../api/work";
import { InfoTip } from "../../components/InfoTip";
import { ErrorBox, LoadingRows } from "../../components/QueryState";
import { StageGlyph } from "../../components/StatusGlyph";
import { Button } from "../../components/ui/button";
import { useSession } from "../../context/session";
import { useShell } from "../../context/shell";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { isMissing } from "../../lib/errors";
import { COLD_STAGES } from "../../lib/labels";
import { ItemCard } from "./Board";
import { type SchemaIndex, workKeys } from "./model";

/**
 * "AI Pipeline" tab of a space (ADR 0007): a board by pipeline stage with only the items that entered
 * the pipeline. Same item and same card as the other views; the columns are always there, empty or not.
 */
export function PipelineBoard({ teamId, index }: { teamId: Id; index: SchemaIndex }) {
  const { tr } = useI18n();
  const { stages } = useSession();
  const { open } = useShell();
  const body = {
    filter: { op: "and" as const, rules: [{ field: "team_id", operator: "eq", value: Number(teamId) || teamId }, { field: "pipeline", operator: "eq", value: true }] },
    sort: [{ field: "rank", dir: "asc" as const }],
    limit: 200,
  };
  const items = useQuery({ queryKey: workKeys.items(body), queryFn: ({ signal }) => work.search(body, signal), retry: false, refetchInterval: 15_000 });
  const byStage = new Map<string, WorkItem[]>();
  // Only items that entered the pipeline (the filter is on the server; this keeps the view honest).
  const inPipeline = (items.data?.data ?? []).filter((i) => Boolean(i.pipeline));
  for (const item of inPipeline) {
    const stage = item.stage ?? "requisito";
    byStage.set(stage, [...(byStage.get(stage) ?? []), item]);
  }
  const columns = stages.filter((s) => s.id !== "requisito" || byStage.has("requisito"));
  const total = items.data ? inPipeline.length : undefined;
  const countItems = (n: number) => (n === 1 ? tr("1 item", "1 item") : tr(`${n} items`, `${n} itens`));

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-wrap items-center gap-3 px-4 py-3 md:px-6">
        <p className="min-w-0 flex-1 text-[13px] text-muted">
          {tr("AI pipeline", "Esteira de IA")}
          {total !== undefined && <span className="font-semibold text-fg"> · {countItems(total)}</span>}{" "}
          <InfoTip label={tr("About AI pipeline", "Sobre a esteira de IA")}>
            {tr("AI writes the spec, the team reviews, AI implements in the repository, and gates guide it to approval.", "A IA escreve a spec, o time revisa, a IA executa no repositório e os gates levam até a aprovação.")}
          </InfoTip>
        </p>
        <Button variant="primary" size="md" icon={<Sparkles className="size-4" aria-hidden="true" />} onClick={() => open("create", { teamId, pipeline: true })}>
          {tr("Create pipeline item", "Criar item na esteira")}
        </Button>
      </div>
      {items.data === undefined ? (
        <div className="px-4 md:px-6">
          {isMissing(items.error) ? (
            <p className="text-[13px] text-muted">{tr("This feature is not available in this environment yet.", "Este recurso ainda não está disponível neste ambiente.")}</p>
          ) : items.error ? (
            <ErrorBox error={items.error} onRetry={() => void items.refetch()} />
          ) : (
            <LoadingRows rows={4} />
          )}
        </div>
      ) : (
        <ul className="flex min-h-0 flex-1 gap-3 overflow-x-auto px-4 pb-6 md:px-6" aria-label={tr("Pipeline stages", "Etapas da esteira")}>
          {columns.map((stage) => {
            const list = byStage.get(stage.id) ?? [];
            const cold = COLD_STAGES.has(stage.id);
            return (
              <li key={stage.id} aria-label={`${stage.name}: ${countItems(list.length)}`} className={cn("flex w-64 shrink-0 flex-col rounded-card bg-surface-2", cold && "w-56 opacity-90")}>
                <header className="flex h-10 items-center gap-2 px-3">
                  <StageGlyph stage={stage.id} size="sm" />
                  <h3 className="min-w-0 flex-1 truncate text-[13px] font-extrabold">{stage.name}</h3>
                  <span className="text-xs font-semibold text-muted tabular-nums">{list.length}</span>
                </header>
                <div className="flex min-h-24 flex-col gap-2 px-2 pb-2">
                  {list.length ? (
                    list.map((item) => <ItemCard key={item.key} item={item} index={index} />)
                  ) : (
                    <p className="rounded-lg border border-dashed border-border-soft px-3 py-4 text-center text-xs text-subtle">{tr("No items", "Nenhum item")}</p>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
