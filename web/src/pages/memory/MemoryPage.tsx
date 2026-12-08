// Memory (docs/memory.md): what people and earlier AI turns taught the platform, read at the start
// of every AI turn. Active memories, and the proposals that wait for a person's decision.
import { useInfiniteQuery } from "@tanstack/react-query";
import { Brain, Check, Pencil, Plus, Search, Trash2, X } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { type KnowledgeScope, knowledge, type MemoryCategory, type MemoryItem } from "../../api/knowledge";
import type { Id } from "../../api/types";
import { ChipSelect } from "../../components/ChipSelect";
import { EmptyState } from "../../components/EmptyState";
import { InfoTip } from "../../components/InfoTip";
import { PageHeader } from "../../components/PageHeader";
import { ErrorBox, InlineError, LoadingRows } from "../../components/QueryState";
import { RelativeTime } from "../../components/RelativeTime";
import { Badge } from "../../components/ui/badge";
import { Button, IconButton } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Select, Textarea } from "../../components/ui/field";
import { Tabs, TabsList, TabsTrigger } from "../../components/ui/tabs";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { isMissing } from "../../lib/errors";
import { queryClient } from "../../lib/queries";
import { useTitle } from "../../lib/useTitle";
import { LibraryUnavailable, scopeHelp, scopeLabel } from "../library/shared";
import { categoryLabel, memoryKeys, useMemoryProposals } from "./shared";

const MAX_CHARS = 600;
const CATEGORIES: MemoryCategory[] = ["fact", "decision", "lesson", "preference"];
const refresh = () => void queryClient.invalidateQueries({ queryKey: ["knowledge"] });

function ScopeLabel({ memory }: { memory: MemoryItem }) {
  const { teamById, productById } = useSession();
  if (memory.product_id) return <Badge tone="violet">{productById(memory.product_id)?.name ?? scopeLabel("team")}</Badge>;
  if (memory.scope === "team") return <Badge tone="blue">{teamById(memory.team_id)?.name ?? scopeLabel("team")}</Badge>;
  return <Badge tone={memory.scope === "personal" ? "gray" : "green"}>{scopeLabel(memory.scope)}</Badge>;
}

/** Where a memory came from: the item turn (a link), the Chat, or the person who wrote it. */
function SourceLink({ memory }: { memory: MemoryItem }) {
  const { nameOf } = useSession();
  const source = memory.sources[memory.sources.length - 1];
  if (source?.kind === "run" && source.ref)
    return (
      <Link to={`/itens/${encodeURIComponent(source.ref)}`} className="font-mono text-xs font-bold text-primary-fg hover:underline">
        {source.ref}
      </Link>
    );
  if (source?.kind === "chat") return <span className="text-xs text-muted">Chat</span>;
  return <span className="text-xs text-muted">{memory.owner_person?.display_name ?? nameOf(memory.owner)}</span>;
}

/* ---------- Dialogs ---------- */

