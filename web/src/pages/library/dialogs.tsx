import { useQuery } from "@tanstack/react-query";
import { Eye, FileUp, Pencil } from "lucide-react";
import { type DragEvent, useState } from "react";
import { useNavigate } from "react-router-dom";
import { type KnowledgeReview, type KnowledgeScope, knowledge, type ResourceDetail, type ResourceKind } from "../../api/knowledge";
import { InfoTip } from "../../components/InfoTip";
import { LineDiff } from "../../components/LineDiff";
import { Markdown } from "../../components/Markdown";
import { Avatar } from "../../components/Person";
import { ErrorBox, InlineError, LoadingRows } from "../../components/QueryState";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Input, Select, Textarea } from "../../components/ui/field";
import { useSession } from "../../context/session";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { formatDateTime } from "../../lib/format";
import { queryClient } from "../../lib/queries";
import { kindLabel, knowledgeKeys, scopeHelp, scopeLabel } from "./shared";

const MAX_BYTES = 20 * 1024 * 1024;
const ACCEPT = ".md,.markdown,.txt,.html,.htm,.json,.yaml,.yml,.pdf,.docx";
const SKILL_DESCRIPTION_MAX = 300;

const refresh = () => void queryClient.invalidateQueries({ queryKey: ["knowledge"] });

/* ---------- Drop zone ---------- */

