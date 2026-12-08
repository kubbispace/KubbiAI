import { ArrowDown, ArrowUp, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import type { Id } from "../../api/types";
import { type BoardColumn, type BoardConfig, type SavedView, work } from "../../api/work";
import { InfoTip } from "../../components/InfoTip";
import { InlineError } from "../../components/QueryState";
import { Button, IconButton } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Input, Select } from "../../components/ui/field";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { StatusPill } from "./fields";
import type { SchemaIndex } from "./model";
import { invalidateWork, isVersionConflict, refusalText } from "./save";

const slug = (text: string, taken: Set<string>) => {
  const base =
    text
      .toLowerCase()
      .normalize("NFD")
      .replace(/\p{M}/gu, "")
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "")
      .slice(0, 30) || "column";
  let id = base;
  for (let n = 2; taken.has(id); n++) id = `${base}_${n}`;
  return id;
};

const limit = (raw: string): number | null => {
  const n = Number(raw);
  return raw.trim() === "" || !Number.isInteger(n) || n < 0 ? null : Math.min(n, 1000);
};

/** Columns ↔ statuses, WIP limits and swimlanes of the team board, saved as a team view (layout board). */
export function BoardConfigDialog({
  teamId,
  index,
  view,
  initial,
  onClose,
  onSaved,
}: {
  teamId: Id;
  index: SchemaIndex;
  view?: SavedView;
  initial: BoardConfig;
  onClose: () => void;
  onSaved: (view: SavedView) => void;
}) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const swimlanes: { value: string; label: string }[] = [
    { value: "none", label: tr("No swimlanes", "Sem raias") },
    { value: "assignee", label: tr("Assignee", "Responsável") },
    { value: "priority", label: tr("Priority", "Prioridade") },
    { value: "parent", label: tr("Parent (epic)", "Pai (épico)") },
    { value: "type", label: tr("Type", "Tipo") },
  ];
  const [name, setName] = useState(() => view?.name ?? tr("Team board", "Quadro do time"));
  const [columns, setColumns] = useState<BoardColumn[]>(initial.columns.map((c) => ({ ...c, statuses: [...c.statuses] })));
  const [lane, setLane] = useState(initial.swimlane?.by ?? "none");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const columnOfStatus = (status: string) => columns.find((c) => c.statuses.includes(status))?.id ?? "";
  const assign = (status: string, columnId: string) =>
    setColumns((current) => current.map((c) => ({ ...c, statuses: c.id === columnId ? [...c.statuses.filter((s) => s !== status), status] : c.statuses.filter((s) => s !== status) })));
  const update = (id: string, patch: Partial<BoardColumn>) => setColumns((current) => current.map((c) => (c.id === id ? { ...c, ...patch } : c)));
  const move = (i: number, delta: number) =>
    setColumns((current) => {
      const next = [...current];
      const [moved] = next.splice(i, 1);
      if (moved) next.splice(i + delta, 0, moved);
      return next;
    });

  const invalid = !name.trim() || !columns.length || columns.some((c) => !c.name.trim() || (c.wip_min != null && c.wip_max != null && c.wip_min > c.wip_max));

  const save = async () => {
    if (invalid) return;
    setBusy(true);
    setError(null);
    const board: BoardConfig = { columns, swimlane: { by: lane }, quick_filters: initial.quick_filters ?? [] };
    try {
      const saved = view
        ? await work.patchView(view.id, view.version, { name: name.trim(), board })
        : await work.createView({
            name: name.trim(),
            scope: "team",
            team_id: teamId,
            layout: "board",
            filter: { op: "and", rules: [{ field: "team_id", operator: "eq", value: Number(teamId) || teamId }] },
            sort: [{ field: "rank", dir: "asc" }],
            board,
          });
      invalidateWork();
      toast.success(view ? tr("Board updated.", "Quadro atualizado.") : tr("Board saved for the team.", "Quadro salvo para o time."));
      onSaved(saved);
      onClose();
    } catch (err) {
      setError(
        isVersionConflict(err)
          ? new Error(tr("Someone else changed this board while you were editing. Close and reopen it.", "Alguém mudou este quadro enquanto você editava. Feche e abra de novo."))
          : new Error(refusalText(err)),
      );
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      size="xl"
      title={view ? tr(`Configure ${view.name}`, `Configurar ${view.name}`) : tr("Save team board", "Salvar o quadro do time")}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy} disabled={invalid}>
            {tr("Save board", "Salvar quadro")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-[1fr_220px]">
          <Field label={tr("Name", "Nome")}>{(control) => <Input {...control} value={name} maxLength={80} onChange={(e) => setName(e.target.value)} />}</Field>
          <Field label={tr("Swimlanes", "Raias")}>
            {(control) => (
              <Select {...control} value={lane} onChange={(e) => setLane(e.target.value)}>
                {swimlanes.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        </div>
        <section aria-label={tr("Columns", "Colunas")}>
          <div className="flex items-center justify-between pb-1">
            <h3 className="text-sm font-extrabold text-fg">{tr("Columns & WIP limits", "Colunas e limites de WIP")}</h3>
            <Button
              size="sm"
              variant="ghost"
              disabled={columns.length >= 20}
              icon={<Plus className="size-3.5" aria-hidden="true" />}
              onClick={() => {
                const colName = tr("New column", "Nova coluna");
                setColumns((current) => [...current, { id: slug(colName, new Set(current.map((c) => c.id))), name: colName, statuses: [], wip_min: null, wip_max: null }]);
              }}
            >
              {tr("Column", "Coluna")}
            </Button>
          </div>
          <div className="space-y-1.5">
            {columns.map((column, i) => (
              <div key={column.id} className="grid grid-cols-[1fr_84px_84px_auto] items-center gap-2 rounded-md border border-border-soft px-2 py-1.5">
                <input
                  aria-label={tr(`Column ${i + 1} name`, `Nome da coluna ${i + 1}`)}
                  value={column.name}
                  maxLength={60}
                  onChange={(e) => update(column.id, { name: e.target.value })}
                  className="h-7 min-w-0 rounded border border-transparent bg-transparent px-1 text-[13px] font-bold hover:border-border-soft focus:border-primary focus:outline-none"
                />
                <input
                  aria-label={tr(`Minimum WIP for ${column.name}`, `WIP mínimo de ${column.name}`)}
                  inputMode="numeric"
                  placeholder={tr("min", "mín.")}
                  defaultValue={column.wip_min ?? ""}
                  onBlur={(e) => update(column.id, { wip_min: limit(e.target.value) })}
                  className="h-7 rounded border border-border-soft bg-surface px-1.5 text-right font-mono text-[13px]"
                />
                <input
                  aria-label={tr(`Maximum WIP for ${column.name}`, `WIP máximo de ${column.name}`)}
                  inputMode="numeric"
                  placeholder={tr("max", "máx.")}
                  defaultValue={column.wip_max ?? ""}
                  onBlur={(e) => update(column.id, { wip_max: limit(e.target.value) })}
                  className="h-7 rounded border border-border-soft bg-surface px-1.5 text-right font-mono text-[13px]"
                />
                <span className="flex">
                  <IconButton label={tr("Move left", "Mover para a esquerda")} disabled={i === 0} onClick={() => move(i, -1)}>
                    <ArrowUp className="size-3.5" aria-hidden="true" />
                  </IconButton>
                  <IconButton label={tr("Move right", "Mover para a direita")} disabled={i === columns.length - 1} onClick={() => move(i, 1)}>
                    <ArrowDown className="size-3.5" aria-hidden="true" />
                  </IconButton>
                  <IconButton label={tr(`Remove ${column.name}`, `Remover ${column.name}`)} tone="danger" disabled={columns.length <= 1} onClick={() => setColumns((current) => current.filter((c) => c.id !== column.id))}>
                    <Trash2 className="size-3.5" aria-hidden="true" />
                  </IconButton>
                </span>
              </div>
            ))}
          </div>
        </section>
        <section aria-label={tr("Status per column", "Status em cada coluna")}>
          <h3 className="pb-1 text-sm font-extrabold text-fg">
            {tr("Which column each status appears in", "Em que coluna cada status aparece")}{" "}
            <InfoTip>{tr("Dragging an item to a column moves it to its first status allowed by the workflow and pipeline.", "Arrastar um item para a coluna leva ao primeiro status dela que o fluxo e a esteira permitirem.")}</InfoTip>
          </h3>
          <p className="pb-2 text-xs text-muted">{tr("Each status belongs to at most one column.", "Cada status fica em no máximo uma coluna.")}</p>
          <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
            {index.statuses.map((status) => (
              <div key={status.key} className="flex items-center gap-2 rounded-md px-1 py-0.5 text-[13px]">
                <span className="w-44 shrink-0">
                  <StatusPill status={status} />
                </span>
                <Select aria-label={tr(`Column for ${status.name}`, `Coluna de ${status.name}`)} value={columnOfStatus(status.key)} onChange={(e) => assign(status.key, e.target.value)} className="h-7 text-[13px]">
                  <option value="">{tr("Off the board", "Fora do quadro")}</option>
                  {columns.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </Select>
              </div>
            ))}
          </div>
        </section>
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}
