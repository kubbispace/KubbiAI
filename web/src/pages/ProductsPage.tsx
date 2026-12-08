import { useQuery } from "@tanstack/react-query";
import { Boxes, ChevronRight, GitFork, Link2, List, Network, Plus, Trash2, UserPlus, Users, X } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api/platform";
import type { JoinRequest, Member, Role, Team } from "../api/types";
import { ContactButtons } from "../components/ContactButtons";
import { ProductDialog } from "../components/ProductDialog";
import { EmptyState } from "../components/EmptyState";
import { PageHeader } from "../components/PageHeader";
import { Avatar } from "../components/Person";
import { ErrorBox, InlineError, LoadingRows } from "../components/QueryState";
import { Badge } from "../components/ui/badge";
import { Button, IconButton, LinkButton } from "../components/ui/button";
import { Dialog } from "../components/ui/dialog";
import { Field, Input, Select, Textarea } from "../components/ui/field";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../components/ui/tabs";
import { Tooltip } from "../components/ui/tooltip";
import { useSession } from "../context/session";
import { useToast } from "../context/toast";
import { useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { isMissing, messageOf } from "../lib/errors";
import { ROLES, roleLabel } from "../lib/labels";
import { keys, queryClient, useProducts, useTeams } from "../lib/queries";
import { useTitle } from "../lib/useTitle";
import { OrgChartView } from "./OrgChartPage";

function refreshCatalog() {
  void queryClient.invalidateQueries({ queryKey: keys.teams });
  void queryClient.invalidateQueries({ queryKey: keys.products });
  void queryClient.invalidateQueries({ queryKey: keys.me });
}

/* ---------- Teams ---------- */

function MemberRow({ team, member, manage }: { team: Team; member: Member; manage: boolean }) {
  const { tr } = useI18n();
  const { me } = useSession();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const changeRole = async (role: Role) => {
    setBusy(true);
    try {
      await api.setMemberRole(team.id, member.subject, role);
      toast.success(tr(`${member.display_name} is now ${roleLabel(role)}.`, `${member.display_name} agora é ${roleLabel(role)}.`));
      refreshCatalog();
    } catch (err) {
      toast.error(isMissing(err) ? tr("Changing roles is not yet available in this environment.", "Trocar papéis ainda não está disponível neste ambiente.") : messageOf(err));
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!window.confirm(tr(`Remove ${member.display_name} from team ${team.name}?`, `Remover ${member.display_name} do time ${team.name}?`))) return;
    try {
      await api.removeMember(team.id, member.subject);
      refreshCatalog();
    } catch (err) {
      toast.error(messageOf(err));
    }
  };
  const invited = member.status === "convidado";
  return (
    <div className="flex h-9 items-center gap-2.5 px-3 text-[13px]">
      <Avatar name={member.display_name} subject={member.subject} src={member.avatar_url} size={24} invited={invited} decorative />
      <span className={cn("min-w-0 flex-1 truncate", invited && "text-muted")}>
        {member.display_name}
        {member.subject === me.subject && <span className="text-subtle"> ({tr("you", "você")})</span>}
        {member.github_login && <span className="ml-2 font-mono text-xs text-subtle">@{member.github_login}</span>}
      </span>
      {invited && <Badge tone="outline">{tr("invited", "convidado")}</Badge>}
      {!invited && <ContactButtons compact subject={member.subject} name={member.display_name} contact={member.contact} />}
      {manage && !invited ? (
        <select
          aria-label={tr(`Role for ${member.display_name}`, `Papel de ${member.display_name}`)}
          disabled={busy}
          value={member.role}
          onChange={(e) => void changeRole(e.target.value as Role)}
          className="h-7 rounded-md border border-border-soft bg-surface px-1.5 text-xs font-bold"
        >
          {ROLES.map((role) => (
            <option key={role} value={role}>
              {roleLabel(role)}
            </option>
          ))}
        </select>
      ) : (
        <Badge tone={member.role === "po" || member.role === "tech_lead" ? "yellow" : "gray"}>{roleLabel(member.role)}</Badge>
      )}
      {manage && team.source !== "github" && (
        <IconButton label={tr(`Remove ${member.display_name}`, `Remover ${member.display_name}`)} tone="danger" onClick={() => void remove()}>
          <Trash2 className="size-3.5" aria-hidden="true" />
        </IconButton>
      )}
    </div>
  );
}

const LINK_PAGE = 20;

function refreshRepos(teamId: Team["id"]) {
  void queryClient.invalidateQueries({ queryKey: ["team-repos", String(teamId)] });
  void queryClient.invalidateQueries({ queryKey: ["repos"] });
  refreshCatalog();
}

/** The repositories a team works on: its team's on GitHub, plus the ones linked here (docs/github.md). */
function TeamRepos({ team }: { team: Team }) {
  const { tr } = useI18n();
  const toast = useToast();
  const [linking, setLinking] = useState(false);
  const repos = useQuery({ queryKey: ["team-repos", String(team.id)], queryFn: ({ signal }) => api.teamRepos(team.id, signal) });
  if (repos.data === undefined) return repos.error ? null : <LoadingRows rows={1} />;
  const unlink = async (repo: string) => {
    try {
      await api.unlinkTeamRepo(team.id, repo);
      refreshRepos(team.id);
    } catch (err) {
      toast.error(messageOf(err));
    }
  };
  return (
    <div className="px-3 pt-1 pb-2">
      <div className="flex items-center gap-2 pb-1">
        <span className="text-xs font-bold text-muted">{tr("Repositories", "Repositórios")}</span>
        {repos.data.can_link && (
          <Button size="sm" variant="ghost" icon={<Link2 className="size-3.5" aria-hidden="true" />} onClick={() => setLinking(true)}>
            {tr("Link repository", "Ligar repositório")}
          </Button>
        )}
      </div>
      {repos.data.data.length === 0 ? (
        <p className="text-[13px] text-subtle">{tr("No repositories yet.", "Nenhum repositório ainda.")}</p>
      ) : (
        <ul className="flex flex-wrap gap-1.5">
          {repos.data.data.map((repo) => (
            <li key={repo.full_name} className="inline-flex items-center gap-1 rounded-full border border-border-soft px-2 py-0.5 font-mono text-xs">
              <GitFork className="size-3 text-muted" aria-hidden="true" />
              {repo.full_name}
              {repo.source === "github" ? (
                <Tooltip content={tr("From the team on GitHub", "Do time no GitHub")}>
                  <span className="text-subtle">· GitHub</span>
                </Tooltip>
              ) : (
                repos.data.can_link && (
                  <IconButton label={tr(`Unlink ${repo.full_name}`, `Desligar ${repo.full_name}`)} onClick={() => void unlink(repo.full_name)}>
                    <X className="size-3" aria-hidden="true" />
                  </IconButton>
                )
              )}
            </li>
          ))}
        </ul>
      )}
      {linking && <LinkRepoDialog team={team} onClose={() => setLinking(false)} />}
    </div>
  );
}

function LinkRepoDialog({ team, onClose }: { team: Team; onClose: () => void }) {
  const { tr } = useI18n();
  const toast = useToast();
  const [q, setQ] = useState("");
  const [page, setPage] = useState(0);
  const found = useQuery({
    queryKey: ["linkable-repos", String(team.id), q, page],
    queryFn: ({ signal }) => api.linkableRepos(team.id, q.trim(), page * LINK_PAGE, signal),
  });
  const link = async (repo: string) => {
    try {
      await api.linkTeamRepo(team.id, repo);
      refreshRepos(team.id);
      void found.refetch();
      toast.success(tr(`${repo} linked to ${team.name}.`, `${repo} ligado a ${team.name}.`));
    } catch (err) {
      toast.error(messageOf(err));
    }
  };
  const pages = Math.max(1, Math.ceil((found.data?.total ?? 0) / LINK_PAGE));
  return (
    <Dialog open onClose={onClose} title={tr(`Link a repository to ${team.name}`, `Ligar um repositório a ${team.name}`)}>
      <Input
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
          setPage(0);
        }}
        placeholder={tr("Search", "Buscar")}
        aria-label={tr("Search repositories", "Buscar repositórios")}
        className="mb-2"
      />
      {found.data === undefined ? (
        found.error ? (
          <InlineError error={found.error} />
        ) : (
          <LoadingRows rows={3} />
        )
      ) : found.data.data.length === 0 ? (
        <p className="py-3 text-[13px] text-subtle">
          {tr("Nothing to link. Install the GitHub App on your account, or ask an administrator.", "Nada para ligar. Instale o GitHub App na sua conta ou peça a um administrador.")}
        </p>
      ) : (
        <ul className="divide-y divide-border-soft/70">
          {found.data.data.map((repo) => (
            <li key={repo.full_name} className="flex items-center gap-2 py-1.5">
              <span className="min-w-0 flex-1 truncate font-mono text-[13px]">{repo.full_name}</span>
              {repo.private && <Badge tone="gray">{tr("private", "privado")}</Badge>}
              <Button size="sm" onClick={() => void link(repo.full_name)}>
                {tr("Link", "Ligar")}
              </Button>
            </li>
          ))}
        </ul>
      )}
      {pages > 1 && (
        <div className="flex items-center justify-end gap-2 pt-2 text-xs text-muted">
          <Button size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
            {tr("Previous", "Anterior")}
          </Button>
          <span>
            {page + 1} / {pages}
          </span>
          <Button size="sm" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>
            {tr("Next", "Próxima")}
          </Button>
        </div>
      )}
    </Dialog>
  );
}