export function DropZone({ file, onFile, compact }: { file: File | null; onFile: (file: File) => void; compact?: boolean }) {
  const { locale, tr } = useI18n();
  const [over, setOver] = useState(false);
  const onDrop = (event: DragEvent<HTMLLabelElement>) => {
    event.preventDefault();
    setOver(false);
    const dropped = event.dataTransfer.files[0];
    if (dropped) onFile(dropped);
  };
  return (
    <label
      onDragOver={(event) => {
        event.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={onDrop}
      className={cn(
        "flex cursor-pointer flex-col items-center justify-center gap-1.5 rounded-lg border-2 border-dashed text-center transition-colors focus-within:outline-2 focus-within:outline-primary",
        compact ? "px-4 py-4" : "px-6 py-8",
        over ? "border-primary bg-primary-soft" : "border-border hover:bg-hover",
      )}
    >
      <FileUp className="size-6 text-primary-fg" aria-hidden="true" />
      <span className="text-[13px] font-bold">{file ? file.name : tr("Drop file here or click to browse", "Arraste o arquivo aqui ou clique para escolher")}</span>
      <span className="text-xs text-muted">
        {file ? `${(file.size / 1024).toLocaleString(locale, { maximumFractionDigits: 0 })} KB` : tr("Markdown, text, HTML, OpenAPI JSON/YAML, PDF, or DOCX · up to 20 MB", "Markdown, texto, HTML, OpenAPI JSON/YAML, PDF ou DOCX · até 20 MB")}
      </span>
      <input
        type="file"
        accept={ACCEPT}
        className="sr-only"
        onChange={(event) => {
          const chosen = event.target.files?.[0];
          if (chosen) onFile(chosen);
        }}
      />
    </label>
  );
}

/* ---------- Scope picker ---------- */

function ScopeFields({ scope, setScope, teamId, setTeamId, allowed }: { scope: KnowledgeScope; setScope: (s: KnowledgeScope) => void; teamId: string; setTeamId: (t: string) => void; allowed: KnowledgeScope[] }) {
  const { t, tr } = useI18n();
  const { myTeams } = useSession();
  return (
    <fieldset className="space-y-2">
      <legend className="mb-1 text-[13px] font-bold">{tr("Scope", "Escopo")}</legend>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
        {allowed.map((option) => (
          <label key={option} className={cn("cursor-pointer rounded-lg border p-2.5 text-[13px]", scope === option ? "border-primary bg-primary-soft" : "border-border-soft hover:bg-hover")}>
            <span className="flex items-center gap-2 font-bold">
              <input type="radio" name="scope" value={option} checked={scope === option} onChange={() => setScope(option)} className="accent-primary" />
              {scopeLabel(option)}
            </span>
            <span className="mt-1 block text-xs text-muted">{scopeHelp(option)}</span>
          </label>
        ))}
      </div>
      {scope === "team" && (
        <Field label={t("scope.team_single")} error={!teamId ? tr("Choose a team.", "Escolha o time.") : null}>
          {(control) => (
            <Select {...control} value={teamId} onChange={(e) => setTeamId(e.target.value)}>
              <option value="">{tr("Choose…", "Escolha…")}</option>
              {myTeams.map((team) => (
                <option key={String(team.id)} value={String(team.id)}>
                  {team.name}
                </option>
              ))}
            </Select>
          )}
        </Field>
      )}
    </fieldset>
  );
}

/* ---------- New resource (upload or editor) ---------- */

export function ResourceDialog({ kind, initialFile, onClose }: { kind: ResourceKind; initialFile?: File | null; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const navigate = useNavigate();
  const { myTeams } = useSession();
  const upload = kind === "document";
  const [file, setFile] = useState<File | null>(initialFile ?? null);
  const [title, setTitle] = useState(initialFile ? initialFile.name.replace(/\.[^.]+$/, "") : "");
  const [description, setDescription] = useState("");
  const [content, setContent] = useState(kind === "skill" ? t("skills.editor.initial_body") : "");
  const [preview, setPreview] = useState(false);
  const [scope, setScope] = useState<KnowledgeScope>("personal");
  const [teamId, setTeamId] = useState(myTeams.length === 1 ? String(myTeams[0]?.id) : "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [touched, setTouched] = useState(false);

  const descriptionError =
    kind === "skill" && touched && !description.trim()
      ? t("skills.editor.field_desc_error")
      : description.length > SKILL_DESCRIPTION_MAX
        ? t("skills.editor.field_desc_max", { max: SKILL_DESCRIPTION_MAX })
        : null;
  const fileError = file && file.size > MAX_BYTES ? tr("File exceeds 20 MB.", "Arquivo acima de 20 MB.") : touched && upload && !file ? tr("Choose a file.", "Escolha um arquivo.") : null;

  const pickFile = (chosen: File) => {
    setFile(chosen);
    if (!title.trim()) setTitle(chosen.name.replace(/\.[^.]+$/, ""));
  };

  const submit = async () => {
    setTouched(true);
    if (!title.trim() || (kind === "skill" && !description.trim()) || description.length > SKILL_DESCRIPTION_MAX) return;
    if (upload && (!file || file.size > MAX_BYTES)) return;
    if (!upload && !content.trim()) return;
    if (scope === "team" && !teamId) return;
    const team = myTeams.find((item) => String(item.id) === teamId);
    const meta = { kind, title: title.trim(), ...(description.trim() ? { description: description.trim() } : {}), scope, ...(scope === "team" && team ? { team_id: team.id } : {}) };
    setBusy(true);
    setError(null);
    try {
      const created = upload && file ? await knowledge.upload(meta, file) : await knowledge.create({ ...meta, content_md: content });
      refresh();
      toast.success(
        scope === "personal"
          ? tr(`${kindLabel(kind)} created.`, `${kindLabel(kind)} criado.`)
          : tr(`${kindLabel(kind)} submitted for review.`, `${kindLabel(kind)} enviado para revisão.`),
      );
      onClose();
      navigate(`/biblioteca/${encodeURIComponent(String(created.id))}`);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };

  return (
    <Dialog
      open
      size="lg"
      title={upload ? tr("Upload document", "Enviar documento") : kind === "skill" ? t("skills.new") : t("palette.action.new_instruction")}
      onClose={onClose}
      onSubmit={() => void submit()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy}>
            {scope === "personal" ? t("common.create") : tr("Submit for review", "Enviar para revisão")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {upload && <DropZone file={file} onFile={pickFile} />}
        {fileError && (
          <p role="alert" className="text-xs font-semibold text-critical-fg">
            {fileError}
          </p>
        )}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label={t("skills.editor.field_title")} error={touched && !title.trim() ? t("skills.editor.field_title_error") : null}>
            {(control) => <Input {...control} value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />}
          </Field>
          <Field
            label={t("skills.editor.field_desc")}
            optional={kind !== "skill"}
            error={descriptionError}
            hint={kind === "skill" ? t("skills.editor.field_desc_hint", { len: description.length, max: SKILL_DESCRIPTION_MAX }) : `${description.length}/${SKILL_DESCRIPTION_MAX}`}
          >
            {(control) => <Input {...control} value={description} maxLength={SKILL_DESCRIPTION_MAX + 50} onChange={(e) => setDescription(e.target.value)} />}
          </Field>
        </div>
        {!upload && (
          <div>
            <div className="mb-1 flex items-center justify-between">
              <label htmlFor="knowledge-content" className="text-[13px] font-bold">
                {t("skills.editor.field_body")}
              </label>
              <Button size="sm" variant="ghost" aria-pressed={preview} onClick={() => setPreview(!preview)} icon={preview ? <Pencil className="size-3.5" aria-hidden="true" /> : <Eye className="size-3.5" aria-hidden="true" />}>
                {preview ? t("common.edit") : t("common.preview")}
              </Button>
            </div>
            {preview ? (
              <div className="min-h-48 rounded-md border border-border-soft bg-surface-2 p-3">
                <Markdown source={content || tr("_No content._", "_Sem conteúdo._")} />
              </div>
            ) : (
              <Textarea id="knowledge-content" mono rows={12} value={content} onChange={(e) => setContent(e.target.value)} aria-invalid={touched && !content.trim() ? true : undefined} />
            )}
          </div>
        )}
        <ScopeFields scope={scope} setScope={setScope} teamId={teamId} setTeamId={setTeamId} allowed={myTeams.length ? ["personal", "team", "organization"] : ["personal", "organization"]} />
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

/* ---------- New version ---------- */

export function NewVersionDialog({ resource, currentContent, onClose }: { resource: ResourceDetail; currentContent: string; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const upload = resource.source === "upload";
  const [file, setFile] = useState<File | null>(null);
  const [content, setContent] = useState(currentContent);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const submit = async () => {
    if (upload ? !file || file.size > MAX_BYTES : !content.trim() || content === currentContent) return;
    setBusy(true);
    setError(null);
    try {
      await knowledge.newVersion(resource.id, upload && file ? file : { content_md: content });
      refresh();
      toast.success(resource.scope === "personal" ? tr("New version published.", "Nova versão publicada.") : tr("New version submitted for review.", "Nova versão enviada para revisão."));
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
      title={tr(`New version of ${resource.title}`, `Nova versão de ${resource.title}`)}
      onClose={onClose}
      onSubmit={() => void submit()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy} disabled={upload ? !file : content === currentContent}>
            {tr(`Publish version ${resource.current_version + 1}`, `Publicar versão ${resource.current_version + 1}`)}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <p className="text-[13px] text-muted">
          {tr(`v${resource.current_version} remains in history.`, `A v${resource.current_version} fica no histórico.`)}
          {resource.scope !== "personal" ? ` ${scopeHelp(resource.scope)}` : ""}
        </p>
        {upload ? <DropZone file={file} onFile={setFile} /> : <Textarea mono rows={16} value={content} onChange={(e) => setContent(e.target.value)} aria-label={tr("New version content", "Conteúdo da nova versão")} />}
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

/* ---------- Promote ---------- */

export function PromoteDialog({ resource, onClose }: { resource: Pick<ResourceDetail, "id" | "scope">; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const { myTeams } = useSession();
  const to: KnowledgeScope = resource.scope === "personal" ? "team" : "organization";
  const [teamId, setTeamId] = useState(myTeams.length === 1 ? String(myTeams[0]?.id) : "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const submit = async () => {
    if (to === "team" && !teamId) return;
    const team = myTeams.find((item) => String(item.id) === teamId);
    setBusy(true);
    setError(null);
    try {
      await knowledge.promote(resource.id, { to_scope: to, ...(to === "team" && team ? { team_id: team.id } : {}) });
      refresh();
      toast.success(tr("Promotion submitted for review.", "Promoção enviada para revisão."));
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      title={tr(`Promote to ${scopeLabel(to).toLowerCase()}`, `Promover para ${scopeLabel(to).toLowerCase()}`)}
      onClose={onClose}
      onSubmit={() => void submit()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy}>
            {tr("Request promotion", "Pedir promoção")}
          </Button>
        </>
      }
    >
      <div className="space-y-3 text-[13px]">
        <p>
          {scopeHelp(to)}{" "}
          <InfoTip label={tr("About promotion", "Sobre a promoção")}>
            {tr(
              `Until approved, the current version remains active in ${scopeLabel(resource.scope).toLowerCase()}.`,
              `Até a aprovação, a versão atual segue valendo em ${scopeLabel(resource.scope).toLowerCase()}.`,
            )}
          </InfoTip>
        </p>
        {to === "team" && (
          <Field label={t("scope.team_single")} error={!teamId ? tr("Choose a team.", "Escolha o time.") : null}>
            {(control) => (
              <Select {...control} value={teamId} onChange={(e) => setTeamId(e.target.value)}>
                <option value="">{tr("Choose…", "Escolha…")}</option>
                {myTeams.map((team) => (
                  <option key={String(team.id)} value={String(team.id)}>
                    {team.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        )}
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}

/* ---------- Review (diff + decision) ---------- */

export function ReviewDrawer({ review, onClose }: { review: KnowledgeReview; onClose: () => void }) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const { me, nameOf, avatarOf } = useSession();
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState<"approve" | "reject" | null>(null);
  const [error, setError] = useState<unknown>(null);
  const proposed = useQuery({ queryKey: knowledgeKeys.version(review.resource_id, review.version), queryFn: ({ signal }) => knowledge.version(review.resource_id, review.version, signal) });
  const previousNumber = review.version - 1;
  const previous = useQuery({
    queryKey: knowledgeKeys.version(review.resource_id, previousNumber),
    queryFn: ({ signal }) => knowledge.version(review.resource_id, previousNumber, signal),
    enabled: previousNumber >= 1,
  });
  const own = review.requested_by === me.subject;
  const canDecide = !own && review.can_decide !== false;
  const decide = async (approve: boolean) => {
    if (!approve && !comment.trim()) {
      setError(new Error(tr("Explain the reason for rejecting.", "Explique o motivo da recusa.")));
      return;
    }
    setBusy(approve ? "approve" : "reject");
    setError(null);
    try {
      await knowledge.decide(review.id, approve, comment.trim() || undefined);
      refresh();
      toast.success(approve ? tr("Review approved.", "Revisão aprovada.") : tr("Review rejected.", "Revisão recusada."));
      onClose();
    } catch (err) {
      setError(err);
      setBusy(null);
    }
  };
  const title = review.resource?.title ?? review.title ?? review.resource_title ?? tr(`Resource ${review.resource_id}`, `Recurso ${review.resource_id}`);
  const requester = review.requested_by_person?.display_name ?? nameOf(review.requested_by);
  return (
    <Dialog open variant="drawer" title={title} onClose={onClose}>
      <div className="space-y-4">
        <p className="flex flex-wrap items-center gap-2 text-[13px]">
          <Avatar name={requester} subject={review.requested_by} src={review.requested_by_person?.avatar_url ?? avatarOf(review.requested_by)} size={24} decorative />
          <span>
            <strong>{requester}</strong> {tr("requests", "pede")} <span className="font-mono">v{review.version}</span> {tr("in", "em")}{" "}
            <strong>
              {review.from_scope && review.from_scope !== review.to_scope ? `${scopeLabel(review.from_scope)} → ` : ""}
              {scopeLabel(review.to_scope)}
            </strong>
          </span>
          {review.created_at && <span className="font-mono text-xs text-subtle">{formatDateTime(review.created_at)}</span>}
        </p>
        <h3 className="text-sm font-extrabold text-fg">
          {tr("Changes", "Diferenças")} {previousNumber >= 1 ? `v${previousNumber} → v${review.version}` : tr("(initial version)", "(primeira versão)")}
        </h3>
        {proposed.data === undefined ? (
          proposed.error ? <ErrorBox error={proposed.error} /> : <LoadingRows rows={6} />
        ) : previousNumber >= 1 && previous.data === undefined && !previous.error ? (
          <LoadingRows rows={6} />
        ) : (
          <LineDiff before={previous.data?.content_md ?? ""} after={proposed.data.content_md ?? ""} />
        )}
        {review.status === "pending" ? (
          !canDecide ? (
            <p className="rounded-md bg-yellow-soft px-3 py-2 text-[13px] text-yellow-fg">
              {own ? tr("Your request awaits", "Seu pedido aguarda") : tr("Awaiting", "Aguarda")}{" "}
              {review.to_scope === "organization" ? tr("organization curation.", "a curadoria da organização.") : tr("the team tech lead.", "o tech lead do time.")}
            </p>
          ) : (
            <div className="space-y-2">
              <Field label={tr("Comment", "Comentário")} optional hint={tr("Required when rejecting.", "Obrigatório para recusar.")}>
                {(control) => <Textarea {...control} rows={3} maxLength={2000} value={comment} onChange={(e) => setComment(e.target.value)} />}
              </Field>
              <InlineError error={error} />
              <div className="flex gap-2">
                <Button variant="solid" busy={busy === "approve"} disabled={busy !== null} onClick={() => void decide(true)}>
                  {t("common.approve")}
                </Button>
                <Button variant="danger" busy={busy === "reject"} disabled={busy !== null} onClick={() => void decide(false)}>
                  {t("common.reject")}
                </Button>
              </div>
            </div>
          )
        ) : (
          <p className="text-[13px]">
            <Badge tone={review.status === "approved" ? "green" : "critical"}>{review.status === "approved" ? tr("approved", "aprovada") : tr("rejected", "recusada")}</Badge>
            {review.comment && <span className="ml-2 text-muted">“{review.comment}”</span>}
          </p>
        )}
      </div>
    </Dialog>
  );
}
