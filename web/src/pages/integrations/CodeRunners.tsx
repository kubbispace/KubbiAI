// ADR 0016: the runners that run the Chat's code. A person sees and removes their own computers
// (Preferences); the admin sees the cluster's pool and everyone's computers, creates pool tokens and
// may turn personal computers off for the organization (Integrations).
import { useQuery } from "@tanstack/react-query";
import { Copy, Laptop, Server, Trash2 } from "lucide-react";
import { useState } from "react";
import { type CodeRunner, code } from "../../api/code";
import { InfoTip } from "../../components/InfoTip";
import { InlineError, LoadingRows } from "../../components/QueryState";
import { RelativeTime } from "../../components/RelativeTime";
import { StatusDot } from "../../components/StatusDot";
import { Button, IconButton } from "../../components/ui/button";
import { Field, Input, Switch } from "../../components/ui/field";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { messageOf } from "../../lib/errors";
import { queryClient } from "../../lib/queries";

const PAGE = 15;

function Command({ text }: { text: string }) {
  const { tr } = useI18n();
  const toast = useToast();
  return (
    <div className="flex items-center gap-2 rounded-md border border-border-soft bg-surface-2 px-2.5 py-1.5">
      <code className="min-w-0 flex-1 truncate font-mono text-xs">{text}</code>
      <IconButton
        label={tr("Copy command", "Copiar comando")}
        onClick={() => {
          void navigator.clipboard?.writeText(text).then(() => toast.success(tr("Command copied.", "Comando copiado.")));
        }}
      >
        <Copy className="size-3.5" aria-hidden="true" />
      </IconButton>
    </div>
  );
}

function RunnerRow({ runner, onRemove, owner }: { runner: CodeRunner; onRemove: () => void; owner?: string }) {
  const { tr } = useI18n();
  const Icon = runner.kind === "cluster" ? Server : Laptop;
  return (
    <li className="flex items-center gap-2.5 px-1 py-2 text-[13px]">
      <StatusDot tone={runner.online ? "green" : "gray"} label={runner.online ? "online" : "offline"} />
      <Icon className="size-4 shrink-0 text-muted" aria-hidden="true" />
      <span className="min-w-0 flex-1">
        <span className="block truncate font-bold">{runner.name}</span>
        <span className="block truncate text-xs text-subtle">
          {[owner, runner.runtime, runner.kind === "cluster" && runner.processes ? `${runner.processes} ${runner.processes === 1 ? "pod" : "pods"}` : null, runner.last_seen ? null : tr("never connected", "nunca conectou")].filter(Boolean).join(" · ")}
          {runner.last_seen && (
            <>
              {owner || runner.runtime ? " · " : ""}
              {tr("seen", "visto")} <RelativeTime value={runner.last_seen} />
            </>
          )}
        </span>
      </span>
      <IconButton label={tr(`Remove ${runner.name}`, `Remover ${runner.name}`)} onClick={onRemove}>
        <Trash2 className="size-4" aria-hidden="true" />
      </IconButton>
    </li>
  );
}

function useRemove() {
  const { tr } = useI18n();
  const toast = useToast();
  return async (runner: CodeRunner) => {
    if (!window.confirm(tr(`Remove ${runner.name}? It stops receiving code immediately.`, `Remover ${runner.name}? Ele para de receber código na hora.`))) return;
    try {
      await code.revoke(runner.id);
      void queryClient.invalidateQueries({ queryKey: ["code"] });
      toast.success(tr(`${runner.name} removed.`, `${runner.name} removido.`));
    } catch (error) {
      toast.error(messageOf(error));
    }
  };
}

/** Preferences: this person's machines. */
export function MyComputers() {
  const { tr } = useI18n();
  const mine = useQuery({ queryKey: ["code", "mine"], queryFn: code.mine, refetchInterval: 30_000, retry: false });
  const remove = useRemove();
  if (mine.isPending) return <LoadingRows rows={2} />;
  if (mine.error) return <InlineError error={mine.error} />;
  if (!mine.data.local_allowed) return <p className="text-[13px] text-subtle">{tr("Personal machines are disabled by the administrator.", "O admin desligou o uso do computador pessoal.")}</p>;
  return (
    <div className="space-y-3 text-[13px]">
      <p className="flex items-center gap-1 text-muted">
        {tr("Run in your terminal so Chat can use this machine when the cluster is busy.", "Rode no terminal para o Chat usar este computador quando o cluster estiver cheio.")}
        <InfoTip label={tr("How it works", "Como funciona")}>
          {tr(
            "Requires Podman or Docker. Each snippet runs in a read-only, network-isolated container without access to your files; your machine only runs your own conversations.",
            "Precisa do Podman ou Docker. Cada código roda num container sem rede, só leitura e sem acesso aos seus arquivos; o computador recebe só as suas conversas.",
          )}
        </InfoTip>
      </p>
      <Command text="kubbi runner" />
      {mine.data.data.length > 0 && (
        <ul className="divide-y divide-border-soft">
          {mine.data.data.map((runner) => (
            <RunnerRow key={runner.id} runner={runner} onRemove={() => void remove(runner)} />
          ))}
        </ul>
      )}
    </div>
  );
}

