import type { Artifact, ArtifactKind, Card, DevEvidence, DevResult } from "./types";

const KINDS: ArtifactKind[] = ["spec", "plan", "dev_evidence"];

export interface ArtifactSet {
  latest: Partial<Record<ArtifactKind, Artifact>>;
  /** Every known version, newest first. */
  history: Artifact[];
}

function isArtifact(value: unknown): value is Artifact {
  return Boolean(value) && typeof value === "object" && "kind" in (value as object) && "content" in (value as object);
}

function collect(value: unknown, out: Artifact[]): void {
  if (Array.isArray(value)) {
    for (const item of value) collect(item, out);
  } else if (isArtifact(value)) {
    out.push(value);
  } else if (value && typeof value === "object") {
    for (const nested of Object.values(value)) collect(nested, out);
  }
}

/**
 * The server sends `artifacts` (latest of each kind, or null) and `artifact_history` (every
 * version). Both are merged into one de-duplicated view, newest first.
 */
export function normalizeArtifacts(card: Pick<Card, "artifacts" | "artifact_history"> | undefined): ArtifactSet {
  const all: Artifact[] = [];
  collect([card?.artifacts, card?.artifact_history], all);
  const seen = new Set<string>();
  const history = all
    .filter((artifact) => {
      const id = `${artifact.kind}:${artifact.version}:${String(artifact.id)}`;
      if (seen.has(id)) return false;
      seen.add(id);
      return true;
    })
    .sort((a, b) => b.version - a.version || String(b.created_at).localeCompare(String(a.created_at)));
  const latest: ArtifactSet["latest"] = {};
  for (const kind of KINDS) {
    const found = history.find((artifact) => artifact.kind === kind);
    if (found) latest[kind] = found;
  }
  return { latest, history };
}

export function textOf(artifact: Artifact | undefined): string {
  if (!artifact) return "";
  if (typeof artifact.content === "string") return artifact.content;
  return JSON.stringify(artifact.content, null, 2);
}

export function evidenceOf(artifact: Artifact | undefined): DevEvidence | null {
  if (!artifact) return null;
  let value: unknown = artifact.content;
  if (typeof value === "string") {
    try {
      value = JSON.parse(value);
    } catch {
      return null;
    }
  }
  if (!value || typeof value !== "object") return null;
  const results = (value as { results?: unknown }).results;
  return {
    sha: (value as { sha?: string | null }).sha ?? null,
    results: Array.isArray(results) ? (results as DevResult[]) : [],
  };
}

export interface Criterion {
  id: string;
  text: string;
  verification: string | null;
}

const VERIFICATION_MARK = /[`*_([]*verific(?:ation|a[çc][ãa]o)[*_`]*\s*:\s*[*_`]*(unit|integra(?:tion|[çc][ãa]o)|dev)\b[`*_)\]]*/gi;

/** Plain one-line text of a criterion block: no list marker, id, emphasis or verification tag. */
export function cleanCriterionText(block: string, id: string): string {
  return block
    .replace(new RegExp(`^\\s*(?:[-*+]|\\d+[.)])?\\s*[*_\`]*${id}[*_\`]*\\s*[—–:-]?\\s*`), "")
    .replace(VERIFICATION_MARK, "")
    .replace(/[*_`]{1,3}/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

/** Criteria parsed by the server when present; otherwise read from the spec text. */
export function criteriaFor(card: Pick<Card, "criteria"> | undefined, spec: string): Criterion[] {
  if (card?.criteria?.length) {
    return card.criteria.map((c) => ({
      id: c.id,
      text: cleanCriterionText(c.text, c.id),
      verification: c.verification ? c.verification.toLowerCase() : null,
    }));
  }
  return criteriaOf(spec);
}

/** Reads the `CA-NN` items (with their `verificação:` tag) from the spec's acceptance section. */
export function criteriaOf(spec: string): Criterion[] {
  const criteria: Criterion[] = [];
  const seen = new Set<string>();
  const lines = spec.split(/\r?\n/);
  let current: Criterion | null = null;
  for (const line of lines) {
    const start = line.match(/\b(CA-\d{1,3})\b[^\p{L}\p{N}]*(.*)$/u);
    if (start && /^\s*([-*+]|\d+[.)]|#{2,6})?\s*(\*\*)?\s*CA-\d/.test(line)) {
      const id = start[1] ?? "";
      if (seen.has(id)) {
        current = null;
        continue;
      }
      seen.add(id);
      current = { id, text: (start[2] ?? "").replace(/\*\*/g, "").trim(), verification: null };
      criteria.push(current);
    } else if (current && /^\s*#{1,6}\s/.test(line)) {
      current = null;
    }
    if (current) {
      const verification = line.match(/verific(?:ation|a[çc][ãa]o)\W*\s*(unit|integra(?:tion|[çc][ãa]o)|dev)\b/i);
      if (verification?.[1]) current.verification = verification[1].toLowerCase();
    }
  }
  for (const criterion of criteria) criterion.text = cleanCriterionText(criterion.text, criterion.id);
  return criteria;
}
