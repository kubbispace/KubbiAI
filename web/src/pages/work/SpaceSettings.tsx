import { useQuery } from "@tanstack/react-query";
import { Boxes, GitFork, Pencil, Plus, Settings2 } from "lucide-react";
import { type ReactNode, useState } from "react";
import type { Id } from "../../api/types";
import { type IntakeForm, type SavedView, work } from "../../api/work";
import { InfoTip } from "../../components/InfoTip";
import { PageBody, Panel } from "../../components/PageHeader";
import { ProductDialog } from "../../components/ProductDialog";
import { ErrorBox, LoadingRows } from "../../components/QueryState";
import { Badge } from "../../components/ui/badge";
import { Button, IconButton } from "../../components/ui/button";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { isMissing, messageOf } from "../../lib/errors";
import { plural, unavailable } from "../../lib/messages";
import { queryClient } from "../../lib/queries";
import { FieldsSettings } from "./FieldsSettings";
import { FormDialog } from "./Intake";
import { categoryLabel, type SchemaIndex } from "./model";

function Section({ title, info, description, action, children }: { title: string; info?: ReactNode; description?: ReactNode; action?: ReactNode; children: ReactNode }) {
  return (
    <Panel
      title={
        info ? (
          <>
            {title} <InfoTip>{info}</InfoTip>
          </>
        ) : (
          title
        )
      }
      actions={action}
    >
      {description && <p className="-mt-1 pb-3 text-[13px] text-muted">{description}</p>}
      {children}
    </Panel>
  );
}

/** A query section: loading skeleton, error, "not in this environment", or the content. */
function QueryBody<T>({ query, children }: { query: { data: T | undefined; error: unknown; refetch: () => unknown }; children: (data: T) => ReactNode }) {
  useI18n();
  if (query.data !== undefined) return <>{children(query.data)}</>;
  if (isMissing(query.error)) return <p className="text-[13px] text-muted">{unavailable()}</p>;
  if (query.error) return <ErrorBox error={query.error} onRetry={() => void query.refetch()} />;
  return <LoadingRows rows={2} />;
}

/**
 * Space settings (ADR 0007): products and GitHub repositories, status flow, fields,
 * boards and WIP, SLA and request forms, in one place. Editing follows each item's permission.
 */
