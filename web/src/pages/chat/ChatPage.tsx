// The Chat (ADR 0015): everyone talks to the AI here. Its tools are the person's through the tool
// gateway (their teams' connections, the Library, dashboards); a change waits for their approval.
import { useQuery } from "@tanstack/react-query";
import { Check, ChevronDown, ChevronRight, Database, FileDown, MessageSquarePlus, MessagesSquare, PanelRight, Search, Send, ShieldAlert, Square, SquareTerminal, TerminalSquare, WandSparkles, X } from "lucide-react";
import { type FormEvent, type KeyboardEvent, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { chat, type ToolApproval } from "../../api/chat";
import { type CodePlacement, code } from "../../api/code";
import { knowledge } from "../../api/knowledge";
import type { ModelChoice } from "../../api/models";
import type { OutputFile, TranscriptMessage } from "../../api/runtime";
import { EmptyState } from "../../components/EmptyState";
import { InfoTip } from "../../components/InfoTip";
import { Markdown } from "../../components/Markdown";
import { ModelPicker, ModelUsed } from "../../components/ModelPicker";
import { PageHeader } from "../../components/PageHeader";
import { Avatar } from "../../components/Person";
import { ErrorBox, InlineError, LoadingRows } from "../../components/QueryState";
import { RunningDots } from "../../components/RunningDots";
import { StatusDot } from "../../components/StatusDot";
import { Terminal } from "../../components/Terminal";
import { Badge } from "../../components/ui/badge";
import { Button, IconButton } from "../../components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuTrigger } from "../../components/ui/dropdown-menu";
import { Kbd } from "../../components/ui/field";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../../components/ui/tabs";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { ApiError, messageOf } from "../../lib/errors";
import { formatRelative } from "../../lib/format";
import { queryClient } from "../../lib/queries";
import { useTitle } from "../../lib/useTitle";
import { isSandbox, stepLabel, type ToolStep, useChat } from "./useChat";

const SESSIONS_KEY = ["chat", "sessions"];

/* ---------- Left: list ---------- */

function SessionList({ activeId, onNew, creating }: { activeId: string | null; onNew: () => void; creating: boolean }) {
  const { t, tr } = useI18n();
  const sessions = useQuery({ queryKey: SESSIONS_KEY, queryFn: chat.sessions, refetchInterval: 15_000, retry: false });
  const [term, setTerm] = useState("");
  const list = (sessions.data ?? []).filter((s) => s.title.toLowerCase().includes(term.trim().toLowerCase()));
  const statusOf = (status: string): { label: string; tone: "blue" | "gray" | "critical" } => {
    if (status === "running") return { label: t("status.running"), tone: "blue" };
    if (status === "error") return { label: t("status.error"), tone: "critical" };
    return { label: t("status.idle"), tone: "gray" };
  };
  return (
    <nav aria-label={t("chat.conversations")} className="flex min-h-0 flex-1 flex-col border-r border-border-soft bg-surface">
      <div className="space-y-2 p-3">
        <Button variant="solid" className="w-full" busy={creating} onClick={onNew} icon={<MessageSquarePlus className="size-4" aria-hidden="true" />}>
          {t("chat.new")}
        </Button>
        <label className="relative flex items-center">
          <Search className="pointer-events-none absolute left-2 size-3.5 text-subtle" aria-hidden="true" />
          <span className="sr-only">{tr("Search conversation", "Buscar conversa")}</span>
          <input
            data-page-search-target="true"
            value={term}
            onChange={(e) => setTerm(e.target.value)}
            placeholder={t("common.search")}
            className="h-8 w-full rounded-md border border-border-soft bg-surface-2 pr-2 pl-7 text-[13px] outline-none focus:border-primary"
          />
        </label>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        {sessions.data === undefined ? (
          sessions.error ? <p className="px-2 text-xs text-critical-fg">{messageOf(sessions.error)}</p> : <LoadingRows rows={5} />
        ) : list.length === 0 ? (
          <p className="px-2 py-3 text-[13px] text-subtle">{term ? t("chat.empty_search") : t("chat.empty_list")}</p>
        ) : (
          list.map((session) => {
            const status = statusOf(session.status);
            return (
              <Link
                key={session.id}
                to={`/chat/${encodeURIComponent(session.id)}`}
                aria-current={session.id === activeId ? "page" : undefined}
                className={cn("flex h-11 items-center gap-2.5 rounded-md px-2.5 text-[13px] hover:bg-hover", session.id === activeId && "bg-selected font-bold")}
              >
                <StatusDot tone={status.tone} live={session.status === "running"} label={status.label} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{session.title}</span>
                  <span className="block truncate font-mono text-xs text-subtle">
                    {status.label} · {formatRelative(session.updated_at ?? session.created_at)}
                  </span>
                </span>
              </Link>
            );
          })
        )}
      </div>
    </nav>
  );
}

/* ---------- Thread ---------- */

function Duration({ step }: { step: ToolStep }) {
  const { locale } = useI18n();
  const [now, setNow] = useState(Date.now());
  const running = step.status === "running";
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => setNow(Date.now()), 500);
    return () => window.clearInterval(timer);
  }, [running]);
  const ms = step.durationMs ?? (step.startedAt !== undefined ? (running ? now : step.startedAt) - step.startedAt : undefined);
  if (ms === undefined) return null;
  const shown = ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toLocaleString(locale, { maximumFractionDigits: 1, minimumFractionDigits: 1 })} s`;
  return <span className="font-mono text-xs text-subtle">{shown}</span>;
}

function StepStatus({ status }: { status: ToolStep["status"] }) {
  const { t, tr } = useI18n();
  if (status === "running") return <RunningDots label={tr("Running", "Executando")} />;
  if (status === "error") return <Badge tone="critical">{t("status.error")}</Badge>;
  if (status === "denied") return <Badge tone="yellow">{t("status.denied")}</Badge>;
  if (status === "pending") return <Badge tone="yellow">{t("status.awaiting_approval")}</Badge>;
  return (
    <Badge tone="green" icon={<Check className="size-3" aria-hidden="true" />}>
      {t("status.done")}
    </Badge>
  );
}

function StepRow({ step, log }: { step: ToolStep; log: string }) {
  const { locale, t, tr } = useI18n();
  const [open, setOpen] = useState(step.status === "error");
  const sandbox = isSandbox(step.name);
  const Icon = sandbox ? SquareTerminal : Database;
  const args = step.args && Object.keys(step.args).length ? JSON.stringify(step.args, null, 2) : null;
  return (
    <div className={cn("rounded-lg border bg-surface-2", step.status === "error" ? "border-critical/40" : "border-border-soft")}>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex h-9 w-full items-center gap-2.5 px-3 text-left text-[13px]">
        {open ? <ChevronDown className="size-3.5 text-subtle" aria-hidden="true" /> : <ChevronRight className="size-3.5 text-subtle" aria-hidden="true" />}
        <Icon className="size-4 text-muted" aria-hidden="true" />
        <span className="min-w-0 truncate font-bold">{stepLabel(step)}</span>
        <span className="ml-auto flex shrink-0 items-center gap-2">
          <StepStatus status={step.status} />
          <Duration step={step} />
        </span>
      </button>
      {open && (
        <div className="space-y-2 border-t border-border-soft px-3 py-2.5 text-[13px]">
          <dl className="grid grid-cols-[110px_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
            <dt className="text-muted">{t("chat.step_tool")}</dt>
            <dd className="font-mono">{step.name}</dd>
            {step.startedAt !== undefined && (
              <>
                <dt className="text-muted">{t("chat.step_start")}</dt>
                <dd className="font-mono">{new Date(step.startedAt).toLocaleTimeString(locale)}</dd>
              </>
            )}
            <dt className="text-muted">{t("chat.step_params")}</dt>
            <dd className="min-w-0">
              {args ? <pre className="max-h-48 overflow-auto rounded-md border border-border-soft bg-surface p-2 font-mono text-xs">{args}</pre> : <span className="font-mono">{t("chat.step_none")}</span>}
            </dd>
          </dl>
          {sandbox && <Terminal title={`${step.name} · ${tr("output", "saída")}`} text={step.output ?? log} empty={t("chat.step_no_output")} />}
          {step.files && step.files.length > 0 && <OutputFiles files={step.files} />}
          {!sandbox && step.output != null && <Terminal title={t("chat.step_output")} text={step.output} />}
        </div>
      )}
    </div>
  );
}

/** What the code left in ./saida: images shown, the rest downloaded (ADR 0016). */
function OutputFiles({ files }: { files: OutputFile[] }) {
  const { t } = useI18n();
  const size = (bytes: number) => (bytes < 1024 ? `${bytes} B` : bytes < 1_048_576 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1_048_576).toFixed(1)} MB`);
  const image = (file: OutputFile) => file.media_type === "image/png" || file.media_type === "image/jpeg";
  return (
    <ul aria-label={t("chat.generated_files")} className="flex flex-wrap gap-2">
      {files.map((file) => (
        <li key={file.id} className="rounded-md border border-border-soft bg-surface p-1.5">
          <a href={code.fileUrl(file.id)} target="_blank" rel="noopener noreferrer" download={image(file) ? undefined : file.name} className="flex flex-col items-start gap-1 text-xs">
            {image(file) ? <img src={code.fileUrl(file.id)} alt={file.name} className="max-h-48 max-w-72 rounded" /> : <FileDown className="size-4 text-muted" aria-hidden="true" />}
            <span className="font-mono">
              {file.name} · {size(file.size)}
            </span>
          </a>
        </li>
      ))}
    </ul>
  );
}

