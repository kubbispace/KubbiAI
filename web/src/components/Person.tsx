import { Bot } from "lucide-react";
import { useState } from "react";
import { cn } from "../lib/cn";

export type AvatarSize = 20 | 24 | 32 | 40 | 64;
export type AvatarStatus = "green" | "yellow" | "gray" | "blue" | "critical";

const DIMS: Record<AvatarSize, string> = {
  20: "size-5 text-[8px]",
  24: "size-6 text-[9px]",
  32: "size-8 text-xs",
  40: "size-10 text-[13px]",
  64: "size-16 text-[20px]",
};
const DOT: Record<AvatarSize, string> = { 20: "size-1.5", 24: "size-2", 32: "size-2.5", 40: "size-3", 64: "size-4" };
const DOT_TONE: Record<AvatarStatus, string> = { green: "bg-green", yellow: "bg-yellow", gray: "bg-subtle", blue: "bg-primary", critical: "bg-critical" };
const PALETTE = ["bg-primary-soft text-primary-fg", "bg-yellow-soft text-yellow-fg", "bg-green-soft text-green-fg", "bg-gray-soft text-muted", "bg-violet/12 text-violet", "bg-critical-soft text-critical-fg"];

function initials(name: string): string {
  const parts = name.replace(/[^\p{L}\p{N}\s.-]/gu, " ").split(/[\s.-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "?") + (parts[1]?.[0] ?? "")).toUpperCase();
}

/** Stable tint per person: same subject, same colour, everywhere. */
function tint(seed: string): string {
  let hash = 0;
  for (const char of seed) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return PALETTE[hash % PALETTE.length] ?? "";
}

/** Only same-origin images: the CSP allows img-src 'self' and a remote URL would leak the viewer. */
export function safeAvatarUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url, window.location.origin);
    return parsed.origin === window.location.origin ? parsed.pathname + parsed.search : null;
  } catch {
    return null;
  }
}

export interface AvatarProps {
  name: string;
  subject?: string | null;
  src?: string | null;
  size?: AvatarSize;
  /** Agents get a robot glyph instead of a photo. */
  agent?: boolean;
  /** GitHub member without a platform account yet. */
  invited?: boolean;
  status?: AvatarStatus;
  /** Pulsing status dot (e.g. an agent running now). */
  live?: boolean;
  statusLabel?: string;
  /** The name is already shown next to the avatar: keep the image out of the accessibility tree. */
  decorative?: boolean;
  className?: string;
}

/** The one avatar used for every person and agent: photo, initials fallback, status and "convidado". */
export function Avatar({ name, subject, src, size = 24, agent, invited, status, live, statusLabel, decorative, className }: AvatarProps) {
  const [failed, setFailed] = useState<string | null>(null);
  const isAgent = agent || (subject ?? "").startsWith("agent:");
  const url = isAgent ? null : safeAvatarUrl(src);
  const showPhoto = url && failed !== url;
  const label = invited ? `${name} (convidado)` : name;
  const wrapper = cn("relative inline-flex shrink-0", className);
  const content = (
    <>
      <span
        className={cn(
          "inline-grid shrink-0 place-items-center overflow-hidden rounded-full font-extrabold select-none",
          DIMS[size],
          isAgent ? "bg-primary-soft text-primary-fg" : showPhoto ? "bg-gray-soft" : tint(subject || name),

        )}
      >
        {isAgent ? (
          <Bot className={size >= 40 ? "size-1/2" : "size-[60%]"} aria-hidden="true" />
        ) : showPhoto ? (
          <img
            src={url}
            alt=""
            width={size}
            height={size}
            loading="lazy"
            decoding="async"
            draggable={false}
            onError={() => setFailed(url)}
            className="size-full object-cover"
          />
        ) : (
          <span aria-hidden="true">{initials(name)}</span>
        )}
      </span>
      {/* Guest (on GitHub, not in the platform yet): a small grey dot; the photo stays whole. */}
      {invited && !status && <span title="Convidado" className={cn("absolute right-0 bottom-0 rounded-full bg-subtle ring-2 ring-surface", DOT[size])} />}
      {status && (
        <span
          title={statusLabel}
          className={cn("absolute right-0 bottom-0 rounded-full ring-2 ring-surface", DOT[size], DOT_TONE[status], live && "motion-safe:animate-live")}
        />
      )}
    </>
  );
  return decorative ? (
    <span className={wrapper} aria-hidden="true">
      {content}
    </span>
  ) : (
    <span className={wrapper} role="img" aria-label={label} title={label}>
      {content}
    </span>
  );
}

export function PersonChip({ name, subject, src, suffix, invited }: { name: string; subject?: string; src?: string | null; suffix?: string; invited?: boolean }) {
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5">
      <Avatar name={name} subject={subject} src={src} size={20} invited={invited} decorative />
      <span className="truncate">{name}</span>
      {suffix && <span className="shrink-0 text-subtle">{suffix}</span>}
    </span>
  );
}
