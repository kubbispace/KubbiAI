import { RelativeTime } from "../../components/RelativeTime";
import { ChevronRight, ExternalLink, MessageSquare, Send } from "lucide-react";
import { type ReactNode, useEffect, useMemo, useState } from "react";
import { type ArtifactSet, type Criterion, evidenceOf, textOf } from "../../api/normalize";
import { api } from "../../api/platform";
import type { ArtifactKind, Card, Check, PersonView, PlatformEvent, Run } from "../../api/types";
import { CostAmount } from "../../components/CostAmount";
import { LineDiff } from "../../components/LineDiff";
import { LogViewer } from "../../components/LogViewer";
import { Markdown } from "../../components/Markdown";
import { ModelUsed } from "../../components/ModelPicker";
import { Avatar, PersonChip } from "../../components/Person";
import { PropertyChip, PropertyRow, PropertySection } from "../../components/PropertyRow";
import { InlineError } from "../../components/QueryState";
import { RunningDots } from "../../components/RunningDots";
import { CheckGlyph, PrGlyph, StageGlyph } from "../../components/StatusGlyph";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Kbd } from "../../components/ui/field";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { formatDateTime, formatNumber, formatRelative, safeHref } from "../../lib/format";
import { REQUIRED_CHECKS, stageName, type Tone } from "../../lib/labels";
import { invalidateCards, isActiveRun, keys, queryClient } from "../../lib/queries";

type Tr = (en: string, ptBr: string) => string;

function checkStatusLabel(status: string, tr: Tr): string {
  if (status === "pending") return tr("Pending", "Pendente");
  if (status === "pass") return tr("Passed", "Aprovado");
  if (status === "fail") return tr("Failed", "Falhou");
  return status;
}

function checkNameLabel(name: string, tr: Tr): string {
  if (name === "tests") return tr("Tests", "Testes");
  if (name === "sast") return "SAST";
  if (name === "review") return tr("Code review", "Revisão de código");
  return name;
}

function cardRunKind(kind: string, tr: Tr): string {
  if (kind === "refinement") return tr("Refinement", "Refinamento");
  if (kind === "execution") return tr("Execution", "Execução");
  if (kind === "implementation") return tr("Code", "Código");
  if (kind === "heartbeat") return "Heartbeat";
  if (kind === "manual") return "Manual";
  return kind;
}

function cardRunStatus(status: string, tr: Tr): [string, Tone] {
  if (status === "queued") return [tr("Queued", "Na fila"), "gray"];
  if (status === "running") return [tr("Running", "Em execução"), "blue"];
  if (status === "succeeded") return [tr("Succeeded", "Concluído"), "green"];
  if (status === "failed") return [tr("Failed", "Falhou"), "critical"];
  return [status, "gray"];
}

function cardEventLabel(type: string, tr: Tr): string {
  switch (type) {
    case "card_created":
    case "created":
      return tr("created the card", "criou o card");
    case "artifact_added":
      return tr("published an artifact", "publicou um artefato");
    case "dev_failed":
      return tr("recorded evidence with open dev criteria", "registrou evidência com critérios de dev em aberto");
    case "run_discarded":
      return tr("discarded a previous run", "descartou uma execução antiga");
    case "agent_run":
      return tr("ran an agent", "executou um agente");
    case "heartbeat_run":
      return tr("ran a heartbeat", "executou um heartbeat");
    case "stage_changed":
      return tr("changed stage", "mudou a etapa");
    case "refinement_started":
      return tr("started refinement", "iniciou o refinamento");
    case "refinement_done":
      return tr("finished refinement", "concluiu o refinamento");
    case "assigned":
      return tr("assigned product and team", "atribuiu produto e time");
    case "spec_approved":
    case "approve_spec":
      return tr("approved the spec", "aprovou a spec");
    case "changes_requested":
    case "request_changes":
      return tr("requested changes", "pediu ajustes");
    case "run_execution":
      return tr("started execution with team AI", "pediu a execução com a IA do time");
    case "plan_approved":
    case "approve_plan":
      return tr("approved the plan for the AI to code", "aprovou o plano para a IA programar");
    case "code_pushed":
      return tr("pushed the AI's code to the draft PR", "enviou o código da IA ao PR em rascunho");
    case "run_started":
      return tr("started a run", "iniciou uma execução");
    case "run_queued":
      return tr("queued a run", "colocou uma execução na fila");
    case "run_succeeded":
      return tr("completed a run", "concluiu uma execução");
    case "run_failed":
      return tr("had a failed run", "teve uma execução com falha");
    case "pr_set":
    case "set_pr":
      return tr("linked the PR", "registrou o PR");
    case "check_recorded":
    case "record_check":
      return tr("recorded a check", "registrou um check");
    case "ci_failed":
      return tr("quality gate failed", "falha no quality gate");
    case "dev_evidence_recorded":
    case "record_dev_evidence":
      return tr("recorded dev evidence", "registrou evidência de dev");
    case "release_approved":
    case "approve_release":
      return tr("approved for production", "aprovou para produção");
    case "rejected":
    case "reject":
      return tr("rejected the card", "rejeitou o card");
    case "retry":
      return tr("retried the AI step", "pediu nova tentativa da etapa de IA");
    case "comment":
    case "commented":
      return tr("commented", "comentou");
    default:
      return type.replace(/_/g, " ");
  }
}

