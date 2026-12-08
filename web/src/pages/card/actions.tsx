import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import type { Criterion } from "../../api/normalize";
import type { ModelChoice } from "../../api/models";
import { api } from "../../api/platform";
import type { Card, CardAction, CheckStatus, DevResult } from "../../api/types";
import { ModelPicker } from "../../components/ModelPicker";
import { InlineError } from "../../components/QueryState";
import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Input, Select, Textarea } from "../../components/ui/field";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { ACTION_ORDER, REQUIRED_CHECKS } from "../../lib/labels";
import { invalidateCards, keys, queryClient } from "../../lib/queries";

const POSITIVE: CardAction[] = ["approve_spec", "approve_plan", "run_execution", "approve_release", "set_pr", "retry"];
const COMMENT_REQUIRED: CardAction[] = ["request_changes", "reject"];
/** Actions that start an AI run: they take an optional model ("Run with…"). */
const RUNS_AI: CardAction[] = ["run_execution", "retry", "request_changes"];
// Same limits as harness/platform/models.py (CheckIn, DevEvidence, PullRequest).
const HTTPS_URL = /^https:\/\/[^\s/@]+(\/\S*)?$/i;
const CHECK_NAME = /^[a-z][a-z0-9_-]{0,39}$/;
const SHA = /^[0-9a-f]{7,40}$/;
const CRITERION = /^CA-\d{2}$/;

type Tr = (en: string, ptBr: string) => string;

function actionLabel(action: CardAction, tr: Tr): string {
  switch (action) {
    case "approve_spec":
      return tr("Approve spec", "Aprovar spec");
    case "request_changes":
      return tr("Request changes", "Pedir ajustes");
    case "run_execution":
      return tr("Run with team AI", "Executar com a IA do time");
    case "approve_plan":
      return tr("Approve plan", "Aprovar plano");
    case "set_pr":
      return tr("Link PR", "Registrar PR");
    case "record_check":
      return tr("Record check", "Registrar check");
    case "record_dev_evidence":
      return tr("Record dev evidence", "Registrar evidência de dev");
    case "approve_release":
      return tr("Approve for production", "Aprovar para produção");
    case "reject":
      return tr("Reject", "Rejeitar");
    case "retry":
      return tr("Try again", "Tentar de novo");
  }
}

function actionDescription(action: CardAction, tr: Tr): string {
  switch (action) {
    case "approve_spec":
      return tr("The spec moves to execution with the team's AI.", "A spec segue para a execução com a IA do time.");
    case "request_changes":
      return tr("The card returns to refinement with your comment.", "O card volta para o refinamento com o seu comentário.");
    case "run_execution":
      return tr("AI generates the plan and opens the PR from the approved spec.", "A IA gera o plano e abre o PR a partir da spec aprovada.");
    case "approve_plan":
      return tr("The AI writes the code on a draft pull request.", "A IA escreve o código num pull request em rascunho.");
    case "set_pr":
      return tr("Once the PR is linked, the card enters the quality gate.", "Com o PR registrado, o card entra no quality gate.");
    case "record_check":
      return tr("Only for repositories without GitHub (manual entry).", "Só para repositórios sem GitHub (registro manual).");
    case "record_dev_evidence":
      return tr("Report the result of each criterion in dev.", "Informe o resultado de cada critério em dev.");
    case "approve_release":
      return tr("Confirms the card is ready for production.", "Confirma que o card pode ir para produção.");
    case "reject":
      return tr("The card is cancelled. Explain why.", "O card é cancelado. Explique o motivo.");
    case "retry":
      return tr("Re-runs the failed AI step.", "Reexecuta a etapa de IA que falhou.");
  }
}

const CHECK_STATUSES: CheckStatus[] = ["pending", "pass", "fail"];

function checkStatusLabel(status: CheckStatus, tr: Tr): string {
  switch (status) {
    case "pending":
      return tr("Pending", "Pendente");
    case "pass":
      return tr("Passed", "Aprovado");
    case "fail":
      return tr("Failed", "Falhou");
  }
}

