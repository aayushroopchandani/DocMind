import { Info } from "lucide-react";
import type { AnalysisRun } from "@/lib/data-analysis/analysis-types";

/** Warnings written for the user. The others are about the pipeline itself. */
const USER_NOTES = new Set([
  "identical_rows",
  "planner_cannot_answer",
  "sheet_not_changed",
  "sheet_table_left_out",
]);

/** What the user should know about an answer, such as identical rows. */
export function RunNotes({ run }: { run: AnalysisRun | null }) {
  const notes = (run?.warnings_summary ?? []).filter((warning) =>
    USER_NOTES.has(warning.code),
  );
  if (notes.length === 0) return null;

  return (
    <ul
      aria-label="Notes about this answer"
      className="flex flex-col gap-1.5 rounded-lg border border-border bg-card/60 p-3 text-xs leading-relaxed text-foreground"
    >
      {notes.map((note) => (
        <li key={`${note.code}:${note.message}`} className="flex items-start gap-1.5">
          <Info className="mt-0.5 size-3.5 shrink-0 text-[color:var(--accent-cyan)]" />
          {note.message}
        </li>
      ))}
    </ul>
  );
}
