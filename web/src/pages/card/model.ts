import { useMemo } from "react";
import { criteriaFor, normalizeArtifacts, textOf } from "../../api/normalize";
import type { Card } from "../../api/types";
import { useSession } from "../../context/session";
import { aiWorking } from "../../lib/queries";

/** Artifacts, acceptance criteria and "AI working" of an item that entered the pipeline (the /cards facade). */
export function useCardModel(card: Card | undefined) {
  const { stages } = useSession();
  const artifacts = useMemo(() => normalizeArtifacts(card), [card]);
  const criteria = useMemo(() => criteriaFor(card, textOf(artifacts.latest.spec)), [card, artifacts]);
  return { artifacts, criteria, working: aiWorking(card, stages) };
}
