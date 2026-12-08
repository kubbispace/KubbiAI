// The item's conversation with its AI (ADR 0008), docked beside the item.
// Patterns from the references: the queue sits above the field with edit/remove (open-webui), Stop
// shows only with an empty field (open-webui), the stop names the turn the person saw (agent-
// orchestrator), and the thread follows the bottom until the person scrolls up (vibe-kanban, 64 px).
import { AlertTriangle, ArrowDown, Bot, Check, CircleStop, FileText, ListPlus, Pencil, Send, Square, X } from "lucide-react";
import { type KeyboardEvent, useCallback, useLayoutEffect, useRef, useState } from "react";
import { type ConversationMessage, type ConversationSnapshot, conversationApi, type DocumentKind, type QueuedMessage, type Turn, type TurnStep } from "../../../api/conversation";
import type { ModelChoice } from "../../../api/models";
import { Markdown } from "../../../components/Markdown";
import { ModelPicker } from "../../../components/ModelPicker";
import { Avatar } from "../../../components/Person";
import { InlineError, LoadingRows } from "../../../components/QueryState";
import { RelativeTime } from "../../../components/RelativeTime";
import { RunningDots } from "../../../components/RunningDots";
import { Badge } from "../../../components/ui/badge";
import { Button } from "../../../components/ui/button";
import { Dialog } from "../../../components/ui/dialog";
import { Kbd } from "../../../components/ui/field";
import { useSession } from "../../../context/session";
import { useToast } from "../../../context/toast";
import { tr as trCurrent, useI18n } from "../../../i18n";
import { cn } from "../../../lib/cn";
import { messageOf } from "../../../lib/errors";
import type { Connection } from "./useConversation";

const FOLLOW_PX = 64;

function docName(kind: DocumentKind, tr: (en: string, ptBr: string) => string): string {
  return kind === "spec" ? "Spec" : tr("Plan", "Plano");
}

/** What a turn's error code means for the people reading the conversation. */
export function turnError(code: string | null | undefined): string {
  if (!code) return trCurrent("AI could not respond.", "A IA não conseguiu responder.");
  if (code === "stopped") return trCurrent("Stopped before finishing.", "Parada antes de terminar.");
  if (code === "interrupted") return trCurrent("Interrupted: the server restarted during the response.", "Interrompida: o servidor reiniciou durante a resposta.");
  if (code === "no_document") return trCurrent("The response did not include the document.", "A resposta não trouxe o documento.");
  if (code.startsWith("invalid_spec")) return trCurrent("The spec failed validation (sections or criteria).", "A spec não passou na validação (seções ou critérios).");
  if (code.startsWith("invalid_plan")) return trCurrent("The plan failed validation (required sections).", "O plano não passou na validação (seções obrigatórias).");
  if (code === "budget_exceeded") return trCurrent("Monthly AI budget exceeded.", "Orçamento de IA do mês esgotado.");
  if (code === "model_not_configured") return trCurrent("No model configured for the team's AI.", "Nenhum modelo configurado para a IA do time.");
  if (code.startsWith("model_http_") || code.startsWith("model_unavailable")) return trCurrent("The model provider did not respond.", "O provedor do modelo não respondeu.");
  if (code === "model_not_allowed" || code === "policy_blocked") return trCurrent("The model policy does not allow the chosen model.", "A política de modelos não permite o modelo escolhido.");
  return trCurrent("AI could not respond.", "A IA não conseguiu responder.");
}

function stageHint(document: DocumentKind | null, stage: string, tr: (en: string, ptBr: string) => string): string {
  if (document === "spec") {
    return stage === "refinamento"
      ? tr("AI writes the spec from the requirement.", "A IA escreve a spec a partir do requisito.")
      : tr("Ask for changes to generate a new spec version.", "Peça mudanças: sai uma nova versão da spec.");
  }
  if (document === "plan") return tr("Ask for plan changes before the pipeline continues.", "Peça mudanças no plano antes de a esteira seguir.");
  return tr("Spec and plan are frozen: AI only answers questions.", "Spec e plano congelados: a IA só responde perguntas.");
}

/* ---------- Thread pieces ---------- */

