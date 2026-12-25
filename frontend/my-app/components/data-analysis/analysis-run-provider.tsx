"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { toast } from "sonner";
import { createChat, uploadPdfs } from "@/lib/api";
import {
  controlAnalysisRun,
  createAnalysisRun,
  decideAnalysisPlan,
  getAnalysisPlan,
  getAnalysisRun,
  listAnalysisRuns,
  resumeAnalysisRunAsNew,
  streamAnalysisEvents,
  uploadWorkbookSnapshot,
} from "@/lib/data-analysis/analysis-api";
import type {
  AnalysisPlan,
  AnalysisRun,
  AnalysisRunEvent,
  WorkbookVersionGuard,
} from "@/lib/data-analysis/analysis-types";
import { TERMINAL_RUN_STATUSES } from "@/lib/data-analysis/analysis-types";
import {
  getRunExecution,
  getRunExecutionChart,
  getRunExecutionPreview,
} from "@/lib/data-analysis/execution/execution-api";
import {
  IDLE_EXECUTION_PROGRESS,
  foldExecutionEvent,
  type ExecutionProgress,
} from "@/lib/data-analysis/execution/execution-events";
import type {
  ExecutionChartResponse,
  ExecutionPreviewResponse,
  ExecutionView,
} from "@/lib/data-analysis/execution/execution-types";
import { loadPdfBuffer } from "@/lib/data-analysis/pdf/pdf-storage";
import { writeTargets } from "@/lib/data-analysis/plan-approval";
import { needsAnotherQuestion } from "@/lib/data-analysis/run-status";
import type { AnalystRequestContext } from "@/lib/data-analysis/types";
import { isPdfArtifact } from "@/lib/data-analysis/types";
import { captureWorkbookContext } from "@/lib/data-analysis/workbook-snapshot";
import { activeArtifact } from "@/lib/data-analysis/workspace-state";
import { useWorkspace } from "@/components/data-analysis/workspace-provider";

interface AnalysisRunsValue {
  activeRun: AnalysisRun | null;
  activePlan: AnalysisPlan | null;
  /** Folded from the event stream; the live view while a run is executing. */
  executionProgress: ExecutionProgress;
  /** The durable record, fetched once the run has one. */
  execution: ExecutionView | null;
  /** The bounded sample, fetched once a result is published. */
  executionPreview: ExecutionPreviewResponse | null;
  /** The chart under the sample, or why there is none. Fetched once the run is done. */
  executionChart: ExecutionChartResponse | null;
  events: AnalysisRunEvent[];
  history: AnalysisRun[];
  submitting: boolean;
  historyLoading: boolean;
  /** Start a run for a question. Returns it, or `null` if it couldn't be started. */
  submit: (request: AnalystRequestContext) => Promise<AnalysisRun | null>;
  approvePlan: () => Promise<void>;
  rejectPlan: (reason?: "wrong_dataset" | "wrong_operation" | "wrong_target" | "too_destructive" | "other") => Promise<void>;
  pause: () => Promise<void>;
  resume: () => Promise<void>;
  cancel: () => Promise<void>;
  resumeAsNew: (run?: AnalysisRun) => Promise<void>;
  openRun: (run: AnalysisRun) => Promise<void>;
  refreshHistory: () => Promise<void>;
}

// Every event that changes the stored plan or its approval state. `plan_ready`
// completes a run when no native engine is installed; `execution_queued` is the
// same moment in a deployment that has one, so both must refresh the panel.
const PLAN_REFRESH_EVENTS = new Set([
  "plan_ready",
  "execution_queued",
  "plan_approval_required",
  "plan_approved",
  "plan_rejected",
]);

// The execution record only exists once something has published it, and the
// preview only once the bundle is durable. Fetching on these two events rather
// than on every event keeps a long execution to one round trip instead of one
// per step.
const EXECUTION_REFRESH_EVENTS = new Set([
  "result_materialized",
  "run_completed",
]);
const RECONNECT_MIN_MS = 900;
const RECONNECT_MAX_MS = 15_000;

const AnalysisRunsContext = createContext<AnalysisRunsValue | null>(null);

