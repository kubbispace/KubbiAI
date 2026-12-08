import { useQuery } from "@tanstack/react-query";
import { Boxes, CornerDownLeft, Plus, Sparkles } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import type { Id } from "../../api/types";
import { type ItemRef, type ItemType, type WorkItem, work } from "../../api/work";
import { InfoTip } from "../../components/InfoTip";
import { ProductDialog } from "../../components/ProductDialog";
import { InlineError, LoadingRows } from "../../components/QueryState";
import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Input, Select, Textarea } from "../../components/ui/field";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { invalidateCards } from "../../lib/queries";
import { FieldEditor, PersonPicker, PriorityPicker, TypeIcon } from "./fields";
import { ItemPicker } from "./ItemPicker";
import { indexSchema, isEmptyValue, type SchemaIndex, useWorkSchema } from "./model";
import { invalidateWork } from "./save";

/** Types that can be created under `parent` (one level below), or top-level types when there is none. */
export function creatableTypes(index: SchemaIndex, parent?: { type?: string } | null): ItemType[] {
  // Only the types the space uses: a developer space has no incidents, a SOC space no stories.
  const space = index.schema.space_types;
  const types = (index.schema.types ?? []).filter((t) => !t.archived && (!space || space.includes(t.key)));
  if (!parent) return types.filter((t) => t.level >= 0);
  const parentLevel = index.type(parent.type)?.level ?? 0;
  const below = types.filter((t) => t.level === parentLevel - 1);
  return below.length ? below : types.filter((t) => t.level < parentLevel);
}

/** One-line creation: type + title (+ parent), Enter creates. */
export function QuickCreate({ teamId, index, parent, onCreated, className }: { teamId: Id; index: SchemaIndex; parent?: ItemRef | null; onCreated?: (item: WorkItem) => void; className?: string }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const types = creatableTypes(index, parent);
  const [typeId, setTypeId] = useState(types.find((tItem) => tItem.key === "story" || tItem.key === "subtask")?.key ?? types[0]?.key ?? "");
  const [title, setTitle] = useState("");
  const [chosenParent, setChosenParent] = useState<ItemRef | null>(null);
  const [busy, setBusy] = useState(false);
  const effectiveParent = parent ?? chosenParent;
  const submit = async () => {
    if (!title.trim() || !typeId) return;
    setBusy(true);
    try {
      const created = await work.create({ team_id: teamId, type: typeId, title: title.trim(), ...(effectiveParent ? { parent_key: effectiveParent.key } : {}) });
      setTitle("");
      invalidateWork();
      toast.success(tr(`${created.key} created.`, `${created.key} criado.`));
      onCreated?.(created);
    } catch (error) {
      const msg = error instanceof Error ? error.message : String(error);
      toast.error(tr(`Could not create: ${msg}`, `Não foi possível criar: ${msg}`));
    } finally {
      setBusy(false);
    }
  };
  return (
    <form
      className={cn("flex items-center gap-2", className)}
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <Plus className="size-4 shrink-0 text-subtle" aria-hidden="true" />
      <TypeIcon type={index.type(typeId)} />
      <Select aria-label={tr("New item type", "Tipo do novo item")} value={typeId} onChange={(e) => setTypeId(e.target.value)} className="h-7 w-32 text-[13px]">
        {types.map((tItem) => (
          <option key={tItem.key} value={tItem.key}>
            {tItem.name}
          </option>
        ))}
      </Select>
      <input
        value={title}
        onChange={(e) => setTitle(e.target.value)}
        placeholder={parent ? tr("Child item title…", "Título do item filho…") : tr("What needs to be done?", "O que precisa ser feito?")}
        aria-label={tr("New item title", "Título do novo item")}
        maxLength={255}
        className="h-7 min-w-0 flex-1 rounded-md border border-transparent bg-transparent px-2 text-[13px] hover:border-border-soft focus:border-primary focus:bg-surface focus:outline-none"
      />
      {!parent && (
        <ItemPicker
          label={tr("Parent", "Pai")}
          index={index}
          teamId={teamId}
          value={chosenParent}
          onChange={setChosenParent}
          accept={(item) => (index.type(item.type)?.level ?? 0) > (index.type(typeId)?.level ?? 0)}
          trigger={
            chosenParent ? (
              <span className="font-mono text-xs text-muted">
                {tr("parent", "pai")} {chosenParent.key}
              </span>
            ) : (
              <span className="text-xs text-subtle">+ {tr("parent", "pai")}</span>
            )
          }
        />
      )}
      <Button type="submit" size="sm" variant="ghost" busy={busy} disabled={!title.trim()} aria-label={t("nav.create_item")}>
        <CornerDownLeft className="size-3.5" aria-hidden="true" />
      </Button>
    </form>
  );
}