function TeamRow({ team, requests, onAddMember, expand }: { team: Team; requests: JoinRequest[]; onAddMember: (team: Team) => void; expand: boolean }) {
  const { t, tr } = useI18n();
  const { roleIn, canManageTeam } = useSession();
  const toast = useToast();
  // Open only my teams, and only while the list is short: hundreds of open teams are unreadable.
  const [open, setOpen] = useState(expand && roleIn(team.id) !== null);
  const myRole = roleIn(team.id);
  const manage = canManageTeam(team.id);
  const members = team.members ?? [];
  const memberCount = team.member_count ?? members.length;
  const requestJoin = async () => {
    try {
      await api.requestJoin(team.id);
      toast.success(tr(`Request sent to the tech lead of ${team.name}.`, `Pedido enviado ao tech lead de ${team.name}.`));
    } catch (err) {
      toast.error(isMissing(err) ? tr("Join requests are not yet available in this environment.", "Pedidos de entrada ainda não disponíveis neste ambiente.") : messageOf(err));
    }
  };
  const decide = async (id: Team["id"], approve: boolean) => {
    try {
      await api.decideJoin(id, approve);
      refreshCatalog();
      void queryClient.invalidateQueries({ queryKey: ["join-requests"] });
    } catch (err) {
      toast.error(messageOf(err));
    }
  };
  return (
    <section className="border-b border-border-soft/70">
      <div className="flex h-11 items-center gap-3 px-4 hover:bg-hover md:px-6">
        <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="flex min-w-0 flex-1 items-center gap-2.5 text-left">
          <ChevronRight className={cn("size-3.5 text-subtle transition-transform", open && "rotate-90")} aria-hidden="true" />
          <Users className="size-4 text-muted" aria-hidden="true" />
          <span className="truncate text-[13px] font-bold">{team.name}</span>
          {team.source === "github" ? (
            <Badge tone="outline" mono icon={<GitFork className="size-3" aria-hidden="true" />}>
              {team.github_org}/{team.github_slug}
            </Badge>
          ) : (
            <Badge tone="gray">{tr("manual", "manual")}</Badge>
          )}
          {myRole && (
            <Badge tone="blue">
              {tr("you", "você")}: {roleLabel(myRole)}
            </Badge>
          )}
        </button>
        <span className="font-mono text-xs text-subtle">
          {memberCount} {memberCount === 1 ? tr("person", "pessoa") : tr("people", "pessoas")}
        </span>
        {!myRole ? (
          <Button size="sm" onClick={() => void requestJoin()}>
            {tr("Request to join", "Pedir para entrar")}
          </Button>
        ) : manage && team.source !== "github" ? (
          <IconButton label={tr("Add member", "Adicionar membro")} onClick={() => onAddMember(team)}>
            <UserPlus className="size-4" aria-hidden="true" />
          </IconButton>
        ) : null}
      </div>
      {open && (
        <div className="pb-2 pl-10 md:pl-12">
          {team.description && <p className="px-3 pb-1 text-[13px] text-muted">{team.description}</p>}
          {requests.length > 0 && manage && (
            <div className="mx-3 mb-2 rounded-md border border-yellow-2 bg-yellow-soft px-3 py-2">
              <p className="text-yellow-fg text-sm font-extrabold text-fg">{tr("Join requests", "Pedidos de entrada")}</p>
              {requests.map((request) => (
                <div key={String(request.id)} className="flex items-center gap-2 py-1 text-[13px]">
                  <Avatar name={request.person?.display_name ?? request.display_name ?? request.subject} subject={request.subject} src={request.person?.avatar_url} size={24} decorative />
                  <span className="flex-1">{request.person?.display_name ?? request.display_name ?? request.subject}</span>
                  <Button size="sm" variant="solid" onClick={() => void decide(request.id, true)}>
                    {t("common.approve")}
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => void decide(request.id, false)}>
                    {t("common.reject")}
                  </Button>
                </div>
              ))}
            </div>
          )}
          {team.members !== undefined && <TeamRepos team={team} />}
          {team.members === undefined ? (
            <p className="px-3 py-1 text-[13px] text-subtle">{tr("Only team members can see the member list.", "Só quem participa do time vê os membros.")}</p>
          ) : members.length === 0 ? (
            <p className="px-3 py-1 text-[13px] text-subtle">{tr("No members yet.", "Nenhum membro ainda.")}</p>
          ) : (
            members.map((member) => <MemberRow key={member.subject} team={team} member={member} manage={manage} />)
          )}
        </div>
      )}
    </section>
  );
}

