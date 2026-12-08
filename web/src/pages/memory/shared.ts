// Memory helpers shared with the sidebar (the page itself stays lazy-loaded).
import { useQuery } from "@tanstack/react-query";
import { knowledge, type MemoryCategory } from "../../api/knowledge";

export const memoryKeys = {
  all: ["knowledge", "memories"] as const,
  list: (filters: object) => ["knowledge", "memories", filters] as const,
};

export function categoryLabel(category: MemoryCategory, tr: (en: string, pt: string) => string): string {
  switch (category) {
    case "fact":
      return tr("Fact", "Fato");
    case "decision":
      return tr("Decision", "Decisão");
    case "lesson":
      return tr("Lesson", "Lição");
    case "preference":
      return tr("Preference", "Preferência");
  }
}

/** Proposals the person may see (the sidebar badge counts the ones they decide). */
export const useMemoryProposals = () =>
  useQuery({
    queryKey: memoryKeys.list({ status: "proposed", limit: 100 }),
    queryFn: ({ signal }) => knowledge.memories({ status: "proposed", limit: 100 }, signal),
    refetchInterval: (query) => (query.state.error ? false : 30_000),
    retry: false,
  });
