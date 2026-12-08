// Adapted from Paperclip — ui/src/components/StatusGlyph.tsx (commit fb66325).
// Copyright (c) 2025 Paperclip AI. MIT License: see web/THIRD_PARTY_NOTICES.md.
// Changes: mapped to pipeline stages, checks, and PRs with KubbiAI design tokens.
import {
  Ban,
  CircleCheck,
  CircleDashed,
  CircleDot,
  CircleMinus,
  Clock,
  createLucideIcon,
  GitMerge,
  GitPullRequest,
  GitPullRequestClosed,
  GitPullRequestDraft,
  type LucideIcon,
} from "lucide-react";
import { cn } from "../lib/cn";

export type GlyphSize = "sm" | "md" | "lg";

/** sm 14 / md 16 / lg 20 — the only sizes the glyph ships at. */
const SIZE_PX: Record<GlyphSize, number> = { sm: 14, md: 16, lg: 20 };

// LoaderCircle uses a 9-unit radius. Keep its open arc on the same 10-unit circle as the others.
const ProgressSpinner = createLucideIcon("ProgressSpinner", [
  ["circle", { cx: "12", cy: "12", r: "10", pathLength: "100", strokeDasharray: "80 20", key: "progress" }],
]);

interface GlyphSpec {
  icon: LucideIcon;
  color: string;
  spin?: boolean;
}

/** One shape per stage, used everywhere (list, board, peek, detail, palette, home). */
const STAGE: Record<string, GlyphSpec> = {
  requisito: { icon: CircleDashed, color: "text-stage-requisito" },
  refinamento: { icon: ProgressSpinner, color: "text-stage-ia", spin: true },
  execucao: { icon: ProgressSpinner, color: "text-stage-ia", spin: true },
  revisao: { icon: CircleDot, color: "text-stage-humano" },
  aprovacao: { icon: CircleDot, color: "text-stage-humano" },
  quality_gate: { icon: Clock, color: "text-stage-auto" },
  dev: { icon: Clock, color: "text-stage-auto" },
  concluido: { icon: CircleCheck, color: "text-stage-done" },
  cancelado: { icon: Ban, color: "text-stage-cancel" },
};

const CHECK: Record<string, GlyphSpec> = {
  pass: { icon: CircleCheck, color: "text-stage-done" },
  fail: { icon: CircleMinus, color: "text-critical" },
  pending: { icon: CircleDashed, color: "text-stage-requisito" },
};

const PR: Record<string, GlyphSpec> = {
  open: { icon: GitPullRequest, color: "text-stage-done" },
  draft: { icon: GitPullRequestDraft, color: "text-stage-requisito" },
  merged: { icon: GitMerge, color: "text-violet" },
  closed: { icon: GitPullRequestClosed, color: "text-critical" },
};

interface GlyphProps {
  size?: GlyphSize;
  className?: string;
  /** Accessible label; when set the SVG gets role="img", else it is decorative. */
  title?: string;
}

function Glyph({ spec, size = "md", className, title }: GlyphProps & { spec: GlyphSpec }) {
  const Icon = spec.icon;
  const a11y = title ? ({ role: "img", "aria-label": title } as const) : ({ "aria-hidden": true } as const);
  return (
    <Icon
      size={SIZE_PX[size]}
      strokeWidth={2}
      className={cn(
        "inline-block shrink-0 align-middle",
        spec.color,
        spec.spin && "motion-safe:animate-[spin_2.4s_linear_infinite]",
        className,
      )}
      {...a11y}
    />
  );
}

export function StageGlyph({ stage, ...props }: GlyphProps & { stage: string }) {
  return <Glyph spec={STAGE[stage] ?? STAGE.requisito} {...props} />;
}

export function CheckGlyph({ status, ...props }: GlyphProps & { status: string }) {
  return <Glyph spec={CHECK[status] ?? CHECK.pending} {...props} />;
}

export function PrGlyph({ state, draft, ...props }: GlyphProps & { state: string; draft?: boolean }) {
  const key = draft && state === "open" ? "draft" : state;
  return <Glyph spec={PR[key] ?? PR.open} {...props} />;
}
