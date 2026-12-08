// Error codes from `{"detail": "<code>"}` (src/kubbiai/platform/*.py) mapped by active locale (English default + pt-BR).
// Some codes carry a suffix after ":" (a field or parameter name), shown next to the message.
// Unknown codes fall back to a message chosen by HTTP status, so a new code never shows up raw.
import { getLocale, t, tr } from "../i18n";

const MESSAGES_EN: Record<string, string> = {
  authentication_required: "Your session expired. Sign in again.",
  forbidden: "You do not have permission for this action.",
  not_found: "Not found.",
  invalid_json: "The request body is not valid JSON.",
  invalid_request: "Invalid data",
  invalid_body: "Invalid request body.",
  invalid_id: "Invalid identifier.",
  invalid_product_id: "Invalid product.",
  invalid_team_id: "Invalid team.",
  invalid_agent_id: "Invalid agent.",
  invalid_heartbeat_id: "Invalid heartbeat.",
  invalid_stage: "This action is not available in the card's current stage.",
  stage_changed: "The card moved to another stage while you were acting. Refresh the page.",
  admin_only: "Only an organization administrator can do this.",
  dashboard_not_found: "Dashboard not found: it may have been deleted or not shared with you.",
  dashboard_read_only: "You have read-only access to this dashboard.",
  dashboard_changed: "Someone changed this dashboard while you were editing. Refresh the page.",
  dashboard_delete_forbidden: "Only the author, team tech lead, or admin can delete this dashboard.",
  save_first: "Save the dashboard before sharing.",
  unshare_first: "Remove sharing before turning the dashboard back into a temporary draft.",
  team_forbidden: "You can only choose a team you belong to.",
  only_author_unsaves: "Only the author can revert a dashboard to temporary.",
  invalid_filter: "Filter value outside dashboard options",
  invalid_dashboard: "The dashboard definition has an issue",
  invalid_share_person: "That person does not exist in the organization.",
  invalid_share_team: "That team does not exist.",
  snapshots_disabled: "Evidence snapshots are disabled by the administrator.",
  snapshot_not_found: "Snapshot not found, expired, or contains data from connections you cannot access.",
  no_conversation: "This dashboard did not come from an item conversation.",
  unknown_limit: "That limit does not exist on this connector",
  invalid_limit: "Invalid limit value",
  invalid_preset: "Unknown preset.",
  tool_limits_not_found: "This connector has no configurable limits.",
  tool_action_not_found: "This action does not exist on the connector.",
  source_required: "Choose a tool connection.",
  connection_unavailable: "The connection is disabled or needs to be reconfigured.",
  edge_not_allowed: "This connector has no remote zone: the platform calls it directly.",
  param_required: "Missing parameter",
  invalid_param: "Invalid parameter",
  unknown_param: "Unknown parameter",
  invalid_window: "Invalid time window: start must precede end, and end cannot be in the future.",
  no_search_action: "This connector has no search action to simulate.",
  type_not_in_space: "This team's space does not enable that item type (see Settings → Item types).",
  unknown_space_preset: "Unknown space template.",
  space_types_required: "Select at least one item type.",
  space_needs_a_top_level_type: "Include at least one non-subtask item type.",
  ai_working: "The AI is working on this item. Wait for it to finish or stop the turn.",
  spec_outdated: "The AI wrote a newer spec while you were reading. Review the latest version before approving.",
  turn_changed: "The AI already started another reply. Check the conversation before stopping.",
  no_active_turn: "The AI is not currently running.",
  turn_in_progress: "The AI is still replying. Your message was queued.",
  queue_empty: "There are no queued messages.",
  message_required: "Write a message.",
  message_too_long: "Message exceeds 8,000 characters.",
  message_not_found: "Message not found.",
  message_already_sent: "That message was already delivered to the AI.",
  not_message_author: "Only the author can remove a queued message.",
  conversation_forbidden: "Only the requester, their team, and admins can chat on this item.",
  turn_not_found: "AI reply not found.",
  card_key_conflict: "Conflict generating card key. Try again.",
  card_not_found: "Card not found.",
  comment_required: "Write a comment to continue.",
  invalid_action_data: "Invalid action data. Check the fields.",
  unknown_product: "Unknown product.",
  unknown_team: "Unknown team.",
  team_not_in_product: "The selected team does not belong to that product.",
  product_exists: "A product with that key already exists.",
  team_exists: "A team with that name already exists in this product.",
  team_not_found: "Team not found.",
  unknown_subject: "That person is not a known gateway user.",
  member_not_found: "That person is not a member of the team.",
  notification_not_found: "Notification not found.",
  agent_not_found: "Agent not found.",
  agent_disabled: "This agent is disabled.",
  unknown_agent: "Unknown agent.",
  invalid_connector: "Connector not allowed: use team connectors or ones you created.",
  heartbeat_not_found: "Heartbeat not found.",
  connector_not_found: "Connector not found.",
  auth_header_required: "Provide the authentication header name.",
  auth_header_unused: 'Custom header name is only used with the "Custom header" auth scheme.',
  credential_missing: "Configure your personal or team key before calling.",
  credential_not_found: "No key configured to remove.",
  invalid_scope: "Invalid scope.",
  call_not_found: "Tool call not found.",
  call_not_pending: "This call is no longer awaiting approval.",
  invalid_spec: "Invalid OpenAPI specification.",
  openapi_3_required: "The specification must be OpenAPI 3.",
  spec_too_large: "Specification is too large.",
  spec_without_paths: "The specification contains no paths.",
  too_many_operations: "The specification contains too many operations.",
  duplicate_operation_id: "Duplicate operationId found in the specification.",
  unresolved_reference: "The specification contains an unresolved $ref.",
  unsupported_reference: "External $ref references are not supported.",
  yaml_unavailable: "This server does not parse YAML. Upload the specification as JSON.",
  invalid_operation: "Invalid operation in specification.",
  invalid_path: "Invalid path in specification.",
  invalid_parameter: "Invalid parameter in specification.",
  invalid_parameters: "Invalid parameters.",
  path_parameters_mismatch: "Path parameters do not match the operation path.",
  invalid_base_url: "Invalid base URL.",
  https_required: "Base URL must use HTTPS.",
  blocked_address: "Blocked address: the URL resolves to an internal network.",
  address_not_found: "Could not resolve the API hostname.",
  invalid_ip: "Invalid IP address.",
  unknown_operation: "Operation not found in specification.",
  not_mcp_connector: "This connector is not a Remote MCP server.",
  mcp_timeout: "The remote MCP server timed out.",
  mcp_connection_failed: "Could not reach the remote MCP server.",
  mcp_auth_failed: "The remote MCP server rejected the credentials (401).",
  mcp_forbidden: "The remote MCP server denied access (403).",
  mcp_invalid_response: "The remote MCP server returned an invalid MCP JSON-RPC response.",
  mcp_initialize_failed: "MCP handshake (initialize) failed on the remote server.",
  mcp_tools_list_failed: "Could not list tools from the remote MCP server.",
  mcp_invalid_tools: "The remote MCP server returned an invalid tool catalog.",
  invalid_mcp_arguments: "MCP tool arguments must be a JSON object.",
  missing_argument: "Missing required argument",
  unknown_argument: "Unknown argument",
  body_not_allowed: "This operation does not accept a request body.",
  body_required: "This operation requires a JSON body.",
  body_too_large: "Request body is too large.",
  missing_path_parameter: "Missing path parameter",
  missing_query_parameter: "Missing query parameter",
  unknown_path_parameter: "Unknown path parameter",
  unknown_query_parameter: "Unknown query parameter",
  invalid_parameter_value: "Invalid value for parameter",
  value_not_in_enum: "Value outside allowed options for parameter",
  too_many_values: "Too many values for parameter",
  invalid_kind: "Invalid resource kind.",
  title_required: "Enter a title.",
  description_required: "A skill needs a description so the AI knows when to load it.",
  description_too_long: "Description exceeds 300 characters.",
  team_required: "Choose a team.",
  team_not_allowed: "Only team-scoped resources accept a team.",
  not_a_team_member: "You are not a member of that team.",
  managed_by_github: "This resource is synced from GitHub: edit it in the repository.",
  invalid_promotion: "Invalid promotion: personal promotes to team, and team promotes to organization.",
  promotion_pending: "A promotion request is already awaiting review.",
  resource_not_found: "Resource not found.",
  version_not_found: "Version not found.",
  review_not_found: "Review not found.",
  ingestion_not_found: "Ingestion not yet recorded.",
  own_request: "The requester cannot approve their own review.",
  ingestion_not_ready: "This version is still processing. Decide once ingestion completes.",
  file_required: "Choose a file.",
  content_required: "Content is empty.",
  too_large: "File exceeds the 20 MB limit.",
  unsupported_type: "Unsupported format: upload Markdown, text, HTML, OpenAPI, PDF, or DOCX.",
  conversion_failed: "Could not convert file",
  ingestion_error: "Error processing file. Republish or contact the platform team.",
  query_required: "Enter a search query.",
  section_not_found: "Section not found.",
  unsafe_unicode: "Text contains disallowed invisible or bidirectional control characters",
  unsafe_instruction: "Skill contains an instruction blocked by security guardrails",
  catalog_skill_not_found: "Skill template not found.",
  already_installed: "This skill is already in your skills.",
  skill_not_found: "Skill not found.",
  skill_not_ready: "This skill is still processing.",
  invalid_category: "Invalid category.",
  no_changes: "Nothing changed compared to the current version.",
  item_not_found: "Item not found.",
  version_conflict: "Someone else updated this item while you were editing.",
  stale_version: "Someone else updated this item while you were editing.",
  transition_not_allowed: "The team workflow does not allow that status transition.",
  gate_blocked: "Pipeline gate blocks that status",
  spec_not_approved: "The spec has not been approved yet.",
  pr_required: "Link a pull request before moving forward.",
  checks_pending: "CI checks have not passed yet.",
  checks_failed: "CI checks are failing.",
  dev_evidence_required: "Development evidence is required.",
  release_not_approved: "Production release approval is required.",
  field_required: "Fill in the required field",
  invalid_parent: "Invalid parent for this item type.",
  invalid_type: "Invalid item type.",
  invalid_option: "Invalid option for field",
  invalid_link: "Invalid link.",
  link_exists: "That link already exists.",
  attachment_too_large: "Attachment exceeds size limit.",
  bulk_too_large: "Select at most 100 items.",
  unknown_provider: "Model provider not found or outside your scope.",
  model_not_in_catalog: "This model is not in the provider catalog (or is hidden). Pick another.",
  protocol_mismatch: "Only OpenAI-compatible models can be used by platform agents.",
  model_required: "Choose a model from the provider.",
  model_requires_pipeline: "Model selection applies only to AI pipeline items.",
  model_not_available: "No allowed model for this area. Pick another or ask an admin to update policy.",
  model_window_unknown: "This model has no context window configured. Admins set it in Integrations › Models.",
  model_context_invalid: "Selected model has an invalid context window. Admins set it in Integrations › Models.",
  model_not_allowed: "This model is not allowed here.",
  policy_blocked: "Organization policy blocks providers of this scope in this area.",
  domain_not_allowed: "The URL domain is not in the policy allowlist.",
  provider_disabled: "This provider is disabled.",
  provider_not_found: "Provider not found.",
  provider_out_of_scope: "You cannot create a provider in this scope.",
  managed_by_config: "This provider comes from server configuration and cannot be edited here.",
  model_not_found: "Model not found in catalog.",
  unknown_model: "Unknown model: choose one from the catalog.",
  invalid_model_choice: "Invalid model selection.",
  https_base_url_required: "Use an HTTPS base URL.",
  invalid_provider_name: "Invalid provider name.",
  invalid_provider_kind: "Invalid provider kind.",
  invalid_credential: "Invalid key.",
  invalid_header_value: "Invalid header value.",
  too_many_headers: "Too many extra headers.",
  invalid_policy_scope: "Invalid policy scope.",
  invalid_allowed_domains: "Invalid domain in allowlist (use example.com or *.example.com).",
  budget_exceeded: "Monthly model budget exceeded.",
  upstream_unavailable: "The model provider did not respond.",
  upstream_timeout: "The model provider timed out.",
  catalog_unavailable: "The provider did not return its model catalog.",
  catalog_timeout: "Timed out fetching the model catalog.",
  catalog_invalid: "Provider returned an unexpected model list format.",
  catalog_too_large: "Provider model list is too large.",
  catalog_http_401: "Provider rejected the API key (401).",
  catalog_http_403: "Provider denied access (403).",
  catalog_http_404: "Base URL has no /models endpoint (404). Check whether it ends in /v1.",
};

