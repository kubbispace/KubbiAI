// Adaptado de Paperclip — ui/src/components/CostAmount.tsx (commit fb66325).
// Copyright (c) 2025 Paperclip AI. Licença MIT: veja web/THIRD_PARTY_NOTICES.md.
// Alterações: reais (R$) com centavos fracionários, sem rótulo de estimativa.
import type { ReactNode } from "react";
import { formatCents } from "../lib/format";

export function CostAmount({ costCents, suffix }: { costCents: number | null | undefined; suffix?: ReactNode }) {
  return (
    <span className="font-mono font-medium whitespace-nowrap tabular-nums">
      {typeof costCents === "number" ? formatCents(costCents) : "—"}
      {suffix}
    </span>
  );
}
