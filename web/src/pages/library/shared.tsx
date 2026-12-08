import { useQuery } from "@tanstack/react-query";
import { BookOpenText, Brain, FileText, GitFork, Library, PenLine, Upload, WandSparkles } from "lucide-react";
import type { ReactNode } from "react";
import { type KnowledgeResource, type KnowledgeScope, knowledge, parseSourceRef, type ResourceKind, type ResourceStatus } from "../../api/knowledge";
import type { Id } from "../../api/types";
import { EmptyState } from "../../components/EmptyState";
import { Badge } from "../../components/ui/badge";
import { useSession } from "../../context/session";
import { t, tr, useI18n } from "../../i18n";
import { cn } from "../../lib/cn";

export const KIND: Record<ResourceKind, { label: string; plural: string; icon: typeof FileText }> = {
  document: { label: "Document", plural: "Documents", icon: FileText },
  skill: { label: "Skill", plural: "Skills", icon: WandSparkles },
  instruction: { label: "Instruction", plural: "Instructions", icon: BookOpenText },
  memory: { label: "Memory", plural: "Memories", icon: Brain },
};

export function kindLabel(kind: ResourceKind): string {
  switch (kind) {
    case "document":
      return tr("Document", "Documento");
    case "skill":
      return "Skill";
    case "instruction":
      return tr("Instruction", "Instrução");
    case "memory":
      return tr("Memory", "Memória");
  }
}

export const SCOPE_LABEL: Record<KnowledgeScope, string> = { personal: "Personal", team: "Team", organization: "Organization" };

export function scopeLabel(scope: KnowledgeScope): string {
  switch (scope) {
    case "personal":
      return t("scope.personal");
    case "team":
      return t("scope.team_single");
    case "organization":
      return t("scope.organization");
  }
}

/** Who reviews a resource created in, or promoted to, each scope (contract: "Revisão"). */
export const SCOPE_HELP: Record<KnowledgeScope, string> = {
  personal: "Active immediately; visible only to you.",
  team: "Active after tech lead approval.",
  organization: "Active for everyone after curation approval.",
};

export function scopeHelp(scope: KnowledgeScope): string {
  switch (scope) {
    case "personal":
      return tr("Active immediately; visible only to you.", "Vale na hora; só você vê.");
    case "team":
      return tr("Active after tech lead approval.", "Vale após aprovação do tech lead.");
    case "organization":
      return tr("Active for everyone after curation approval.", "Vale para todos após aprovação da curadoria.");
  }
}

export const STATUS: Record<ResourceStatus, { label: string; tone: "green" | "yellow" | "critical" | "gray" }> = {
  active: { label: "active", tone: "green" },
  pending: { label: "pending", tone: "yellow" },
  rejected: { label: "rejected", tone: "critical" },
  archived: { label: "archived", tone: "gray" },
};

export function statusLabel(status: ResourceStatus): string {
  switch (status) {
    case "active":
      return t("status.active");
    case "pending":
      return t("status.pending");
    case "rejected":
      return t("status.rejected");
    case "archived":
      return t("status.archived");
  }
}

export const knowledgeKeys = {
  resources: (filters: Record<string, unknown>) => ["knowledge", "resources", filters] as const,
  resource: (id: Id) => ["knowledge", "resource", String(id)] as const,
  version: (id: Id, n: number) => ["knowledge", "version", String(id), n] as const,
  reviews: ["knowledge", "reviews"] as const,
  ingestion: (id: Id) => ["knowledge", "ingestion", String(id)] as const,
  search: (params: Record<string, unknown>) => ["knowledge", "search", params] as const,
};

export const usePendingReviews = () =>
  useQuery({
    queryKey: knowledgeKeys.reviews,
    queryFn: ({ signal }) => knowledge.reviews("pending", signal),
    // Stops polling when the gateway has no knowledge routes yet (404).
    refetchInterval: (query) => (query.state.error ? false : 30_000),
    retry: false,
  });

export function KindIcon({ kind, className }: { kind: ResourceKind; className?: string }) {
  useI18n();
  const Icon = KIND[kind]?.icon ?? FileText;
  return <Icon className={cn("size-4 shrink-0 text-muted", className)} aria-label={kindLabel(kind) ?? kind} role="img" />;
}

