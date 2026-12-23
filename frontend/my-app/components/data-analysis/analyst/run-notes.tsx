import { Info } from "lucide-react";
import type { AnalysisRun } from "@/lib/data-analysis/analysis-types";
import { answerNotes } from "@/lib/data-analysis/run-status";

/** What the user should know about an answer, such as identical rows. */
export function RunNotes({ run }: { run: AnalysisRun | null }) {
  const notes = run ? answerNotes(run) : [];
  if (notes.length === 0) return null;

  return (
    <ul
      aria-label="Notes about this answer"
      className="flex flex-col gap-1.5 rounded-lg border border-border bg-card/60 p-3 text-xs leading-relaxed text-foreground"
    >
      {notes.map((note) => (
        <li key={note} className="flex items-start gap-1.5">
          <Info className="mt-0.5 size-3.5 shrink-0 text-[color:var(--accent-cyan)]" />
          {note}
        </li>
      ))}
    </ul>
  );
}
