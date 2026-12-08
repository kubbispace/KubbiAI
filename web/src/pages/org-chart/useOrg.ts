import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { api } from "../../api/platform";
import type { OrgUnit } from "../../api/types";
import { isMissing } from "../../lib/errors";
import { useAgents, useRuns, useTeams } from "../../lib/queries";
import { composeOrg, normalizeOrg } from "./data";

/** GET /org when the gateway has it; otherwise the same tree composed from /teams, /agents and /runs. */
export function useOrgUnits(): { units: OrgUnit[] | undefined; error: unknown; refetch: () => void; composed: boolean } {
  const org = useQuery({ queryKey: ["org"], queryFn: ({ signal }) => api.org(signal), refetchInterval: 30_000 });
  const fallback = isMissing(org.error);
  const teams = useTeams();
  const agents = useAgents();
  const runs = useRuns({});
  const units = useMemo(() => {
    if (org.data !== undefined) return normalizeOrg(org.data);
    if (fallback && teams.data && agents.data) return composeOrg(teams.data, agents.data, runs.data ?? []);
    return undefined;
  }, [org.data, fallback, teams.data, agents.data, runs.data]);
  return {
    units,
    error: fallback ? (teams.error ?? agents.error) : org.error,
    refetch: () => void (fallback ? teams.refetch() : org.refetch()),
    composed: fallback,
  };
}