/* ---------- Collapsible document section (requirement, spec, plan) ---------- */

export function DocSection({ title, defaultOpen = true, meta, children, forceOpen, id }: { title: string; defaultOpen?: boolean; meta?: ReactNode; children: ReactNode; forceOpen?: number; id?: string }) {
  const [open, setOpen] = useState(defaultOpen);
  // A link from the conversation opens the section (each request carries a new number).
  useEffect(() => {
    if (forceOpen) setOpen(true);
  }, [forceOpen]);
  return (
    <section id={id} className="scroll-mt-16 border-b border-border-soft py-3">
      <div className="flex items-center gap-2">
        <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="flex items-center gap-1.5 text-sm font-extrabold text-fg hover:text-primary-fg">
          <ChevronRight className={cn("size-3.5 transition-transform", open && "rotate-90")} aria-hidden="true" />
          {title}
        </button>
        <div className="ml-auto flex items-center gap-2 text-xs text-subtle">{meta}</div>
      </div>
      {open && <div className="pt-2 pl-5">{children}</div>}
    </section>
  );
}

export function ArtifactBody({
  artifacts,
  kind,
  working,
  emptyText,
  live,
  focus,
}: {
  artifacts: ArtifactSet;
  kind: Extract<ArtifactKind, "spec" | "plan">;
  working: boolean;
  emptyText: string;
  /** The version the AI is writing right now, as it streams (ADR 0008). */
  live?: string | null;
  /** A version asked for from the conversation (`nonce` changes on every request; 0 = the newest). */
  focus?: { version: number; nonce: number } | null;
}) {
  const { tr } = useI18n();
  const versions = artifacts.history.filter((artifact) => artifact.kind === kind);
  const [selected, setSelected] = useState<string | null>(null);
  const [changes, setChanges] = useState(false);
  useEffect(() => {
    if (!focus) return;
    setSelected(focus.version ? String(focus.version) : null);
    setChanges(focus.version > 1);
  }, [focus]);
  const current = versions.find((artifact) => String(artifact.version) === selected) ?? versions[0];
  const previous = current ? versions.find((artifact) => artifact.version === current.version - 1) : undefined;
  if (live) {
    const nextVersion = (versions[0]?.version ?? 0) + 1;
    const prevVersion = versions[0]?.version;
    return (
      <div className="space-y-2">
        <p className="flex items-center gap-2 rounded-lg bg-primary-soft px-2.5 py-1.5 text-xs font-bold text-primary-fg" aria-live="polite">
          <RunningDots label={tr("Writing", "Escrevendo")} />
          {tr(
            `AI is writing v${nextVersion} live${versions.length ? ` · v${prevVersion} remains active until it finishes` : ""}`,
            `A IA está escrevendo a v${nextVersion} ao vivo${versions.length ? ` · a v${prevVersion} vale até ela terminar` : ""}`,
          )}
        </p>
        <div className="after:ml-0.5 after:inline-block after:h-4 after:w-1.5 after:animate-pulse after:bg-primary after:align-middle">
          <Markdown source={live} />
        </div>
      </div>
    );
  }
  if (!current) {
    return working ? (
      <p className="flex items-center gap-2 text-[13px] text-muted">
        <RunningDots /> {tr("AI is writing. This page updates automatically.", "A IA está escrevendo. Esta página atualiza sozinha.")}
      </p>
    ) : (
      <p className="text-[13px] text-subtle">{emptyText}</p>
    );
  }
  return (
    <div className="space-y-2">
      {versions.length > 1 && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
          <label className="flex items-center gap-2">
            {tr("Version", "Versão")}
            <select className="h-7 rounded-md border border-border-soft bg-surface px-1.5 font-mono text-xs" value={String(current.version)} onChange={(e) => setSelected(e.target.value)}>
              {versions.map((artifact) => (
                <option key={`${artifact.version}-${String(artifact.id)}`} value={String(artifact.version)}>
                  v{artifact.version} · {formatDateTime(artifact.created_at)}
                </option>
              ))}
            </select>
          </label>
          {previous && (
            <Button size="sm" variant={changes ? "outline" : "ghost"} aria-pressed={changes} onClick={() => setChanges(!changes)}>
              {changes ? tr("View document", "Ver o documento") : tr(`Changes since v${previous.version}`, `Mudanças desde a v${previous.version}`)}
            </Button>
          )}
        </div>
      )}
      {changes && previous ? <LineDiff before={textOf(previous)} after={textOf(current)} /> : <Markdown source={textOf(current)} />}
    </div>
  );
}