const SPACE_KEY = "kubbiai.espaco";

/** The space this browser used last (Work remembers it on each visit). */
export function rememberedSpace(): string | null {
  try {
    return window.localStorage.getItem(SPACE_KEY);
  } catch {
    return null;
  }
}

export function rememberSpace(teamId: Id) {
  try {
    window.localStorage.setItem(SPACE_KEY, String(teamId));
  } catch {
    // per-browser convenience only
  }
}

/**
 * "Create item", the one way to create work (key c, the top button, Ctrl+K): space, type, title and
 * the option "Send to AI pipeline". With the pipeline on, the product and repository the AI works
 * on; a space without a product offers "Register product" in a modal, without leaving the flow.
 */
export function CreateItemDialog({ teamId: initialTeam, parent, pipeline: pipelineDefault = false, onClose }: { teamId?: Id | null; parent?: ItemRef | null; pipeline?: boolean; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const navigate = useNavigate();
  const { myTeams, teams, products, canManageTeam, teamById } = useSession();
  const spaces = myTeams.length ? myTeams : teams;
  const [team, setTeam] = useState<string>(String(initialTeam ?? rememberedSpace() ?? spaces[0]?.id ?? ""));
  const teamId: Id = teamById(team)?.id ?? team;
  const schema = useWorkSchema(team ? teamId : undefined);
  const index = useMemo(() => (schema.data ? indexSchema(schema.data) : null), [schema.data]);
  const types = index ? creatableTypes(index, parent) : [];
  const [typeId, setTypeId] = useState("");
  const effectiveType = types.some((tItem) => tItem.key === typeId) ? typeId : (types.find((tItem) => tItem.key === "story")?.key ?? types[0]?.key ?? "");
  const [pipeline, setPipeline] = useState(pipelineDefault);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [assignee, setAssignee] = useState<string | null>(null);
  const [priority, setPriority] = useState<number | null>(3);
  const [chosenParent, setChosenParent] = useState<ItemRef | null>(parent ?? null);
  const [fields, setFields] = useState<Record<string, unknown>>({});
  const [productId, setProductId] = useState("");
  const [repo, setRepo] = useState("");
  const [addingProduct, setAddingProduct] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [touched, setTouched] = useState(false);
  const templates = useQuery({ queryKey: ["work", "templates", String(teamId)], queryFn: ({ signal }) => work.templates(teamId, signal), retry: false, enabled: Boolean(index) });
  const [templateId, setTemplateId] = useState("");
  const template = (templates.data ?? []).find((tItem) => String(tItem.id) === templateId);
  const type = index?.type(effectiveType);
  const required = index ? index.requiredFor(effectiveType) : [];
  const toPipeline = Boolean(type?.pipeline && pipeline);
  const teamProducts = products.filter((p) => String(p.team_id ?? "") === String(teamId));
  const product = teamProducts.find((p) => String(p.id) === productId) ?? (teamProducts.length === 1 ? teamProducts[0] : undefined);
  const repos = product?.repos ?? [];

  const fromTemplate = async () => {
    if (!template) return;
    setBusy(true);
    setError(null);
    try {
      const created = await work.instantiate(template.id, chosenParent ? { parent_key: chosenParent.key } : {});
      invalidateWork();
      rememberSpace(teamId);
      toast.success(tr(`${created.key} created from ${template.name}.`, `${created.key} criado a partir de ${template.name}.`));
      onClose();
      navigate(`/itens/${encodeURIComponent(created.key)}`);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };
  const missing = required.filter((f) => isEmptyValue(fields[f.key]));

  const submit = async () => {
    if (template) return fromTemplate();
    setTouched(true);
    if (!index || !title.trim() || !effectiveType || missing.length || (type?.level === -1 && !chosenParent)) return;
    setBusy(true);
    setError(null);
    try {
      const created = await work.create({
        team_id: teamId,
        type: effectiveType,
        title: title.trim(),
        ...(description.trim() ? { description_md: description.trim() } : {}),
        ...(chosenParent ? { parent_key: chosenParent.key } : {}),
        assignee,
        priority,
        ...(Object.keys(fields).length ? { fields } : {}),
        ...(toPipeline ? { pipeline: true, ...(product ? { product_id: product.id } : {}), ...(repo || repos.length === 1 ? { repo: repo || repos[0] } : {}) } : {}),
      });
      invalidateWork();
      invalidateCards();
      rememberSpace(teamId);
      toast.success(
        toPipeline
          ? tr(`${created.key} created. AI started refinement.`, `${created.key} criado. A IA começou o refinamento.`)
          : tr(`${created.key} created.`, `${created.key} criado.`),
      );
      onClose();
      navigate(`/itens/${encodeURIComponent(created.key)}`);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  const childCount = template?.children?.length ?? 0;

  return (
    <Dialog
      open
      size="lg"
      title={t("nav.create_item")}
      onClose={onClose}
      onSubmit={() => void submit()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="primary" size="md" busy={busy} disabled={!index}>
            {toPipeline ? tr("Create and send to pipeline", "Criar e enviar para a esteira") : t("common.create")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,12rem)_minmax(0,11rem)_minmax(0,1fr)]">
          <Field label={tr("Space", "Espaço")}>
            {(control) => (
              <Select {...control} value={team} onChange={(e) => { setTeam(e.target.value); setProductId(""); setRepo(""); setFields({}); }}>
                {spaces.map((tItem) => (
                  <option key={String(tItem.id)} value={String(tItem.id)}>
                    {tItem.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={tr("Type", "Tipo")}>
            {(control) => (
              <Select {...control} value={effectiveType} disabled={!index} onChange={(e) => setTypeId(e.target.value)}>
                {types.map((tItem) => (
                  <option key={tItem.key} value={tItem.key}>
                    {tItem.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={tr("Title", "Título")} error={touched && !title.trim() ? tr("Enter a title.", "Dê um título.") : null}>
            {(control) => <Input {...control} data-autofocus value={title} maxLength={255} onChange={(e) => setTitle(e.target.value)} placeholder={tr("What needs to be done?", "O que precisa ser feito?")} />}
          </Field>
        </div>
        {!index ? (
          schema.error ? <InlineError error={schema.error} /> : <LoadingRows rows={3} />
        ) : (
          <>
            <div className={cn("rounded-lg border px-3 py-2.5 text-[13px]", toPipeline ? "border-primary/40 bg-primary-soft/60" : "border-border-soft")}>
              <label className={cn("flex items-start gap-2.5", !type?.pipeline && "opacity-60")}>
                <input type="checkbox" checked={toPipeline} disabled={!type?.pipeline} onChange={(e) => setPipeline(e.target.checked)} className="mt-0.5 size-4 accent-primary" />
                <span>
                  <span className="flex items-center gap-1.5 font-bold">
                    <Sparkles className="size-3.5 text-primary-fg" aria-hidden="true" />
                    {tr("Send to AI pipeline", "Enviar para a esteira de IA")}
                  </span>
                  <span className="block text-muted">
                    {type?.pipeline
                      ? tr("AI writes the spec for the team to review, then executes.", "A IA escreve a spec para o time revisar e depois executa.")
                      : tr(`${type?.name ?? "This type"} does not go through the pipeline. Use Story or Bug.`, `${type?.name ?? "Este tipo"} não passa pela esteira. Use História ou Bug.`)}
                  </span>
                </span>
              </label>
              {toPipeline &&
                (teamProducts.length ? (
                  <div className="mt-2.5 grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <Field label={tr("Product", "Produto")}>
                      {(control) => (
                        <Select {...control} value={product ? String(product.id) : ""} onChange={(e) => { setProductId(e.target.value); setRepo(""); }}>
                          {teamProducts.length > 1 && <option value="">{tr("AI suggests", "A IA sugere")}</option>}
                          {teamProducts.map((p) => (
                            <option key={String(p.id)} value={String(p.id)}>
                              {p.name} ({p.key})
                            </option>
                          ))}
                        </Select>
                      )}
                    </Field>
                    <Field label={tr("Repository", "Repositório")} optional={repos.length !== 1}>
                      {(control) => (
                        <Select {...control} value={repo || (repos.length === 1 ? repos[0] : "")} disabled={!repos.length} onChange={(e) => setRepo(e.target.value)}>
                          {repos.length !== 1 && <option value="">{repos.length ? tr("AI chooses", "A IA escolhe") : tr("Product has no repository", "Produto sem repositório")}</option>}
                          {repos.map((r) => (
                            <option key={r} value={r}>
                              {r}
                            </option>
                          ))}
                        </Select>
                      )}
                    </Field>
                  </div>
                ) : (
                  <div className="mt-2.5 flex flex-wrap items-center gap-2 rounded-md bg-surface px-3 py-2">
                    <span className="min-w-0 flex-1 text-muted">
                      {tr("This space has no product yet.", "Este espaço ainda não tem produto.")}{" "}
                      <InfoTip label={tr("About products", "Sobre produtos")}>{tr("A product lists the GitHub repositories where AI works.", "O produto lista os repositórios do GitHub onde a IA trabalha.")}</InfoTip>
                    </span>
                    {canManageTeam(teamId) ? (
                      <Button size="sm" icon={<Boxes className="size-3.5" aria-hidden="true" />} onClick={() => setAddingProduct(true)}>
                        {tr("Register product", "Cadastrar produto")}
                      </Button>
                    ) : (
                      <span className="text-xs text-subtle">{tr("Ask your team's tech lead to register one.", "Peça ao tech lead do time para cadastrar.")}</span>
                    )}
                  </div>
                ))}
            </div>
            {(templates.data ?? []).length > 0 && (
              <Field
                label={tr("Template", "Modelo")}
                optional
                hint={
                  template
                    ? tr(
                        `Creates “${template.title}”${childCount ? ` with ${childCount} ${childCount === 1 ? "subtask" : "subtasks"}` : ""}; the rest of the form is ignored.`,
                        `Cria “${template.title}”${childCount ? ` com ${childCount} ${childCount === 1 ? "subtarefa" : "subtarefas"}` : ""}; o resto do formulário é ignorado.`,
                      )
                    : tr("Creates the item with preset subtasks.", "Cria o item com subtarefas prontas.")
                }
              >
                {(control) => (
                  <Select {...control} value={templateId} onChange={(e) => setTemplateId(e.target.value)}>
                    <option value="">{tr("No template", "Sem modelo")}</option>
                    {(templates.data ?? []).map((tItem) => (
                      <option key={String(tItem.id)} value={String(tItem.id)}>
                        {tItem.name}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
            )}
            <div className="grid grid-cols-1 gap-x-6 gap-y-2 sm:grid-cols-2">
              <div className="flex min-w-0 items-center gap-3 text-[13px]">
                <span className="w-24 shrink-0 text-xs text-muted">{tr("Parent", "Pai")}</span>
                <ItemPicker label={tr("Parent", "Pai")} index={index} teamId={teamId} value={chosenParent} onChange={setChosenParent} accept={(item) => (index.type(item.type)?.level ?? 0) > (type?.level ?? 0)} />
              </div>
              <div className="flex min-w-0 items-center gap-3 text-[13px]">
                <span className="w-24 shrink-0 text-xs text-muted">{tr("Assignee", "Responsável")}</span>
                <PersonPicker label={tr("Assignee", "Responsável")} value={assignee} teamId={teamId} onChange={setAssignee} />
              </div>
              <div className="flex min-w-0 items-center gap-3 text-[13px]">
                <span className="w-24 shrink-0 text-xs text-muted">{tr("Priority", "Prioridade")}</span>
                <PriorityPicker value={priority} onChange={setPriority} names={index.schema.priorities} />
              </div>
              {required.map((field) => (
                <div key={field.key} className="flex min-w-0 items-center gap-3 text-[13px]">
                  <span className={cn("w-24 shrink-0 text-xs", touched && isEmptyValue(fields[field.key]) ? "font-bold text-critical-fg" : "text-muted")}>{field.label} *</span>
                  <FieldEditor field={field} value={fields[field.key]} teamId={teamId} onChange={(value) => setFields((current) => ({ ...current, [field.key]: value }))} />
                </div>
              ))}
            </div>
            {touched && type?.level === -1 && !chosenParent && <p className="text-xs font-semibold text-critical-fg">{tr("A subtask requires a parent.", "Subtarefa precisa de um pai.")}</p>}
            <Field
              label={toPipeline ? tr("Requirement", "Requisito") : tr("Description", "Descrição")}
              optional={!toPipeline}
              hint={toPipeline ? tr("What, for whom, why, and how to know it is done. Markdown.", "O quê, para quem, por quê e como saber que ficou pronto. Markdown.") : "Markdown."}
            >
              {(control) => <Textarea {...control} rows={6} value={description} onChange={(e) => setDescription(e.target.value)} />}
            </Field>
          </>
        )}
        <InlineError error={error} />
      </div>
      {addingProduct && <ProductDialog teamId={teamId} onClose={() => setAddingProduct(false)} onCreated={(p) => setProductId(String(p.id))} />}
    </Dialog>
  );
}