const MESSAGES_PT: Partial<Record<string, string>> = {
  authentication_required: "Sua sessão expirou. Entre novamente.",
  forbidden: "Você não tem permissão para esta ação.",
  not_found: "Não encontrado.",
  invalid_request: "Dados inválidos",
  admin_only: "Só o admin da organização pode fazer isso.",
  unsafe_unicode: "O texto contém caracteres invisíveis de controle não permitidos",
  unsafe_instruction: "A skill contém uma instrução bloqueada pelos guardrails",
  catalog_skill_not_found: "Modelo de skill não encontrado.",
  already_installed: "Esta skill já está nas suas skills.",
  skill_not_found: "Skill não encontrada.",
  skill_not_ready: "Esta skill ainda está sendo processada.",
  invalid_category: "Categoria inválida.",
  no_changes: "Nada mudou em relação à versão atual.",
  managed_by_github: "Este recurso vem do GitHub: edite no repositório.",
  own_request: "Quem pediu a revisão não pode decidir: outra pessoa aprova.",
  not_a_team_member: "Você não participa desse time.",
  gate_blocked: "A esteira ainda não permite esse status",
  not_mcp_connector: "Este conector não é um servidor MCP remoto.",
  mcp_timeout: "O servidor MCP remoto demorou demais para responder.",
  mcp_connection_failed: "Não foi possível conectar ao servidor MCP remoto.",
  mcp_auth_failed: "O servidor MCP remoto rejeitou a credencial (401).",
  mcp_forbidden: "O servidor MCP remoto negou o acesso (403).",
  mcp_invalid_response: "O servidor MCP remoto retornou uma resposta JSON-RPC inválida.",
  mcp_initialize_failed: "Falha no handshake MCP (initialize) com o servidor remoto.",
  mcp_tools_list_failed: "Não foi possível listar as ferramentas do servidor MCP remoto.",
  mcp_invalid_tools: "O servidor MCP remoto retornou um catálogo de ferramentas inválido.",
  invalid_mcp_arguments: "Os argumentos da ferramenta MCP precisam ser um objeto JSON.",
  missing_argument: "Falta argumento obrigatório",
  unknown_argument: "Argumento desconhecido",
};

