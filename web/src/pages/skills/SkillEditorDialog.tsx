import { useQuery } from "@tanstack/react-query";
import { Eye, Pencil } from "lucide-react";
import { useEffect, useState } from "react";
import { currentVersion, knowledge } from "../../api/knowledge";
import type { Id } from "../../api/types";
import { Markdown } from "../../components/Markdown";
import { ErrorBox, InlineError, LoadingRows } from "../../components/QueryState";
import { Button } from "../../components/ui/button";
import { Dialog } from "../../components/ui/dialog";
import { Field, Input, Textarea } from "../../components/ui/field";
import { useToast } from "../../context/toast";
import { useI18n } from "../../i18n";
import { cn } from "../../lib/cn";
import { queryClient } from "../../lib/queries";
import { knowledgeKeys } from "../library/shared";

const DESCRIPTION_MAX = 300;

const parseTags = (raw: string) =>
  raw
    .split(",")
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean);

const sameTags = (a: string[], b: string[]) => a.length === b.length && a.every((v, i) => v === b[i]);

const refresh = () => void queryClient.invalidateQueries({ queryKey: ["knowledge"] });

/** Create or edit a user-owned personal skill (metadata + Markdown content). */
export function SkillEditorDialog({ resourceId, onClose }: { resourceId?: Id | null; onClose: () => void }) {
  const { t, tr } = useI18n();
  const editing = resourceId != null;
  const toast = useToast();
  const detail = useQuery({
    queryKey: resourceId != null ? knowledgeKeys.resource(resourceId) : ["knowledge", "skill", "new"],
    queryFn: ({ signal }) => knowledge.get(resourceId as Id, signal),
    enabled: editing,
    retry: false,
  });

  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [tagsRaw, setTagsRaw] = useState("");
  const [content, setContent] = useState(() => t("skills.editor.initial_body"));
  const [loaded, setLoaded] = useState(!editing);
  const [preview, setPreview] = useState(false);
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    if (!editing || !detail.data || loaded) return;
    const version = currentVersion(detail.data);
    setTitle(detail.data.title);
    setDescription(detail.data.description ?? "");
    setTagsRaw((detail.data.tags ?? []).join(", "));
    setContent(version.content_md ?? "");
    setLoaded(true);
  }, [detail.data, editing, loaded]);

  const descriptionError =
    touched && !description.trim()
      ? t("skills.editor.field_desc_error")
      : description.length > DESCRIPTION_MAX
        ? t("skills.editor.field_desc_max", { max: DESCRIPTION_MAX })
        : null;

  const submit = async () => {
    setTouched(true);
    if (!title.trim() || !description.trim() || description.length > DESCRIPTION_MAX || !content.trim()) return;
    const nextTags = parseTags(tagsRaw);
    setBusy(true);
    setError(null);
    try {
      if (!editing) {
        await knowledge.create({
          kind: "skill",
          scope: "personal",
          title: title.trim(),
          description: description.trim(),
          tags: nextTags,
          content_md: content,
        });
        refresh();
        toast.success(t("skills.toast.created"));
        onClose();
        return;
      }
      const existing = detail.data;
      if (!existing) return;
      const currentBody = currentVersion(existing).content_md ?? "";
      const metaChanged =
        title.trim() !== existing.title ||
        description.trim() !== (existing.description ?? "") ||
        !sameTags(nextTags, existing.tags ?? []);
      const bodyChanged = content.replace(/\r\n?/g, "\n").trim() !== currentBody.replace(/\r\n?/g, "\n").trim();
      if (!metaChanged && !bodyChanged) {
        onClose();
        return;
      }
      if (metaChanged) {
        await knowledge.patch(existing.id, {
          title: title.trim(),
          description: description.trim(),
          tags: nextTags,
        });
      }
      if (bodyChanged) {
        await knowledge.newVersion(existing.id, { content_md: content });
      }
      refresh();
      toast.success(t("skills.toast.updated"));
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
      title={editing ? t("skills.editor.edit_title") : t("skills.editor.new_title")}
      onClose={onClose}
      onSubmit={() => void submit()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy} disabled={editing && !loaded}>
            {editing ? t("common.save") : t("common.create")}
          </Button>
        </>
      }
    >
      {editing && !loaded ? (
        detail.error ? (
          <ErrorBox error={detail.error} onRetry={() => void detail.refetch()} />
        ) : (
          <LoadingRows rows={4} />
        )
      ) : (
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Field label={t("skills.editor.field_title")} error={touched && !title.trim() ? t("skills.editor.field_title_error") : null}>
              {(control) => <Input {...control} value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />}
            </Field>
            <Field label={t("skills.editor.field_tags")} optional hint={t("skills.editor.field_tags_hint")}>
              {(control) => <Input {...control} value={tagsRaw} maxLength={240} onChange={(e) => setTagsRaw(e.target.value)} />}
            </Field>
          </div>
          <Field
            label={t("skills.editor.field_desc")}
            error={descriptionError}
            hint={t("skills.editor.field_desc_hint", { len: description.length, max: DESCRIPTION_MAX })}
          >
            {(control) => <Input {...control} value={description} maxLength={DESCRIPTION_MAX + 50} onChange={(e) => setDescription(e.target.value)} />}
          </Field>
          <div>
            <div className="mb-1 flex items-center justify-between">
              <label htmlFor="skill-editor-body" className="text-[13px] font-bold">
                {t("skills.editor.field_body")}
              </label>
              <div className="flex rounded-md border border-border-soft bg-surface p-0.5 text-xs font-semibold">
                <button
                  type="button"
                  aria-pressed={!preview}
                  onClick={() => setPreview(false)}
                  className={cn("inline-flex h-6 items-center gap-1 rounded px-2 text-muted", !preview && "bg-hover text-fg")}
                >
                  <Pencil className="size-3" aria-hidden="true" /> {t("common.edit")}
                </button>
                <button
                  type="button"
                  aria-pressed={preview}
                  onClick={() => setPreview(true)}
                  className={cn("inline-flex h-6 items-center gap-1 rounded px-2 text-muted", preview && "bg-hover text-fg")}
                >
                  <Eye className="size-3" aria-hidden="true" /> {t("common.preview")}
                </button>
              </div>
            </div>
            {preview ? (
              <div className="min-h-60 max-h-[42vh] overflow-y-auto rounded-lg border border-border-soft bg-surface-2 p-3">
                <Markdown source={content || tr("_No content._", "_Sem conteúdo._")} />
              </div>
            ) : (
              <Textarea
                id="skill-editor-body"
                rows={12}
                value={content}
                onChange={(e) => setContent(e.target.value)}
                className="font-mono text-xs"
              />
            )}
            {touched && !content.trim() && (
              <p role="alert" className="mt-1 text-xs font-semibold text-critical-fg">
                {t("skills.editor.field_body_error")}
              </p>
            )}
          </div>
          <InlineError error={error} />
        </div>
      )}
    </Dialog>
  );
}
