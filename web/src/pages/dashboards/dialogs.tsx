// ADR 0012: save, share, history, sources and security, and evidence snapshots of a dashboard.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, Camera, Copy, Database, History, KeyRound, Lock, Shield, Trash2, Users } from "lucide-react";
import { type ReactNode, useMemo, useState } from "react";
import { type Dashboard, dashboardKeys, dashboardsApi, type Refresh, type ShareRole } from "../../api/dashboards";
import { InfoTip } from "../../components/InfoTip";
import { Avatar } from "../../components/Person";
import { ErrorBox, InlineError, LoadingRows } from "../../components/QueryState";
import { RelativeTime } from "../../components/RelativeTime";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Input, Select, Switch, Textarea } from "../../components/ui/field";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { Blocks } from "./blocks";
import { edgeLabel, REFRESH_LABEL } from "./shared";

function Choice({ checked, onSelect, title, children }: { checked: boolean; onSelect: () => void; title: string; children: ReactNode }) {
  return (
    <label className={cn("flex cursor-pointer gap-3 rounded-lg border px-3 py-2.5", checked ? "border-primary bg-primary-soft/40" : "border-border-soft hover:bg-hover")}>
      <input type="radio" checked={checked} onChange={onSelect} className="mt-1 accent-primary" />
      <span className="min-w-0 flex-1">
        <span className="block text-[13px] font-bold">{title}</span>
        <span className="block text-xs text-muted">{children}</span>
      </span>
    </label>
  );
}

function useRefresh(id: string) {
  const client = useQueryClient();
  return () => {
    void client.invalidateQueries({ queryKey: dashboardKeys.all, exact: true });
    void client.invalidateQueries({ queryKey: dashboardKeys.one(id) });
  };
}

