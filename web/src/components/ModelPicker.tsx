import { useQuery } from "@tanstack/react-query";
import { Command } from "cmdk";
import { Brain, Check, ChevronDown, Eye, Lock, Wrench } from "lucide-react";
import { useState } from "react";
import { type CatalogEntry, type ModelArea, type ModelChoice, models, price, SCOPE_NAMES, tokens } from "../api/models";
import type { Id } from "../api/types";
import { tr as trStatic, useI18n } from "../i18n";
import { cn } from "../lib/cn";
import { describeCode, isMissing } from "../lib/errors";
import { formatCents } from "../lib/format";
import { Badge } from "./ui/badge";
import { Popover, PopoverContent, PopoverTrigger } from "./ui/popover";

const CAP_ICON: Record<string, typeof Wrench> = { tools: Wrench, vision: Eye, reasoning: Brain };
const capLabel = (c: string) =>
  c === "tools" ? trStatic("tools", "ferramentas") : c === "vision" ? trStatic("vision", "visão") : c === "reasoning" ? trStatic("reasoning", "raciocínio") : c;

export const useModelOptions = (area?: ModelArea, teamId?: Id | null) =>
  useQuery({ queryKey: ["models", "catalog", area ?? "", String(teamId ?? "")], queryFn: ({ signal }) => models.catalog(area, teamId, signal), retry: false, staleTime: 60_000 });

/** Platform agents (refinement, execution, heartbeats, triage) speak only the OpenAI protocol. */
const blockReason = (o: CatalogEntry, protocol?: string) =>
  o.policy?.allowed === false
    ? trStatic(
        `Blocked by policy in this area${o.policy.reason && o.policy.reason !== "policy_blocked" ? `: ${(describeCode(o.policy.reason) ?? o.policy.reason).replace(/\.$/, "").toLowerCase()}` : ""}`,
        `Bloqueado pela política nesta área${o.policy.reason && o.policy.reason !== "policy_blocked" ? `: ${(describeCode(o.policy.reason) ?? o.policy.reason).replace(/\.$/, "").toLowerCase()}` : ""}`,
      )
    : protocol && o.protocol && o.protocol !== protocol
      ? trStatic("Unavailable here: platform agents only use the OpenAI protocol", "Indisponível aqui: os agentes da plataforma só usam o protocolo OpenAI")
      : null;

function Caps({ list }: { list?: string[] }) {
  return (
    <span className="flex items-center gap-0.5">
      {(list ?? []).map((c) => {
        const Icon = CAP_ICON[c];
        return Icon ? <Icon key={c} className="size-3 text-subtle" role="img" aria-label={capLabel(c)} /> : null;
      })}
    </span>
  );
}

/**
 * The one model picker: non-modal popover with search, grouped by provider, window and price on
 * each option; options the area's policy blocks are disabled with the reason. `null` = default
 * resolution (personal preference → team → organization).
 */