function Who({ name, subject, label, at }: { name: string; subject?: string; label?: string; at?: string | null }) {
  return (
    <p className="flex items-center gap-1.5 pb-1 text-xs text-muted">
      <span className="font-bold text-fg">{name}</span>
      {label && <span>{label}</span>}
      {at && (
        <>
          <span aria-hidden="true">·</span>
          <RelativeTime value={at} />
        </>
      )}
      <span className="sr-only">{subject}</span>
    </p>
  );
}

function PersonMessage({ message, requirement }: { message: Pick<ConversationMessage, "author" | "author_person" | "body" | "at">; requirement?: boolean }) {
  const { tr } = useI18n();
  const { nameOf, avatarOf } = useSession();
  const name = message.author_person?.display_name ?? nameOf(message.author);
  const [open, setOpen] = useState(!requirement || message.body.length < 360);
  return (
    <li className="flex gap-2.5">
      <Avatar name={name} subject={message.author} src={message.author_person?.avatar_url ?? avatarOf(message.author)} size={24} decorative className="mt-0.5" />
      <div className="min-w-0 flex-1">
        <Who name={name} label={requirement ? tr("wrote the requirement", "escreveu o requisito") : undefined} at={message.at} />
        <div className={cn("rounded-2xl rounded-tl-sm px-3 py-2 text-[13px] whitespace-pre-wrap break-words", requirement ? "border border-border-soft bg-surface-2" : "bg-primary-soft text-fg")}>
          {open ? message.body : `${message.body.slice(0, 340).trimEnd()}…`}
        </div>
        {!open && (
          <button type="button" onClick={() => setOpen(true)} className="mt-1 text-xs font-bold text-primary-fg hover:underline">
            {tr("Read full requirement", "Ler o requisito inteiro")}
          </button>
        )}
      </div>
    </li>
  );
}

// Code steps (docs/task-workspaces.md): [running en, done en, running pt, done pt] per tool.
const CODE_VERBS: Record<string, [string, string, string, string]> = {
  read_file: ["Reading", "Read", "Lendo", "Leu"],
  find_files: ["Finding files", "Found files", "Procurando arquivos", "Procurou arquivos"],
  search_code: ["Searching", "Searched", "Buscando", "Buscou"],
  run_command: ["Running", "Ran", "Rodando", "Rodou"],
  write_file: ["Writing", "Wrote", "Escrevendo", "Escreveu"],
  edit_file: ["Editing", "Edited", "Editando", "Editou"],
};
// Beyond this many code steps, the turn shows a count and a toggle instead of every line.
const CODE_STEPS_SHOWN = 4;

function stepLabel(step: TurnStep, tr: (en: string, ptBr: string) => string): string {
  const running = step.status === "running";
  if (step.name === "workspace") return running ? tr("Preparing the workspace", "Preparando o workspace") : tr("Workspace ready", "Workspace pronto");
  if (step.name === "publish") return running ? tr("Publishing to", "Publicando em") : tr("Published to", "Publicou em");
  if (step.name === "check") return `${tr("Check", "Verificação")} ${step.label}`;
  const verbs = step.name === "code" && step.tool ? CODE_VERBS[step.tool] : undefined;
  if (!verbs) return step.label;
  return tr(running ? verbs[0] : verbs[1], running ? verbs[2] : verbs[3]);
}

function StepLine({ step }: { step: TurnStep }) {
  const { locale, tr } = useI18n();
  const seconds = step.duration_ms !== undefined ? (step.duration_ms / 1000).toLocaleString(locale === "pt-BR" ? "pt-BR" : "en-US", { maximumFractionDigits: 1 }) : null;
  const label = stepLabel(step, tr);
  // Code, publish and check steps show what they acted on (a path, a branch, a command).
  const code = (step.name === "code" || step.name === "publish" || step.name === "check") && !!step.target;
  return (
    <li className="flex items-start gap-2 text-xs">
      {step.status === "running" ? (
        <RunningDots label={label} />
      ) : step.status === "error" ? (
        <AlertTriangle className="mt-px size-3.5 shrink-0 text-yellow-fg" aria-hidden="true" />
      ) : (
        <Check className="mt-px size-3.5 shrink-0 text-green-fg" aria-hidden="true" />
      )}
      <span className="min-w-0 break-words">
        <span className="font-bold">{label}</span>
        {code && step.target ? <span className="font-mono"> {step.target}</span> : null}
        {step.detail ? <span className="text-muted"> — {step.detail}</span> : null}
        {step.status === "error" && step.name === "validation" && <span className="text-muted"> · {tr("rewriting", "reescrevendo")}</span>}
      </span>
      {seconds && <span className="ml-auto shrink-0 font-mono text-subtle">{seconds} s</span>}
    </li>
  );
}