const BY_STATUS_EN: Record<number, string> = {
  400: "Bad request.",
  401: "Your session expired. Sign in again.",
  403: "You do not have permission for this action.",
  404: "Not found.",
  409: "Conflict: the record changed or already exists. Refresh the page.",
  413: "Payload too large.",
  422: "Invalid data. Check the fields.",
  429: "Too many requests. Wait a moment and try again.",
  500: "Internal server error. Try again shortly.",
  502: "Service unavailable. Try again shortly.",
  503: "Service unavailable. Try again shortly.",
  504: "The server took too long to respond.",
};

const BY_STATUS_PT: Record<number, string> = {
  400: "Requisição inválida.",
  401: "Sua sessão expirou. Entre novamente.",
  403: "Você não tem permissão para esta ação.",
  404: "Não encontrado.",
  409: "Conflito: o registro mudou ou já existe. Atualize a página.",
  413: "Conteúdo grande demais.",
  422: "Dados inválidos. Confira os campos.",
  429: "Muitas requisições. Aguarde um pouco e tente de novo.",
  500: "Erro interno do servidor. Tente de novo em instantes.",
  502: "Serviço indisponível. Tente de novo em instantes.",
  503: "Serviço indisponível. Tente de novo em instantes.",
  504: "O servidor demorou demais para responder.",
};

