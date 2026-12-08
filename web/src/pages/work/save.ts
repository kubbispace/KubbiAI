import { type ItemPatch, type WorkItem, type WorkItemDetail, work } from "../../api/work";
import { tr } from "../../i18n";
import { ApiError, describeCode, messageOf } from "../../lib/errors";
import { DEFAULT_STAGES } from "../../lib/labels";
import { queryClient } from "../../lib/queries";
import { workKeys } from "./model";

export const invalidateWork = () => void queryClient.invalidateQueries({ queryKey: workKeys.all });

/** 409 from PATCH with a stale If-Match (any version-ish code, or none). */
export function isVersionConflict(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 409 || error.status === 412) && (!error.code || /version|stale|conflict|precondition/.test(error.code));
}

function stageLabel(id: string): string {
  switch (id) {
    case "requisito":
      return tr("Requirement", "Requisito");
    case "refinamento":
      return tr("AI Refinement", "Refinamento IA");
    case "revisao":
      return tr("Team review", "Revisão do time");
    case "execucao":
      return tr("Team AI execution", "Execução IA do time");
    case "quality_gate":
      return "Quality gate";
    case "dev":
      return tr("Deploy & test in dev", "Deploy e testes em dev");
    case "aprovacao":
      return tr("Approval", "Aprovação");
    case "concluido":
      return tr("Done", "Concluído");
    case "cancelado":
      return tr("Cancelled", "Cancelado");
    default:
      return DEFAULT_STAGES.find((s) => s.id === id)?.name ?? id;
  }
}

/** Reason codes of the workflow and the pipeline gates, in words (`gate:<stage>`, `stage_backwards`…). */
export function reasonText(code: string | null | undefined): string | null {
  if (!code) return null;
  if (code.startsWith("gate:")) {
    const stage = code.slice(5);
    const gate = DEFAULT_STAGES.find((s) => s.id === stage)?.gate;
    return tr(
      `Blocked by pipeline gate: the item is in ${stageLabel(stage)} and must pass that gate first${gate ? ` (${gate.toLowerCase()})` : ""}.`,
      `Bloqueado pelo gate da esteira: o item está em ${stageLabel(stage)} e precisa passar por esse gate antes${gate ? ` (${gate.toLowerCase()})` : ""}.`,
    );
  }
  if (code === "stage_backwards") {
    return tr(
      'The pipeline does not move backward by dragging: use "Request changes" or "Reject" on the item.',
      "A esteira não volta arrastando: use “pedir mudanças” ou “recusar” no item.",
    );
  }
  if (code === "transition_role") return tr("Your team role cannot make this transition.", "O seu papel no time não pode fazer essa mudança.");
  if (code === "transition_not_allowed") return tr("Transition not allowed from this status.", "Transição não permitida a partir deste status.");
  if (code.startsWith("required_fields") || code.startsWith("missing_fields")) {
    const fields = code.includes(":") ? `: ${code.split(":").slice(1).join(", ")}` : "";
    return tr(`Fill in the required fields${fields}.`, `Preencha os campos obrigatórios${fields}.`);
  }
  return describeCode(code) ?? code;
}

/** Gate or workflow refusal with the reason in words. */
export function refusalText(error: unknown): string {
  if (error instanceof ApiError && error.code) return reasonText(error.code) ?? error.message;
  return messageOf(error);
}

/** Paths a patch touches: native names or `fields.<key>`. */
export function patchPaths(patch: ItemPatch): string[] {
  return Object.entries(patch).flatMap(([key, value]) => (key === "fields" && value && typeof value === "object" ? Object.keys(value).map((k) => `fields.${k}`) : [key]));
}

export function valueAt(item: WorkItem | WorkItemDetail, path: string): unknown {
  if (path.startsWith("fields.")) return item.fields?.[path.slice(7)];
  if (path === "parent_key") return item.parent?.key ?? null;
  return (item as unknown as Record<string, unknown>)[path];
}

export function patchValue(patch: ItemPatch, path: string): unknown {
  if (path.startsWith("fields.")) return patch.fields?.[path.slice(7)];
  return (patch as Record<string, unknown>)[path];
}

const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

export interface Conflict {
  path: string;
  /** What I started from, what the server has now, what I wanted. */
  base: unknown;
  latest: unknown;
  mine: unknown;
}

/** Fields I changed that someone else changed too since `base`. */
export function conflictsOf(base: WorkItem, latest: WorkItem, patch: ItemPatch): Conflict[] {
  return patchPaths(patch)
    .filter((path) => !same(valueAt(base, path), valueAt(latest, path)) && !same(valueAt(latest, path), patchValue(patch, path)))
    .map((path) => ({ path, base: valueAt(base, path), latest: valueAt(latest, path), mine: patchValue(patch, path) }));
}

export interface ConflictState {
  key: string;
  latest: WorkItemDetail;
  conflicts: Conflict[];
  patch: ItemPatch;
}

/**
 * PATCH with If-Match. On a stale version it reloads the item: when nobody touched the same
 * fields, it re-applies the patch on the new version (merge); otherwise it hands the conflict to
 * `onConflict` (detail page) or returns null after reloading (inline edits).
 */
export async function saveItem(
  item: WorkItem,
  patch: ItemPatch,
  options: { onConflict?: (state: ConflictState) => void; onMerged?: () => void } = {},
): Promise<WorkItemDetail | null> {
  try {
    const saved = await work.patch(item.key, item.version, patch);
    invalidateWork();
    return saved;
  } catch (error) {
    if (!isVersionConflict(error)) throw error;
    const latest = await work.get(item.key);
    const conflicts = conflictsOf(item, latest, patch);
    if (!conflicts.length) {
      const saved = await work.patch(item.key, latest.version, patch);
      invalidateWork();
      options.onMerged?.();
      return saved;
    }
    queryClient.setQueryData(workKeys.item(item.key), latest);
    invalidateWork();
    if (options.onConflict) options.onConflict({ key: item.key, latest, conflicts, patch });
    else throw error;
    return null;
  }
}

export async function moveItem(item: WorkItem, toStatus: string, comment?: string): Promise<WorkItemDetail> {
  const moved = await work.transition(item.key, { to_status: toStatus, ...(comment ? { comment } : {}) });
  invalidateWork();
  return moved;
}