function Message({ message }: { message: TranscriptMessage }) {
  const { me, myName } = useSession();
  // Tool-call turns carry no text: the step rows already show them.
  if (!message.text.trim()) return null;
  if (message.role === "note") return <p className="text-center text-xs text-subtle italic">{message.text}</p>;
  if (message.role === "user") {
    return (
      <div className="flex justify-end gap-2.5">
        <div className="max-w-[85%] rounded-2xl rounded-tr-sm bg-primary-fill px-3.5 py-2 text-sm whitespace-pre-wrap text-white">{message.text}</div>
        <Avatar name={myName} subject={me.subject} src={me.avatar_url} size={32} decorative />
      </div>
    );
  }
  return (
    <div className="flex gap-2.5">
      <Avatar name="KubbiAI" agent size={32} decorative />
      <div className="min-w-0 flex-1 rounded-2xl rounded-tl-sm border border-border-soft bg-surface px-4 py-3">
        <Markdown source={message.text} />
      </div>
    </div>
  );
}

function ApprovalCard({ approval, onDecided }: { approval: ToolApproval; onDecided: (decision: "approve" | "reject") => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const [busy, setBusy] = useState<"approve" | "reject" | null>(null);
  const decide = async (decision: "approve" | "reject") => {
    setBusy(decision);
    try {
      await chat.decide(approval.id, decision, approval.source ?? "tool");
      toast.success(decision === "approve" ? t("chat.approval_approved", { label: approval.label }) : t("chat.approval_rejected", { label: approval.label }));
      void queryClient.invalidateQueries({ queryKey: ["chat", "approvals"] });
      onDecided(decision);
    } catch (error) {
      toast.error(error instanceof ApiError && error.status === 409 ? t("chat.approval_stale") : messageOf(error));
    } finally {
      setBusy(null);
    }
  };
  return (
    <section className="space-y-2 rounded-lg border border-yellow-2 bg-yellow-soft p-3" aria-label={t("chat.approval_label", { label: approval.label })}>
      <p className="flex items-center gap-2 text-[13px] font-bold">
        <ShieldAlert className="size-4 text-yellow-fg" aria-hidden="true" />
        {approval.label}
        <span className="font-mono text-xs font-normal text-muted">
          {approval.connector}
          {approval.connection && approval.connection !== approval.connector ? ` · ${approval.connection}` : ""}
        </span>
        <InfoTip label={t("chat.approval_tip_label")}>{t("chat.approval_tip_body")}</InfoTip>
      </p>
      <pre className="max-h-40 overflow-auto rounded-md bg-surface p-2 font-mono text-xs">{JSON.stringify(approval.params ?? {}, null, 2)}</pre>
      <div className="flex gap-2">
        <Button size="sm" variant="solid" busy={busy === "approve"} disabled={busy !== null} onClick={() => void decide("approve")}>
          {t("common.approve")}
        </Button>
        <Button size="sm" variant="danger" busy={busy === "reject"} disabled={busy !== null} onClick={() => void decide("reject")}>
          {t("common.reject")}
        </Button>
      </div>
    </section>
  );
}

/* ---------- Right: approvals and execution ---------- */

function Side({ log, approvals, onClose }: { log: string; approvals: ToolApproval[]; onClose: () => void }) {
  const { t, tr } = useI18n();
  return (
    <aside aria-label={t("chat.panel")} className="flex min-h-0 flex-1 flex-col border-l border-border-soft bg-surface">
      <div className="flex h-11 shrink-0 items-center justify-between border-b border-border-soft px-3">
        <span className="text-[13px] font-extrabold">{t("chat.panel")}</span>
        <IconButton label={tr("Close panel", "Fechar painel")} onClick={onClose}>
          <X className="size-4" aria-hidden="true" />
        </IconButton>
      </div>
      <Tabs defaultValue="approvals" className="flex min-h-0 flex-1 flex-col">
        <TabsList className="px-2">
          <TabsTrigger value="approvals">{t("chat.tab_approvals")} {approvals.length ? <Badge tone="yellow">{approvals.length}</Badge> : null}</TabsTrigger>
          <TabsTrigger value="terminal">{t("chat.tab_execution")}</TabsTrigger>
        </TabsList>
        <TabsContent value="approvals" className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
          {approvals.length ? approvals.map((a) => <ApprovalCard key={`${a.source ?? "tool"}:${a.id}`} approval={a} onDecided={() => undefined} />) : <p className="text-[13px] text-subtle">{t("chat.no_approvals")}</p>}
        </TabsContent>
        <TabsContent value="terminal" className="min-h-0 flex-1 overflow-y-auto p-3">
          <Terminal title={t("chat.execution_title")} text={log} empty={t("chat.no_execution")} />
        </TabsContent>
      </Tabs>
    </aside>
  );
}

/** Model, provider and cost of the open conversation. */
function SessionModel({ id }: { id: string }) {
  const sessions = useQuery({ queryKey: SESSIONS_KEY, queryFn: chat.sessions, refetchInterval: 15_000, retry: false });
  const used = sessions.data?.find((s) => s.id === id)?.platform_model;
  if (!used) return null;
  return <ModelUsed providerId={used.provider_id} provider={used.provider_name} model={used.model} className="rounded-md bg-surface-2 px-2 py-1" />;
}

/** Where the AI's code runs in this conversation (ADR 0016). */
function PlacementChip({ value, onChange }: { value: CodePlacement; onChange: (value: CodePlacement) => void }) {
  const { t, tr } = useI18n();
  const mine = useQuery({ queryKey: ["code", "mine"], queryFn: code.mine, staleTime: 30_000, retry: false });
  const online = mine.data?.data.some((r) => r.online) ?? false;
  const allowed = mine.data?.local_allowed ?? true;
  const placementLabel = (option: CodePlacement) => {
    if (option === "auto") return tr("Automatic", "Automático");
    if (option === "local") return tr("My computer", "Meu computador");
    return "Cluster";
  };
  return (
    <DropdownMenu>
      <DropdownMenuTrigger className="inline-flex h-7 items-center gap-1.5 rounded-md border border-border-soft bg-surface-2 px-2 text-xs font-semibold text-muted hover:bg-hover">
        <TerminalSquare className="size-3.5" aria-hidden="true" />
        {t("chat.code_prefix", { place: placementLabel(value) })}
        <ChevronDown className="size-3" aria-hidden="true" />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" side="top" className="w-60">
        <DropdownMenuLabel>{t("chat.code_where")}</DropdownMenuLabel>
        {(["auto", "cluster", "local"] as const).map((option) => (
          <DropdownMenuItem key={option} disabled={option === "local" && !allowed} onSelect={() => onChange(option)}>
            {value === option ? <Check className="size-3.5" aria-hidden="true" /> : <span className="size-3.5" />}
            {placementLabel(option)}
            {option === "local" && allowed && (
              <span className="ml-auto">
                <StatusDot tone={online ? "green" : "gray"} label={online ? "online" : "offline"} showLabel />
              </span>
            )}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** Shortcut to the user's active skills in this Chat (ADR 0018). */
function SkillsChip() {
  const { t } = useI18n();
  const mine = useQuery({
    queryKey: ["knowledge", "skills", "summary"],
    queryFn: ({ signal }) => knowledge.mySkills({ limit: 1 }, signal),
    staleTime: 30_000,
    retry: false,
  });
  const count = mine.data?.active_count;
  const label =
    count == null
      ? t("chat.skills_chip_fallback")
      : count === 0
        ? t("chat.skills_chip_zero")
        : count === 1
          ? t("chat.skills_chip_one")
          : t("chat.skills_chip_many", { count });
  return (
    <Link
      to="/skills"
      className="inline-flex h-7 items-center gap-1.5 rounded-md border border-border-soft bg-surface-2 px-2 text-xs font-semibold text-muted hover:bg-hover hover:text-fg"
      title={t("chat.skills_chip_title")}
    >
      <WandSparkles className="size-3.5" aria-hidden="true" />
      {label}
    </Link>
  );
}

/* ---------- Page ---------- */

export function ChatPage() {
  const { t, tr } = useI18n();
  const { id = null } = useParams();
  useTitle(t("chat.title"));
  const navigate = useNavigate();
  const toast = useToast();
  const { me } = useSession();
  const state = useChat(id);
  const approvals = useQuery({ queryKey: ["chat", "approvals", me.subject], queryFn: () => chat.approvals(me.subject), refetchInterval: 15_000, retry: false });
  const sessions = useQuery({ queryKey: SESSIONS_KEY, queryFn: chat.sessions, retry: false });
  const [text, setText] = useState("");
  const [modelChoice, setModelChoice] = useState<ModelChoice | null>(null);
  const [placement, setPlacement] = useState<CodePlacement>("auto");
  const placementRef = useRef<CodePlacement>("auto");
  placementRef.current = placement;
  // The choice goes with each prompt (resolved per turn); a ref feeds the deferred first prompt.
  const choiceRef = useRef<ModelChoice | null>(null);
  choiceRef.current = modelChoice;
  // Opening a conversation: the picker starts on the model of its last turn.
  const current = sessions.data?.find((s) => s.id === id);
  const sessionModel = current?.platform_model;
  const seeded = useRef<string | null>(null);
  // A conversation started here keeps what the person picked before it existed.
  const createdHere = useRef<string | null>(null);
  useEffect(() => {
    if (!id || seeded.current === id || !current) return;
    seeded.current = id;
    if (createdHere.current === id) return;
    if (sessionModel) setModelChoice({ provider_id: sessionModel.provider_id, model: sessionModel.model });
    setPlacement(current.code_placement ?? "auto");
  }, [id, current, sessionModel]);
  const [creating, setCreating] = useState(false);
  // The side panel starts closed and opens by itself when a change waits for approval.
  const [panel, setPanel] = useState(false);
  const waiting = approvals.data ?? [];
  // In the thread, only the changes this conversation asked for; the panel lists all of the person's.
  const conversationSteps = [...state.items.flatMap((item) => (item.kind === "step" ? [item.step] : [])), ...state.steps];
  const askedTools = new Set(
    conversationSteps
      .filter((step) => !/^c\d+__/.test(step.name))
      .map((step) => step.approvalId)
      .filter((stepId): stepId is number => typeof stepId === "number"),
  );
  const askedConnectors = new Set(
    conversationSteps
      .filter((step) => /^c\d+__/.test(step.name))
      .map((step) => step.approvalId)
      .filter((stepId): stepId is number => typeof stepId === "number"),
  );
  const mine = waiting.filter((approval) =>
    approval.source === "connector" ? askedConnectors.has(approval.id) : askedTools.has(approval.id),
  );
  const opened = useRef(false);
  useEffect(() => {
    if (opened.current || !mine.length) return;
    opened.current = true;
    setPanel(true);
  }, [mine.length]);
  const pending = useRef<string | null>(null);
  const threadEnd = useRef<HTMLDivElement>(null);
  const running = state.status === "running";

  // Keep the newest text in view while it streams.
  // biome-ignore lint/correctness/useExhaustiveDependencies: scroll when the thread grows.
  useEffect(() => {
    threadEnd.current?.scrollIntoView({ block: "end" });
  }, [state.items.length, state.partial, state.steps.length]);

  // A prompt typed before the conversation existed goes out once its page is open.
  useEffect(() => {
    if (!id || !pending.current) return;
    const first = pending.current;
    pending.current = null;
    state.send(first, id, choiceRef.current, placementRef.current).catch((error) => {
      // The first message must not vanish: back to the field, with the reason.
      setText((current) => current || first);
      toast.error(messageOf(error));
    });
  }, [id, state.send, toast]);

  const create = async () => {
    setCreating(true);
    try {
      const session = await chat.create();
      createdHere.current = session.id;
      void queryClient.invalidateQueries({ queryKey: SESSIONS_KEY });
      navigate(`/chat/${encodeURIComponent(session.id)}`);
      return session.id;
    } catch (error) {
      toast.error(messageOf(error));
      return null;
    } finally {
      setCreating(false);
    }
  };

  const submit = async (event?: FormEvent) => {
    event?.preventDefault();
    const message = text.trim();
    if (!message || running) return;
    setText("");
    if (!id) {
      pending.current = message;
      if (!(await create())) {
        pending.current = null;
        setText(message);
      }
      return;
    }
    try {
      await state.send(message, id, modelChoice, placement);
    } catch {
      setText(message);
    }
  };

  const interrupt = async () => {
    if (!id) return;
    try {
      await chat.interrupt(id);
    } catch (error) {
      toast.error(messageOf(error));
    }
  };

  const onKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void submit();
    } else if (event.key === "Escape" && running) {
      event.preventDefault();
      void interrupt();
    }
  };

  // Persisted steps come in the transcript order; live ones render after the message they followed.
  const items = useMemo(() => {
    const out: Array<{ key: string; message?: TranscriptMessage; step?: ToolStep }> = [];
    let seen = 0;
    const liveAt = (count: number) => {
      for (const step of state.steps) if (step.anchor === count) out.push({ key: step.key, step });
    };
    state.items.forEach((item, index) => {
      if (item.kind === "step") out.push({ key: item.step.key, step: item.step });
      else {
        out.push({ key: `m${index}`, message: item.message });
        liveAt(++seen);
      }
    });
    for (const step of state.steps) if (step.anchor === undefined || step.anchor > seen || step.anchor === 0) out.push({ key: step.key, step });
    return out;
  }, [state.items, state.steps]);

  const statusLine = running
    ? (() => {
        const live = [...state.steps].reverse().find((s) => s.status === "running");
        return live ? t("chat.querying", { label: stepLabel(live) }) : t("chat.thinking");
      })()
    : state.status === "error"
      ? t("chat.error_incomplete")
      : null;

  // Decisions taken while the AI answers wait for its turn to end: the next turn gets their results.
  const decided = useRef<string[]>([]);
  const followUp = (approval: ToolApproval, decision: "approve" | "reject") => {
    if (!id) return;
    const text = `${decision === "approve" ? tr("Approved", "Aprovei") : tr("Rejected", "Recusei")}: ${approval.label} (${approval.connector}).`;
    if (running) {
      decided.current.push(text);
      return;
    }
    state.send(text, id, modelChoice, placement).catch(() => undefined);
  };
  useEffect(() => {
    if (running || !id || !decided.current.length) return;
    const text = decided.current.join("\n");
    decided.current = [];
    state.send(text, id, modelChoice, placement).catch(() => undefined);
  }, [running, id, modelChoice, placement, state]);

  return (
    <div className="flex h-dvh min-h-0 flex-col">
      <PageHeader
        title={t("chat.title")}
        actions={
          <IconButton label={panel ? t("chat.panel_hide") : t("chat.panel_show")} onClick={() => setPanel(!panel)} aria-pressed={panel}>
            <PanelRight className="size-4" aria-hidden="true" />
          </IconButton>
        }
      />
      <div className={cn("grid min-h-0 flex-1 grid-cols-1 md:grid-cols-[272px_minmax(0,1fr)]", panel && "xl:grid-cols-[272px_minmax(0,1fr)_400px]")}>
        <div className="hidden min-h-0 md:flex md:flex-col">
          <SessionList activeId={id} onNew={() => void create()} creating={creating} />
        </div>
        <section aria-label={t("chat.conversation")} className="flex min-h-0 flex-col">
          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-5 md:px-8">
            <div className="mx-auto w-full max-w-[820px] space-y-4">
              {mine.map((approval) => (
                <ApprovalCard key={`${approval.source ?? "tool"}:${approval.id}`} approval={approval} onDecided={(decision) => followUp(approval, decision)} />
              ))}
              {!id && <EmptyState icon={<MessagesSquare className="size-5" />} title={t("chat.empty_title")} message={t("chat.empty_msg")} />}
              {state.error ? <ErrorBox error={state.error} onRetry={() => void state.refreshContext()} /> : null}
              {items.map((item) => (item.message ? <Message key={item.key} message={item.message} /> : item.step ? <StepRow key={item.key} step={item.step} log={state.log} /> : null))}
              {state.partial && <Message message={{ role: "assistant", text: state.partial }} />}
              {running && !state.partial && (
                <p className="flex items-center gap-2 pl-11 text-[13px] text-muted">
                  <RunningDots /> {statusLine}
                </p>
              )}
              <div ref={threadEnd} />
            </div>
          </div>
          <form onSubmit={(e) => void submit(e)} className="shrink-0 border-t border-border-soft bg-bg px-4 py-3 md:px-8">
            <div className="mx-auto w-full max-w-[820px] rounded-xl border border-border bg-surface focus-within:border-primary">
              <label htmlFor="chat-input" className="sr-only">
                {t("chat.message_label")}
              </label>
              <textarea
                id="chat-input"
                rows={3}
                maxLength={8000}
                value={text}
                onChange={(e) => setText(e.target.value)}
                onKeyDown={onKey}
                placeholder={t("chat.placeholder")}
                className="block w-full resize-none bg-transparent px-3.5 pt-3 text-sm outline-none placeholder:text-subtle"
              />
              <div className="flex flex-wrap items-center gap-2 px-2.5 pb-2.5">
                <ModelPicker compact area="soc" value={modelChoice} onChange={setModelChoice} label={t("chat.model_label")} defaultLabel={t("chat.model_default")} />
                <PlacementChip value={placement} onChange={setPlacement} />
                <SkillsChip />
                {id && <SessionModel id={id} />}
                <span className="hidden items-center gap-1 text-xs text-subtle sm:flex">
                  <Kbd>Enter</Kbd> {t("chat.key_send")} · <Kbd>Shift</Kbd>+<Kbd>Enter</Kbd> {t("chat.key_newline")}{running ? " · " : ""}
                  {running && (
                    <>
                      <Kbd>Esc</Kbd> {t("chat.key_stop")}
                    </>
                  )}
                </span>
                <span className="ml-auto flex items-center gap-2">
                  {state.connection === "reconnecting" && id && <span className="text-xs text-yellow-fg">{t("chat.reconnecting")}</span>}
                  {running && (
                    <Button size="sm" variant="danger-ghost" onClick={() => void interrupt()} icon={<Square className="size-3.5" aria-hidden="true" />}>
                      {t("common.stop")}
                    </Button>
                  )}
                  <Button type="submit" size="sm" variant="solid" disabled={!text.trim() || running} busy={creating} icon={<Send className="size-3.5" aria-hidden="true" />}>
                    {t("common.send")}
                  </Button>
                </span>
              </div>
            </div>
            {statusLine && <p className="mx-auto mt-1.5 w-full max-w-[820px] text-xs text-subtle">{statusLine}</p>}
            {state.error && !id ? <InlineError error={state.error} /> : null}
          </form>
        </section>
        {panel && (
          <div className="hidden min-h-0 xl:flex xl:flex-col">
            <Side log={state.log} approvals={waiting} onClose={() => setPanel(false)} />
          </div>
        )}
      </div>
    </div>
  );
}
