import { useState } from "react";
import { api } from "../api/platform";
import type { Id, Product } from "../api/types";
import { useSession } from "../context/session";
import { useI18n } from "../i18n";
import { keys, queryClient, useRepos } from "../lib/queries";
import { InlineError } from "./QueryState";
import { Button } from "./ui/button";
import { Dialog } from "./ui/dialog";
import { Field, Input, Select, Textarea } from "./ui/field";

/**
 * "Register product" as a modal, usable inside any flow (create item, AI pipeline, space settings):
 * key, name, owner team and the team's GitHub repositories. Only tech leads (or admin) can create.
 */
export function ProductDialog({ teamId, onClose, onCreated }: { teamId?: Id | null; onClose: () => void; onCreated?: (product: Product) => void }) {
  const { t, tr } = useI18n();
  const { managedTeams } = useSession();
  const [form, setForm] = useState({ key: "", name: "", team: String(teamId ?? managedTeams[0]?.id ?? ""), dev_workflow: "", verify_check: "", reposText: "" });
  const [repos, setRepos] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const available = useRepos(form.team || undefined);
  const keyValid = /^[A-Z][A-Z0-9]{1,9}$/.test(form.key) && form.key !== "REQ";
  const submit = async () => {
    const team = managedTeams.find((t) => String(t.id) === form.team);
    if (!keyValid || !form.name.trim()) return;
    const chosen = available.data ? repos : form.reposText.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    setBusy(true);
    try {
      const created = await api.createProduct({
        key: form.key,
        name: form.name.trim(),
        ...(team ? { team_id: team.id } : {}),
        repos: chosen,
        ...(form.dev_workflow.trim() ? { dev_workflow: form.dev_workflow.trim() } : {}),
        ...(form.verify_check.trim() ? { verify_check: form.verify_check.trim() } : {}),
      });
      void queryClient.invalidateQueries({ queryKey: keys.teams });
      void queryClient.invalidateQueries({ queryKey: keys.products });
      void queryClient.invalidateQueries({ queryKey: keys.me });
      onCreated?.(created);
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      size="lg"
      title={tr("Register product", "Cadastrar produto")}
      onClose={onClose}
      onSubmit={() => void submit()}
      footer={
        <>
          <Button onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit" variant="primary" size="md" busy={busy}>
            {tr("Register product", "Cadastrar produto")}
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Field
          label={tr("Key", "Chave")}
          hint={tr("Prefix for item keys (e.g., SOC-12).", "Prefixo das chaves dos itens (ex.: SOC-12).")}
          error={form.key && !keyValid ? (form.key === "REQ" ? tr("REQ is reserved.", "REQ é reservada.") : tr("Start with a letter, 2 to 10 characters.", "Letra inicial e 2 a 10 caracteres.")) : null}
        >
          {(c) => <Input {...c} mono autoFocus maxLength={10} value={form.key} onChange={(e) => setForm({ ...form, key: e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, "") })} placeholder="SOC" />}
        </Field>
        <Field label={tr("Name", "Nome")}>{(c) => <Input {...c} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />}</Field>
        <Field className="sm:col-span-2" label={tr("Owner team", "Time dono")}>
          {(c) => (
            <Select {...c} value={form.team} onChange={(e) => { setForm({ ...form, team: e.target.value }); setRepos([]); }}>
              {managedTeams.map((teamItem) => (
                <option key={String(teamItem.id)} value={String(teamItem.id)}>
                  {teamItem.name}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <fieldset className="sm:col-span-2">
          <legend className="mb-1 text-[13px] font-bold">{tr("Repositories", "Repositórios")}</legend>
          {available.data ? (
            available.data.length ? (
              <div className="grid grid-cols-1 max-h-48 gap-1 overflow-y-auto rounded-md border border-border-soft p-2 sm:grid-cols-2">
                {available.data.map((repo) => (
                  <label key={repo.full_name} className="flex items-center gap-2 font-mono text-xs">
                    <input type="checkbox" className="size-4 accent-primary" checked={repos.includes(repo.full_name)} onChange={(e) => setRepos((list) => (e.target.checked ? [...list, repo.full_name] : list.filter((r) => r !== repo.full_name)))} />
                    {repo.full_name}
                  </label>
                ))}
              </div>
            ) : (
              <p className="text-xs text-muted">{tr("This team has no synced GitHub repositories.", "O time não tem repositórios sincronizados do GitHub.")}</p>
            )
          ) : (
            <Textarea mono rows={3} value={form.reposText} onChange={(e) => setForm({ ...form, reposText: e.target.value })} placeholder={tr("org/repository (one per line)", "org/repositorio (um por linha)")} aria-label={tr("Repositories, one per line", "Repositórios, um por linha")} />
          )}
        </fieldset>
        <Field label={tr("Dev deploy workflow", "Workflow de deploy em dev")} optional>{(c) => <Input {...c} mono value={form.dev_workflow} onChange={(e) => setForm({ ...form, dev_workflow: e.target.value })} placeholder="deploy-dev.yml" />}</Field>
        <Field label={tr("Dev verification check", "Check de verificação em dev")} optional>{(c) => <Input {...c} mono value={form.verify_check} onChange={(e) => setForm({ ...form, verify_check: e.target.value })} placeholder="verify-dev" />}</Field>
      </div>
      <div className="pt-3">
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}