function statusMessage(status: number): string | undefined {
  return getLocale() === "pt-BR" ? BY_STATUS_PT[status] : BY_STATUS_EN[status];
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string | null;

  constructor(status: number, code: string | null, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

interface ValidationItem {
  loc?: unknown[];
  msg?: string;
}

function validationMessage(items: ValidationItem[]): string {
  const fields = items
    .map((item) => (Array.isArray(item.loc) ? item.loc.filter((p) => p !== "body").join(".") : ""))
    .filter(Boolean);
  const unique = [...new Set(fields)];
  return unique.length
    ? t("err.invalid_fields", { fields: unique.join(", ") })
    : (statusMessage(422) ?? tr("Invalid data.", "Dados inválidos."));
}

/** Text for an error code such as `invalid_request:title` or `secret_detected:line:12:aws_key`; null when unknown. */
export function describeCode(code: string): string | null {
  const cut = code.indexOf(":");
  const base = cut < 0 ? code : code.slice(0, cut);
  const suffix = cut < 0 ? "" : code.slice(cut + 1);
  if (base === "limit_out_of_range") {
    const [, low, high] = suffix.split(":");
    return t("err.limit_out_of_range", { range: low ? ` (${low}–${high})` : "" });
  }
  if (base === "window_too_long") return t("err.window_too_long", { days: suffix });
  if (base === "tool_busy") return t("err.tool_busy");
  if (base === "tool_error") return t("err.tool_error", { reason: suffix });
  if (base === "secret_detected") {
    const [, line, kind] = suffix.split(":");
    return t("err.secret_detected", {
      kind: kind ? ` (${kind})` : "",
      line: line ? tr(` on line ${line}`, ` na linha ${line}`) : "",
    });
  }
  const locale = getLocale();
  const known =
    locale === "pt-BR"
      ? (MESSAGES_PT[code] ?? MESSAGES_PT[base] ?? MESSAGES_EN[code] ?? MESSAGES_EN[base])
      : (MESSAGES_EN[code] ?? MESSAGES_EN[base]);
  if (!known) return null;
  if (suffix) return `${known.replace(/\.$/, "")}: ${suffix}.`;
  return /[.!?]$/.test(known) ? known : `${known}.`;
}

/** Builds an ApiError from a response body of any shape (string code, FastAPI list, or nothing). */
export function errorFrom(status: number, body: unknown): ApiError {
  const fields = body && typeof body === "object" ? (body as { detail?: unknown; error?: unknown }) : {};
  const detail = fields.detail ?? (typeof fields.error === "string" ? fields.error : undefined);
  if (typeof detail === "string") {
    return new ApiError(status, detail, describeCode(detail) ?? statusMessage(status) ?? t("err.code_status", { status }));
  }
  if (Array.isArray(detail)) {
    return new ApiError(status, "validation_error", validationMessage(detail as ValidationItem[]));
  }
  return new ApiError(status, null, statusMessage(status) ?? t("err.unexpected_status", { status }));
}

export function messageOf(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof TypeError) return t("err.network");
  if (error instanceof Error && error.message) return error.message;
  return t("err.unexpected");
}

/** True when the endpoint does not exist yet. */
export function isMissing(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 404 || error.status === 405) && error.code === "not_found";
}
