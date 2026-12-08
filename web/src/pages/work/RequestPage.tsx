import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, ChevronRight, FileInput, Search } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { type WorkItem, work } from "../../api/work";
import { EmptyState } from "../../components/EmptyState";
import { InfoTip } from "../../components/InfoTip";
import { MentionTextarea } from "../../components/MentionTextarea";
import { PageHeader } from "../../components/PageHeader";
import { ErrorBox, InlineError, LoadingRows } from "../../components/QueryState";
import { Button } from "../../components/ui/button";
import { Field, Input } from "../../components/ui/field";
import { useSession } from "../../context/session";
import { useI18n } from "../../i18n";
import { isMissing } from "../../lib/errors";
import { unavailable } from "../../lib/messages";
import { useTitle } from "../../lib/useTitle";
import { FieldEditor, PriorityPicker, TypeIcon, usePeople } from "./fields";
import { nativeFormFields } from "./Intake";
import { indexSchema, isEmptyValue, useWorkSchema } from "./model";
import { refusalText } from "./save";

/** Every form the person can see, in one call (the API lists all teams' forms without team_id). */
function useAllForms() {
  const query = useQuery({ queryKey: ["work", "forms", "all"], queryFn: ({ signal }) => work.forms(undefined, signal), retry: false });
  const missing = isMissing(query.error);
  return { data: query.data, error: missing ? { missing: true } : query.error, missing };
}

const PAGE = 30;

export function RequestsHome() {
  const { t, tr } = useI18n();
  useTitle(tr("Request another team", "Pedir a outro time"));
  const forms = useAllForms();
  const { teamById } = useSession();
  const [q, setQ] = useState("");
  const [shown, setShown] = useState(PAGE);
  const term = q.trim().toLowerCase();
  const enabled = (forms.data ?? []).filter((f) => f.enabled);
  const matching = enabled.filter((f) => !term || `${f.name} ${f.description ?? ""} ${teamById(f.team_id)?.name ?? ""}`.toLowerCase().includes(term));
  const open = matching.slice(0, shown);
  const byTeam = new Map<string, typeof open>();
  for (const f of open) {
    const name = teamById(f.team_id)?.name ?? tr(`Team ${f.team_id}`, `Time ${f.team_id}`);
    byTeam.set(name, [...(byTeam.get(name) ?? []), f]);
  }
  return (
    <>
      <PageHeader
        title={
          <span className="inline-flex items-center gap-1.5">
            {tr("Request another team", "Pedir a outro time")}{" "}
            <InfoTip>{tr("The request enters the team's triage queue; track updates in Inbox.", "O pedido entra na triagem do time; você acompanha pela Inbox.")}</InfoTip>
          </span>
        }
      />
      <div className="mx-auto w-full max-w-[860px] space-y-5 px-4 py-6 md:px-8">
        {enabled.length > PAGE / 3 && (
          <div className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-subtle" aria-hidden="true" />
            <Input
              aria-label={tr("Search form or team", "Buscar formulário ou time")}
              value={q}
              onChange={(e) => {
                setQ(e.target.value);
                setShown(PAGE);
              }}
              placeholder={tr("Search form or team…", "Buscar formulário ou time…")}
              className="pl-8"
            />
          </div>
        )}
        {forms.data === undefined || forms.missing ? (
          forms.missing ? (
            <EmptyState icon={<FileInput className="size-5" />} title={tr("Forms unavailable", "Formulários indisponíveis")} message={unavailable()} />
          ) : (
            <LoadingRows rows={4} />
          )
        ) : forms.error ? (
          <ErrorBox error={forms.error} />
        ) : !open.length ? (
          <EmptyState
            icon={<FileInput className="size-5" />}
            title={term ? tr("Nothing matches that search", "Nada com essa busca") : tr("No open forms", "Nenhum formulário aberto")}
            message={term ? tr("Try another name.", "Tente outro nome.") : tr("Teams publish forms in the Intake tab.", "Os times publicam formulários na aba Entrada.")}
          />
        ) : (
          [...byTeam.entries()].map(([team, list]) => (
            <section key={team} aria-label={team}>
              <h2 className="pb-2 text-sm font-extrabold text-fg">{team}</h2>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                {list.map((f) => (
                  <Link key={String(f.id)} to={`/pedidos/${encodeURIComponent(String(f.id))}`} className="group flex items-start gap-3 rounded-card border border-border-soft bg-surface px-4 py-3 hover:border-primary/50">
                    <FileInput className="mt-0.5 size-5 shrink-0 text-primary-fg" aria-hidden="true" />
                    <span className="min-w-0 flex-1">
                      <span className="block font-extrabold group-hover:text-primary-fg">{f.name}</span>
                      {f.description && <span className="line-clamp-2 block text-[13px] text-muted">{f.description}</span>}
                    </span>
                    <ChevronRight className="size-4 text-subtle" aria-hidden="true" />
                  </Link>
                ))}
              </div>
            </section>
          ))
        )}
        {matching.length > open.length && (
          <Button size="sm" onClick={() => setShown(shown + PAGE)}>
            {t("common.show_more", { count: matching.length - open.length })}
          </Button>
        )}
      </div>
    </>
  );
}

