// Alert sources (ADR 0009): Elastic Security and CrowdStrike Falcon open items with SLA.
import { tr } from "../i18n";
import { http } from "./client";
import type { Id, PersonView } from "./types";

export type AlertKindKey = "elk" | "crowdstrike" | "artex" | "cloudflare" | "panos" | "fortigate";
export type Severity = "informational" | "low" | "medium" | "high" | "critical";

/** A field of the connector's form, declared by its manifest. */
export interface ConfigField {
  key: string;
  label: string;
  type: "url" | "string" | "secret" | "enum";
  required: boolean;
  default: string | null;
  hint: string | null;
  placeholder: string | null;
  /** `enum`: the only values; `url`: suggestions (the tool's regions). */
  options: { value: string; label: string }[];
}

export interface AlertKind {
  kind: AlertKindKey;
  name: string;
  category: string;
  item_type: string | null;
  available: boolean;
  summary: string;
  permissions: string | null;
  fields: ConfigField[];
  every_seconds: number;
  /** ADR 0010: the manifest declares gateway limits (the "Limits & queue" screen). */
  has_limits: boolean;
  /** False for action-only connectors (firewalls): no alerts read, no items opened. */
  reads_alerts: boolean;
  /** ADR 0011: false for a global service: no remote zone, the platform calls it directly. */
  edges: boolean;
  actions: { id: string; label: string; description: string | null; write: boolean; params: { key: string; type: string; required: boolean; hint: string | null }[] }[];
}

export interface AlertSource {
  id: number;
  kind: AlertKindKey;
  name: string;
  base_url: string;
  config: Record<string, string>;
  team_id: Id;
  team_name: string | null;
  item_type: "siem_alert" | "incident" | "none";
  /** `edge` (ADR 0011; `zone` before it): the datacenter of this connection; `read_alerts` false =
   * a search-only connection (no alerts read, no items opened). */
  settings: { min_severity: Severity; zone?: string; edge?: string; read_alerts?: boolean };
  enabled: boolean;
  has_credential: boolean;
  /** Optional authenticated webhook endpoint for real-time push (e.g. ARTEX outbound webhook). */
  webhook_url?: string | null;
  /** Where each stream of the manifest has read up to. */
  cursors: Record<string, string>;
  last_poll_at: string | null;
  last_error: string | null;
  last_count: number;
  total_count: number;
  /** Items this source opened. */
  opened: number;
  /** The team has an SLA policy for the item type (null: unknown). */
  sla: boolean | null;
  created_by: string;
  created_by_person?: PersonView | null;
  version: number;
}

export interface AlertCatalog {
  /** Teams whose space takes each item type (a developer space has no incidents). */
  eligible?: Record<string, Id[]>;
  kinds: AlertKind[];
  sources: AlertSource[];
  item_types: string[];
  read_seconds: number;
  /** Demo only: the synthetic tools' address and keys. */
  demo: Partial<Record<AlertKindKey, Record<string, string>>> | null;
}

export interface AlertSourceInput {
  kind?: AlertKindKey;
  team_id?: Id;
  name?: string;
  item_type?: "siem_alert" | "incident";
  min_severity?: Severity;
  zone?: string;
  edge?: string;
  read_alerts?: boolean;
  config?: Record<string, string>;
  secrets?: Record<string, string>;
  enabled?: boolean;
  create_sla?: boolean;
  version?: number;
}

export interface AlertTestInput {
  source_id?: number;
  kind?: AlertKindKey;
  team_id?: Id;
  config?: Record<string, string>;
  secrets?: Record<string, string>;
}

export interface AlertTest {
  ok: boolean;
  error: string | null;
  count: number;
  skipped?: number;
  more?: boolean;
  sample: { title: string; severity: string | null; status: string | null; detected_at: string | null }[];
  /** Action-only connectors: the read used for the test and the start of its answer. */
  action?: string;
  preview?: string;
}

const base = "/integrations/alert-sources";