/* ---------- Properties panel ---------- */

function verificationLabel(value: string, tr: Tr): string {
  if (value === "unit") return "unit";
  if (value === "integração" || value === "integracao" || value === "integration") return tr("integration", "integração");
  if (value === "dev") return "dev";
  return value;
}

export function Properties({ card, criteria, artifacts }: { card: Card; criteria: Criterion[]; artifacts: ArtifactSet }) {
  const { tr } = useI18n();
  const { stages, nameOf, avatarOf, invitedOf } = useSession();
  const gate = stages.find((stage) => stage.id === card.stage)?.gate;
  const checks = card.checks ?? [];
  const byName = new Map(checks.map((check) => [check.name, check]));
  const checkRows: Check[] = [...REQUIRED_CHECKS.map((name) => byName.get(name) ?? { name, status: "pending" as const }), ...checks.filter((c) => !REQUIRED_CHECKS.includes(c.name))];
  const evidence = evidenceOf(artifacts.latest.dev_evidence);
  const results = new Map((evidence?.results ?? []).map((r) => [r.criterion.toUpperCase(), r]));
  // v2 lists the card's people with photos; older gateways: requester plus whoever acted on it.
  // The API sends everyone on the card keyed by subject; older gateways: requester plus actors.
  const people = useMemo<PersonView[]>(() => {
    const listed = Object.values(card.people ?? {}).filter((p) => p.subject !== "system" && !p.subject.startsWith("agent:"));
    if (listed.length) return listed;
    const seen = new Set<string>([card.requester]);
    for (const event of card.events ?? []) if (event.actor && event.actor !== "system" && !event.actor.startsWith("agent:")) seen.add(event.actor);
    return [...seen].map((subject) => ({ subject, display_name: nameOf(subject) }));
  }, [card, nameOf]);
  const requester = card.requester_person ?? card.people?.[card.requester];
  const runs = card.runs ?? [];
  const tokens = runs.reduce((sum, run) => sum + (run.tokens_in ?? 0) + (run.tokens_out ?? 0), 0);
  const cost = runs.reduce((sum, run) => sum + (run.cost_cents ?? 0), 0);
  const prs = card.prs ?? [];
  const legacyPr = safeHref(card.pr_url);

  return (
    <div className="space-y-1 p-4">
      <PropertySection title={tr("Properties", "Propriedades")} first>
        <PropertyRow label={tr("Stage", "Etapa")}>
          <StageGlyph stage={card.stage} />
          <span className="font-bold">{stageName(card.stage, stages)}</span>
        </PropertyRow>
        {gate && gate !== "—" && (
          <PropertyRow label={tr("To advance", "Para sair")} wrap>
            <span className="text-xs text-muted">{gate}</span>
          </PropertyRow>
        )}
        <PropertyRow label={tr("Product", "Produto")}>{card.product ? <PropertyChip>{card.product.name}</PropertyChip> : <span className="text-subtle">{tr("AI will suggest", "IA vai sugerir")}</span>}</PropertyRow>
        <PropertyRow label={tr("Team", "Time")}>{card.team ? <PropertyChip>{card.team.name}</PropertyChip> : <span className="text-subtle">{tr("AI will suggest", "IA vai sugerir")}</span>}</PropertyRow>
        <PropertyRow label={tr("Repository", "Repositório")}>{card.repo ? <span className="truncate font-mono text-xs">{card.repo}</span> : <span className="text-subtle">—</span>}</PropertyRow>
        <PropertyRow label={tr("Requester", "Solicitante")}>
          <PersonChip name={requester?.display_name ?? nameOf(card.requester)} subject={card.requester} src={requester?.avatar_url ?? avatarOf(card.requester)} invited={invitedOf(card.requester)} />
        </PropertyRow>
        <PropertyRow label={tr("People", "Pessoas")}>
          <span className="flex -space-x-1.5">
            {people.slice(0, 8).map((person) => (
              <Avatar
                key={person.subject}
                name={person.display_name || nameOf(person.subject)}
                subject={person.subject}
                src={person.avatar_url ?? avatarOf(person.subject)}
                invited={person.subject.startsWith("github:") || invitedOf(person.subject)}
                size={24}
                className="rounded-full ring-2 ring-surface"
              />
            ))}
            {people.length > 8 && <span className="pl-2.5 font-mono text-xs text-subtle">+{people.length - 8}</span>}
          </span>
        </PropertyRow>
        <PropertyRow label={tr("Created", "Criado")}>
          <RelativeTime value={card.created_at} />
        </PropertyRow>
        <PropertyRow label={tr("Updated", "Atualizado")}>
          <RelativeTime value={card.updated_at} />
        </PropertyRow>
      </PropertySection>

      <PropertySection title="Pull requests">
        {prs.length === 0 && !legacyPr && <p className="py-1 text-xs text-subtle">{tr("No PRs yet.", "Nenhum PR ainda.")}</p>}
        {prs.map((pr) => (
          <a key={pr.number} href={safeHref(pr.url) ?? undefined} target="_blank" rel="noopener noreferrer" className="flex h-7 items-center gap-2 rounded px-1 text-[13px] hover:bg-hover">
            <PrGlyph state={pr.state} draft={pr.draft} size="sm" />
            <span className="font-mono text-xs">#{pr.number}</span>
            <span className="truncate font-mono text-xs text-subtle">{pr.head_ref}</span>
            <span className="ml-auto text-xs text-muted">{pr.draft && pr.state === "open" ? tr("draft", "rascunho") : pr.state}</span>
          </a>
        ))}
        {prs.length === 0 && legacyPr && (
          <a href={legacyPr} target="_blank" rel="noopener noreferrer" className="flex h-7 items-center gap-2 rounded px-1 text-[13px] text-primary-fg hover:bg-hover">
            <PrGlyph state="open" size="sm" /> {tr("Open PR", "Abrir PR")} <ExternalLink className="size-3" aria-hidden="true" />
          </a>
        )}
      </PropertySection>

      <PropertySection title="Checks">
        {checkRows.map((check) => {
          const href = safeHref(check.url);
          return (
            <div key={check.name} className="flex h-7 items-center gap-2 px-1 text-[13px]" title={check.summary ?? undefined}>
              <CheckGlyph status={check.status} size="sm" title={checkStatusLabel(check.status, tr)} />
              <span className="truncate">{checkNameLabel(check.name, tr)}</span>
              {check.source && <Badge tone={check.source === "github" ? "outline" : "yellow"}>{check.source === "github" ? "github" : "manual"}</Badge>}
              {href && (
                <a href={href} target="_blank" rel="noopener noreferrer" className="ml-auto text-subtle hover:text-fg" aria-label={tr(`Open ${check.name}`, `Abrir ${check.name}`)}>
                  <ExternalLink className="size-3.5" aria-hidden="true" />
                </a>
              )}
            </div>
          );
        })}
      </PropertySection>

      {criteria.length > 0 && (
        <PropertySection title={tr("Acceptance criteria", "Critérios de aceite")}>
          {criteria.map((criterion) => {
            const result = results.get(criterion.id);
            return (
              <div key={criterion.id} className="flex items-start gap-2 px-1 py-1 text-[13px]" title={criterion.text}>
                <CheckGlyph status={result ? result.status : "pending"} size="sm" className="mt-0.5" />
                <span className="font-mono text-xs">{criterion.id}</span>
                <span className="min-w-0 flex-1 truncate text-xs text-muted">{criterion.text}</span>
                {criterion.verification && <Badge tone={criterion.verification === "dev" ? "blue" : "outline"}>{verificationLabel(criterion.verification, tr)}</Badge>}
              </div>
            );
          })}
        </PropertySection>
      )}

      {runs.length > 0 && (
        <PropertySection title={tr("AI", "IA")}>
          <PropertyRow label={tr("Runs", "Execuções")}>
            <span className="font-mono text-xs">{runs.length}</span>
          </PropertyRow>
          <PropertyRow label="Tokens">
            <span className="font-mono text-xs">{formatNumber(tokens)}</span>
          </PropertyRow>
          <PropertyRow label={tr("Cost", "Custo")}>
            <span className="text-xs">
              <CostAmount costCents={cost} />
            </span>
          </PropertyRow>
        </PropertySection>
      )}
    </div>
  );
}