export function ScopeBadge({ scope, teamId }: { scope: KnowledgeScope; teamId?: Id | null }) {
  const { t } = useI18n();
  const { teamById } = useSession();
  if (scope === "team") return <Badge tone="blue">{teamById(teamId)?.name ?? t("scope.team_single")}</Badge>;
  return <Badge tone={scope === "organization" ? "green" : "gray"}>{scopeLabel(scope) ?? scope}</Badge>;
}

export function StatusBadge({ status }: { status: ResourceStatus }) {
  useI18n();
  const meta = STATUS[status];
  return <Badge tone={meta?.tone ?? "gray"}>{statusLabel(status) ?? status}</Badge>;
}

/** Where the content came from: upload (type), editor, or GitHub with repo@commit in mono. */
export function SourceLabel({ resource, link, compact }: { resource: Pick<KnowledgeResource, "source" | "source_ref" | "media_type">; link?: boolean; compact?: boolean }) {
  if (resource.source === "github") {
    const ref = parseSourceRef(resource.source_ref);
    // Compact (lists): repository name without the organization, so the commit stays visible.
    const repo = ref && compact ? (ref.repo.split("/").pop() ?? ref.repo) : ref?.repo;
    const text = ref ? `${repo}@${ref.sha.slice(0, 7)}` : (resource.source_ref ?? "GitHub");
    const body = (
      <>
        <GitFork className="size-3.5 shrink-0" aria-hidden="true" />
        <span className="truncate font-mono text-xs">{text}</span>
      </>
    );
    return link && ref ? (
      <a href={ref.url} target="_blank" rel="noopener noreferrer" className="inline-flex min-w-0 items-center gap-1 text-primary-fg hover:underline" title={resource.source_ref ?? undefined}>
        {body}
      </a>
    ) : (
      <span className="inline-flex min-w-0 items-center gap-1 text-muted" title={resource.source_ref ?? undefined}>
        {body}
      </span>
    );
  }
  const Icon = resource.source === "upload" ? Upload : PenLine;
  return (
    <span className="inline-flex min-w-0 items-center gap-1 text-muted">
      <Icon className="size-3.5 shrink-0" aria-hidden="true" />
      <span className="truncate text-xs">{resource.source === "upload" ? (resource.media_type ? `upload · ${resource.media_type.split("/").pop()}` : "upload") : "editor"}</span>
    </span>
  );
}

/** The library routes are not on this gateway yet (404 on /knowledge). */
export function LibraryUnavailable({ action }: { action?: ReactNode }) {
  const { tr } = useI18n();
  return (
    <EmptyState
      icon={<Library className="size-5" />}
      title={tr("Library is not available in this environment yet", "A Biblioteca ainda não está disponível neste ambiente")}
      message={tr("Documents, skills, and instructions from your teams will appear here.", "Documentos, skills e instruções dos seus times vão aparecer aqui.")}
      action={action}
    />
  );
}

/** Lowercase without accents, one character per character (offsets stay valid). */
const fold = (text: string) => Array.from(text, (c) => c.normalize("NFD").charAt(0).toLowerCase()).join("");

/** Highlights the query terms in a plain-text snippet, ignoring case and accents (React escapes the text). */
export function Highlight({ text, query }: { text: string; query: string }) {
  const terms = [...new Set(fold(query).split(/\s+/).filter((t) => t.length > 1))];
  if (!terms.length) return <>{text}</>;
  const chars = Array.from(text);
  const folded = fold(text);
  const marked = new Array<boolean>(chars.length).fill(false);
  for (const term of terms) {
    for (let at = folded.indexOf(term); at >= 0; at = folded.indexOf(term, at + term.length)) marked.fill(true, at, at + term.length);
  }
  const parts: { start: number; text: string; hit: boolean }[] = [];
  chars.forEach((c, i) => {
    const last = parts[parts.length - 1];
    if (last && last.hit === marked[i]) last.text += c;
    else parts.push({ start: i, text: c, hit: Boolean(marked[i]) });
  });
  return (
    <>
      {parts.map((part) =>
        part.hit ? (
          <mark key={part.start} className="rounded-sm bg-yellow-2/70 text-fg">
            {part.text}
          </mark>
        ) : (
          <span key={part.start}>{part.text}</span>
        ),
      )}
    </>
  );
}

/** Search snippets come from the Markdown text: drop heading marks and emphasis so they read as prose. */
export const plainSnippet = (snippet: string) => snippet.replace(/(^|\s)#{1,6}\s+/g, "$1").replace(/\*\*|__/g, "");