function checkNameLabel(name: string, tr: Tr): string {
  if (name === "tests") return tr("Tests", "Testes");
  if (name === "sast") return "SAST";
  if (name === "review") return tr("Code review", "Revisão de código");
  return name;
}

export function allowedActions(card: Card): CardAction[] {
  const allowed = new Set(card.allowed_actions ?? []);
  return ACTION_ORDER.filter((action) => allowed.has(action));
}

/** Allowed actions as contextual buttons; each opens its own dialog. */
export function ActionBar({ card, criteria, compact, className }: { card: Card; criteria: Criterion[]; compact?: boolean; className?: string }) {
  const { tr } = useI18n();
  const [active, setActive] = useState<CardAction | null>(null);
  const actions = allowedActions(card);
  if (!actions.length) return null;
  const primary = actions.find((action) => POSITIVE.includes(action));
  return (
    <div className={cn("flex flex-wrap items-center gap-1.5", className)}>
      {actions.map((action) => (
        <Button
          key={action}
          size={compact ? "sm" : "md"}
          variant={action === primary ? "solid" : action === "reject" ? "danger-ghost" : "outline"}
          onClick={() => setActive(action)}
        >
          {actionLabel(action, tr)}
        </Button>
      ))}
      {active && <ActionDialog key={active} action={active} card={card} criteria={criteria} onClose={() => setActive(null)} />}
    </div>
  );
}

interface ResultRow extends DevResult {
  uid: number;
}

let nextRowId = 0;
const row = (criterion: string): ResultRow => ({ uid: ++nextRowId, criterion, status: "pass", detail: "" });