function codeSummary(steps: TurnStep[], tr: (en: string, ptBr: string) => string): string {
  const count = (tools: string[]) => steps.filter((s) => s.tool && tools.includes(s.tool)).length;
  const parts: string[] = [];
  const reads = count(["read_file"]);
  const searches = count(["search_code", "find_files"]);
  const commands = count(["run_command"]);
  const edits = count(["write_file", "edit_file"]);
  if (reads) parts.push(tr(`${reads} ${reads === 1 ? "file read" : "files read"}`, `${reads} ${reads === 1 ? "arquivo lido" : "arquivos lidos"}`));
  if (searches) parts.push(tr(`${searches} ${searches === 1 ? "search" : "searches"}`, `${searches} ${searches === 1 ? "busca" : "buscas"}`));
  if (commands) parts.push(tr(`${commands} ${commands === 1 ? "command" : "commands"}`, `${commands} ${commands === 1 ? "comando" : "comandos"}`));
  if (edits) parts.push(tr(`${edits} ${edits === 1 ? "change" : "changes"}`, `${edits} ${edits === 1 ? "alteração" : "alterações"}`));
  return parts.join(" · ");
}

export function StepList({ steps }: { steps: TurnStep[] }) {
  const { tr } = useI18n();
  const [open, setOpen] = useState(false);
  const code = steps.filter((s) => s.name === "code");
  const collapse = code.length > CODE_STEPS_SHOWN && !open;
  // Collapsed: the other steps, the code count, and the code step still running.
  const shown = collapse ? steps.filter((s) => s.name !== "code" || s.status === "running") : steps;
  return (
    <ul className="mt-2 space-y-1 border-t border-border-soft pt-2" aria-label={tr("Steps", "Passos")}>
      {code.length > CODE_STEPS_SHOWN && (
        <li className="flex items-center gap-2 text-xs text-muted">
          <span>{codeSummary(code, tr)}</span>
          <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open} className="font-bold text-primary-fg hover:underline">
            {open ? tr("hide", "ocultar") : tr("show", "mostrar")}
          </button>
        </li>
      )}
      {shown.map((step) => (
        <StepLine key={step.step_id} step={step} />
      ))}
    </ul>
  );
}

function DocumentChip({ turn, onOpenDocument, onOpenDraft }: { turn: Turn; onOpenDocument: (kind: DocumentKind, version: number) => void; onOpenDraft: (turn: Turn) => void }) {
  const { tr } = useI18n();
  if (turn.document) {
    const { kind, version } = turn.document;
    return (
      <button type="button" onClick={() => onOpenDocument(kind, version)} className="mt-2 inline-flex items-center gap-1.5 rounded-full border border-primary/40 bg-primary-soft px-2.5 py-1 text-xs font-bold text-primary-fg hover:border-primary">
        <FileText className="size-3.5" aria-hidden="true" />
        {docName(kind, tr)} v{version}
        {version > 1 ? tr(" · view changes", " · ver mudanças") : tr(" · open", " · abrir")}
      </button>
    );
  }
  if (turn.draft_chars > 0) {
    return (
      <button type="button" onClick={() => onOpenDraft(turn)} className="mt-2 inline-flex items-center gap-1.5 rounded-full border border-border-soft px-2.5 py-1 text-xs font-bold text-muted hover:text-fg">
        <FileText className="size-3.5" aria-hidden="true" />
        {tr("Unapplied draft · view", "Rascunho não aplicado · ver")}
      </button>
    );
  }
  return null;
}