/* ---------- Timeline (events + comments + runs) ---------- */

type Entry = { at: string; kind: "event"; event: PlatformEvent } | { at: string; kind: "run"; run: Run };

// Shown as their own entries (runs) or redundant with the comment event.
const HIDDEN_EVENTS = new Set(["run_queued"]);

function EventLine({ event, people }: { event: PlatformEvent; people?: Record<string, PersonView> }) {
  const { tr } = useI18n();
  const { me, nameOf, avatarOf, stages } = useSession();
  const data = event.data ?? {};
  const actor = event.actor_person ?? people?.[event.actor];
  const fullName = actor?.display_name || nameOf(event.actor);
  const who = event.actor === me.subject ? tr("You", "Você") : event.actor === "system" || !event.actor ? tr("System", "Sistema") : fullName;
  const photo = actor?.avatar_url ?? avatarOf(event.actor);
  const human = Boolean(event.actor) && event.actor !== "system";
  const isComment = event.type === "comment" || event.type === "commented";
  if (isComment) {
    const body = typeof data.body === "string" ? data.body : "";
    return (
      <div className="flex gap-2.5">
        <Avatar name={fullName} subject={event.actor} src={photo} size={32} decorative className="mt-0.5" />
        <div className="min-w-0 flex-1 rounded-lg border border-border-soft bg-surface px-3 py-2">
          <p className="mb-1 text-xs">
            <span className="font-bold">{who}</span>
            <span className="text-subtle"> · {formatRelative(event.created_at)}</span>
          </p>
          <Markdown source={body} className="text-[13px]" />
        </div>
      </div>
    );
  }
  const to = typeof data.to === "string" ? data.to : null;
  const from = typeof data.from === "string" ? data.from : null;
  const extra =
    event.type === "stage_changed" && to
      ? `${from ? `${stageName(from, stages)} → ` : ""}${stageName(to, stages)}`
      : event.type === "artifact_added" && typeof data.kind === "string"
        ? `${data.kind === "spec" ? "spec" : data.kind === "plan" ? tr("plan", "plano") : tr("evidence", "evidência")}${typeof data.version === "number" ? ` v${data.version}` : ""}`
        : typeof data.pr_url === "string"
          ? data.pr_url
          : typeof data.name === "string" && typeof data.status === "string"
            ? `${checkNameLabel(data.name, tr)}: ${checkStatusLabel(data.status, tr)}`
            : Array.isArray(data.open)
              ? `${tr("open", "em aberto")}: ${data.open.join(", ")}`
              : null;
  return (
    <div className="flex items-center gap-2.5 pl-1 text-[13px] text-muted">
      <span className="grid w-5 place-items-center">
        {event.type === "stage_changed" && to ? (
          <StageGlyph stage={to} size="sm" />
        ) : human ? (
          <Avatar name={fullName} subject={event.actor} src={photo} size={20} decorative />
        ) : (
          <span className="size-1.5 rounded-full bg-border" />
        )}
      </span>
      <span className="min-w-0 truncate">
        <span className="font-bold text-fg">{who}</span> {cardEventLabel(event.type, tr)}
        {extra && <span className="font-mono text-xs text-subtle"> · {extra}</span>}
      </span>
      <RelativeTime value={event.created_at} className="ml-auto shrink-0" />
    </div>
  );
}