/** /pedidos/:id: the form itself (fields of the form's type, with the team's help texts). */
export function RequestFormPage() {
  const { t, tr } = useI18n();
  const { id = "" } = useParams();
  const all = useAllForms();
  const found = all.data?.find((f) => String(f.id) === id);
  const form = { data: found, error: all.missing || (all.data && !found) ? { missing: true } : all.error };
  const schema = useWorkSchema(form.data?.team_id);
  const index = useMemo(() => (schema.data ? indexSchema(schema.data) : null), [schema.data]);
  const people = usePeople();
  const { teamById } = useSession();
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [native, setNative] = useState<{ priority?: number | null; due_date?: string | null; labels?: string; components?: string }>({});
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [created, setCreated] = useState<WorkItem | null>(null);
  useTitle(form.data?.name ?? tr("Request", "Pedido"));
  const nativeFields = nativeFormFields(tr);

  const crumbs = (
    <span className="flex items-center gap-1.5 text-[13px] text-muted">
      <Link to="/pedidos" className="font-semibold hover:text-fg">
        {tr("Requests", "Pedidos")}
      </Link>
      <ChevronRight className="size-3.5" aria-hidden="true" />
    </span>
  );
  if (!form.data || !index) {
    return (
      <>
        <PageHeader title="" titleTag="p" crumbs={crumbs} />
        <div className="px-6 py-6">
          {form.error ? (
            "missing" in (form.error as object) ? (
              <EmptyState title={tr("Form not found", "Formulário não encontrado")} message={tr("It does not exist or was closed by the team.", "Ele não existe ou foi fechado pelo time.")} />
            ) : (
              <ErrorBox error={form.error} />
            )
          ) : (
            <LoadingRows rows={6} />
          )}
        </div>
      </>
    );
  }
  const f = form.data;
  const custom = f.fields
    .filter((ff) => ff.field.startsWith("cf."))
    .map((ff) => ({ spec: ff, key: ff.field.slice(3), def: (index.schema.fields ?? []).find((d) => d.key === ff.field.slice(3)) }))
    .filter((x) => x.def);
  const natives = f.fields.filter((ff) => !ff.field.startsWith("cf.") && ff.field !== "description_md");
  const nativeValue = (field: string) => (native as Record<string, unknown>)[field];
  const missing = [...custom.filter((x) => x.spec.required && isEmptyValue(values[x.key])), ...natives.filter((n) => n.required && isEmptyValue(nativeValue(n.field)))];
  const descriptionRequired = f.fields.some((ff) => ff.field === "description_md" && ff.required);
  const team = teamById(f.team_id)?.name ?? tr("the team", "o time");

  const submit = async () => {
    setTouched(true);
    if (!title.trim() || missing.length || (descriptionRequired && !description.trim())) return;
    setBusy(true);
    setError(null);
    try {
      const list = (text?: string) =>
        (text ?? "")
          .split(",")
          .map((item) => item.trim())
          .filter(Boolean);
      setCreated(
        await work.submitForm(f.id, {
          title: title.trim(),
          description_md: description.trim() || undefined,
          ...(native.priority ? { priority: native.priority } : {}),
          ...(native.due_date ? { due_date: native.due_date } : {}),
          ...(native.labels ? { labels: list(native.labels) } : {}),
          ...(native.components ? { components: list(native.components) } : {}),
          fields: values,
        }),
      );
    } catch (err) {
      setError(new Error(refusalText(err)));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <PageHeader title={<span className="font-semibold text-muted">{f.name}</span>} titleTag="p" crumbs={crumbs} />
      <div className="mx-auto w-full max-w-[720px] px-4 py-6 md:px-8">
        {created ? (
          <div className="space-y-3 rounded-card border border-green/40 bg-green-soft px-5 py-5 text-sm">
            <p className="flex items-center gap-2 text-lg font-black text-green-fg">
              <CheckCircle2 className="size-6" aria-hidden="true" /> {tr("Request submitted", "Pedido enviado")}
            </p>
            <p>
              <span className="font-mono font-bold">{created.key}</span>{" "}
              {tr(`entered ${team}'s triage queue. You will receive updates in your Inbox.`, `entrou na fila de triagem de ${team}. Você recebe as novidades na Inbox.`)}
            </p>
            <div className="flex gap-2">
              <Link to={`/itens/${encodeURIComponent(created.key)}`} className="font-bold text-primary-fg hover:underline">
                {tr("Track request", "Acompanhar o pedido")}
              </Link>
              <button
                type="button"
                className="font-bold text-primary-fg hover:underline"
                onClick={() => {
                  setCreated(null);
                  setTitle("");
                  setDescription("");
                  setValues({});
                  setNative({});
                  setTouched(false);
                }}
              >
                {tr("Submit another", "Abrir outro")}
              </button>
            </div>
          </div>
        ) : (
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              void submit();
            }}
          >
            <header>
              <p className="flex items-center gap-1.5 text-xs font-bold text-muted">
                <TypeIcon type={index.type(f.type)} /> {index.type(f.type)?.name} {tr("for", "para")} {team}
              </p>
              <h1 className="text-2xl font-black">{f.name}</h1>
              {f.description && <p className="mt-1 text-sm text-muted">{f.description}</p>}
            </header>
            <Field label={tr("Request summary", "Resumo do pedido")} error={touched && !title.trim() ? tr("Write a summary.", "Escreva um resumo.") : null}>
              {(control) => <Input {...control} value={title} maxLength={255} onChange={(e) => setTitle(e.target.value)} />}
            </Field>
            <div className="flex flex-col gap-1">
              <label htmlFor="pedido-descricao" className="text-[13px] font-bold">
                {tr("Details", "Detalhes")} {!descriptionRequired && <span className="font-normal text-subtle">({t("common.optional")})</span>}
              </label>
              <MentionTextarea id="pedido-descricao" value={description} onChange={setDescription} people={people} rows={6} placeholder={tr("Context, impact, deadline. Use @ to mention someone.", "Contexto, impacto, prazo. @ menciona alguém.")} />
            </div>
            {natives.map((n) => (
              <div key={n.field} className="flex flex-col gap-1">
                <span className="text-[13px] font-bold">
                  {n.label ?? nativeFields.find((x) => x.key === n.field)?.label ?? n.field}
                  {!n.required && <span className="ml-1 font-normal text-subtle">({t("common.optional")})</span>}
                </span>
                {n.field === "priority" ? (
                  <PriorityPicker value={native.priority ?? null} names={index.priorities} onChange={(v) => setNative((c) => ({ ...c, priority: v }))} />
                ) : n.field === "due_date" ? (
                  <Input type="date" aria-label={n.label ?? tr("Target date", "Data desejada")} value={native.due_date ?? ""} onChange={(e) => setNative((c) => ({ ...c, due_date: e.target.value || null }))} className="w-48" />
                ) : (
                  <Input aria-label={n.label ?? n.field} placeholder={tr("Separate with commas", "Separe por vírgula")} value={(native as Record<string, string | undefined>)[n.field] ?? ""} onChange={(e) => setNative((c) => ({ ...c, [n.field]: e.target.value }))} />
                )}
                {n.help && <span className="text-xs text-muted">{n.help}</span>}
                {touched && n.required && isEmptyValue(nativeValue(n.field)) && (
                  <span role="alert" className="text-xs font-semibold text-critical-fg">
                    {tr("Required field.", "Campo obrigatório.")}
                  </span>
                )}
              </div>
            ))}
            {custom.map(({ spec, key, def }) =>
              def ? (
                <div key={key} className="flex flex-col gap-1">
                  <span className="text-[13px] font-bold">
                    {spec.label ?? def.label}
                    {!spec.required && <span className="ml-1 font-normal text-subtle">({t("common.optional")})</span>}
                  </span>
                  <div className="rounded-md border border-border-soft bg-surface px-1 py-0.5">
                    <FieldEditor field={def} value={values[key]} teamId={f.team_id} onChange={(v) => setValues((c) => ({ ...c, [key]: v }))} />
                  </div>
                  {spec.help && <span className="text-xs text-muted">{spec.help}</span>}
                  {touched && spec.required && isEmptyValue(values[key]) && (
                    <span role="alert" className="text-xs font-semibold text-critical-fg">
                      {tr("Required field.", "Campo obrigatório.")}
                    </span>
                  )}
                </div>
              ) : null,
            )}
            <InlineError error={error} />
            <Button type="submit" variant="primary" busy={busy}>
              {tr("Submit request", "Enviar pedido")}
            </Button>
          </form>
        )}
      </div>
    </>
  );
}
