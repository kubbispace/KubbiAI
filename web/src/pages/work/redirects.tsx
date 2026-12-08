import { useEffect } from "react";
import { Navigate, useParams, useSearchParams } from "react-router-dom";
import { useSession } from "../../context/session";
import { useShell } from "../../context/shell";
import { rememberedSpace } from "./create";

/** The space a person lands on: the one used last in this browser, else the first of their teams. */
export function useDefaultSpace(): string | null {
  const { myTeams, teams, teamById } = useSession();
  const last = rememberedSpace();
  if (last && teamById(last)) return last;
  const first = myTeams[0] ?? teams[0];
  return first ? String(first.id) : null;
}

/** ADR 0007: /esteira is now the "Esteira IA" tab of a space; ?card=KEY opens the item. */
export function PipelineRedirect() {
  const [params] = useSearchParams();
  const fallback = useDefaultSpace();
  const card = params.get("card");
  if (card) return <Navigate to={`/itens/${encodeURIComponent(card)}`} replace />;
  const team = params.get("time") ?? fallback;
  return <Navigate to={team ? `/trabalho/${encodeURIComponent(team)}/esteira` : "/trabalho"} replace />;
}

/** /cards/:key → /itens/:key (cards are items that entered the pipeline). */
export function CardRedirect() {
  const { key = "" } = useParams();
  return <Navigate to={`/itens/${encodeURIComponent(key)}`} replace />;
}

/** Old "Novo requisito" link: open "Criar item" with the AI pipeline on, over the default space. */
export function NewItemRoute() {
  const fallback = useDefaultSpace();
  const { open } = useShell();
  useEffect(() => open("create", { teamId: fallback, pipeline: true }), [open, fallback]);
  return <Navigate to={fallback ? `/trabalho/${encodeURIComponent(fallback)}/esteira` : "/trabalho"} replace />;
}