export function SaveDialog({ dashboard, onClose }: { dashboard: Dashboard; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const { me, myTeams, teams } = useSession();
  const refresh = useRefresh(dashboard.id);
  const choices = me.admin ? teams : myTeams;
  const [title, setTitle] = useState(dashboard.title);
  const [description, setDescription] = useState(dashboard.description ?? "");
  const [team, setTeam] = useState(String(dashboard.team_id ?? choices[0]?.id ?? ""));
  const [every, setEvery] = useState<Refresh>(dashboard.refresh === "manual" ? "15min" : dashboard.refresh);
  const [keep, setKeep] = useState(true);
  const save = useMutation({
    mutationFn: () =>
      dashboardsApi.patch(dashboard.id, {
        ...(title.trim() !== dashboard.title ? { title: title.trim() } : {}),
        description: description.trim() || null,
        ...(team ? { team_id: Number(team) } : {}),
        refresh: every,
        keep,
      }),
    onSuccess: (saved) => {
      refresh();
      toast.success(saved.saved ? tr(`Saved in team ${saved.team_name ?? ""}, with no expiration.`, `Salvo no time ${saved.team_name ?? ""}, sem prazo.`) : tr("Kept temporary.", "Continua temporário."));
      onClose();
    },
  });
  return (
    <Dialog
      open
      title={tr("Save dashboard", "Salvar dashboard")}
      onClose={onClose}
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
      footer={
        <>
          <span className="flex-1" />
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit" variant="primary" size="md" busy={save.isPending} disabled={!title.trim() || !team}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="space-y-4 text-[13px]">
        <Field label={tr("Name", "Nome")}>{(p) => <Input {...p} value={title} onChange={(e) => setTitle(e.target.value)} maxLength={120} />}</Field>
        <Field label={tr("Description", "Descrição")} optional>
          {(p) => <Textarea {...p} value={description} onChange={(e) => setDescription(e.target.value)} maxLength={500} className="min-h-16" />}
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={tr("Owner team", "Time dono")}>
            {(p) => (
              <Select {...p} value={team} onChange={(e) => setTeam(e.target.value)}>
                {!team && <option value="">{tr("Choose a team", "Escolha um time")}</option>}
                {choices.map((tItem) => (
                  <option key={String(tItem.id)} value={String(tItem.id)}>
                    {tItem.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label={tr("Refresh", "Atualização")} hint={tr("While someone has it open.", "Enquanto alguém estiver com ele aberto.")}>
            {(p) => (
              <Select {...p} value={every} onChange={(e) => setEvery(e.target.value as Refresh)}>
                {(Object.keys(REFRESH_LABEL) as Refresh[]).map((r) => (
                  <option key={r} value={r}>
                    {REFRESH_LABEL[r]}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        </div>
        <fieldset className="space-y-2">
          <legend className="pb-1 text-[13px] font-bold">{tr("How long to keep", "Por quanto tempo")}</legend>
          <Choice checked={keep} onSelect={() => setKeep(true)} title={tr("Keep saved", "Manter salvo")}>
            {tr("No expiration, with version history.", "Sem prazo, com histórico de versões.")}
          </Choice>
          <Choice checked={!keep} onSelect={() => setKeep(false)} title={tr("Temporary", "Temporário")}>
            {tr("Expires in 7 days.", "Some em 7 dias.")}
          </Choice>
        </fieldset>
        <p className="text-xs text-muted">
          {tr("Stores queries, layout, and filters — not the data.", "Guarda consultas, layout e filtros, não os dados.")}{" "}
          <InfoTip label={tr("What is stored", "O que fica guardado")}>
            {tr("Every open runs queries fresh with the viewer's access. Credentials stay in gateway connections.", "Cada abertura consulta de novo, com o acesso de quem abre. Credenciais ficam nas conexões do gateway.")}
          </InfoTip>
        </p>
        {save.error && <InlineError error={save.error} />}
      </div>
    </Dialog>
  );
}

interface Entry {
  kind: "pessoa" | "time";
  ref: string;
  role: ShareRole;
  name: string;
}

export function ShareDialog({ dashboard, onClose }: { dashboard: Dashboard; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const { teams, avatarOf } = useSession();
  const refresh = useRefresh(dashboard.id);
  const [entries, setEntries] = useState<Entry[]>(dashboard.shares);
  const [q, setQ] = useState("");
  const [org, setOrg] = useState(dashboard.org_view);
  const people = useMemo(() => {
    const found = new Map<string, string>();
    for (const team of teams) for (const m of team.members ?? []) if (!found.has(m.subject)) found.set(m.subject, m.display_name);
    return [...found.entries()].map(([subject, name]) => ({ subject, name }));
  }, [teams]);
  const taken = new Set(entries.map((e) => `${e.kind}:${e.ref}`));
  const term = q.trim().toLowerCase();
  const suggestions = term
    ? [
        ...teams.filter((tItem) => String(tItem.id) !== String(dashboard.team_id)).map((tItem) => ({ kind: "time" as const, ref: String(tItem.id), name: tItem.name })),
        ...people.map((p) => ({ kind: "pessoa" as const, ref: p.subject, name: p.name })),
      ]
        .filter((s) => !taken.has(`${s.kind}:${s.ref}`) && s.name.toLowerCase().includes(term))
        .slice(0, 8)
    : [];
  const link = `${window.location.origin}/kubbi/app/dashboards/${dashboard.id}`;
  const save = useMutation({
    mutationFn: () => dashboardsApi.share(dashboard.id, { shares: entries.map((e) => ({ kind: e.kind, ref: e.kind === "time" ? Number(e.ref) : e.ref, role: e.role })), org_view: org }),
    onSuccess: () => {
      refresh();
      toast.success(tr("Sharing saved.", "Compartilhamento salvo."));
      onClose();
    },
  });
  return (
    <Dialog
      open
      title={tr(`Share · ${dashboard.title}`, `Compartilhar · ${dashboard.title}`)}
      onClose={onClose}
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
      footer={
        <>
          <Button
            variant="ghost"
            icon={<Copy className="size-3.5" aria-hidden="true" />}
            onClick={() =>
              void navigator.clipboard?.writeText(link).then(
                () => toast.success(tr("Link copied. Only opens for people with access.", "Link copiado. Só abre para quem tem acesso.")),
                () => toast.error(tr("Could not copy the link.", "Não consegui copiar o link.")),
              )
            }
          >
            {tr("Copy link", "Copiar link")}
          </Button>
          <span className="flex-1" />
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit" variant="primary" size="md" busy={save.isPending}>
            {t("common.save")}
          </Button>
        </>
      }
    >
      <div className="space-y-4 text-[13px]">
        <div className="relative">
          <Field label={tr("Add people or teams", "Adicionar pessoas ou times")}>
            {(p) => <Input {...p} value={q} onChange={(e) => setQ(e.target.value)} placeholder={tr("Person or team name…", "Nome da pessoa ou do time…")} autoComplete="off" />}
          </Field>
          {term && (
            <ul className="absolute inset-x-0 top-full z-10 mt-1 overflow-hidden rounded-lg border border-border-soft bg-surface shadow-pop">
              {suggestions.length ? (
                suggestions.map((s) => (
                  <li key={`${s.kind}:${s.ref}`}>
                    <button
                      type="button"
                      className="flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-hover"
                      onClick={() => {
                        setEntries([...entries, { ...s, role: "ver" }]);
                        setQ("");
                      }}
                    >
                      {s.kind === "time" ? <Users className="size-4 text-muted" aria-hidden="true" /> : <Avatar name={s.name} subject={s.ref} src={avatarOf(s.ref)} size={20} />}
                      {s.name}
                      <span className="ml-auto text-xs text-muted">{s.kind === "time" ? tr("team", "time") : tr("person", "pessoa")}</span>
                    </button>
                  </li>
                ))
              ) : (
                <li className="px-3 py-2 text-muted">{tr("No one with that name.", "Ninguém com esse nome.")}</li>
              )}
            </ul>
          )}
        </div>
        <ul className="divide-y divide-border-soft rounded-lg border border-border-soft">
          <li className="flex items-center gap-2.5 px-3 py-2">
            <Users className="size-4 text-muted" aria-hidden="true" />
            <span className="flex-1 font-semibold">{tr(`Team ${dashboard.team_name}`, `Time ${dashboard.team_name}`)}</span>
            <span className="text-xs text-muted">{tr("Owner · edits", "Dono · edita")}</span>
          </li>
          {entries.map((entry) => (
            <li key={`${entry.kind}:${entry.ref}`} className="flex items-center gap-2.5 px-3 py-2">
              {entry.kind === "time" ? <Users className="size-4 text-muted" aria-hidden="true" /> : <Avatar name={entry.name} subject={entry.ref} src={avatarOf(entry.ref)} size={20} />}
              <span className="min-w-0 flex-1 truncate font-semibold">{entry.kind === "time" ? tr(`Team ${entry.name}`, `Time ${entry.name}`) : entry.name}</span>
              <Select
                aria-label={tr(`Access for ${entry.name}`, `Acesso de ${entry.name}`)}
                value={entry.role}
                onChange={(e) => {
                  const role = e.target.value;
                  setEntries(role === "remover" ? entries.filter((x) => x !== entry) : entries.map((x) => (x === entry ? { ...x, role: role as ShareRole } : x)));
                }}
                className="w-36"
              >
                <option value="ver">{tr("Can view", "Pode ver")}</option>
                <option value="editar">{tr("Can edit", "Pode editar")}</option>
                <option value="remover">{tr("Remove", "Remover")}</option>
              </Select>
            </li>
          ))}
          <li className="flex items-center gap-2.5 px-3 py-2">
            <Building2 className="size-4 text-muted" aria-hidden="true" />
            <span className="flex-1">
              <span className="block font-semibold">{tr("Everyone in KubbiAI Cloud", "Toda a KubbiAI Cloud")}</span>
              <span className="block text-xs text-muted">{tr("Any signed-in user can view.", "Qualquer pessoa logada pode ver.")}</span>
            </span>
            <Switch checked={org} onChange={setOrg} label={tr("Everyone in KubbiAI Cloud can view", "Toda a KubbiAI Cloud pode ver")} />
          </li>
        </ul>
        <div className="flex gap-3 rounded-lg border border-primary/30 bg-primary-soft/40 px-3 py-2.5">
          <Shield className="mt-0.5 size-4 shrink-0 text-primary-fg" aria-hidden="true" />
          <p className="text-xs text-muted">
            <strong className="text-fg">{tr("Viewers see data with their own access.", "Quem abre vê os dados com o próprio acesso.")}</strong>{" "}
            <InfoTip label={tr("About data access", "Sobre o acesso aos dados")}>
              {tr('A block for a tool the viewer cannot access shows "no access". Sharing never exposes data.', "Um bloco de uma ferramenta que a pessoa não acessa aparece como “sem acesso”. Compartilhar nunca abre dados.")}
            </InfoTip>
          </p>
        </div>
        {save.error && <InlineError error={save.error} />}
      </div>
    </Dialog>
  );
}

export function VersionsDrawer({ dashboard, onClose }: { dashboard: Dashboard; onClose: () => void }) {
  const { tr } = useI18n();
  const toast = useToast();
  const refresh = useRefresh(dashboard.id);
  const versions = useQuery({ queryKey: dashboardKeys.versions(dashboard.id), queryFn: () => dashboardsApi.versions(dashboard.id) });
  const restore = useMutation({
    mutationFn: (version: number) => dashboardsApi.restore(dashboard.id, version),
    onSuccess: (made, version) => {
      refresh();
      void versions.refetch();
      toast.success(tr(`Version ${version} restored as version ${made.version}.`, `Versão ${version} voltou como versão ${made.version}.`));
    },
  });
  return (
    <Dialog open variant="drawer" title={tr("Version history", "Histórico de versões")} onClose={onClose}>
      {versions.data === undefined ? (
        versions.error ? (
          <ErrorBox error={versions.error} />
        ) : (
          <LoadingRows rows={4} />
        )
      ) : (
        <ol className="space-y-3 text-[13px]">
          {versions.data.data.map((v) => (
            <li key={v.version} className="flex gap-3 rounded-lg border border-border-soft px-3 py-2.5">
              <History className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden="true" />
              <div className="min-w-0 flex-1">
                <p className="font-bold">
                  v{v.version}{" "}
                  <span className="font-normal text-muted">
                    · {v.via_agent ? tr(`AI, requested by ${v.author_name}`, `IA, a pedido de ${v.author_name}`) : v.author_name} · <RelativeTime value={v.created_at} />
                  </span>
                </p>
                <p className="text-muted">{v.note}</p>
              </div>
              {v.version === dashboard.version ? (
                <Badge tone="green">{tr("Current", "Atual")}</Badge>
              ) : dashboard.can_edit ? (
                <Button size="sm" variant="ghost" busy={restore.isPending && restore.variables === v.version} onClick={() => restore.mutate(v.version)}>
                  {tr("Restore", "Restaurar")}
                </Button>
              ) : null}
            </li>
          ))}
        </ol>
      )}
      {restore.error && <InlineError error={restore.error} />}
    </Dialog>
  );
}

export function SourcesDrawer({ dashboard, onClose }: { dashboard: Dashboard; onClose: () => void }) {
  const { tr } = useI18n();
  const stored = [
    { icon: Database, what: tr("Definition", "Definição"), how: tr("In the platform database, versioned.", "No banco da plataforma, com versões.") },
    { icon: Shield, what: tr("Results", "Resultados"), how: tr("Not persisted; only encrypted cache for up to 5 min.", "Não ficam guardados; só cache cifrado de até 5 min.") },
    { icon: Lock, what: tr("Evidence snapshot", "Foto para evidência"), how: tr("On demand, encrypted for 90 days.", "Sob pedido, cifrada por 90 dias.") },
    { icon: KeyRound, what: tr("Credentials", "Credenciais"), how: tr("Never in the dashboard; kept in the gateway.", "Nunca no dashboard; ficam no gateway.") },
  ];
  return (
    <Dialog open variant="drawer" title={tr("Sources & security", "Fontes e segurança")} onClose={onClose}>
      <div className="space-y-5 text-[13px]">
        <section className="space-y-2">
          <h3 className="font-extrabold">
            {tr("Saved queries", "Consultas salvas")}{" "}
            <InfoTip label={tr("About queries", "Sobre as consultas")}>{tr('Runs in the gateway "dashboard" lane under admin limits.', "Rodam na fila “dashboard” do gateway, com os limites do admin.")}</InfoTip>
          </h3>
          {dashboard.spec.consultas.map((query) => (
            <div key={query.id} className="space-y-1.5 rounded-lg border border-border-soft px-3 py-2.5">
              <p className="font-bold">
                {query.conector.toUpperCase()} · {query.acao} <span className="font-mono text-xs font-normal text-muted">{query.id}</span>
              </p>
              <p className="text-xs text-muted">
                {query.edges ? `Edges: ${query.edges === "todos" ? tr("all", "todos") : query.edges.map(edgeLabel).join(", ")}` : tr(`Connection ${query.conexao}`, `Conexão ${query.conexao}`)}
              </p>
              <pre className="max-h-56 overflow-auto rounded-md bg-surface-2 px-2.5 py-2 font-mono text-xs">{JSON.stringify(query.parametros, null, 2)}</pre>
            </div>
          ))}
        </section>
        <section className="space-y-2">
          <h3 className="font-extrabold">
            {tr("What is stored", "O que fica guardado")}{" "}
            <InfoTip label={tr("About storage", "Sobre o armazenamento")}>
              {tr("Cache lives on the server, isolated by viewer access, never in the browser. Snapshots only open for users who can reach all source connections.", "O cache fica no servidor, separado pelo acesso de quem consultou, nunca no navegador. A foto só abre para quem alcança todas as conexões de origem.")}
            </InfoTip>
          </h3>
          <ul className="space-y-2">
            {stored.map(({ icon: Icon, what, how }) => (
              <li key={what} className="flex gap-3">
                <Icon className="mt-0.5 size-4 shrink-0 text-primary-fg" aria-hidden="true" />
                <span>
                  <span className="font-bold">{what}.</span> <span className="text-muted">{how}</span>
                </span>
              </li>
            ))}
          </ul>
        </section>
        <section className="space-y-1">
          <h3 className="font-extrabold">{tr("Audit", "Auditoria")}</h3>
          <p className="text-muted">
            {tr("Creation, changes, sharing, CSV exports, and snapshots are logged.", "Criação, mudanças, compartilhamento, CSV e fotos ficam registrados.")}{" "}
            <InfoTip label={tr("About audit", "Sobre a auditoria")}>{tr("Query result data is never included in audit logs.", "Os dados das consultas não entram na auditoria.")}</InfoTip>
          </p>
        </section>
      </div>
    </Dialog>
  );
}

export function SnapshotDialog({ dashboard, filters, onClose }: { dashboard: Dashboard; filters: Record<string, unknown>; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const client = useQueryClient();
  const [note, setNote] = useState("");
  const save = useMutation({
    mutationFn: () => dashboardsApi.snapshot(dashboard.id, filters, note.trim()),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: dashboardKeys.snapshots(dashboard.id) });
      toast.success(tr("Snapshot saved: encrypted for 90 days.", "Foto guardada: cifrada, por 90 dias."));
      onClose();
    },
  });
  return (
    <Dialog
      open
      title={tr("Save evidence snapshot", "Guardar foto para evidência")}
      onClose={onClose}
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
      footer={
        <>
          <span className="flex-1" />
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit" variant="primary" size="md" busy={save.isPending} icon={<Camera className="size-3.5" aria-hidden="true" />}>
            {tr("Save snapshot", "Guardar foto")}
          </Button>
        </>
      }
    >
      <div className="space-y-3 text-[13px]">
        <p className="text-muted">
          {tr("Freezes current numbers with the active screen filters.", "Congela os números de agora, com os filtros da tela.")}{" "}
          <InfoTip label={tr("About snapshots", "Sobre a foto")}>
            {tr("Encrypted for 90 days and opens only for users who can reach all source connections.", "Fica cifrada por 90 dias e só abre para quem alcança todas as conexões de onde os dados vieram.")}
          </InfoTip>
        </p>
        <Field label={tr("What is it for", "Para que é")} optional hint={tr("For example, the incident item.", "Por exemplo, o item do incidente.")}>
          {(p) => <Input {...p} value={note} onChange={(e) => setNote(e.target.value)} maxLength={300} placeholder={tr("SEC-1902 · scan from staging", "SEG-1902 · varredura vinda da homologação")} />}
        </Field>
        {save.error && <InlineError error={save.error} />}
      </div>
    </Dialog>
  );
}

export function SnapshotsDrawer({ dashboard, onClose }: { dashboard: Dashboard; onClose: () => void }) {
  const { tr } = useI18n();
  const { me } = useSession();
  const toast = useToast();
  const [open, setOpen] = useState<string | null>(null);
  const list = useQuery({ queryKey: dashboardKeys.snapshots(dashboard.id), queryFn: () => dashboardsApi.snapshots(dashboard.id) });
  const remove = useMutation({
    mutationFn: (id: string) => dashboardsApi.removeSnapshot(id),
    onSuccess: () => {
      void list.refetch();
      toast.success(tr("Snapshot deleted.", "Foto apagada."));
    },
  });
  if (open) return <SnapshotView snapshotId={open} onClose={() => setOpen(null)} />;
  return (
    <Dialog open variant="drawer" title={tr("Evidence snapshots", "Fotos para evidência")} onClose={onClose}>
      {list.data === undefined ? (
        list.error ? (
          <ErrorBox error={list.error} />
        ) : (
          <LoadingRows rows={3} />
        )
      ) : list.data.data.length === 0 ? (
        <p className="text-[13px] text-muted">{tr('No snapshots yet. Save one from the dashboard "⋯" menu.', "Nenhuma foto. Guarde uma pelo menu “⋯” do dashboard.")}</p>
      ) : (
        <ul className="space-y-2 text-[13px]">
          {list.data.data.map((s) => (
            <li key={s.id} className="flex items-center gap-3 rounded-lg border border-border-soft px-3 py-2.5">
              <Camera className="size-4 shrink-0 text-muted" aria-hidden="true" />
              <span className="min-w-0 flex-1">
                <span className="block truncate font-bold">{s.note || s.title}</span>
                <span className="block text-xs text-muted">
                  {s.created_by_name} · <RelativeTime value={s.created_at} /> · v{s.version} · {tr("expires", "expira")} <RelativeTime value={s.expires_at} />
                </span>
              </span>
              <Button size="sm" onClick={() => setOpen(s.id)}>
                {tr("Open", "Abrir")}
              </Button>
              {(me.admin || s.created_by === me.subject) && (
                <Button size="sm" variant="danger-ghost" aria-label={tr("Delete snapshot", "Apagar foto")} icon={<Trash2 className="size-3.5" aria-hidden="true" />} onClick={() => remove.mutate(s.id)} />
              )}
            </li>
          ))}
        </ul>
      )}
    </Dialog>
  );
}

function SnapshotView({ snapshotId, onClose }: { snapshotId: string; onClose: () => void }) {
  const { tr } = useI18n();
  const snap = useQuery({ queryKey: ["dashboard-snapshot", snapshotId], queryFn: () => dashboardsApi.openSnapshot(snapshotId), staleTime: Number.POSITIVE_INFINITY });
  return (
    <Dialog open size="xl" title={snap.data ? tr(`Snapshot · ${snap.data.title}`, `Foto · ${snap.data.title}`) : tr("Snapshot", "Foto")} onClose={onClose}>
      {snap.data === undefined ? (
        snap.error ? (
          <ErrorBox error={snap.error} />
        ) : (
          <LoadingRows rows={4} />
        )
      ) : (
        <div className="space-y-4">
          <p className="rounded-lg bg-yellow-soft px-3 py-2 text-xs text-yellow-fg">
            {tr("Data frozen by", "Dados congelados por")} {snap.data.created_by_name} <RelativeTime value={snap.data.created_at} long /> (v{snap.data.version}).
            {snap.data.note ? ` ${snap.data.note}.` : ""}
          </p>
          <Blocks data={snap.data.data} wide />
        </div>
      )}
    </Dialog>
  );
}

export function DeleteDialog({ dashboard, onClose, onDeleted }: { dashboard: Dashboard; onClose: () => void; onDeleted: () => void }) {
  const { t, tr } = useI18n();
  const remove = useMutation({ mutationFn: () => dashboardsApi.remove(dashboard.id), onSuccess: onDeleted });
  return (
    <Dialog
      open
      size="sm"
      title={tr("Delete dashboard?", "Excluir dashboard?")}
      onClose={onClose}
      footer={
        <>
          <span className="flex-1" />
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="danger" busy={remove.isPending} onClick={() => remove.mutate()}>
            {t("common.delete")}
          </Button>
        </>
      }
    >
      <p className="text-[13px] text-muted">
        {tr(`"${dashboard.title}" will be hidden from everyone and kept in trash for 30 days before permanent deletion.`, `“${dashboard.title}” some para todos e fica 30 dias na lixeira antes de ser apagado.`)}
      </p>
      {remove.error && <InlineError error={remove.error} />}
    </Dialog>
  );
}
