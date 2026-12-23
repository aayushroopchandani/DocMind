import type {
  AnalysisPlan,
  PlanWriteTarget,
} from "@/lib/data-analysis/analysis-types";

/**
 * The places in a sheet that a plan writes to.
 *
 * An approval has to prove that these cells didn't change since the plan was made. A
 * plan that only reads has none, and the backend refuses an approval that names one.
 */
export function writeTargets(
  plan: Pick<AnalysisPlan, "write_intents">,
): PlanWriteTarget[] {
  const targets = new Map<string, PlanWriteTarget>();
  for (const { kind, target } of plan.write_intents) {
    if (kind !== "write_workbook" || !target) continue;
    const { workbook_id, worksheet_id, source_range_a1 } = target;
    targets.set(`${workbook_id}:${worksheet_id}:${source_range_a1}`, target);
  }
  return [...targets.values()];
}
