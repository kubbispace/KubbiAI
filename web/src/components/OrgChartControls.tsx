// Adapted from Paperclip — ui/src/components/OrgChartControls.tsx (commit fb66325).
// Copyright (c) 2025 Paperclip AI. MIT License: see web/THIRD_PARTY_NOTICES.md.
// Changes: tooltip + shortcut buttons, "center" action, i18n labels.
import { Crosshair, Maximize2, Minus, Plus } from "lucide-react";
import type { ReactNode } from "react";
import { useI18n } from "../i18n";
import { IconButton } from "./ui/button";

export interface OrgChartActions {
  zoomIn: () => void;
  zoomOut: () => void;
  fit: () => void;
  center: () => void;
}

export function OrgChartControls({ zoomIn, zoomOut, fit, center, zoom, children }: OrgChartActions & { zoom: number; children?: ReactNode }) {
  const { tr } = useI18n();
  return (
    <div className="flex items-center gap-2">
      {children}
      <fieldset className="flex items-center rounded-md border border-border-soft bg-surface p-0.5">
        <legend className="sr-only">{tr("Org chart camera", "Câmera do organograma")}</legend>
        <IconButton label={tr("Zoom out", "Diminuir zoom")} shortcut="-" onClick={zoomOut}>
          <Minus className="size-4" aria-hidden="true" />
        </IconButton>
        <span className="w-11 text-center font-mono text-xs text-muted" aria-live="polite">
          {Math.round(zoom * 100)}%
        </span>
        <IconButton label={tr("Zoom in", "Aumentar zoom")} shortcut="+" onClick={zoomIn}>
          <Plus className="size-4" aria-hidden="true" />
        </IconButton>
        <IconButton label={tr("Fit to screen", "Ajustar à tela")} shortcut="0" onClick={fit}>
          <Maximize2 className="size-4" aria-hidden="true" />
        </IconButton>
        <IconButton label={tr("Center", "Centralizar")} shortcut="C" onClick={center}>
          <Crosshair className="size-4" aria-hidden="true" />
        </IconButton>
      </fieldset>
    </div>
  );
}