function ActionDialog({ action, card, criteria, onClose }: { action: CardAction; card: Card; criteria: Criterion[]; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [comment, setComment] = useState("");
  const [prUrl, setPrUrl] = useState(card.pr_url ?? "");
  const [check, setCheck] = useState({ name: "tests", custom: "", status: "pass" as CheckStatus, url: "", summary: "" });
  const [sha, setSha] = useState("");
  const [results, setResults] = useState<ResultRow[]>(() => {
    const dev = criteria.filter((criterion) => criterion.verification === "dev");
    return (dev.length ? dev : criteria).map((criterion) => row(criterion.id));
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [touched, setTouched] = useState(false);
  const [modelChoice, setModelChoice] = useState<ModelChoice | null>(null);
  const needsComment = COMMENT_REQUIRED.includes(action);

  const validate = (): string | null => {
    if (needsComment && !comment.trim()) return "comment";
    if (action === "set_pr" && !HTTPS_URL.test(prUrl.trim())) return "pr";
    if (action === "record_check" && check.name === "outro" && !CHECK_NAME.test(check.custom.trim())) return "check";
    if (action === "record_check" && check.url.trim() && !HTTPS_URL.test(check.url.trim())) return "check_url";
    if (action === "record_dev_evidence" && sha.trim() && !SHA.test(sha.trim().toLowerCase())) return "sha";
    if (action === "record_dev_evidence" && (!results.length || results.some((r) => !CRITERION.test(r.criterion.trim().toUpperCase())))) return "evidence";
    return null;
  };
  const invalid = touched ? validate() : null;

  const data = (): Record<string, unknown> | undefined => {
    if (RUNS_AI.includes(action)) return modelChoice ? { model: modelChoice.model, provider_id: modelChoice.provider_id } : undefined;
    // The version the reviewer read: a newer one the AI wrote meanwhile is refused (ADR 0008).
    if (action === "approve_spec") {
      const spec = card.artifacts?.spec;
      return spec ? { version: spec.version } : undefined;
    }
    // The plan version the person read: approving authorizes the AI's pushes for that version only.
    if (action === "approve_plan") {
      const plan = card.artifacts?.plan;
      return plan ? { version: plan.version } : undefined;
    }
    if (action === "set_pr") return { pr_url: prUrl.trim() };
    if (action === "record_check")
      return {
        name: check.name === "outro" ? check.custom.trim() : check.name,
        status: check.status,
        ...(check.url.trim() ? { url: check.url.trim() } : {}),
        ...(check.summary.trim() ? { summary: check.summary.trim() } : {}),
      };
    if (action === "record_dev_evidence")
      return {
        ...(sha.trim() ? { sha: sha.trim().toLowerCase() } : {}),
        results: results.map((r) => ({ criterion: r.criterion.trim().toUpperCase(), status: r.status, detail: r.detail.trim() })),
      };
    return undefined;
  };

  const label = actionLabel(action, tr);

  const submit = async () => {
    setTouched(true);
    if (validate()) return;
    setBusy(true);
    setError(null);
    try {
      const payload = data();
      const updated = await api.cardAction(card.key, { action, ...(comment.trim() ? { comment: comment.trim() } : {}), ...(payload ? { data: payload } : {}) });
      if (updated && typeof updated === "object" && "key" in updated) queryClient.setQueryData(keys.card(card.key), updated);
      void queryClient.invalidateQueries({ queryKey: keys.card(card.key) });
      invalidateCards();
      toast.success(`${label}: ${tr("done.", "feito.")}`);
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  const update = (uid: number, patch: Partial<DevResult>) => setResults((list) => list.map((item) => (item.uid === uid ? { ...item, ...patch } : item)));

  return (
    <Dialog
      open
      title={label}
      onClose={onClose}
      onSubmit={() => void submit()}
      size={action === "record_dev_evidence" ? "lg" : "md"}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant={action === "reject" ? "danger" : "solid"} busy={busy}>
            {label}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <p className="text-[13px] text-muted">{actionDescription(action, tr)}</p>
        {RUNS_AI.includes(action) && (
          <div className="flex flex-wrap items-center gap-2 text-[13px]">
            <span className="font-bold">{tr("Run with", "Executar com")}</span>
            <ModelPicker
              area="engineering"
              protocol="openai"
              teamId={card.team?.id}
              value={modelChoice}
              onChange={setModelChoice}
              label={tr("Model", "Modelo")}
              defaultLabel={tr("Team default model", "Modelo padrão do time")}
              compact
            />
          </div>
        )}
        {action === "set_pr" && (
          <Field label={tr("PR link", "Link do PR")} error={invalid === "pr" ? tr("Enter a valid https URL.", "Informe uma URL https válida.") : null}>
            {(control) => <Input {...control} type="url" mono autoFocus value={prUrl} onChange={(e) => setPrUrl(e.target.value)} placeholder="https://github.com/org/repo/pull/123" />}
          </Field>
        )}
        {action === "record_check" && (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Field label={tr("Check", "Check")}>
              {(control) => (
                <Select {...control} value={check.name} onChange={(e) => setCheck({ ...check, name: e.target.value })}>
                  {REQUIRED_CHECKS.map((name) => (
                    <option key={name} value={name}>
                      {checkNameLabel(name, tr)} ({name})
                    </option>
                  ))}
                  <option value="outro">{tr("Other…", "Outro…")}</option>
                </Select>
              )}
            </Field>
            <Field label="Status">
              {(control) => (
                <Select {...control} value={check.status} onChange={(e) => setCheck({ ...check, status: e.target.value as CheckStatus })}>
                  {CHECK_STATUSES.map((status) => (
                    <option key={status} value={status}>
                      {checkStatusLabel(status, tr)}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            {check.name === "outro" && (
              <Field
                className="sm:col-span-2"
                label={tr("Check name", "Nome do check")}
                error={invalid === "check" ? tr("Lowercase letters, numbers, _ or -, starting with a letter.", "Letras minúsculas, números, _ ou -, começando por letra.") : null}
              >
                {(control) => <Input {...control} mono value={check.custom} onChange={(e) => setCheck({ ...check, custom: e.target.value })} />}
              </Field>
            )}
            <Field className="sm:col-span-2" label="Link" optional error={invalid === "check_url" ? tr("Use an https link.", "Use um link https.") : null}>
              {(control) => <Input {...control} type="url" value={check.url} onChange={(e) => setCheck({ ...check, url: e.target.value })} placeholder="https://ci.example.com/run/42" />}
            </Field>
            <Field className="sm:col-span-2" label={tr("Summary", "Resumo")} optional>
              {(control) => <Textarea {...control} rows={2} value={check.summary} onChange={(e) => setCheck({ ...check, summary: e.target.value })} />}
            </Field>
          </div>
        )}
        {action === "record_dev_evidence" && (
          <div className="space-y-3">
            <Field label="Commit (SHA)" optional error={invalid === "sha" ? tr("Use 7 to 40 hexadecimal characters.", "Use de 7 a 40 caracteres hexadecimais.") : null}>
              {(control) => <Input {...control} mono maxLength={40} value={sha} onChange={(e) => setSha(e.target.value)} />}
            </Field>
            {invalid === "evidence" && (
              <p role="alert" className="text-xs font-semibold text-critical-fg">
                {tr("Include at least one criterion, each in CA-NN format (two digits).", "Inclua ao menos um critério, cada um no formato CA-NN (dois dígitos).")}
              </p>
            )}
            {results.map((result) => (
              <fieldset key={result.uid} className="grid grid-cols-[96px_120px_minmax(0,1fr)_28px] items-end gap-2">
                <legend className="sr-only">
                  {tr("Criterion", "Critério")} {result.criterion}
                </legend>
                <Field label={tr("Criterion", "Critério")}>
                  {(control) => <Input {...control} mono value={result.criterion} onChange={(e) => update(result.uid, { criterion: e.target.value })} />}
                </Field>
                <Field label={tr("Result", "Resultado")}>
                  {(control) => (
                    <Select {...control} value={result.status} onChange={(e) => update(result.uid, { status: e.target.value as DevResult["status"] })}>
                      <option value="pass">{tr("Passed", "Passou")}</option>
                      <option value="fail">{tr("Failed", "Falhou")}</option>
                    </Select>
                  )}
                </Field>
                <Field label={tr("Detail", "Detalhe")}>
                  {(control) => <Input {...control} value={result.detail} onChange={(e) => update(result.uid, { detail: e.target.value })} placeholder={tr("How it was verified", "Como foi verificado")} />}
                </Field>
                <button
                  type="button"
                  className="mb-0.5 inline-flex size-7 items-center justify-center rounded-md text-muted hover:bg-critical-soft hover:text-critical-fg"
                  aria-label={tr(`Remove ${result.criterion}`, `Remover ${result.criterion}`)}
                  onClick={() => setResults((list) => list.filter((item) => item.uid !== result.uid))}
                >
                  <Trash2 className="size-4" aria-hidden="true" />
                </button>
              </fieldset>
            ))}
            <Button variant="ghost" size="sm" icon={<Plus className="size-3.5" aria-hidden="true" />} onClick={() => setResults((list) => [...list, row(`CA-${String(list.length + 1).padStart(2, "0")}`)])}>
              {tr("Add criterion", "Adicionar critério")}
            </Button>
          </div>
        )}
        <Field label={tr("Comment", "Comentário")} optional={!needsComment} error={invalid === "comment" ? tr("A comment is required for this action.", "O comentário é obrigatório para esta ação.") : null}>
          {(control) => (
            <Textarea
              {...control}
              rows={needsComment ? 5 : 3}
              maxLength={5000}
              autoFocus={needsComment}
              value={comment}
              onChange={(e) => setComment(e.target.value)}
              placeholder={needsComment ? tr("What needs to change and why", "O que precisa mudar e por quê") : tr("Optional", "Opcional")}
            />
          )}
        </Field>
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}