function AiTurn({ turn, live, onOpenDocument, onOpenDraft }: { turn: Turn; live?: boolean; onOpenDocument: (kind: DocumentKind, version: number) => void; onOpenDraft: (turn: Turn) => void }) {
  const { locale, t, tr } = useI18n();
  const note = live ? (turn.live_note ?? "") : turn.note;
  const writing = live && (turn.live_document ?? "").length > 0;
  const docKind = turn.document_kind ?? (turn.kind === "refinement" ? "spec" : turn.kind === "execution" ? "plan" : null);
  const failed = turn.status === "failed";
  const aiName = tr("Team AI", "IA do time");
  const liveChars = (turn.live_document ?? "").length.toLocaleString(locale === "pt-BR" ? "pt-BR" : "en-US");
  return (
    <li className="flex gap-2.5">
      <Avatar name={aiName} agent size={24} decorative className="mt-0.5" />
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-center gap-1.5 pb-1 text-xs text-muted">
          <span className="font-bold text-fg">{aiName}</span>
          {turn.model && <span className="truncate font-mono">{turn.model}</span>}
          {!live && turn.finished_at && (
            <>
              <span aria-hidden="true">·</span>
              <RelativeTime value={turn.finished_at} />
            </>
          )}
          {turn.stopped && <Badge tone="gray">{tr("stopped", "parada")}</Badge>}
          {failed && <Badge tone="yellow">{tr("no reply", "sem resposta")}</Badge>}
          {turn.discarded && <Badge tone="gray">{tr("not applied", "não aplicada")}</Badge>}
        </p>
        <div className={cn("rounded-2xl rounded-tl-sm border bg-surface px-3 py-2", failed ? "border-yellow/50" : "border-border-soft")}>
          {note ? (
            <div className={cn(live && !writing && "after:ml-0.5 after:inline-block after:h-3.5 after:w-1.5 after:animate-pulse after:bg-primary after:align-middle")}>
              <Markdown source={note} className="text-[13px]" />
            </div>
          ) : live ? (
            <p className="flex items-center gap-2 text-[13px] text-muted">
              <RunningDots label={tr("AI thinking", "IA pensando")} /> {turn.status === "queued" ? tr("Waiting for AI…", "Na vez da IA…") : t("chat.thinking")}
            </p>
          ) : null}
          {writing && docKind && (
            <p className="mt-1.5 flex items-center gap-2 text-xs text-primary-fg">
              <RunningDots label={tr("Writing", "Escrevendo")} />
              {tr(`Writing ${docKind === "spec" ? "the spec" : "the plan"} · ${liveChars} chars`, `Escrevendo ${docKind === "spec" ? "a spec" : "o plano"} · ${liveChars} caracteres`)}
              <button type="button" onClick={() => onOpenDocument(docKind, 0)} className="font-bold underline-offset-2 hover:underline">
                {tr("follow", "acompanhar")}
              </button>
            </p>
          )}
          {turn.steps.length > 0 && <StepList steps={turn.steps} />}
          {failed && <p className="mt-1.5 text-xs text-yellow-fg">{turnError(turn.error)}</p>}
          {turn.stopped && !note && <p className="text-xs text-muted">{tr("Stopped before writing.", "Parada antes de escrever.")}</p>}
          {turn.discarded && <p className="mt-1.5 text-xs text-muted">{tr("The item changed stage during the reply; the document was not applied.", "O item mudou de etapa durante a resposta; o documento não foi aplicado.")}</p>}
          {!live && <DocumentChip turn={turn} onOpenDocument={onOpenDocument} onOpenDraft={onOpenDraft} />}
        </div>
      </div>
    </li>
  );
}

/* ---------- Queue and composer ---------- */

