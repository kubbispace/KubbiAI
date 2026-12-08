import { CalendarRange, Flag, Target } from "lucide-react";
import { useState } from "react";
import type { Id } from "../../api/types";
import { type Sprint, type WorkItem, work } from "../../api/work";
import { InlineError } from "../../components/QueryState";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Input, Textarea } from "../../components/ui/field";
import { useToast } from "../../context/toast";
import { getLocale, tr as trCurrent, useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { ApiError } from "../../lib/errors";
import { TypeIcon } from "./fields";
import { isClosed, type SchemaIndex } from "./model";
import { invalidateWork, refusalText } from "./save";

const DAY = 86_400_000;
const today = () => new Date().toISOString().slice(0, 10);
const plusDays = (iso: string, n: number) => new Date(Date.parse(`${iso.slice(0, 10)}T12:00:00Z`) + n * DAY).toISOString().slice(0, 10);

/** Calendar days left until the end date (0 on the last day; negative when late). */
export function daysLeft(end: string | null | undefined): number | null {
  if (!end) return null;
  return Math.ceil((Date.parse(`${end.slice(0, 10)}T23:59:59`) - Date.now()) / DAY) - 1;
}

function shortDate(iso: string | null | undefined): string {
  if (!iso) return "?";
  const [y, m, d] = iso.slice(0, 10).split("-");
  if (!y || !m || !d) return iso;
  if (getLocale() === "pt-BR") return `${d}/${m}`;
  return new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric" }).format(new Date(Number(y), Number(m) - 1, Number(d)));
}

export function sprintDates(s: Sprint): string {
  if (!s.start_date && !s.end_date) return trCurrent("no dates", "sem datas");
  return `${shortDate(s.start_date)} → ${shortDate(s.end_date)}`;
}

export const sprintPoints = (items: WorkItem[]) => items.reduce((n, i) => n + (i.estimate ?? 0), 0);

/** Points against capacity: a thin meter (same-ramp track), red above capacity. */
export function CapacityMeter({ points, capacity, done }: { points: number; capacity?: number | null; done?: number }) {
  const { tr } = useI18n();
  const limit = capacity && capacity > 0 ? capacity : null;
  const share = limit ? Math.min(1, points / limit) : 0;
  const over = limit !== null && points > limit;
  const label = limit ? tr(`${points} of ${limit} capacity points`, `${points} de ${limit} pontos de capacidade`) : tr(`${points} points`, `${points} pontos`);
  return (
    <span className="inline-flex items-center gap-2 text-xs text-muted" title={label}>
      {limit && (
        <span className="h-1.5 w-24 overflow-hidden rounded-full bg-primary-soft" role="img" aria-label={label}>
          <span className={cn("block h-full rounded-full", over ? "bg-critical" : "bg-primary")} style={{ width: `${share * 100}%` }} />
        </span>
      )}
      <span className={cn("font-mono tabular-nums", over && "font-bold text-critical-fg")}>
        {done !== undefined ? `${done}/` : ""}
        {points}
        {limit ? tr(` of ${limit}`, ` de ${limit}`) : ""} pts
      </span>
      {over && <span className="font-semibold text-critical-fg">{tr("over capacity", "acima da capacidade")}</span>}
    </span>
  );
}

/* ---------- Create / edit ---------- */

export function SprintDialog({ teamId, sprint, suggestedName, onClose }: { teamId: Id; sprint?: Sprint; suggestedName: string; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [name, setName] = useState(sprint?.name ?? suggestedName);
  const [goal, setGoal] = useState(sprint?.goal ?? "");
  const [start, setStart] = useState(sprint?.start_date?.slice(0, 10) ?? today());
  const [end, setEnd] = useState(sprint?.end_date?.slice(0, 10) ?? plusDays(today(), 13));
  const [capacity, setCapacity] = useState(sprint?.capacity != null ? String(sprint.capacity) : "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const invalid = !name.trim() || (start && end && end < start);
  const save = async () => {
    if (invalid) return;
    setBusy(true);
    setError(null);
    const input = { name: name.trim(), goal: goal.trim(), start_date: start || null, end_date: end || null, capacity: capacity.trim() ? Number(capacity) : null };
    try {
      if (sprint) await work.patchSprint(sprint.id, sprint.version, input);
      else await work.createSprint({ team_id: teamId, ...input });
      invalidateWork();
      toast.success(sprint ? tr("Sprint updated.", "Sprint atualizada.") : tr(`${input.name} created.`, `${input.name} criada.`));
      onClose();
    } catch (err) {
      setError(new Error(refusalText(err)));
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      title={sprint ? tr(`Edit ${sprint.name}`, `Editar ${sprint.name}`) : tr("Create sprint", "Criar sprint")}
      onClose={onClose}
      onSubmit={() => void save()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy} disabled={Boolean(invalid)}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Field label={tr("Name", "Nome")}>{(control) => <Input {...control} value={name} maxLength={80} onChange={(e) => setName(e.target.value)} />}</Field>
        <Field label={tr("Sprint goal", "Meta da sprint")} optional hint={tr("Shown at the top of the board.", "Aparece no topo do quadro.")}>
          {(control) => <Textarea {...control} rows={2} maxLength={500} value={goal} onChange={(e) => setGoal(e.target.value)} />}
        </Field>
        <div className="grid grid-cols-3 gap-3">
          <Field label={tr("Start", "Início")}>{(control) => <Input {...control} type="date" value={start} onChange={(e) => setStart(e.target.value)} />}</Field>
          <Field label={tr("End", "Fim")} error={start && end && end < start ? tr("End date is before start date.", "Fim antes do início.") : null}>
            {(control) => <Input {...control} type="date" value={end} onChange={(e) => setEnd(e.target.value)} />}
          </Field>
          <Field label={tr("Capacity", "Capacidade")} optional hint={tr("Points", "Pontos")}>
            {(control) => <Input {...control} inputMode="numeric" value={capacity} onChange={(e) => setCapacity(e.target.value.replace(/[^\d.]/g, ""))} />}
          </Field>
        </div>
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

/* ---------- Start ---------- */

export function StartSprintDialog({ sprint, items, onClose }: { sprint: Sprint; items: WorkItem[]; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [start, setStart] = useState(sprint.start_date?.slice(0, 10) ?? today());
  const [end, setEnd] = useState(sprint.end_date?.slice(0, 10) ?? plusDays(today(), 13));
  const [goal, setGoal] = useState(sprint.goal ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const points = sprintPoints(items);
  const start_ = async () => {
    if (!start || !end || end < start) return;
    setBusy(true);
    setError(null);
    try {
      // Dates and goal are sprint fields; starting only flips the state and records the committed points.
      if (start !== (sprint.start_date ?? "") || end !== (sprint.end_date ?? "") || (goal.trim() || null) !== (sprint.goal ?? null))
        await work.patchSprint(sprint.id, sprint.version, { start_date: start, end_date: end, goal: goal.trim() });
      await work.startSprint(sprint.id);
      invalidateWork();
      toast.success(tr(`${sprint.name} started.`, `${sprint.name} começou.`));
      onClose();
    } catch (err) {
      setError(new Error(refusalText(err)));
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      title={tr(`Start ${sprint.name}`, `Iniciar ${sprint.name}`)}
      onClose={onClose}
      onSubmit={() => void start_()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy} disabled={!items.length}>
            {tr("Start sprint", "Iniciar sprint")}
          </Button>
        </>
      }
    >
      <div className="space-y-3 text-[13px]">
        <p>
          {tr(`${items.length} planned ${items.length === 1 ? "item" : "items"}`, `${items.length} ${items.length === 1 ? "item planejado" : "itens planejados"}`)} · <CapacityMeter points={points} capacity={sprint.capacity} />
        </p>
        {!items.length && <p className="font-semibold text-critical-fg">{tr("Drag items from the backlog into the sprint before starting.", "Arraste itens do backlog para a sprint antes de iniciar.")}</p>}
        <div className="grid grid-cols-2 gap-3">
          <Field label={tr("Start", "Início")}>{(control) => <Input {...control} type="date" value={start} onChange={(e) => setStart(e.target.value)} />}</Field>
          <Field label={tr("End", "Fim")} error={end < start ? tr("End date is before start date.", "Fim antes do início.") : null}>
            {(control) => <Input {...control} type="date" value={end} onChange={(e) => setEnd(e.target.value)} />}
          </Field>
        </div>
        <Field label={tr("Sprint goal", "Meta da sprint")} optional>
          {(control) => <Textarea {...control} rows={2} maxLength={500} value={goal} onChange={(e) => setGoal(e.target.value)} />}
        </Field>
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

/* ---------- Complete (carry-over with justification) ---------- */

export function CompleteSprintDialog({ sprint, items, next, index, onClose }: { sprint: Sprint; items: WorkItem[]; next: Sprint[]; index: SchemaIndex; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const open = items.filter((i) => !isClosed(index.status(i.status)));
  const done = items.length - open.length;
  const donePoints = sprintPoints(items.filter((i) => isClosed(index.status(i.status))));
  const [target, setTarget] = useState<string>(next[0] ? `sprint:${next[0].id}` : "backlog");
  const [why, setWhy] = useState<Record<string, string>>({});
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const missing = open.filter((i) => (why[i.key] ?? "").trim().length < 5);

  const complete = async () => {
    setTouched(true);
    if (missing.length) return;
    setBusy(true);
    setError(null);
    try {
      await work.completeSprint(sprint.id, {
        unfinished: target.startsWith("sprint:") ? "sprint" : "backlog",
        target_sprint_id: target.startsWith("sprint:") ? target.slice(7) : null,
        justifications: Object.fromEntries(open.map((i) => [i.key, (why[i.key] ?? "").trim()])),
      });
      invalidateWork();
      toast.success(
        tr(
          `${sprint.name} completed: ${done} delivered, ${open.length} carried over.`,
          `${sprint.name} concluída: ${done} ${done === 1 ? "entregue" : "entregues"}, ${open.length} ${open.length === 1 ? "transbordou" : "transbordaram"}.`,
        ),
      );
      onClose();
    } catch (err) {
      const code = err instanceof ApiError ? err.code : null;
      if (code?.startsWith("justification_required:")) {
        setTouched(true);
        setError(new Error(tr(`Missing justification for ${code.split(":")[1]}.`, `Falta a justificativa de ${code.split(":")[1]}.`)));
      } else setError(new Error(refusalText(err)));
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      size="lg"
      title={tr(`Complete ${sprint.name}`, `Concluir ${sprint.name}`)}
      onClose={onClose}
      onSubmit={() => void complete()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy}>
            {tr("Complete sprint", "Concluir sprint")}
          </Button>
        </>
      }
    >
      <div className="space-y-4 text-[13px]">
        <div className="grid grid-cols-3 gap-2">
          <div className="rounded-lg bg-green-soft px-3 py-2 text-green-fg">
            <p className="text-xs font-semibold">{tr("Completed", "Concluídos")}</p>
            <p className="text-xl font-black">{done}</p>
            <p className="text-xs">
              {donePoints} {tr("points", "pontos")}
            </p>
          </div>
          <div className={cn("rounded-lg px-3 py-2", open.length ? "bg-yellow-soft text-yellow-fg" : "bg-gray-soft text-muted")}>
            <p className="text-xs font-semibold">{tr("Carry-over", "Transbordam")}</p>
            <p className="text-xl font-black">{open.length}</p>
            <p className="text-xs">
              {sprintPoints(open)} {tr("points", "pontos")}
            </p>
          </div>
          <div className="rounded-lg bg-gray-soft px-3 py-2 text-muted">
            <p className="text-xs font-semibold">{tr("Goal", "Meta")}</p>
            <p className="line-clamp-2 text-xs">{sprint.goal || "—"}</p>
          </div>
        </div>
        {open.length > 0 ? (
          <>
            <fieldset className="space-y-1.5">
              <legend className="pb-1 text-[13px] font-bold">{tr("Where open items should go", "Para onde vão os itens abertos")}</legend>
              {next.map((s) => (
                <label key={String(s.id)} className="flex items-center gap-2">
                  <input type="radio" name="carry" checked={target === `sprint:${s.id}`} onChange={() => setTarget(`sprint:${s.id}`)} className="accent-primary" />
                  {tr("Next sprint:", "Próxima sprint:")} <strong>{s.name}</strong> <span className="text-muted">({sprintDates(s)})</span>
                </label>
              ))}
              <label className="flex items-center gap-2">
                <input type="radio" name="carry" checked={target === "backlog"} onChange={() => setTarget("backlog")} className="accent-primary" />
                {tr("Back to backlog", "De volta ao backlog")}
              </label>
            </fieldset>
            <section aria-label={tr("Carry-over justifications", "Justificativas de transbordo")} className="space-y-2">
              <p className="font-bold">
                {tr("Carry-over justification", "Justificativa de transbordo")} <span className="font-normal text-muted">{tr("(required per item)", "(obrigatória por item)")}</span>
              </p>
              {open.map((item) => {
                const bad = touched && (why[item.key] ?? "").trim().length < 5;
                return (
                  <div key={item.key} className="rounded-lg border border-border-soft p-2">
                    <p className="flex items-center gap-2 pb-1">
                      <TypeIcon type={index.type(item.type)} />
                      <span className="font-mono text-xs text-muted">{item.key}</span>
                      <span className="min-w-0 flex-1 truncate font-semibold">{item.title}</span>
                      <Badge tone="outline">{index.status(item.status)?.name ?? item.status}</Badge>
                    </p>
                    <textarea
                      aria-label={tr(`Justification for ${item.key}`, `Justificativa de ${item.key}`)}
                      aria-invalid={bad || undefined}
                      rows={2}
                      maxLength={2000}
                      value={why[item.key] ?? ""}
                      onChange={(e) => setWhy((current) => ({ ...current, [item.key]: e.target.value }))}
                      placeholder={tr("Why wasn't this completed in this sprint?", "Por que não fechou nesta sprint?")}
                      className={cn("w-full rounded-md border bg-surface px-2 py-1.5 text-[13px] focus:border-primary focus:outline-none", bad ? "border-critical" : "border-border-soft")}
                    />
                    {bad && <p className="text-xs font-semibold text-critical-fg">{tr("Explain the reason for carry-over.", "Explique o motivo do transbordo.")}</p>}
                  </div>
                );
              })}
            </section>
          </>
        ) : (
          <p className="rounded-md bg-green-soft px-3 py-2 text-green-fg">{tr("Everything completed: nothing carried over.", "Tudo concluído: nada transborda.")}</p>
        )}
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

/* ---------- Active sprint banner (top of the board) ---------- */

export function SprintBanner({ sprint, items, onComplete, showAll, onToggleAll }: { sprint: Sprint; items: WorkItem[]; onComplete: () => void; showAll: boolean; onToggleAll: () => void }) {
  const { tr } = useI18n();
  const left = daysLeft(sprint.end_date);
  const points = sprint.points ?? sprintPoints(items);
  const done = sprintPoints(items.filter((i) => i.status_category === "done"));
  return (
    <section aria-label={tr("Active sprint", "Sprint ativa")} className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-b border-border-soft bg-surface px-4 py-2 md:px-6">
      <span className="inline-flex items-center gap-1.5 text-[13px] font-extrabold">
        <CalendarRange className="size-4 text-primary-fg" aria-hidden="true" /> {sprint.name}
      </span>
      <span className="font-mono text-xs text-muted">{sprintDates(sprint)}</span>
      {left !== null && (
        <Badge tone={left < 0 ? "critical" : left <= 2 ? "yellow" : "blue"} icon={<Flag className="size-3" aria-hidden="true" />}>
          {left < 0
            ? tr(`${-left} ${-left === 1 ? "day" : "days"} overdue`, `atrasada ${-left} ${-left === 1 ? "dia" : "dias"}`)
            : left === 0
              ? tr("last day", "último dia")
              : tr(`${left} ${left === 1 ? "day" : "days"} left`, `faltam ${left} ${left === 1 ? "dia" : "dias"}`)}
        </Badge>
      )}
      {sprint.goal && (
        <span className="inline-flex min-w-0 items-center gap-1 text-[13px] text-muted" title={sprint.goal}>
          <Target className="size-3.5 shrink-0" aria-hidden="true" />
          <span className="max-w-96 truncate">{sprint.goal}</span>
        </span>
      )}
      <CapacityMeter points={points} capacity={sprint.capacity} done={done} />
      <span className="ml-auto flex items-center gap-2">
        <button type="button" aria-pressed={!showAll} onClick={onToggleAll} className={cn("h-7 rounded-md border px-2 text-[13px] font-semibold", !showAll ? "border-primary/40 bg-primary-soft text-primary-fg" : "border-border-soft text-muted hover:bg-hover")}>
          {tr("Sprint only", "Só a sprint")}
        </button>
        <Button size="sm" onClick={onComplete}>
          {tr("Complete sprint", "Concluir sprint")}
        </Button>
      </span>
    </section>
  );
}