export function SpaceSettings({ teamId, index, boards, onConfigureBoard }: { teamId: Id; index: SchemaIndex; boards: SavedView[]; onConfigureBoard: (board?: SavedView) => void }) {
  const { tr } = useI18n();
  const { products, canManageTeam } = useSession();
  const manage = canManageTeam(teamId);
  const [addingProduct, setAddingProduct] = useState(false);
  const [form, setForm] = useState<IntakeForm | "new" | null>(null);
  const teamProducts = products.filter((p) => String(p.team_id ?? "") === String(teamId));
  const forms = useQuery({ queryKey: ["work", "forms", String(teamId)], queryFn: ({ signal }) => work.forms(teamId, signal), retry: false });
  const sla = useQuery({ queryKey: ["work", "sla-policies", String(teamId)], queryFn: ({ signal }) => work.slaPolicies(teamId, signal), retry: false });
  const workflow = index.schema.workflow;
  const fields = (index.schema.fields ?? []).filter((f) => !f.archived);

  return (
    <PageBody className="grid grid-cols-1 items-start gap-5 xl:grid-cols-2">
      <Section
        title={tr("Products & repositories", "Produtos e repositórios")}
        info={tr("Products tell the AI which GitHub repositories to work in.", "O produto diz em quais repositórios do GitHub a IA trabalha.")}
        action={
          manage && (
            <Button size="sm" icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setAddingProduct(true)}>
              {tr("Add product", "Cadastrar produto")}
            </Button>
          )
        }
      >
        {teamProducts.length ? (
          <ul className="divide-y divide-border-soft rounded-lg border border-border-soft">
            {teamProducts.map((p) => (
              <li key={String(p.id)} className="px-3 py-2.5 text-[13px]">
                <p className="flex items-center gap-2">
                  <Boxes className="size-4 text-muted" aria-hidden="true" />
                  <span className="font-bold">{p.name}</span>
                  <span className="font-mono text-xs text-muted">{p.key}</span>
                </p>
                <p className="mt-1 flex flex-wrap gap-1.5 pl-6">
                  {(p.repos ?? []).length ? (
                    (p.repos ?? []).map((r) => (
                      <span key={r} className="inline-flex items-center gap-1 rounded-md bg-surface-2 px-1.5 py-0.5 font-mono text-xs">
                        <GitFork className="size-3 text-muted" aria-hidden="true" />
                        {r}
                      </span>
                    ))
                  ) : (
                    <span className="text-xs text-muted">{tr("No repository: AI cannot execute.", "Sem repositório: a IA não consegue executar.")}</span>
                  )}
                </p>
              </li>
            ))}
          </ul>
        ) : (
          <p className="rounded-lg border border-dashed border-border px-3 py-3 text-[13px] text-muted">
            {manage
              ? tr("Add a product so the AI can work in the team's repositories.", "Cadastre um produto para a IA trabalhar nos repositórios do time.")
              : tr("Ask the team tech lead to add a product.", "Peça ao tech lead do time para cadastrar um produto.")}
          </p>
        )}
      </Section>

      <Section title={tr("Status workflow", "Fluxo de status")} description={workflow?.own ? tr("Team's custom workflow.", "Fluxo próprio do time.") : tr("Organization default workflow.", "Fluxo padrão da organização.")}>
        <ol className="flex flex-wrap gap-1.5">
          {(workflow?.statuses ?? []).map((status) => (
            <li key={status.key} className="inline-flex items-center gap-1.5 rounded-full border border-border-soft px-2.5 py-1 text-[13px]">
              <span className="font-semibold">{status.name}</span>
              <span className="text-xs text-muted">{categoryLabel(status.category)}</span>
            </li>
          ))}
        </ol>
        <p className="pt-3 text-xs text-muted">
          {plural(workflow?.transitions?.length ?? 0, tr("transition", "transição"), tr("transitions", "transições"))}.{" "}
          {tr("To change the workflow, contact an administrator.", "Para mudar o fluxo, fale com o administrador.")}
        </p>
      </Section>

      <Section title={tr("Fields", "Campos")} info={tr("Required fields appear in Create item. Expand a choice field to add options.", "Os obrigatórios aparecem no Criar item. Abra um campo de seleção para cadastrar opções.")}>
        <FieldsSettings teamId={teamId} fields={fields} />
      </Section>

      <Section
        title={tr("Boards & WIP limits", "Quadros e limites de WIP")}
        action={
          <Button size="sm" icon={<Settings2 className="size-3.5" aria-hidden="true" />} onClick={() => onConfigureBoard(boards[0])}>
            {boards.length ? tr("Configure board", "Configurar quadro") : tr("Create team board", "Criar quadro do time")}
          </Button>
        }
      >
        {boards.length ? (
          <ul className="space-y-2">
            {boards.map((board) => (
              <li key={String(board.id)} className="rounded-lg border border-border-soft px-3 py-2.5 text-[13px]">
                <p className="flex items-center gap-2">
                  <span className="min-w-0 flex-1 truncate font-bold">{board.name}</span>
                  <IconButton label={tr(`Configure ${board.name}`, `Configurar ${board.name}`)} onClick={() => onConfigureBoard(board)}>
                    <Pencil className="size-3.5" aria-hidden="true" />
                  </IconButton>
                </p>
                <p className="mt-1 flex flex-wrap gap-1.5">
                  {(board.board?.columns ?? []).map((column) => (
                    <span key={column.id} className="rounded-md bg-surface-2 px-2 py-0.5 text-xs">
                      {column.name}
                      {column.wip_max ? (
                        <span className="text-muted">
                          {tr(" · max ", " · máx. ")}
                          {column.wip_max}
                        </span>
                      ) : null}
                    </span>
                  ))}
                </p>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-[13px] text-muted">{tr("Save a board to define columns and WIP limits.", "Salve um quadro para definir colunas e limites de WIP.")}</p>
        )}
      </Section>

      <SpaceTypesSection teamId={teamId} index={index} manage={manage} />

      <Section title="SLA" description={tr("First response and resolution targets by priority.", "Metas de primeira resposta e resolução por prioridade.")}>
        <QueryBody query={sla}>
          {(policies) =>
            policies.length ? (
              <ul className="space-y-2">
                {policies.map((policy) => (
                  <li key={String(policy.id)} className="rounded-lg border border-border-soft px-3 py-2.5 text-[13px]">
                    <p className="flex items-center gap-2">
                      <span className="font-bold">{policy.name}</span>
                      {policy.enabled === false && <Badge tone="gray">{tr("disabled", "desligada")}</Badge>}
                    </p>
                    {policy.types?.length ? (
                      <p className="text-xs text-muted">
                        {tr("Applies to", "Vale para")}: {policy.types.map((tItem) => index.type(tItem)?.name ?? tItem).join(", ")}
                      </p>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-[13px] text-muted">{tr("No SLA policies in this space.", "Nenhuma política de SLA neste espaço.")}</p>
            )
          }
        </QueryBody>
      </Section>

      <Section
        title={tr("Request forms", "Formulários de pedido")}
        info={tr('What other teams fill out under "Request another team". Submissions land in this space\'s Intake.', "O que outros times preenchem em “Pedir a outro time”. O pedido cai na Entrada deste espaço.")}
        action={
          manage && (
            <Button size="sm" icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setForm("new")}>
              {tr("New form", "Novo formulário")}
            </Button>
          )
        }
      >
        <QueryBody query={forms}>
          {(list) =>
            list.length ? (
              <ul className="divide-y divide-border-soft rounded-lg border border-border-soft">
                {list.map((f) => (
                  <li key={String(f.id)} className="flex items-center gap-2 px-3 py-2 text-[13px]">
                    <span className="min-w-0 flex-1 truncate font-semibold">{f.name}</span>
                    <span className="text-xs text-muted">{plural(f.fields.length, tr("field", "campo"), tr("fields", "campos"))}</span>
                    {!f.enabled && <Badge tone="gray">{tr("disabled", "desligado")}</Badge>}
                    {manage && (
                      <IconButton label={tr(`Edit ${f.name}`, `Editar ${f.name}`)} onClick={() => setForm(f)}>
                        <Pencil className="size-3.5" aria-hidden="true" />
                      </IconButton>
                    )}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-[13px] text-muted">{tr("Create a form to receive requests from other teams.", "Crie um formulário para receber pedidos de outros times.")}</p>
            )
          }
        </QueryBody>
      </Section>

      {addingProduct && <ProductDialog teamId={teamId} onClose={() => setAddingProduct(false)} />}
      {form && <FormDialog teamId={teamId} index={index} form={form === "new" ? undefined : form} onClose={() => setForm(null)} />}
    </PageBody>
  );
}

/** The item types this space uses (Jira's issue type scheme): a developer space works with stories
 * and bugs through the AI pipeline; SecOps and SOC handle incidents and SIEM alerts. */
function SpaceTypesSection({ teamId, index, manage }: { teamId: Id; index: SchemaIndex; manage: boolean }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const query = useQuery({ queryKey: ["work", "space-types", String(teamId)], queryFn: ({ signal }) => work.spaceTypes(teamId, signal), retry: false });
  const [editing, setEditing] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  const all = (index.schema.types ?? []).filter((tItem) => !tItem.archived);
  const save = async (body: { types?: string[] | null; preset?: string | null }, done: string) => {
    setBusy(true);
    try {
      await work.putSpaceTypes(teamId, body);
      void queryClient.invalidateQueries({ queryKey: ["work", "space-types", String(teamId)] });
      void queryClient.invalidateQueries({ queryKey: ["work", "schema", String(teamId)] });
      void queryClient.invalidateQueries({ queryKey: ["integrations", "alert-sources"] });
      setEditing(null);
      toast.success(done);
    } catch (err) {
      toast.error(messageOf(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Section
      title={tr("Item types", "Tipos de item")}
      info={tr("ELK and CrowdStrike alerts only route to spaces using SIEM or Incident.", "Alertas do ELK e do CrowdStrike só vão para espaços que usam SIEM ou Incidente.")}
      action={
        manage && !editing && query.data ? (
          <Button size="sm" variant="ghost" icon={<Pencil className="size-3.5" aria-hidden="true" />} onClick={() => setEditing(query.data?.types ?? all.map((tItem) => tItem.key))}>
            {tr("Choose types", "Escolher tipos")}
          </Button>
        ) : null
      }
    >
      <QueryBody query={query}>
        {(data) => {
          const preset = data.presets.find((p) => p.key === data.preset);
          if (!editing) {
            return (
              <div className="space-y-2 text-[13px]">
                <p className="flex flex-wrap items-center gap-2">
                  {preset ? (
                    <Badge tone="blue">{preset.name}</Badge>
                  ) : data.types ? (
                    <Badge tone="outline">{tr("custom selection", "escolha própria")}</Badge>
                  ) : (
                    <Badge tone="gray">{tr("all types", "todos os tipos")}</Badge>
                  )}
                  {preset && <span className="text-xs text-muted">{preset.description}</span>}
                </p>
                <p className="flex flex-wrap gap-1.5">
                  {(data.types ?? all.map((tItem) => tItem.key)).map((key) => (
                    <span key={key} className="rounded-full bg-surface-2 px-2 py-0.5 text-xs">
                      {index.type(key)?.name ?? key}
                    </span>
                  ))}
                </p>
              </div>
            );
          }
          return (
            <div className="space-y-3 text-[13px]">
              <div className="flex flex-wrap gap-2">
                {data.presets.map((p) => (
                  <Button key={p.key} size="sm" variant="outline" busy={busy} onClick={() => void save({ preset: p.key }, tr(`Space configured as ${p.name}.`, `Espaço configurado como ${p.name}.`))} title={p.description}>
                    {p.name}
                  </Button>
                ))}
                <Button size="sm" variant="ghost" busy={busy} onClick={() => void save({ types: null, preset: null }, tr("Space now uses all item types again.", "O espaço volta a usar todos os tipos."))}>
                  {tr("All types", "Todos os tipos")}
                </Button>
              </div>
              <fieldset className="grid grid-cols-2 gap-1.5">
                <legend className="sr-only">{tr("Types for this space", "Tipos deste espaço")}</legend>
                {all.map((tItem) => (
                  <label key={tItem.key} className="flex items-center gap-2 rounded px-1 py-0.5 hover:bg-hover">
                    <input type="checkbox" checked={editing.includes(tItem.key)} onChange={(e) => setEditing((list) => (e.target.checked ? [...(list ?? []), tItem.key] : (list ?? []).filter((k) => k !== tItem.key)))} />
                    {tItem.name}
                  </label>
                ))}
              </fieldset>
              <p className="text-xs text-muted">{tr("Applies only to items created from now on.", "Vale só para os itens criados daqui em diante.")}</p>
              <div className="flex gap-2">
                <Button size="sm" variant="solid" busy={busy} disabled={!editing.length} onClick={() => void save({ types: editing }, tr("Space item types saved.", "Tipos do espaço salvos."))}>
                  {t("common.save")}
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setEditing(null)}>
                  {t("common.cancel")}
                </Button>
              </div>
            </div>
          );
        }}
      </QueryBody>
    </Section>
  );
}