function QueueList({ queue, idle, onEdit, onRemove, onSendNow, busy }: { queue: QueuedMessage[]; idle: boolean; onEdit: (m: QueuedMessage) => void; onRemove: (m: QueuedMessage) => void; onSendNow: () => void; busy: boolean }) {
  const { t, tr } = useI18n();
  const { me, nameOf } = useSession();
  if (!queue.length) return null;
  return (
    <section aria-label={tr("Queued messages", "Mensagens na fila")} className="mb-2 rounded-xl border border-border-soft bg-surface-2">
      <header className="flex items-center gap-2 px-3 pt-2 text-xs">
        <ListPlus className="size-3.5 text-muted" aria-hidden="true" />
        <span className="font-bold">{tr(`Queued (${queue.length})`, `Na fila (${queue.length})`)}</span>
        <span className="text-muted">{idle ? tr("waiting for you", "esperando você") : tr("AI will read when done", "a IA lê quando terminar")}</span>
        {idle && (
          <Button size="sm" variant="solid" className="ml-auto" busy={busy} onClick={onSendNow} icon={<Send className="size-3.5" aria-hidden="true" />}>
            {tr("Send now", "Enviar agora")}
          </Button>
        )}
      </header>
      <ul className="space-y-1 px-2 py-2">
        {queue.map((m) => {
          // The live feed does not know who is viewing: authorship is decided here.
          const mine = m.mine || m.author === me.subject;
          return (
          <li key={m.id} className="group flex items-start gap-2 rounded-lg px-1.5 py-1 text-[13px] hover:bg-hover">
            <span className="min-w-0 flex-1">
              {!mine && <span className="font-bold">{m.author_person?.display_name ?? nameOf(m.author)}: </span>}
              <span className="line-clamp-2 break-words whitespace-pre-wrap">{m.body}</span>
            </span>
            {mine && (
              <span className="flex shrink-0 gap-0.5">
                <button type="button" aria-label={tr("Edit queued message", "Editar mensagem da fila")} title={t("common.edit")} onClick={() => onEdit(m)} className="rounded p-1 text-muted hover:bg-surface hover:text-fg">
                  <Pencil className="size-3.5" aria-hidden="true" />
                </button>
                <button type="button" aria-label={tr("Remove from queue", "Retirar da fila")} title={tr("Remove from queue", "Retirar da fila")} onClick={() => onRemove(m)} className="rounded p-1 text-muted hover:bg-surface hover:text-critical-fg">
                  <X className="size-3.5" aria-hidden="true" />
                </button>
              </span>
            )}
          </li>
          );
        })}
      </ul>
    </section>
  );
}

/* ---------- Panel ---------- */