function MemoryDialog({ memory, onClose }: { memory?: MemoryItem; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const { myTeams, products } = useSession();
  const [text, setText] = useState(memory?.text ?? "");
  const [category, setCategory] = useState<MemoryCategory>(memory?.category ?? "fact");
  const [scope, setScope] = useState<KnowledgeScope>("personal");
  const [teamId, setTeamId] = useState(myTeams.length === 1 ? String(myTeams[0]?.id) : "");
  const [productId, setProductId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [touched, setTouched] = useState(false);
  const teamProducts = products.filter((p) => String(p.team_id) === teamId);
  const tooLong = text.length > MAX_CHARS;

  const submit = async () => {
    setTouched(true);
    if (!text.trim() || tooLong || (!memory && scope === "team" && !teamId)) return;
    setBusy(true);
    setError(null);
    try {
      if (memory) {
        const saved = await knowledge.editMemory(memory.id, text.trim());
        toast.success(saved.status === "active" && saved.scope === "personal" ? tr("Memory updated.", "Memória atualizada.") : tr("Change sent for review.", "Mudança enviada para revisão."));
      } else {
        const team = myTeams.find((item) => String(item.id) === teamId);
        const saved = await knowledge.remember({
          text: text.trim(),
          category,
          scope,
          ...(scope === "team" && team ? { team_id: team.id } : {}),
          ...(scope === "team" && productId ? { product_id: productId as Id } : {}),
        });
        toast.success(
          saved.duplicate
            ? tr("Already remembered; counted again.", "Já estava na memória; contou de novo.")
            : saved.status === "active"
              ? tr("Saved to memory.", "Salvo na memória.")
              : tr("Sent for review.", "Enviado para revisão."),
        );
      }
      refresh();
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      title={memory ? tr("Edit memory", "Editar memória") : tr("New memory", "Nova memória")}
      onClose={onClose}
      onSubmit={() => void submit()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field
          label={tr("What to remember", "O que lembrar")}
          hint={`${text.length}/${MAX_CHARS}`}
          error={touched && !text.trim() ? tr("Write the memory.", "Escreva a memória.") : tooLong ? tr("Keep it to one short paragraph.", "Use um parágrafo curto.") : null}
        >
          {(control) => (
            <Textarea
              {...control}
              rows={4}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={tr("e.g. The juice-shop frontend tests take about 11 minutes.", "ex.: Os testes do frontend do juice-shop levam cerca de 11 minutos.")}
            />
          )}
        </Field>
        {!memory && (
          <>
            <Field label={tr("Kind", "Tipo")}>
              {(control) => (
                <Select {...control} value={category} onChange={(e) => setCategory(e.target.value as MemoryCategory)}>
                  {CATEGORIES.map((c) => (
                    <option key={c} value={c}>
                      {categoryLabel(c, tr)}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <fieldset className="space-y-2">
              <legend className="mb-1 text-[13px] font-bold">{tr("Who it is for", "Para quem")}</legend>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                {(["personal", "team", "organization"] as KnowledgeScope[]).map((option) => (
                  <label key={option} className={cn("cursor-pointer rounded-lg border p-2.5 text-[13px]", scope === option ? "border-primary bg-primary-soft" : "border-border-soft hover:bg-hover")}>
                    <span className="flex items-center gap-2 font-bold">
                      <input type="radio" name="memory-scope" value={option} checked={scope === option} onChange={() => setScope(option)} className="accent-primary" />
                      {scopeLabel(option)}
                    </span>
                    <span className="mt-1 block text-xs text-muted">{scopeHelp(option)}</span>
                  </label>
                ))}
              </div>
              {scope === "team" && (
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <Field label={t("scope.team_single")} error={touched && !teamId ? tr("Choose a team.", "Escolha o time.") : null}>
                    {(control) => (
                      <Select
                        {...control}
                        value={teamId}
                        onChange={(e) => {
                          setTeamId(e.target.value);
                          setProductId("");
                        }}
                      >
                        <option value="">{tr("Choose…", "Escolha…")}</option>
                        {myTeams.map((team) => (
                          <option key={String(team.id)} value={String(team.id)}>
                            {team.name}
                          </option>
                        ))}
                      </Select>
                    )}
                  </Field>
                  <Field label={tr("Product", "Produto")} optional>
                    {(control) => (
                      <Select {...control} value={productId} onChange={(e) => setProductId(e.target.value)} disabled={!teamProducts.length}>
                        <option value="">{tr("Whole team", "Time todo")}</option>
                        {teamProducts.map((product) => (
                          <option key={String(product.id)} value={String(product.id)}>
                            {product.name}
                          </option>
                        ))}
                      </Select>
                    )}
                  </Field>
                </div>
              )}
            </fieldset>
          </>
        )}
        {Boolean(error) && <InlineError error={error} />}
      </div>
    </Dialog>
  );
}

function ForgetDialog({ memory, onClose }: { memory: MemoryItem; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const forget = async () => {
    setBusy(true);
    try {
      await knowledge.forgetMemory(memory.id);
      refresh();
      toast.success(tr("Memory forgotten.", "Memória esquecida."));
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      title={tr("Forget this memory?", "Esquecer esta memória?")}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button variant="danger" busy={busy} onClick={() => void forget()}>
            {tr("Forget", "Esquecer")}
          </Button>
        </>
      }
    >
      <p className="text-[13px]">{memory.text}</p>
      <p className="mt-2 text-xs text-muted">{tr("AI turns stop reading it. Its history stays.", "Os turnos da IA deixam de ler. O histórico fica.")}</p>
      {Boolean(error) && <InlineError error={error} />}
    </Dialog>
  );
}

/* ---------- Lists ---------- */

function ActiveList({ scope, productId, q, onEdit, onForget }: { scope: KnowledgeScope | null; productId: string | null; q: string; onEdit: (m: MemoryItem) => void; onForget: (m: MemoryItem) => void }) {
  const { t, tr } = useI18n();
  const filters = { status: "active" as const, scope: scope ?? undefined, product_id: productId ?? undefined, q: q || undefined };
  const memories = useInfiniteQuery({
    queryKey: [...memoryKeys.list(filters), "pages"],
    queryFn: ({ signal, pageParam }) => knowledge.memories({ ...filters, offset: pageParam }, signal),
    initialPageParam: 0,
    getNextPageParam: (last) => last.next_offset ?? undefined,
    retry: false,
  });
  const list = memories.data?.pages.flatMap((page) => page.data);
  const total = memories.data?.pages[0]?.total ?? 0;
  if (list === undefined) {
    if (isMissing(memories.error)) return <LibraryUnavailable />;
    return <div className="px-6 py-4">{memories.error ? <ErrorBox error={memories.error} onRetry={() => void memories.refetch()} /> : <LoadingRows />}</div>;
  }
  if (!list.length)
    return (
      <EmptyState
        icon={<Brain className="size-5 text-primary-fg" />}
        title={scope || productId || q ? tr("Nothing matches these filters", "Nada com esses filtros") : tr("No memories yet", "Nenhuma memória ainda")}
        message={tr('Ask the Chat to "remember…" or use "New memory".', "Peça ao Chat para “lembrar…” ou use “Nova memória”.")}
      />
    );
  return (
    <ul className="mx-4 my-4 overflow-hidden rounded-card bg-surface shadow-card md:mx-6" aria-label={tr("Memories", "Memórias")}>
      {list.map((memory) => (
        <li key={String(memory.id)} className="flex items-start gap-3 border-b border-border-soft/70 px-4 py-3 md:px-6">
          <span className="min-w-0 flex-1">
            <span className="block text-[13px]">{memory.text}</span>
            <span className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted">
              <Badge tone="outline">{categoryLabel(memory.category, tr)}</Badge>
              <ScopeLabel memory={memory} />
              {memory.seen > 1 && <span title={tr("Times it came back", "Vezes que voltou")}>×{memory.seen}</span>}
              {memory.origin === "learned" && <span>{tr("learned from", "aprendida em")}</span>}
              <SourceLink memory={memory} />
              {memory.last_used_at && (
                <span>
                  · {tr("used", "usada")} <RelativeTime value={memory.last_used_at} />
                </span>
              )}
            </span>
          </span>
          {memory.allowed_actions.includes("edit") && (
            <IconButton label={tr("Edit", "Editar")} onClick={() => onEdit(memory)}>
              <Pencil className="size-3.5" aria-hidden="true" />
            </IconButton>
          )}
          {memory.allowed_actions.includes("forget") && (
            <IconButton label={tr("Forget", "Esquecer")} tone="danger" onClick={() => onForget(memory)}>
              <Trash2 className="size-3.5" aria-hidden="true" />
            </IconButton>
          )}
        </li>
      ))}
      {memories.hasNextPage && (
        <li className="px-4 py-2 md:px-6">
          <Button size="sm" busy={memories.isFetchingNextPage} onClick={() => void memories.fetchNextPage()}>
            {t("common.show_more", { count: total - list.length })}
          </Button>
        </li>
      )}
    </ul>
  );
}

function ProposalList() {
  const { tr } = useI18n();
  const toast = useToast();
  const proposals = useMemoryProposals();
  const [busy, setBusy] = useState<string | null>(null);
  const decide = async (memory: MemoryItem, approve: boolean) => {
    if (memory.review_id === undefined) return;
    setBusy(String(memory.review_id));
    try {
      await knowledge.decide(memory.review_id, approve);
      refresh();
      toast.success(approve ? tr("Memory approved.", "Memória aprovada.") : tr("Proposal rejected.", "Proposta recusada."));
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };
  if (proposals.data === undefined) {
    if (isMissing(proposals.error)) return <LibraryUnavailable />;
    return <div className="px-6 py-4">{proposals.error ? <ErrorBox error={proposals.error} /> : <LoadingRows rows={4} />}</div>;
  }
  if (!proposals.data.data.length)
    return <EmptyState icon={<Brain className="size-5" />} title={tr("No proposals", "Nenhuma proposta")} message={tr("What the AI learns after a turn waits here for a person.", "O que a IA aprende depois de um turno espera aqui por uma pessoa.")} />;
  return (
    <ul className="mx-4 my-4 overflow-hidden rounded-card bg-surface shadow-card md:mx-6" aria-label={tr("Proposals", "Propostas")}>
      {proposals.data.data.map((memory) => {
        const source = memory.sources[memory.sources.length - 1];
        return (
          <li key={String(memory.review_id)} className="flex items-start gap-3 border-b border-border-soft/70 px-4 py-3 md:px-6">
            <span className="min-w-0 flex-1">
              {memory.replaces && <span className="block text-xs text-muted line-through">{memory.replaces}</span>}
              <span className="block text-[13px]">{memory.text}</span>
              <span className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted">
                <Badge tone="outline">{categoryLabel(memory.category, tr)}</Badge>
                <ScopeLabel memory={memory} />
                {memory.origin === "learned" ? (
                  <>
                    <span>{tr("AI, after", "IA, depois de")}</span>
                    <SourceLink memory={memory} />
                  </>
                ) : (
                  <span>{memory.proposed_by_person?.display_name ?? memory.proposed_by}</span>
                )}
                {source?.why && <span className="italic">· {source.why}</span>}
              </span>
            </span>
            {memory.can_decide ? (
              <span className="flex shrink-0 gap-1.5">
                <Button size="sm" variant="ghost" icon={<X className="size-3.5" />} busy={busy === String(memory.review_id)} onClick={() => void decide(memory, false)}>
                  {tr("Reject", "Recusar")}
                </Button>
                <Button size="sm" variant="primary" icon={<Check className="size-3.5" />} busy={busy === String(memory.review_id)} onClick={() => void decide(memory, true)}>
                  {tr("Approve", "Aprovar")}
                </Button>
              </span>
            ) : (
              <Badge tone="yellow">{tr("awaiting review", "aguarda revisão")}</Badge>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/* ---------- Page ---------- */

export function MemoryPage() {
  const { t, tr } = useI18n();
  useTitle(t("nav.memory"));
  const { myTeams, products } = useSession();
  const [params, setParams] = useSearchParams();
  const tab = params.get("aba") === "propostas" ? "propostas" : "ativas";
  const scope = params.get("escopo") as KnowledgeScope | null;
  const productId = params.get("produto");
  const q = params.get("q") ?? "";
  const [dialog, setDialog] = useState<{ memory?: MemoryItem } | null>(null);
  const [forgetting, setForgetting] = useState<MemoryItem | null>(null);
  const proposals = useMemoryProposals();
  const waiting = proposals.data?.data.filter((m) => m.can_decide).length ?? 0;
  const myProducts = products.filter((p) => myTeams.some((team) => String(team.id) === String(p.team_id)));

  const set = (name: string, value: string | null) =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (value === null || value === "") next.delete(name);
        else next.set(name, value);
        return next;
      },
      { replace: name === "q" },
    );
  const scopeChip = (value: KnowledgeScope) => (
    <button
      type="button"
      aria-pressed={scope === value}
      onClick={() => set("escopo", scope === value ? null : value)}
      className={cn("inline-flex h-7 items-center rounded-md border px-2 text-[13px] font-semibold", scope === value ? "border-primary/40 bg-primary-soft text-primary-fg" : "border-border-soft bg-surface text-muted hover:bg-hover")}
    >
      {scopeLabel(value)}
    </button>
  );

  return (
    <>
      <PageHeader
        title={
          <span className="inline-flex items-center gap-1.5">
            {t("nav.memory")}
            <InfoTip label={tr("About memory", "Sobre a memória")}>
              {tr(
                "Every AI turn starts with the memories in its reach: yours, your team's and product's, and the organization's. Shared ones count after a review; what the AI learns after a turn waits in Proposals.",
                "Todo turno da IA começa com as memórias ao seu alcance: as suas, as do time e do produto, e as da organização. As compartilhadas valem depois de revisadas; o que a IA aprende depois de um turno espera em Propostas.",
              )}
            </InfoTip>
          </span>
        }
        actions={
          <Button variant="primary" icon={<Plus className="size-4" />} onClick={() => setDialog({})}>
            {tr("New memory", "Nova memória")}
          </Button>
        }
      />
      <div className="border-b border-border-soft px-4 md:px-6">
        <Tabs value={tab} onValueChange={(value) => set("aba", value === "ativas" ? null : value)}>
          <TabsList className="border-b-0">
            <TabsTrigger value="ativas">{tr("Active", "Ativas")}</TabsTrigger>
            <TabsTrigger value="propostas">
              {tr("Proposals", "Propostas")} {waiting > 0 && <Badge tone="yellow">{waiting}</Badge>}
            </TabsTrigger>
          </TabsList>
        </Tabs>
      </div>
      {tab === "ativas" ? (
        <>
          <div className="flex flex-wrap items-center gap-1.5 border-b border-border-soft px-4 py-2 md:px-6">
            <label className="relative flex items-center">
              <Search className="pointer-events-none absolute left-2 size-3.5 text-subtle" aria-hidden="true" />
              <span className="sr-only">{tr("Search memories", "Buscar memórias")}</span>
              <input
                data-page-search-target="true"
                value={q}
                onChange={(e) => set("q", e.target.value)}
                placeholder={tr("Search…", "Buscar…")}
                className="h-7 w-60 rounded-md border border-border-soft bg-surface-2 pr-2 pl-7 text-[13px] outline-none focus:border-primary"
              />
            </label>
            <span className="mx-1 h-5 w-px bg-border-soft" aria-hidden="true" />
            {scopeChip("personal")}
            {scopeChip("team")}
            {scopeChip("organization")}
            {myProducts.length > 0 && (
              <ChipSelect label={tr("Product", "Produto")} removable value={productId} options={myProducts.map((p) => ({ value: String(p.id), label: p.name }))} onChange={(v) => set("produto", v)} />
            )}
          </div>
          <ActiveList scope={scope} productId={productId} q={q} onEdit={(memory) => setDialog({ memory })} onForget={setForgetting} />
        </>
      ) : (
        <ProposalList />
      )}
      {dialog && <MemoryDialog memory={dialog.memory} onClose={() => setDialog(null)} />}
      {forgetting && <ForgetDialog memory={forgetting} onClose={() => setForgetting(null)} />}
    </>
  );
}
