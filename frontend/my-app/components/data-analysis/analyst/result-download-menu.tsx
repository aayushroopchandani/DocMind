"use client";

import { useState } from "react";
import { ChevronDown, Download, LoaderCircle } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { AnalysisApiError } from "@/lib/data-analysis/api-client";
import {
  downloadRunExecutionResult,
  type ResultFileKind,
} from "@/lib/data-analysis/execution/execution-api";
import {
  RESULT_FILES,
  resultFileName,
  resultProblem,
} from "@/lib/data-analysis/execution/full-result";
import { downloadBlob } from "@/lib/data-analysis/sheet/download";

/**
 * Download the full result as an Excel or a CSV file (P23 in docs/known-problems.md).
 *
 * The backend writes the file from the stored result, so it has every row and not
 * only the ones on the screen. The Excel file keeps text as text and dates as dates.
 * The CSV file is for other programs, and for a result that is too big for Excel.
 */

interface Props {
  runId: string;
  /** The question that the result answers. The file is named after it. */
  question: string;
  size?: "xs" | "sm";
}

export function ResultDownloadMenu({ runId, question, size = "xs" }: Props) {
  const [busy, setBusy] = useState(false);

  const download = async (kind: ResultFileKind) => {
    if (busy) return;
    setBusy(true);
    try {
      const file = await downloadRunExecutionResult(runId, kind);
      downloadBlob(resultFileName(question, kind), file);
    } catch (error) {
      const known = error instanceof AnalysisApiError ? error : null;
      toast.error(resultProblem("file", known?.status ?? null, known?.message));
    } finally {
      setBusy(false);
    }
  };

  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        render={
          <Button variant="outline" size={size} disabled={busy}>
            {busy ? (
              <LoaderCircle data-icon="inline-start" className="animate-spin" />
            ) : (
              <Download data-icon="inline-start" />
            )}
            {busy ? "Preparing…" : "Download"}
            {busy ? null : <ChevronDown data-icon="inline-end" />}
          </Button>
        }
      />
      <DropdownMenuContent align="end" className="w-44">
        {RESULT_FILES.map((file) => (
          <DropdownMenuItem key={file.kind} onClick={() => void download(file.kind)}>
            {file.label}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