/** Integrations (admin): the pool, personal machines, and the switch. */
export function CodeRunnersSection() {
  const { t, tr } = useI18n();
  const toast = useToast();
  const pool = useQuery({ queryKey: ["code", "pool"], queryFn: code.pool, refetchInterval: 15_000, retry: false });
  const remove = useRemove();
  const [name, setName] = useState("");
  const [created, setCreated] = useState<{ name: string; token: string } | null>(null);
  const [term, setTerm] = useState("");
  const [shown, setShown] = useState(PAGE);
  const [image, setImage] = useState<string | null>(null);
  if (pool.isPending) return <LoadingRows rows={3} />;
  if (pool.error) return <InlineError error={pool.error} />;
  const { cluster, local_allowed: allowed } = pool.data;
  const clusterRunners = pool.data.data.filter((r) => r.kind === "cluster");
  const people = pool.data.data.filter((r) => r.kind === "pessoal" && `${r.name} ${r.subject ?? ""}`.toLowerCase().includes(term.trim().toLowerCase()));
  const toggle = async (value: boolean) => {
    try {
      await code.setLocalAllowed(value);
      void queryClient.invalidateQueries({ queryKey: ["code"] });
    } catch (error) {
      toast.error(messageOf(error));
    }
  };
  const saveImage = async () => {
    try {
      await code.setImage((image ?? "").trim() || null);
      setImage(null);
      void queryClient.invalidateQueries({ queryKey: ["code"] });
      toast.success(tr("Approved image saved.", "Imagem aprovada salva."));
    } catch (error) {
      toast.error(messageOf(error));
    }
  };
  const createPool = async () => {
    try {
      const made = await code.createPool(name.trim());
      setCreated({ name: made.runner.name, token: made.token });
      setName("");
      void queryClient.invalidateQueries({ queryKey: ["code"] });
    } catch (error) {
      toast.error(messageOf(error));
    }
  };
  return (
    <div className="space-y-5 text-[13px]">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
        <span>
          Cluster: <strong>{cluster.busy}</strong> {tr("of", "de")} <strong>{cluster.slots}</strong> {tr("slots busy", "vagas ocupadas")} · {cluster.online}{" "}
          {cluster.online === 1 ? tr("process", "processo") : tr("processes", "processos")} online
        </span>
        <span className="flex items-center gap-2">
          <Switch checked={allowed} onChange={(v) => void toggle(v)} label={tr("Allow personal machines", "Permitir no computador pessoal")} showLabel />
          <InfoTip label={tr("About personal machines", "Sobre computadores pessoais")}>
            {tr(
              "When the cluster is full, a user's code can run on their own machine in a network-isolated container. When off, only the cluster runs code.",
              "Quando o cluster está cheio, o código da pessoa pode rodar no computador dela, num container sem rede. Desligado, só o cluster roda.",
            )}
          </InfoTip>
        </span>
      </div>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void saveImage();
        }}
      >
        <Field
          label={
            <span className="inline-flex items-center gap-1">
              {tr("Approved image", "Imagem aprovada")}
              <InfoTip label={tr("About the image", "Sobre a imagem")}>
                {tr(
                  "Container image where code runs, including preinstalled libraries (pandas, matplotlib…). Runners pull it once. Blank uses each runner's default.",
                  "A imagem em que o código roda, com as bibliotecas (pandas, matplotlib…). Os runners baixam uma vez. Vazio: a padrão de cada runner.",
                )}
              </InfoTip>
            </span>
          }
          className="min-w-72 flex-1"
        >
          {(c) => <Input {...c} value={image ?? pool.data.image ?? ""} onChange={(e) => setImage(e.target.value)} placeholder="ghcr.io/kubbispace/kubbiai-sandbox:latest" maxLength={300} />}
        </Field>
        <Button type="submit" size="sm" variant="solid" disabled={image === null}>
          {t("common.save")}
        </Button>
      </form>
      <section className="space-y-2">
        <h3 className="text-xs font-bold text-muted uppercase">{tr("Cluster pool", "Pool do cluster")}</h3>
        {clusterRunners.length > 0 && (
          <ul className="divide-y divide-border-soft">
            {clusterRunners.map((runner) => (
              <RunnerRow key={runner.id} runner={runner} onRemove={() => void remove(runner)} />
            ))}
          </ul>
        )}
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void createPool();
          }}
        >
          <Field label={tr("New pool runner", "Novo runner do pool")} className="min-w-56 flex-1">
            {(c) => <Input {...c} value={name} onChange={(e) => setName(e.target.value)} placeholder="pool-zone-1" maxLength={80} />}
          </Field>
          <Button type="submit" size="sm" variant="solid" disabled={!name.trim()}>
            {tr("Generate token", "Gerar token")}
          </Button>
        </form>
        {created && (
          <div className="space-y-1.5 rounded-md border border-yellow-2 bg-yellow-soft p-2.5">
            <p className="font-bold">{tr(`Token for ${created.name} (shown once)`, `Token de ${created.name} (aparece só agora)`)}</p>
            <Command text={created.token} />
            <Command text="kubbi runner --token-file /run/secrets/runner --isolation process" />
          </div>
        )}
      </section>
      <section className="space-y-2">
        <h3 className="text-xs font-bold text-muted uppercase">{tr("Personal machines", "Computadores das pessoas")}</h3>
        <Input value={term} onChange={(e) => setTerm(e.target.value)} placeholder={tr("Search person or machine…", "Buscar pessoa ou computador…")} aria-label={tr("Search machine", "Buscar computador")} />
        {people.length === 0 ? (
          <p className="text-subtle">{term ? tr("None matching that name.", "Nenhum com esse nome.") : tr("No one has registered a machine yet.", "Ninguém registrou um computador ainda.")}</p>
        ) : (
          <ul className="divide-y divide-border-soft">
            {people.slice(0, shown).map((runner) => (
              <RunnerRow key={runner.id} runner={runner} owner={runner.subject ?? undefined} onRemove={() => void remove(runner)} />
            ))}
          </ul>
        )}
        {people.length > shown && (
          <Button size="sm" variant="ghost" onClick={() => setShown(shown + PAGE)}>
            {t("common.show_more", { count: people.length - shown })}
          </Button>
        )}
      </section>
    </div>
  );
}