export function useAnalysisRuns(): AnalysisRunsValue {
  const value = useContext(AnalysisRunsContext);
  if (!value) throw new Error("useAnalysisRuns must be used inside AnalysisRunProvider");
  return value;
}

/**
 * Read the chart under a result. Whatever goes wrong with it, the table stays: the
 * answer then only has no chart.
 */
async function loadChart(
  runId: string,
  signal: AbortSignal,
): Promise<ExecutionChartResponse | null> {
  try {
    return await getRunExecutionChart(runId, { signal });
  } catch (error) {
    if (!signal.aborted) console.warn("Analysis chart could not be read", error);
    return null;
  }
}

async function sha256(buffer: ArrayBuffer): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  return [...new Uint8Array(digest)].map((value) => value.toString(16).padStart(2, "0")).join("");
}

export function AnalysisRunProvider({ children }: { children: ReactNode }) {
  const { state, actions } = useWorkspace();
  const [activeRun, setActiveRun] = useState<AnalysisRun | null>(null);
  const [activePlan, setActivePlan] = useState<AnalysisPlan | null>(null);
  const [events, setEvents] = useState<AnalysisRunEvent[]>([]);
  const [executionProgress, setExecutionProgress] = useState<ExecutionProgress>(
    IDLE_EXECUTION_PROGRESS,
  );
  const [execution, setExecution] = useState<ExecutionView | null>(null);
  const [executionPreview, setExecutionPreview] =
    useState<ExecutionPreviewResponse | null>(null);
  const [executionChart, setExecutionChart] =
    useState<ExecutionChartResponse | null>(null);
  const [history, setHistory] = useState<AnalysisRun[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const streamAbortRef = useRef<AbortController | null>(null);
  const executionAbortRef = useRef<AbortController | null>(null);
  const streamGenerationRef = useRef(0);
  const activeRunRef = useRef<AnalysisRun | null>(null);

  useEffect(() => { activeRunRef.current = activeRun; }, [activeRun]);

  const refreshHistory = useCallback(async () => {
    if (!state.hydrated) return;
    setHistoryLoading(true);
    try {
      setHistory((await listAnalysisRuns(state.project.id)).items);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Run history could not be loaded.");
    } finally {
      setHistoryLoading(false);
    }
  }, [state.hydrated, state.project.id]);

  /** Read what the events leave out, such as why a run stopped. */
  const reloadRun = useCallback(async (runId: string) => {
    try {
      const run = await getAnalysisRun(runId);
      setActiveRun((current) => current?.run_id === run.run_id ? run : current);
    } catch (error) {
      console.warn("Analysis run could not be read", error);
    }
  }, []);

  const loadPlan = useCallback(async (runId: string) => {
    try {
      const response = await getAnalysisPlan(runId);
      setActivePlan(response.plan);
      setActiveRun(response.run);
    } catch {
      // Planning may still be committing when the event reaches the browser.
    }
  }, []);

  /**
   * Read the durable execution, and its sample when one has been published.
   *
   * Two calls rather than one: the record answers from MongoDB, the sample
   * costs a blob download, so the second is made only when the first says
   * there is something to read.
   */
  const loadExecution = useCallback(async (runId: string) => {
    executionAbortRef.current?.abort();
    const controller = new AbortController();
    executionAbortRef.current = controller;
    try {
      const response = await getRunExecution(runId, { signal: controller.signal });
      if (controller.signal.aborted) return;
      setExecution(response?.execution ?? null);
      if (response?.run) {
        // This read was started by an event, and a later event may already have
        // landed while it was in flight. `last_event_sequence` is monotonic per
        // run, so it decides which of the two views is actually newer — without
        // it, a slow response could put a completed run back into "running".
        const fetched = response.run;
        setActiveRun((current) =>
          current !== null &&
          current.run_id === fetched.run_id &&
          current.last_event_sequence > fetched.last_event_sequence
            ? current
            : fetched,
        );
      }
      if (!response || !response.execution.has_result) {
        setExecutionPreview(null);
        setExecutionChart(null);
        return;
      }
      const preview = await getRunExecutionPreview(runId, {
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      setExecutionPreview(preview);
      // The chart needs the run's notes, such as the one about mixed currencies, and
      // they are only complete once the run is done. A result can be there earlier.
      if (response.run.status !== "succeeded") {
        setExecutionChart(null);
        return;
      }
      setExecutionChart(await loadChart(runId, controller.signal));
    } catch (error) {
      if (controller.signal.aborted) return;
      // A result the browser cannot read is worth saying once, but it must not
      // disturb a run that otherwise succeeded.
      console.warn("Analysis execution could not be read", error);
    }
  }, []);

  const beginStream = useCallback((run: AnalysisRun, replayFrom = 0) => {
    streamAbortRef.current?.abort();
    if (run.status === "paused" || TERMINAL_RUN_STATUSES.has(run.status)) return;
    const controller = new AbortController();
    streamAbortRef.current = controller;
    const generation = ++streamGenerationRef.current;
    let cursor = replayFrom;
    // A run can sit in `waiting` indefinitely while it holds for plan approval
    // or for the execution queue. Backing off keeps an idle run from
    // reconnecting twice a second and holding an SSE slot open for nothing.
    let reconnectDelay = RECONNECT_MIN_MS;

    const consume = async () => {
      while (!controller.signal.aborted && generation === streamGenerationRef.current) {
        try {
          await streamAnalysisEvents({
            runId: run.run_id,
            after: cursor,
            signal: controller.signal,
            onEvent: (event) => {
              if (event.sequence <= cursor) return;
              cursor = event.sequence;
              reconnectDelay = RECONNECT_MIN_MS;
              setEvents((current) => {
                // The cursor above already drops anything at or behind it, so
                // arrivals are ordered and this is a plain append. Sorting on
                // every event made a long run quadratic for no benefit. The
                // fallback covers the one case the cursor cannot: a superseded
                // stream delivering late, after a newer one has moved ahead.
                const last = current[current.length - 1];
                if (last === undefined || event.sequence > last.sequence) {
                  return [...current, event];
                }
                if (current.some((item) => item.sequence === event.sequence)) {
                  return current;
                }
                return [...current, event].sort((a, b) => a.sequence - b.sequence);
              });
              setExecutionProgress((current) =>
                foldExecutionEvent(current, event),
              );
              setActiveRun((current) => current?.run_id === event.run_id
                ? {
                    ...current,
                    status: event.status ?? current.status,
                    phase: event.phase ?? current.phase,
                    version: Math.max(current.version, event.sequence),
                    last_event_sequence: event.sequence,
                    updated_at: event.occurred_at,
                    pause_requested: event.event_type === "pause_requested" || current.pause_requested,
                  }
                : current);
              if (PLAN_REFRESH_EVENTS.has(event.event_type)) {
                void loadPlan(event.run_id);
              }
              if (EXECUTION_REFRESH_EVENTS.has(event.event_type)) {
                void loadExecution(event.run_id);
              }
              if (event.event_type === "clarification_required") {
                void reloadRun(event.run_id);
              }
              if (event.event_type === "run_paused" || event.status && TERMINAL_RUN_STATUSES.has(event.status)) {
                controller.abort();
                void reloadRun(event.run_id);
                void refreshHistory();
              }
            },
          });
          if (controller.signal.aborted) return;
        } catch (error) {
          if (controller.signal.aborted) return;
          console.warn("Analysis event stream reconnecting", error);
        }
        const delay = reconnectDelay;
        reconnectDelay = Math.min(reconnectDelay * 2, RECONNECT_MAX_MS);
        await new Promise((resolve) => window.setTimeout(resolve, delay));
      }
    };
    void consume();
  }, [loadExecution, loadPlan, refreshHistory, reloadRun]);

  const openRun = useCallback(async (run: AnalysisRun) => {
    streamAbortRef.current?.abort();
    executionAbortRef.current?.abort();
    activeRunRef.current = run;
    setActiveRun(run);
    setActivePlan(null);
    setEvents([]);
    // Every derived view belongs to the run that produced it. Replaying from
    // sequence 0 rebuilds the progress fold, so it starts from idle.
    setExecutionProgress(IDLE_EXECUTION_PROGRESS);
    setExecution(null);
    setExecutionPreview(null);
    setExecutionChart(null);
    if (run.current_plan_id) void loadPlan(run.run_id);
    // A finished run has its execution on disk rather than on the stream, so
    // opening one from history reads it directly instead of waiting for events
    // that already happened.
    if (TERMINAL_RUN_STATUSES.has(run.status)) void loadExecution(run.run_id);
    beginStream(run, 0);
  }, [beginStream, loadExecution, loadPlan]);

  useEffect(() => {
    if (!state.hydrated) return;
    void (async () => {
      await refreshHistory();
    })();
    return () => {
      streamAbortRef.current?.abort();
      executionAbortRef.current?.abort();
    };
  }, [refreshHistory, state.hydrated]);

  useEffect(() => {
    if (activeRun || history.length === 0) return;
    const reconnectable = history.find(
      (run) => !TERMINAL_RUN_STATUSES.has(run.status) && !needsAnotherQuestion(run),
    );
    if (!reconnectable) return;
    const timer = window.setTimeout(() => void openRun(reconnectable), 0);
    return () => window.clearTimeout(timer);
  }, [activeRun, history, openRun]);

  const preparePdf = useCallback(async (artifactId: string) => {
    const artifact = state.artifacts.find((item) => item.id === artifactId);
    if (!isPdfArtifact(artifact)) throw new Error("The active PDF is unavailable.");
    let chatId = state.project.analysisChatId;
    if (!chatId) {
      chatId = (await createChat()).id;
      actions.setAnalysisChatId(chatId);
    }
    if (artifact.pdf.analysisDocumentId && artifact.pdf.analysisChatId === chatId) {
      return { chatId, documentId: artifact.pdf.analysisDocumentId };
    }
    const buffer = await loadPdfBuffer(artifact.pdf.storageKey);
    if (!buffer) throw new Error("The PDF bytes are no longer available in this browser.");
    const documentId = await sha256(buffer);
    const response = await uploadPdfs(chatId, [new File(
      [buffer],
      artifact.pdf.originalFileName,
      { type: artifact.pdf.mimeType },
    )]);
    if (!response.documents.some((document) => document.document_id === documentId)) {
      throw new Error("The backend did not register the uploaded PDF.");
    }
    actions.patchPdfMeta(artifact.id, {
      analysisDocumentId: documentId,
      analysisChatId: chatId,
    });
    return { chatId, documentId };
  }, [actions, state.artifacts, state.project.analysisChatId]);

  const submit = useCallback(async (request: AnalystRequestContext) => {
    const artifact = activeArtifact(state);
    if (!artifact || !request.activeArtifactId) {
      toast.error("Open a spreadsheet or PDF before starting an analysis run.");
      return null;
    }
    setSubmitting(true);
    try {
      // Only a follow-up question names an answer. A new question is sent as before.
      const followUp = request.followsRunId
        ? { follows_run_id: request.followsRunId }
        : {};
      let body: Record<string, unknown>;
      if (artifact.type === "spreadsheet") {
        const captured = await captureWorkbookContext({
          preferredRange: request.spreadsheet?.selectedRange ?? null,
          revision: artifact.workbookRevision ?? 0,
        });
        if (!captured.inline) {
          const uploaded = await uploadWorkbookSnapshot({
            workspaceId: state.project.id,
            artifactId: artifact.id,
            artifactName: artifact.name,
            workbookId: captured.context.workbook_id,
            worksheetId: captured.context.worksheet_id,
            range: captured.context.snapshot_range,
            hash: captured.context.snapshot_hash,
            revision: captured.context.client_revision,
            snapshot: captured.snapshot,
          });
          captured.context.snapshot_artifact_version_id = uploaded.version_id;
        }
        body = {
          request_version: "1",
          workspace_id: state.project.id,
          mode: request.mode,
          privacy_mode: request.privacyMode,
          prompt: request.prompt,
          active_artifact: {
            client_artifact_id: artifact.id,
            artifact_type: "spreadsheet",
            name: artifact.name,
          },
          spreadsheet_context: captured.context,
          selected_document_ids: [],
          client_capabilities: { sse: true, workbook_engine: "univer", workbook_engine_version: "0.25.1" },
          ...followUp,
        };
      } else if (artifact.type === "pdf") {
        const pdf = await preparePdf(artifact.id);
        body = {
          request_version: "1",
          workspace_id: state.project.id,
          mode: request.mode,
          privacy_mode: request.privacyMode,
          prompt: request.prompt,
          active_artifact: {
            client_artifact_id: artifact.id,
            artifact_type: "pdf",
            name: artifact.name,
          },
          pdf_context: {
            document_ids: [pdf.documentId],
            chat_id: pdf.chatId,
            active_document_id: pdf.documentId,
            current_page: request.pdf?.pageNumber ?? 1,
          },
          selected_document_ids: [pdf.documentId],
          client_capabilities: { sse: true },
          ...followUp,
        };
      } else {
        throw new Error("This artifact type is not supported by the analysis pipeline yet.");
      }

      const response = await createAnalysisRun(body, crypto.randomUUID());
      await openRun(response.run);
      await refreshHistory();
      return response.run;
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "The analysis run could not be created.");
      return null;
    } finally {
      setSubmitting(false);
    }
  }, [openRun, preparePdf, refreshHistory, state]);

  const currentWorkbookGuards = useCallback(async (): Promise<WorkbookVersionGuard[]> => {
    const targets = activePlan ? writeTargets(activePlan) : [];
    if (targets.length === 0) return [];
    const artifact = activeArtifact(state);
    if (artifact?.type !== "spreadsheet" || targets.length > 1) {
      throw new Error("Open the plan's workbook before approving it.");
    }
    const { context } = await captureWorkbookContext({
      preferredRange: targets[0].source_range_a1,
      revision: artifact.workbookRevision ?? 0,
    });
    return [{
      workbook_id: context.workbook_id,
      worksheet_id: context.worksheet_id,
      workbook_revision: context.client_revision,
      snapshot_hash: context.snapshot_hash,
    }];
  }, [activePlan, state]);

  const decide = useCallback(async (
    decision: "approve" | "reject",
    reason?: "wrong_dataset" | "wrong_operation" | "wrong_target" | "too_destructive" | "other",
  ) => {
    if (!activeRun || !activePlan) return;
    try {
      const response = await decideAnalysisPlan({
        runId: activeRun.run_id,
        planId: activePlan.plan_id,
        revision: activePlan.revision,
        planHash: activePlan.plan_hash,
        inputSignature: activePlan.input_signature,
        guards: decision === "approve" ? await currentWorkbookGuards() : [],
        decision,
        reason,
      });
      setActivePlan(response.plan);
      setActiveRun(response.run);
      await refreshHistory();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "The plan decision failed.");
    }
  }, [activePlan, activeRun, currentWorkbookGuards, refreshHistory]);

  const applyControl = useCallback(async (operation: "pause" | "resume" | "cancel") => {
    const run = activeRunRef.current;
    if (!run) return;
    try {
      const response = await controlAnalysisRun(run, operation);
      activeRunRef.current = response.run;
      setActiveRun(response.run);
      await refreshHistory();
      if (operation === "resume") beginStream(response.run, response.run.last_event_sequence);
      if (operation === "cancel") streamAbortRef.current?.abort();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : `Could not ${operation} the run.`);
    }
  }, [beginStream, refreshHistory]);

  const resumeAsNew = useCallback(async (run = activeRunRef.current ?? undefined) => {
    if (!run) return;
    try {
      const response = await resumeAnalysisRunAsNew(run.run_id);
      await openRun(response.run);
      await refreshHistory();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "The run could not be resumed.");
    }
  }, [openRun, refreshHistory]);

  const value = useMemo<AnalysisRunsValue>(() => ({
    activeRun,
    activePlan,
    executionProgress,
    execution,
    executionPreview,
    executionChart,
    events,
    history,
    submitting,
    historyLoading,
    submit,
    approvePlan: () => decide("approve"),
    rejectPlan: (reason = "other") => decide("reject", reason),
    pause: () => applyControl("pause"),
    resume: () => applyControl("resume"),
    cancel: () => applyControl("cancel"),
    resumeAsNew,
    openRun,
    refreshHistory,
  }), [
    activePlan, activeRun, applyControl, decide, events, execution,
    executionChart, executionPreview, executionProgress, history, historyLoading,
    openRun, refreshHistory, resumeAsNew, submit, submitting,
  ]);

  return <AnalysisRunsContext.Provider value={value}>{children}</AnalysisRunsContext.Provider>;
}