function MemberDialog({ team, onClose }: { team: Team; onClose: () => void }) {
  const { t, tr } = useI18n();
  const [member, setMember] = useState<Member>({ subject: "", display_name: "", role: "dev" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const submit = async () => {
    if (!member.subject.trim() || !member.display_name.trim()) return;
    setBusy(true);
    try {
      await api.addMember(team.id, { subject: member.subject.trim(), display_name: member.display_name.trim(), role: member.role });
      refreshCatalog();
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      size="sm"
      title={tr(`Add to ${team.name}`, `Adicionar a ${team.name}`)}
      onClose={onClose}
      onSubmit={() => void submit()}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit" variant="solid" busy={busy}>
            {t("common.add")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Field label={tr("Identifier (IAM subject)", "Identificador (subject IAM)")}>{(c) => <Input {...c} mono autoFocus value={member.subject} onChange={(e) => setMember({ ...member, subject: e.target.value })} />}</Field>
        <Field label={tr("Display name", "Nome de exibição")}>{(c) => <Input {...c} value={member.display_name} onChange={(e) => setMember({ ...member, display_name: e.target.value })} />}</Field>
        <Field label={tr("Role", "Papel")}>
          {(c) => (
            <Select {...c} value={member.role} onChange={(e) => setMember({ ...member, role: e.target.value as Role })}>
              {ROLES.map((role) => (
                <option key={role} value={role}>
                  {roleLabel(role)}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

function TeamDialog({ onClose }: { onClose: () => void }) {
  const { t, tr } = useI18n();
  const { products } = useSession();
  const [productId, setProductId] = useState(String(products[0]?.id ?? ""));
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const submit = async () => {
    const product = products.find((p) => String(p.id) === productId);
    if (!product || !name.trim()) return;
    setBusy(true);
    try {
      await api.createTeam({ product_id: product.id, name: name.trim(), description: description.trim() });
      refreshCatalog();
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      title={tr("New manual team", "Novo time manual")}
      onClose={onClose}
      onSubmit={() => void submit()}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit" variant="solid" busy={busy}>
            {tr("Create team", "Criar time")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <p className="text-[13px] text-muted">{tr("For teams that do not use GitHub.", "Para quem não usa GitHub.")}</p>
        <Field label={tr("Product", "Produto")}>
          {(c) => (
            <Select {...c} value={productId} onChange={(e) => setProductId(e.target.value)}>
              {products.map((p) => (
                <option key={String(p.id)} value={String(p.id)}>
                  {p.name}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label={tr("Name", "Nome")}>{(c) => <Input {...c} autoFocus value={name} onChange={(e) => setName(e.target.value)} />}</Field>
        <Field label={tr("Description", "Descrição")} hint={tr("The AI uses this to route requirements.", "A IA usa para encaminhar requisitos.")}>
          {(c) => <Textarea {...c} rows={3} value={description} onChange={(e) => setDescription(e.target.value)} />}
        </Field>
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

/* ---------- Products ---------- */

const LIST_PAGE = 30;

export function ProductsPage() {
  const { t, tr } = useI18n();
  useTitle(tr("Products & teams", "Produtos e times"));
  const { me, managedTeams, teamById, roleIn } = useSession();
  const [params, setParams] = useSearchParams();
  const chart = params.get("visao") === "organograma";
  const teams = useTeams();
  const products = useProducts();
  // Pending requests the caller may decide (GET /join-requests); older gateways send them inside /teams.
  const joinRequests = useQuery({ queryKey: ["join-requests"], queryFn: ({ signal }) => api.joinRequests(signal), retry: false });
  const requestsFor = (team: Team): JoinRequest[] =>
    joinRequests.data
      ? joinRequests.data.filter((r) => String(r.team_id) === String(team.id) && (r.status ?? "pending") === "pending" && r.can_decide !== false)
      : (team.join_requests ?? []);
  const [dialog, setDialog] = useState<{ kind: "team" } | { kind: "product" } | { kind: "member"; team: Team } | null>(null);
  const [tab, setTab] = useState("times");
  const [q, setQ] = useState("");
  const [shown, setShown] = useState(LIST_PAGE);
  const term = q.trim().toLowerCase();
  // Mine first, then by name; search and pages keep hundreds of teams usable.
  const teamList = (teams.data ?? [])
    .filter((tItem) => !term || tItem.name.toLowerCase().includes(term))
    .sort((a, b) => Number(roleIn(b.id) !== null) - Number(roleIn(a.id) !== null) || a.name.localeCompare(b.name));
  const productList = (products.data ?? []).filter((p) => !term || `${p.key} ${p.name} ${teamById(p.team_id)?.name ?? ""}`.toLowerCase().includes(term));
  const more = (total: number) =>
    total > shown ? (
      <div className="px-4 py-2 md:px-6">
        <Button size="sm" onClick={() => setShown(shown + LIST_PAGE)}>
          {t("common.show_more", { count: total - shown })}
        </Button>
      </div>
    ) : null;
  const orgs = new Set((teams.data ?? []).map((tItem) => tItem.github_org).filter(Boolean));

  return (
    <>
      <PageHeader
        title={tr("Products & teams", "Produtos e times")}
        actions={
          <>
            <fieldset className="flex rounded-md border border-border-soft bg-surface p-0.5">
              <legend className="sr-only">{tr("View", "Visão")}</legend>
              <Tooltip content={tr("List", "Lista")}>
                <button type="button" aria-label={tr("List", "Lista")} aria-pressed={!chart} onClick={() => setParams({})} className={cn("inline-flex size-7 items-center justify-center rounded text-muted", !chart && "bg-hover text-fg")}>
                  <List className="size-4" aria-hidden="true" />
                </button>
              </Tooltip>
              <Tooltip content={t("nav.org_chart")}>
                <button type="button" aria-label={t("nav.org_chart")} aria-pressed={chart} onClick={() => setParams({ visao: "organograma" })} className={cn("inline-flex size-7 items-center justify-center rounded text-muted", chart && "bg-hover text-fg")}>
                  <Network className="size-4" aria-hidden="true" />
                </button>
              </Tooltip>
            </fieldset>
            {chart ? null : tab === "produtos" && (managedTeams.length > 0 || me.admin) ? (
              <Button variant="primary" onClick={() => setDialog({ kind: "product" })} icon={<Plus className="size-4" aria-hidden="true" />}>
                {tr("New product", "Novo produto")}
              </Button>
            ) : tab === "times" && me.admin ? (
              <Button onClick={() => setDialog({ kind: "team" })} icon={<Plus className="size-4" aria-hidden="true" />}>
                {tr("New manual team", "Novo time manual")}
              </Button>
            ) : null}
          </>
        }
      />
      {chart ? (
        <div className="flex h-[calc(100dvh-56px)] min-h-0 flex-col">
          <OrgChartView />
        </div>
      ) : (
        <Tabs value={tab} onValueChange={setTab} className="flex flex-1 flex-col">
          <div className="flex items-center gap-4 border-b border-border-soft px-4 md:px-6">
            <TabsList className="border-b-0">
              <TabsTrigger value="times">
                {tr("Teams", "Times")} <span className="font-mono text-xs text-subtle">{teams.data?.length ?? ""}</span>
              </TabsTrigger>
              <TabsTrigger value="produtos">
                {tr("Products", "Produtos")} <span className="font-mono text-xs text-subtle">{products.data?.length ?? ""}</span>
              </TabsTrigger>
            </TabsList>
            <Input
              aria-label={tr("Search", "Buscar")}
              value={q}
              onChange={(e) => {
                setQ(e.target.value);
                setShown(LIST_PAGE);
              }}
              placeholder={t("common.search")}
              className="ml-auto h-8 w-48"
            />
            {orgs.size > 0 && <span className="hidden font-mono text-xs text-subtle lg:inline">GitHub: {[...orgs].join(", ")}</span>}
          </div>
          <TabsContent value="times" className="mx-4 my-4 overflow-hidden rounded-card bg-surface shadow-card md:mx-6">
            {teams.data === undefined ? (
              <div className="px-6 py-4">{teams.error ? <ErrorBox error={teams.error} onRetry={() => void teams.refetch()} /> : <LoadingRows />}</div>
            ) : teams.data.length === 0 ? (
              <EmptyState
                icon={<Users className="size-5" />}
                title={tr("No teams yet", "Nenhum time ainda")}
                message={me.admin ? tr("Install the GitHub App to sync your teams.", "Instale o GitHub App para trazer os times.") : tr("Ask an administrator to install the GitHub App.", "Peça a um administrador para instalar o GitHub App.")}
                action={
                  <LinkButton to="/integracoes" variant="solid">
                    {tr("Open Integrations", "Abrir Integrações")}
                  </LinkButton>
                }
              />
            ) : (
              <>
                {teamList.slice(0, shown).map((team) => (
                  <TeamRow key={String(team.id)} team={team} requests={requestsFor(team)} expand={teamList.length <= 5} onAddMember={(targetTeam) => setDialog({ kind: "member", team: targetTeam })} />
                ))}
                {!teamList.length && <p className="px-6 py-4 text-[13px] text-muted">{tr("No teams match that name.", "Nenhum time com esse nome.")}</p>}
                {more(teamList.length)}
              </>
            )}
          </TabsContent>
          <TabsContent value="produtos" className="mx-4 my-4 overflow-hidden rounded-card bg-surface shadow-card md:mx-6">
            {products.data === undefined ? (
              <div className="px-6 py-4">{products.error ? <ErrorBox error={products.error} /> : <LoadingRows />}</div>
            ) : products.data.length === 0 ? (
              <EmptyState
                icon={<Boxes className="size-5" />}
                title={tr("No products", "Nenhum produto")}
                message={tr("The tech lead creates a product with the team's repositories.", "O tech lead cria um produto com os repositórios do time.")}
                action={
                  managedTeams.length > 0 || me.admin ? (
                    <Button variant="solid" onClick={() => setDialog({ kind: "product" })}>
                      {tr("New product", "Novo produto")}
                    </Button>
                  ) : undefined
                }
              />
            ) : (
              productList.slice(0, shown).map((product) => (
                <div key={String(product.id)} className="flex min-h-11 flex-wrap items-center gap-x-3 gap-y-1 border-b border-border-soft/70 px-4 py-2 md:px-6">
                  <span className="w-14 font-mono text-[13px] font-medium text-primary-fg">{product.key}</span>
                  <span className="min-w-40 flex-1">
                    <span className="text-[13px] font-bold">{product.name}</span>
                    {product.description && <span className="block truncate text-xs text-muted">{product.description}</span>}
                  </span>
                  {product.team_id && <Badge tone="gray">{teamById(product.team_id)?.name ?? tr("team", "time")}</Badge>}
                  <span className="flex flex-wrap gap-1">
                    {(product.repos ?? []).slice(0, 4).map((repo) => (
                      <Badge key={repo} tone="outline" mono>
                        {repo}
                      </Badge>
                    ))}
                    {(product.repos?.length ?? 0) > 4 && <span className="text-xs text-subtle">+{(product.repos?.length ?? 0) - 4}</span>}
                  </span>
                  {product.dev_workflow && <span className="font-mono text-xs text-subtle">deploy: {product.dev_workflow}</span>}
                  {product.team_id != null && (
                    <Link to={`/trabalho/${encodeURIComponent(String(product.team_id))}/esteira`} className="text-xs font-bold text-primary-fg">
                      {tr("View in pipeline", "Ver na esteira")}
                    </Link>
                  )}
                </div>
              ))
            )}
            {more(productList.length)}
          </TabsContent>
        </Tabs>
      )}
      {dialog?.kind === "team" && <TeamDialog onClose={() => setDialog(null)} />}
      {dialog?.kind === "product" && <ProductDialog onClose={() => setDialog(null)} />}
      {dialog?.kind === "member" && <MemberDialog team={dialog.team} onClose={() => setDialog(null)} />}
    </>
  );
}