function RunEntry({ run }: { run: Run }) {
  const { tr } = useI18n();
  const [open, setOpen] = useState(false);
  const [label, tone] = cardRunStatus(run.status, tr);
  const live = isActiveRun(run);
  return (
    <div className="rounded-lg border border-border-soft bg-surface-2">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="flex h-9 w-full items-center gap-2.5 px-2.5 text-left text-[13px]">
        <ChevronRight className={cn("size-3.5 text-subtle transition-transform", open && "rotate-90")} aria-hidden="true" />
        <span className="font-bold">
          {tr("AI", "IA")} · {cardRunKind(run.kind, tr)}
        </span>
        {live ? <RunningDots /> : <Badge tone={tone === "critical" ? "critical" : tone === "green" ? "green" : "gray"}>{label}</Badge>}
        {run.model && <span className="hidden min-w-0 truncate font-mono text-xs text-muted md:inline" title={run.provider_name ?? undefined}>{run.model}</span>}
        <span className="ml-auto flex items-center gap-3 font-mono text-xs text-subtle">
          <span title={tr("input/output tokens", "tokens de entrada/saída")}>
            {formatNumber(run.tokens_in)}/{formatNumber(run.tokens_out)} tok
          </span>
          <CostAmount costCents={run.cost_cents} />
          <span>{formatRelative(run.started_at)}</span>
        </span>
      </button>
      {open && (
        <div className="space-y-2 border-t border-border-soft px-3 py-2.5">
          <ModelUsed providerId={run.provider_id} provider={run.provider_name} model={run.model} costCents={run.cost_cents} />
          {run.error && (
            <p className="font-mono text-xs text-critical-fg">
              {tr("Error", "Erro")}: {run.error}
            </p>
          )}
          <LogViewer text={run.output} emptyText={live ? tr("Waiting for output…", "Aguardando saída…") : tr("No output.", "Sem saída.")} />
        </div>
      )}
    </div>
  );
}