export const alertsApi = {
  catalog: (signal?: AbortSignal) => http.get<AlertCatalog>(base, undefined, signal),
  create: (input: AlertSourceInput) => http.post<AlertSource>(base, input),
  patch: (id: number, input: AlertSourceInput) => http.patch<AlertSource>(`${base}/${id}`, input),
  remove: (id: number) => http.del<void>(`${base}/${id}`),
  test: (input: AlertTestInput) => http.post<AlertTest>(`${base}/test`, input),
  read: (id: number) => http.post<AlertSource>(`${base}/${id}/read`),
};

/** Where an item came from when an alert source opened it. */
export interface AlertOrigin {
  kind: AlertKindKey;
  name: string;
  url: string | null;
  /** The OCSF severity label ("critical", "high"…). */
  severity: string | null;
  external_id: string;
  detected_at: string | null;
  /** The alert's status at the source (closed, in_progress, acknowledged…). */
  status?: string | null;
}

export const SEVERITY_LABEL: Record<Severity, string> = {
  critical: "critical",
  high: "high",
  medium: "medium",
  low: "low",
  informational: "informational",
};

export function severityLabel(severity: Severity): string {
  switch (severity) {
    case "critical":
      return tr("critical", "crítica");
    case "high":
      return tr("high", "alta");
    case "medium":
      return tr("medium", "média");
    case "low":
      return tr("low", "baixa");
    case "informational":
      return tr("informational", "informativa");
  }
}

export function sourceError(code: string | null | undefined): string {
  if (!code) return "";
  if (code === "auth_failed") return tr("The tool rejected the credentials.", "A ferramenta recusou a credencial.");
  if (code === "permission_denied")
    return tr("The credential is valid but lacks a permission this connection needs (403).", "A credencial é válida, mas falta uma permissão que esta conexão usa (403).");
  if (code === "type_not_in_space")
    return tr(
      "The team's space no longer uses this item type: edit the source or the space item types.",
      "O espaço do time não usa mais esse tipo de item: edite a fonte ou os tipos do espaço.",
    );
  if (code === "reconfigure")
    return tr(
      "Configuration from an older version: edit the source and save again with credentials.",
      "Configuração de uma versão anterior: edite a fonte e salve de novo com a credencial.",
    );
  if (code === "unreachable") return tr("The address did not respond from the platform server.", "O endereço não responde a partir do servidor da plataforma.");
  if (code === "timeout") return tr("The tool took too long to respond.", "A ferramenta demorou demais para responder.");
  if (code === "credential_required" || code === "config_incomplete")
    return tr("Configuration or credentials are missing.", "Falta preencher a configuração ou a credencial.");
  if (code === "invalid_response" || code === "response_too_large")
    return tr("The response was not in the expected format.", "A resposta não veio no formato esperado.");
  if (code.startsWith("source_error")) {
    const detail = code.slice("source_error_".length);
    return detail === "403"
      ? tr("The tool denied access: alert read permission is missing.", "A ferramenta negou o acesso: falta permissão de leitura de alertas.")
      : tr(`The tool returned an error${detail ? ` (${detail})` : ""}.`, `A ferramenta devolveu erro${detail ? ` ${detail}` : ""}.`);
  }
  if (code.startsWith("http_")) return tr(`The tool responded with HTTP ${code.slice(5)}.`, `A ferramenta respondeu HTTP ${code.slice(5)}.`);
  if (code === "nothing_to_test")
    return tr("This connector has no parameterless read action to test.", "Este conector não tem uma leitura sem parâmetros para testar.");
  if (code.startsWith("tool_error"))
    return tr(`The tool rejected the call: ${code.slice("tool_error:".length)}.`, `A ferramenta recusou: ${code.slice("tool_error:".length)}.`);
  if (code.startsWith("tool_busy"))
    return tr("The tool was busy: reading will be queued again on the next cycle.", "A ferramenta estava ocupada: a leitura entra de novo na fila no próximo ciclo.");
  return tr("Could not read from the source.", "Não foi possível ler a fonte.");
}