export function ModelPicker({
  value,
  onChange,
  area,
  teamId,
  label,
  protocol,
  compact,
  allowDefault = true,
  defaultLabel,
  className,
}: {
  value: ModelChoice | null | undefined;
  onChange: (choice: ModelChoice | null) => void;
  /** Area whose policy seals the options; none = no seal (team and organization defaults). */
  area?: ModelArea;
  teamId?: Id | null;
  label?: string;
  /** Only models of this protocol can be picked (platform agents: "openai"). */
  protocol?: "openai" | "anthropic";
  compact?: boolean;
  allowDefault?: boolean;
  defaultLabel?: string;
  className?: string;
}) {
  const { tr } = useI18n();
  const resolvedLabel = label ?? tr("Model", "Modelo");
  const resolvedDefault = defaultLabel ?? tr("Default", "Padrão");
  const [open, setOpen] = useState(false);
  const options = useModelOptions(area, teamId);
  const list = (options.data ?? []).filter((o) => !o.hidden);
  const current = value ? list.find((o) => String(o.provider_id) === String(value.provider_id) && o.model === value.model) : undefined;
  const groups = new Map<string, CatalogEntry[]>();
  for (const o of list) {
    const key = `${o.provider_id}`;
    groups.set(key, [...(groups.get(key) ?? []), o]);
  }
  const unavailable = isMissing(options.error);
  const text = value ? (current?.name ?? value.model) : resolvedDefault;

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        aria-label={`${resolvedLabel}: ${text}`}
        disabled={unavailable}
        title={unavailable ? tr("Model selection is not yet available in this environment", "Escolha de modelo ainda não disponível neste ambiente") : undefined}
        className={cn(
          "inline-flex max-w-full min-w-0 items-center gap-1.5 rounded-md border border-border-soft bg-surface px-2 text-left text-[13px] hover:bg-hover disabled:opacity-50",
          compact ? "h-7" : "h-8",
          className,
        )}
      >
        {!compact && <span className="shrink-0 text-muted">{resolvedLabel}:</span>}
        <span className={cn("min-w-0 truncate", value ? "font-mono text-xs font-semibold" : "font-semibold text-muted")}>{text}</span>
        {current && <span className="shrink-0 font-mono text-xs text-subtle">{tokens(current.context_window)}</span>}
        <ChevronDown className="size-3 shrink-0 opacity-60" aria-hidden="true" />
      </PopoverTrigger>
      <PopoverContent className="w-[26rem] max-w-[calc(100vw-24px)] p-0">
        <Command label={resolvedLabel} loop>
          <Command.Input autoFocus placeholder={tr("Search model or provider…", "Buscar modelo ou provedor…")} className="h-9 w-full border-b border-border-soft bg-transparent px-3 text-[13px] outline-none" />
          <Command.List className="max-h-80 overflow-y-auto p-1">
            <Command.Empty className="px-3 py-4 text-center text-[13px] text-muted">{options.isLoading ? tr("Loading models…", "Carregando modelos…") : tr("No models found.", "Nenhum modelo encontrado.")}</Command.Empty>
            {allowDefault && (
              <Command.Item
                value={`__default ${resolvedDefault}`}
                onSelect={() => {
                  onChange(null);
                  setOpen(false);
                }}
                className="flex items-start gap-2 rounded-md px-2 py-1.5 text-[13px]"
              >
                <span className="w-4 pt-0.5">{!value && <Check className="size-3.5 text-primary" aria-hidden="true" />}</span>
                <span>
                  <span className="block font-semibold">{resolvedDefault}</span>
                  <span className="block text-xs text-muted">{tr("Your preference → team → organization", "Sua preferência → time → organização")}</span>
                </span>
              </Command.Item>
            )}
            {[...groups.values()].map((group) => {
              const first = group[0];
              if (!first) return null;
              return (
                <Command.Group
                  key={String(first.provider_id)}
                  heading={
                    <span className="flex items-center gap-1.5">
                      {first.provider_name}
                      <Badge tone="outline" className="normal-case">
                        {SCOPE_NAMES[first.provider_scope] ?? first.provider_scope}
                      </Badge>
                    </span>
                  }
                >
                  {group.map((o) => {
                    const blocked = blockReason(o, protocol);
                    const selected = value && String(value.provider_id) === String(o.provider_id) && o.model === value.model;
                    return (
                      <Command.Item
                        key={`${o.provider_id}-${o.model}`}
                        value={`${o.provider_name} ${o.model} ${o.name ?? ""}`}
                        disabled={Boolean(blocked)}
                        onSelect={() => {
                          if (blocked) return;
                          onChange({ provider_id: o.provider_id, model: o.model });
                          setOpen(false);
                        }}
                        className={cn("flex items-start gap-2 rounded-md px-2 py-1.5 text-[13px]", blocked && "cursor-not-allowed opacity-60")}
                      >
                        <span className="w-4 pt-0.5">{selected && <Check className="size-3.5 text-primary" aria-hidden="true" />}</span>
                        <span className="min-w-0 flex-1">
                          <span className="flex items-center gap-1.5">
                            <span className="truncate font-mono text-xs font-semibold">{o.model}</span>
                            {o.default && <Badge tone="blue">{tr("default", "padrão")}</Badge>}
                            <Caps list={o.capabilities} />
                          </span>
                          <span className="flex items-center gap-2 font-mono text-xs text-subtle">
                            <span title={tr("Context window", "Janela de contexto")}>{tokens(o.context_window)} ctx</span>
                            {o.max_output ? <span title={tr("Max output", "Saída máxima")}>{tokens(o.max_output)} {tr("out", "saída")}</span> : null}
                            <span title={tr("Price per million tokens, input / output", "Preço por milhão de tokens, entrada / saída")}>{price(o.input_price, o.output_price)}</span>
                          </span>
                          {blocked && (
                            <span className="mt-0.5 flex items-start gap-1 text-xs font-semibold text-critical-fg">
                              <Lock className="mt-0.5 size-3 shrink-0" aria-hidden="true" />
                              {blocked}
                            </span>
                          )}
                        </span>
                      </Command.Item>
                    );
                  })}
                </Command.Group>
              );
            })}
          </Command.List>
          <p className="border-t border-border-soft px-3 py-1.5 text-xs text-subtle">{tr("USD per million tokens (input / output)", "US$ por milhão de tokens (entrada / saída)")}</p>
        </Command>
      </PopoverContent>
    </Popover>
  );
}

/** "provider · model" + cost, for runs and investigations (the provider name comes from the list when only the id is known). */
export function ModelUsed({ providerId, provider: providerName, model, costCents, className }: { providerId?: Id | null; provider?: string | null; model?: string | null; costCents?: number | null; className?: string }) {
  const providers = useQuery({ queryKey: ["models", "providers"], queryFn: ({ signal }) => models.providers(signal), retry: false, staleTime: 5 * 60_000, enabled: providerId != null && !providerName });
  const provider = providerName ?? providers.data?.find((p) => String(p.id) === String(providerId))?.name ?? null;
  if (!model && !provider && costCents == null) return null;
  return (
    <span className={cn("inline-flex min-w-0 items-center gap-1.5 text-xs text-muted", className)}>
      {provider && <span className="truncate">{provider}</span>}
      {provider && model && <span aria-hidden="true">·</span>}
      {model && <span className="truncate font-mono">{model}</span>}
      {costCents != null && <span className="shrink-0 font-mono text-subtle">{formatCents(costCents)}</span>}
    </span>
  );
}