export function Timeline({ card }: { card: Card }) {
  const { tr } = useI18n();
  const entries = useMemo<Entry[]>(() => {
    const list: Entry[] = [];
    for (const event of card.events ?? []) if (!HIDDEN_EVENTS.has(event.type)) list.push({ at: event.created_at, kind: "event", event });
    for (const run of card.runs ?? []) list.push({ at: run.started_at ?? "", kind: "run", run });
    return list.sort((a, b) => a.at.localeCompare(b.at));
  }, [card.events, card.runs]);

  if (!entries.length) return <p className="py-3 text-[13px] text-subtle">{tr("No activity yet.", "Sem atividade ainda.")}</p>;
  return (
    <ol className="space-y-2.5 py-3">
      {entries.map((entry) => (
        <li key={entry.kind === "run" ? `run-${String(entry.run.id)}` : `ev-${String(entry.event.id)}`}>
          {entry.kind === "run" ? <RunEntry run={entry.run} /> : <EventLine event={entry.event} people={card.people} />}
        </li>
      ))}
    </ol>
  );
}

/** Comment box pinned to the bottom of the main column; Ctrl+Enter sends. */
export function CommentComposer({ card }: { card: Card }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const send = async () => {
    if (!body.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await api.comment(card.key, body.trim());
      if (updated && typeof updated === "object" && "key" in updated) queryClient.setQueryData(keys.card(card.key), updated);
      else void queryClient.invalidateQueries({ queryKey: keys.card(card.key) });
      invalidateCards();
      setBody("");
      toast.success(tr("Comment posted.", "Comentário publicado."));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="sticky bottom-0 z-10 border-t border-border-soft bg-bg/95 py-3 backdrop-blur">
      <div className="rounded-lg border border-border bg-surface focus-within:border-primary">
        <label htmlFor="card-comment" className="sr-only">
          {tr("Comment", "Comentar")}
        </label>
        <textarea
          id="card-comment"
          rows={2}
          maxLength={5000}
          value={body}
          onChange={(e) => setBody(e.target.value)}
          onKeyDown={(e) => {
            if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
              e.preventDefault();
              void send();
            }
          }}
          placeholder={tr("Write a comment (Markdown supported)…", "Comentar (Markdown aceito)…")}
          className="block w-full resize-none bg-transparent px-3 pt-2.5 text-[13px] outline-none placeholder:text-subtle"
        />
        <div className="flex items-center gap-2 px-2 pb-2">
          <MessageSquare className="ml-1 size-3.5 text-subtle" aria-hidden="true" />
          <span className="flex-1 text-xs text-subtle">
            <Kbd>Ctrl</Kbd> + <Kbd>Enter</Kbd> {t("chat.key_send")}
          </span>
          <Button size="sm" variant="solid" busy={busy} disabled={!body.trim()} onClick={() => void send()} icon={<Send className="size-3.5" aria-hidden="true" />}>
            {tr("Comment", "Comentar")}
          </Button>
        </div>
      </div>
      {error ? (
        <div className="pt-2">
          <InlineError error={error} />
        </div>
      ) : null}
    </div>
  );
}
