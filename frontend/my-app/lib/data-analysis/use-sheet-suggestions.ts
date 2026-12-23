"use client";

import { useEffect, useState } from "react";
import { sheetSuggestions } from "@/lib/data-analysis/suggestions";
import { readFirstRows } from "@/lib/data-analysis/workbook-snapshot";
import { activeArtifact } from "@/lib/data-analysis/workspace-state";
import { useWorkspace } from "@/components/data-analysis/workspace-provider";

const ROWS_TO_READ = 50;
const PAUSE_MS = 400;

/**
 * Questions that fit the open sheet. They follow the sheet while it changes.
 *
 * The result is null until the sheet has been read, and when no sheet is open.
 */
export function useSheetSuggestions(): string[] | null {
  const { state } = useWorkspace();
  const [suggestions, setSuggestions] = useState<string[] | null>(null);
  const artifact = activeArtifact(state);
  const isSheet = artifact?.type === "spreadsheet";

  useEffect(() => {
    if (!isSheet || !state.univerReady) return;
    // Wait for a pause, so that this doesn't run for every cell that is typed.
    const timer = window.setTimeout(() => {
      const rows = readFirstRows(ROWS_TO_READ);
      setSuggestions(rows && sheetSuggestions(rows));
    }, PAUSE_MS);
    return () => window.clearTimeout(timer);
  }, [
    isSheet,
    artifact?.id,
    artifact?.workbookRevision,
    state.analystContext.worksheetName,
    state.univerReady,
  ]);

  return isSheet ? suggestions : null;
}