export function ConversationPanel({
  itemKey,
  teamId,
  snapshot,
  connection,
  error,
  onOpenDocument,
}: {
  itemKey: string;
  teamId?: number | string | null;
  snapshot: ConversationSnapshot | null;
  connection: Connection;
  error: unknown;
  onOpenDocument: (kind: DocumentKind, version: number) => void;
}) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [text, setText] = useState("");
  const [model, setModel] = useState<ModelChoice | null>(null);
  const [busy, setBusy] = useState<"send" | "stop" | "resume" | null>(null);
  const [actionError, setActionError] = useState<unknown>(null);
  const [draft, setDraft] = useState<{ turn: Turn; content: string | null } | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const [behind, setBehind] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);

  const active = snapshot?.active ?? null;
  const working = Boolean(active);
  const empty = !text.trim();

  // Follow the bottom while the person is there; stop when they scroll up (64 px).
  const onScroll = () => {
    const el = scroller.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < FOLLOW_PX;
    following.current = atBottom;
    if (atBottom) setBehind(false);
  };
  const jump = useCallback(() => {
    const el = scroller.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
    following.current = true;
    setBehind(false);
  }, []);
  const size = (snapshot?.timeline.length ?? 0) + (active?.live_note?.length ?? 0) + (active?.steps.length ?? 0) + (active ? 1 : 0) + (snapshot?.queue.length ?? 0);
  // biome-ignore lint/correctness/useExhaustiveDependencies: follows every change of the thread's size.
  useLayoutEffect(() => {
    if (following.current) jump();
    else setBehind(true);
  }, [size, jump]);

  const send = async (mode: "queue" | "interrupt") => {
    const body = text.trim();
    if (!body || busy) return;
    setBusy("send");
    setActionError(null);
    try {
      const sent = await conversationApi.send(itemKey, body, mode, model);
      setText("");
      following.current = true;
      if (sent.status === "queued" && mode === "interrupt") toast.success(tr("Stopping AI so it can read your message.", "Parando a IA para ela ler a sua mensagem."));
    } catch (err) {
      setActionError(err);
    } finally {
      setBusy(null);
    }
  };

  const stop = async () => {
    if (!active || busy) return;
    setBusy("stop");
    setActionError(null);
    try {
      await conversationApi.stop(itemKey, active.run_id);
    } catch (err) {
      setActionError(err);
    } finally {
      setBusy(null);
    }
  };

  const resume = async () => {
    setBusy("resume");
    setActionError(null);
    try {
      await conversationApi.resume(itemKey, model);
    } catch (err) {
      setActionError(err);
    } finally {
      setBusy(null);
    }
  };

  const remove = async (message: QueuedMessage) => {
    try {
      await conversationApi.cancel(itemKey, message.id);
    } catch (err) {
      setActionError(err);
    }
  };

  const edit = async (message: QueuedMessage) => {
    try {
      await conversationApi.cancel(itemKey, message.id);
      setText((current) => (current.trim() ? `${current}\n${message.body}` : message.body));
      input.current?.focus();
    } catch (err) {
      setActionError(err);
    }
  };

  const openDraft = async (turn: Turn) => {
    setDraft({ turn, content: null });
    try {
      const found = await conversationApi.draft(itemKey, turn.run_id);
      setDraft({ turn, content: found.content });
    } catch (err) {
      setDraft(null);
      toast.error(messageOf(err));
    }
  };

  const onKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void send(working && (event.ctrlKey || event.metaKey) ? "interrupt" : "queue");
    } else if (event.key === "Escape" && working && empty) {
      // Esc stops the AI only from an empty field: with text, Esc belongs to the field.
      event.preventDefault();
      event.stopPropagation();
      void stop();
    }
  };

  if (!snapshot) {
    return <div className="p-4">{error ? <InlineError error={error} /> : <LoadingRows rows={4} label={tr("Loading conversation…", "Carregando a conversa…")} />}</div>;
  }

  const items = snapshot.timeline;
  return (
    <section aria-label={tr("AI conversation", "Conversa com a IA")} className="flex min-h-0 flex-1 flex-col">
      <header className="flex items-center gap-2 border-b border-border-soft px-4 py-2 text-xs">
        <Bot className="size-4 text-primary-fg" aria-hidden="true" />
        <span className="min-w-0 truncate text-muted">{stageHint(snapshot.document, snapshot.stage, tr)}</span>
        <span className="ml-auto flex shrink-0 items-center gap-1.5" aria-live="polite">
          <span className={cn("size-2 rounded-full", connection === "open" ? "bg-green" : "bg-yellow")} aria-hidden="true" />
          <span className="text-subtle">{connection === "open" ? tr("live", "ao vivo") : connection === "reconnecting" ? t("chat.reconnecting") : tr("connecting…", "conectando…")}</span>
        </span>
      </header>
      <div ref={scroller} onScroll={onScroll} className="relative min-h-0 flex-1 overflow-y-auto px-4 py-3">
        <ol className="space-y-3.5" aria-live="polite" aria-relevant="additions">
          <PersonMessage message={snapshot.requirement} requirement />
          {items.map((item) =>
            item.type === "message" ? (
              <PersonMessage key={`m${item.id}`} message={item} />
            ) : (
              <AiTurn key={`t${item.run_id}`} turn={item} onOpenDocument={onOpenDocument} onOpenDraft={(turnItem) => void openDraft(turnItem)} />
            ),
          )}
          {active && <AiTurn key={`t${active.run_id}`} turn={active} live onOpenDocument={onOpenDocument} onOpenDraft={() => undefined} />}
        </ol>
        {behind && (
          <button type="button" onClick={jump} className="sticky bottom-1 left-1/2 mx-auto mt-2 flex -translate-x-0 items-center gap-1 rounded-full bg-fg px-3 py-1 text-xs font-bold text-bg shadow">
            <ArrowDown className="size-3.5" aria-hidden="true" /> {tr("New messages", "Novas mensagens")}
          </button>
        )}
      </div>
      <div className="shrink-0 border-t border-border-soft px-3 py-2.5">
        <QueueList queue={snapshot.queue} idle={!working} busy={busy === "resume"} onEdit={(m) => void edit(m)} onRemove={(m) => void remove(m)} onSendNow={() => void resume()} />
        {snapshot.can_send ? (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void send("queue");
            }}
            className="rounded-xl border border-border bg-surface focus-within:border-primary"
          >
            <label htmlFor="conversation-input" className="sr-only">
              {tr("Message for the team AI", "Mensagem para a IA do time")}
            </label>
            <textarea
              id="conversation-input"
              ref={input}
              rows={2}
              maxLength={8000}
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={onKey}
              placeholder={
                working
                  ? tr("AI is working: your message will be queued…", "A IA está trabalhando: sua mensagem entra na fila…")
                  : snapshot.document
                    ? tr("Ask for a change or ask a question…", "Peça uma mudança ou faça uma pergunta…")
                    : tr("Ask about the spec, plan, or PR…", "Pergunte sobre a spec, o plano ou o PR…")
              }
              className="block max-h-40 min-h-[52px] w-full resize-y bg-transparent px-3 pt-2.5 text-[13px] outline-none placeholder:text-subtle"
            />
            <div className="flex flex-wrap items-center gap-1.5 px-2 pb-2">
              <ModelPicker compact area="engineering" protocol="openai" teamId={teamId ?? undefined} value={model} onChange={setModel} label={tr("Conversation model", "Modelo da conversa")} defaultLabel={t("chat.model_default")} />
              <span className="ml-auto flex items-center gap-1.5">
                {working && empty ? (
                  <Button size="sm" variant="danger" busy={busy === "stop"} onClick={() => void stop()} icon={<Square className="size-3 fill-current" aria-hidden="true" />}>
                    {tr("Stop", "Parar")}
                  </Button>
                ) : working ? (
                  <>
                    <Button
                      size="sm"
                      variant="ghost"
                      busy={busy === "send"}
                      onClick={() => void send("interrupt")}
                      icon={<CircleStop className="size-3.5" aria-hidden="true" />}
                      title={tr("Stops the current reply and sends now (Ctrl+Enter)", "Para a resposta atual e envia agora (Ctrl+Enter)")}
                    >
                      {tr("Interrupt and send", "Interromper e enviar")}
                    </Button>
                    <Button type="submit" size="sm" variant="solid" busy={busy === "send"} icon={<ListPlus className="size-3.5" aria-hidden="true" />}>
                      {tr("Queue", "Enfileirar")}
                    </Button>
                  </>
                ) : (
                  <Button type="submit" size="sm" variant="solid" disabled={empty} busy={busy === "send"} icon={<Send className="size-3.5" aria-hidden="true" />}>
                    {t("common.send")}
                  </Button>
                )}
              </span>
            </div>
          </form>
        ) : (
          <p className="rounded-lg bg-surface-2 px-3 py-2 text-xs text-muted">
            {snapshot.stage === "concluido" || snapshot.stage === "cancelado"
              ? tr("Item closed: conversation is read-only.", "Item encerrado: a conversa fica só para leitura.")
              : tr("Only the requester, the item's team, and admins can chat with the AI.", "Só quem pediu, o time do item e os admins conversam com a IA.")}
          </p>
        )}
        {snapshot.can_send && (
          <p className="mt-1 hidden flex-wrap gap-x-2.5 gap-y-0.5 text-[11px] text-subtle sm:flex">
            <span className="inline-flex items-center gap-1 whitespace-nowrap">
              <Kbd>Enter</Kbd> {working ? tr("queues", "enfileira") : t("chat.key_send")}
            </span>
            <span className="inline-flex items-center gap-1 whitespace-nowrap">
              <Kbd>Shift</Kbd>+<Kbd>Enter</Kbd> {t("chat.key_newline")}
            </span>
            {working && (
              <>
                <span className="inline-flex items-center gap-1 whitespace-nowrap">
                  <Kbd>Ctrl</Kbd>+<Kbd>Enter</Kbd> {tr("interrupts", "interrompe")}
                </span>
                <span className="inline-flex items-center gap-1 whitespace-nowrap">
                  <Kbd>Esc</Kbd> {tr("stops", "para")}
                </span>
              </>
            )}
          </p>
        )}
        {actionError ? <InlineError error={actionError} /> : null}
      </div>
      {draft && (
        <Dialog open size="lg" title={tr("Unapplied draft", "Rascunho não aplicado")} onClose={() => setDraft(null)}>
          <p className="pb-3 text-xs text-muted">
            {draft.turn.stopped
              ? tr("AI was stopped before finishing.", "A IA foi parada antes de terminar.")
              : draft.turn.discarded
                ? tr("The item changed stage during the reply.", "O item mudou de etapa durante a resposta.")
                : turnError(draft.turn.error)}{" "}
            {tr("This text was not saved as a document version.", "Este texto não virou versão do documento.")}
          </p>
          {draft.content === null ? <LoadingRows rows={4} /> : <Markdown source={draft.content} />}
        </Dialog>
      )}
    </section>
  );
}
