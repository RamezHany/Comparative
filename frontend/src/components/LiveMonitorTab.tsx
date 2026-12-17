"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  cancelRun,
  getActiveRun,
  getRunAiReviewText,
  getRunAiReviewUrl,
  getRunDetail,
  getSuites,
  listRuns,
  subscribeRunStream,
} from "../lib/api";
import { LIFECYCLE_PHASES, TERMINAL_EVENTS } from "../lib/constants";
import { num, percent, timestamp } from "../lib/format";
import type {
  BenchmarkEvent,
  BenchmarkRunDetail,
  BenchmarkRunSummary,
  BenchmarkSuiteInfo,
  ProviderType,
  TaskResultRow,
} from "../lib/types";
import {
  Button,
  Card,
  CardHeader,
  EmptyState,
  ErrorNote,
  Meter,
  Metric,
  Pill,
  Spinner,
  StatusDot,
  focusRing,
} from "./ui";
import TaskDetailDrawer from "./TaskDetailDrawer";

interface LiveMonitorTabProps {
  runId?: string;
  onRunIdChange: (runId?: string) => void;
  initialEvents?: BenchmarkEvent[];
  initialRun?: BenchmarkRunDetail;
}

interface TaskCardData {
  key: string;
  modelId: string;
  taskId: string;
  title: string;
  score: number;
  maxScore: number;
  passed: boolean;
  error?: string;
}

function timeOf(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleTimeString("en-US", { hour12: false });
}

function eventDetail(event: BenchmarkEvent): string {
  const data = event.data;
  switch (event.event) {
    case "model_loading":
      return `Loading ${data.display_name ?? data.model_id ?? "model"} (previous model memory released first)`;
    case "model_loaded":
      return `Resident in ${data.provider ?? "provider"} · load ${num(data.load_time_ms, 0)} ms`;
    case "task_started":
      return `${data.title ?? data.task_id ?? "Task"} started`;
    case "task_completed":
      return `${data.task_id ?? "Task"} · ${num(data.score, 1)}/${num(data.max_score, 0)} · ${data.passed ? "passed" : "below threshold"}`;
    case "model_unloading":
      return `Releasing ${data.model_id ?? "model"} from inference memory`;
    case "model_unloaded":
      return data.clean ? "Memory verified clean" : `Memory not clean${data.error ? `: ${data.error}` : ""}`;
    case "model_error":
      return data.error ?? "Model failed";
    case "run_completed":
      return `Run completed · ${num(data.summary?.average_score, 2)} average score`;
    case "run_failed":
      return data.error ?? "Run failed";
    case "run_cancelled":
      return "Run cancelled after the current step";
  }
}

function eventKey(event: BenchmarkEvent): string {
  return [
    event.event,
    event.timestamp,
    event.data.model_id ?? "",
    event.data.task_id ?? "",
    event.data.status ?? "",
  ].join("|");
}

function taskKey(modelId: string, taskId: string): string {
  return `${modelId}|${taskId}`;
}

function taskCardFromRow(row: TaskResultRow, index: number): TaskCardData {
  return {
    key: `${row.created_at}-${row.task_id}-${row.model_id}-${index}`,
    modelId: row.model_id,
    taskId: row.task_id,
    title: row.task_title ?? row.task_id,
    score: row.score ?? 0,
    maxScore: row.max_score ?? 0,
    passed: Boolean(row.passed),
    error: row.error,
  };
}

interface HydratedState {
  phase: number;
  model?: { id: string; name: string; provider?: ProviderType };
  titles: Record<string, string>;
  terminal: boolean;
}

/** Recover the visible run state from events captured before a tab reopened. */
function hydrateFromEvents(events: BenchmarkEvent[]): HydratedState {
  const state: HydratedState = {
    phase: 0,
    titles: {},
    terminal: false,
  };
  for (const event of events) {
    switch (event.event) {
      case "model_loading":
        state.model = {
          id: event.data.model_id ?? "",
          name: event.data.display_name ?? event.data.model_id ?? "Unknown model",
          provider: event.data.provider,
        };
        state.phase = 1;
        break;
      case "model_loaded":
        state.phase = 2;
        break;
      case "task_started": {
        state.phase = 2;
        const taskId = event.data.task_id;
        const title = event.data.title;
        if (typeof taskId === "string" && typeof title === "string") {
          state.titles[taskId] = title;
        }
        break;
      }
      case "model_unloading":
      case "model_error":
      case "model_unloaded":
        state.phase = 3;
        if (event.event === "model_unloaded" && event.data.clean) {
          state.model = undefined;
        }
        break;
      case "run_completed":
      case "run_failed":
      case "run_cancelled":
        state.phase = 4;
        state.terminal = true;
        break;
      default:
        break;
    }
  }
  return state;
}

export default function LiveMonitorTab({
  runId,
  onRunIdChange,
  initialEvents = [],
  initialRun,
}: LiveMonitorTabProps) {
  const watchId = runId;
  // The event snapshot is fixed for this mount; later events arrive via SSE.
  const [hydrated] = useState(() => hydrateFromEvents(initialEvents));
  const [runs, setRuns] = useState<BenchmarkRunSummary[]>([]);
  const [suites, setSuites] = useState<BenchmarkSuiteInfo[]>([]);
  const [events, setEvents] = useState<BenchmarkEvent[]>(initialEvents);
  const [taskCards, setTaskCards] = useState<TaskCardData[]>([]);
  const [taskTitles, setTaskTitles] = useState<Record<string, string>>(hydrated.titles);
  const [phaseIndex, setPhaseIndex] = useState(hydrated.phase);
  const [currentModel, setCurrentModel] = useState<{
    id: string;
    name: string;
    provider?: ProviderType;
  } | undefined>(hydrated.model);
  const [totalTasks, setTotalTasks] = useState(0);
  const [terminal, setTerminal] = useState(hydrated.terminal);
  const [currentTask, setCurrentTask] = useState<{
    id: string;
    title: string;
    modelId: string;
  } | undefined>();
  const [elapsedSec, setElapsedSec] = useState(0);
  const [cancelling, setCancelling] = useState(false);
  const [copiedAiReview, setCopiedAiReview] = useState(false);
  const [taskRowsByKey, setTaskRowsByKey] = useState<Record<string, TaskResultRow>>({});
  const [inspectedTask, setInspectedTask] = useState<TaskResultRow | undefined>();
  const [inspectingKey, setInspectingKey] = useState<string | undefined>();
  const [connection, setConnection] = useState<"idle" | "live" | "lost">("idle");
  const [error, setError] = useState<string | undefined>();
  const [cancelMessage, setCancelMessage] = useState<string | undefined>();
  const seenEvents = useRef<Set<string>>(new Set(initialEvents.map(eventKey)));
  const seenTasks = useRef<Set<string>>(new Set());
  const feedRef = useRef<HTMLDivElement>(null);
  const initialRunRef = useRef(initialRun);
  const suitesRef = useRef(suites);

  useEffect(() => {
    initialRunRef.current = initialRun;
  }, [initialRun]);

  useEffect(() => {
    suitesRef.current = suites;
  }, [suites]);

  const refreshRuns = useCallback(() => {
    void listRuns()
      .then(setRuns)
      .catch(() => setRuns([]));
  }, []);

  useEffect(() => {
    refreshRuns();
    void getSuites()
      .then((response) => setSuites(response.suites))
      .catch(() => setSuites([]));
  }, [refreshRuns]);

  useEffect(() => {
    if (!runId) return;
    let cancelled = false;
    let closeStream: (() => void) | undefined;

    void Promise.resolve().then(async () => {
      if (cancelled) return;
      setConnection("live");
      const [detail, suiteResponse] = await Promise.all([
        getRunDetail(runId).catch(() => undefined),
        getSuites().catch(() => undefined),
      ]);
      if (cancelled) return;
      const runDetail = detail ?? initialRunRef.current;
      const availableSuites = suiteResponse?.suites ?? suitesRef.current;
      const selectedSuites = runDetail?.selected_suites ?? [];
      const selectedTasks = runDetail?.selected_tasks ?? [];
      const relevant = selectedSuites.length
        ? availableSuites.filter((suite) => selectedSuites.includes(suite.id))
        : availableSuites;
      const perModel = selectedTasks.length
        ? selectedTasks.length
        : relevant.reduce((total, suite) => total + suite.task_count, 0);
      const computedTotal = (runDetail?.selected_models.length ?? 0) * perModel;
      const resolvedTotal =
        runDetail?.status === "completed" &&
        typeof runDetail.summary?.tasks_total === "number"
          ? runDetail.summary.tasks_total
          : computedTotal;
      setTotalTasks(resolvedTotal);

      // Tasks that finished before the tab reopened are part of the run detail,
      // not the live stream. Seed them and remember them so replayed or
      // overlapping events cannot duplicate cards.
      const completedRows = runDetail?.task_results ?? [];
      if (completedRows.length > 0) {
        setTaskCards(completedRows.map(taskCardFromRow));
        setTaskRowsByKey(
          Object.fromEntries(
            completedRows.map((row) => [taskKey(row.model_id, row.task_id), row]),
          ),
        );
        seenTasks.current = new Set(
          completedRows.map((row) => taskKey(row.model_id, row.task_id)),
        );
      }

      const terminalRun = Boolean(runDetail && runDetail.status !== "running");
      if (terminalRun) {
        setPhaseIndex(4);
        setTerminal(true);
        setConnection("idle");
      }

      // The backend replays persisted events to every subscriber, including
      // terminal runs. Subscribe here too so selecting a finished run shows its
      // full lifecycle history instead of an empty feed.
      closeStream = subscribeRunStream(
        runId,
        (event) => {
        setConnection(TERMINAL_EVENTS.has(event.event) ? "idle" : "live");
        if (seenEvents.current.has(eventKey(event))) return;
        seenEvents.current.add(eventKey(event));

        setEvents((previous) => [...previous, event]);
        switch (event.event) {
          case "model_loading":
            setCurrentModel({
              id: event.data.model_id ?? "",
              name: event.data.display_name ?? event.data.model_id ?? "Unknown model",
              provider: event.data.provider,
            });
            setPhaseIndex(1);
            break;
          case "model_loaded":
            setPhaseIndex(2);
            break;
          case "task_started":
            setPhaseIndex(2);
            if (event.data.task_id) {
              setCurrentTask({
                id: event.data.task_id,
                title: event.data.title ?? event.data.task_id,
                modelId: event.data.model_id ?? "",
              });
            }
            {
              const startedTaskId = event.data.task_id;
              const startedTitle = event.data.title;
              if (startedTaskId && startedTitle) {
                setTaskTitles((previous) => ({
                  ...previous,
                  [startedTaskId]: startedTitle,
                }));
              }
            }
            break;
          case "task_completed": {
            setPhaseIndex(2);
            setCurrentTask(undefined);
            const taskId = event.data.task_id ?? "task";
            const dedupeKey = taskKey(event.data.model_id ?? "", taskId);
            if (!seenTasks.current.has(dedupeKey)) {
              seenTasks.current.add(dedupeKey);
              setTaskCards((previous) => [
                ...previous,
                {
                  key: `${event.timestamp}-${taskId}-${event.data.model_id ?? ""}`,
                  modelId: event.data.model_id ?? "",
                  taskId,
                  title: "",
                  score: event.data.score ?? 0,
                  maxScore: event.data.max_score ?? 0,
                  passed: Boolean(event.data.passed),
                  error: event.data.error,
                },
              ]);
            }
            break;
          }
          case "model_unloading":
          case "model_error":
            setCurrentTask(undefined);
            setPhaseIndex(3);
            break;
          case "model_unloaded":
            setCurrentTask(undefined);
            setPhaseIndex(3);
            if (event.data.clean) setCurrentModel(undefined);
            break;
          case "run_completed":
          case "run_failed":
          case "run_cancelled":
            setCurrentTask(undefined);
            if (
              event.event === "run_completed" &&
              typeof event.data.summary?.tasks_total === "number"
            ) {
              setTotalTasks(event.data.summary.tasks_total);
            }
            setPhaseIndex(4);
            setTerminal(true);
            setCancelling(false);
            setConnection("idle");
            refreshRuns();
            void getRunDetail(runId)
              .then((detail) => {
                if (detail.task_results.length > 0) {
                  setTaskRowsByKey((previous) => {
                    const next = { ...previous };
                    for (const row of detail.task_results) {
                      next[taskKey(row.model_id, row.task_id)] = row;
                    }
                    return next;
                  });
                  setTaskCards((previous) => {
                    const next = [...previous];
                    detail.task_results.forEach((row, index) => {
                      const key = taskKey(row.model_id, row.task_id);
                      if (!seenTasks.current.has(key)) {
                        seenTasks.current.add(key);
                        next.push(taskCardFromRow(row, index));
                      }
                    });
                    return next;
                  });
                }
              })
              .catch(() => {});
            closeStream?.();
            break;
        }
        },
        () => setConnection((current) => (current === "idle" ? current : "lost")),
      );
    });

    return () => {
      cancelled = true;
      closeStream?.();
    };
    // Fallback detail and suite data are read from refs so a parent re-render
    // does not tear down and re-open the live event stream.
  }, [runId, refreshRuns]);

  useEffect(() => {
    const element = feedRef.current;
    if (element) element.scrollTop = element.scrollHeight;
  }, [events.length]);

  // Live elapsed timer + polling fallback so the Live Monitor stays responsive
  // even if the SSE proxy closes cleanly between events.
  useEffect(() => {
    if (!watchId || terminal) return;
    const ticker = setInterval(() => {
      setElapsedSec((previous) => previous + 1);
    }, 1000);
    const poller = setInterval(() => {
      void Promise.all([
        getRunDetail(watchId).catch(() => undefined),
        getActiveRun().catch(() => undefined),
      ])
        .then(([detail, active]) => {
          if (active?.active && active.run?.id === watchId && active.events.length > 0) {
            for (const ev of active.events) {
              const key = eventKey(ev);
              if (!seenEvents.current.has(key)) {
                seenEvents.current.add(key);
                setEvents((prev) => [...prev, ev]);
              }
            }
            const state = hydrateFromEvents(active.events);
            setPhaseIndex((prev) => (state.phase > prev ? state.phase : prev));
            if (state.model) setCurrentModel(state.model);
            const last = active.events[active.events.length - 1];
            if (last?.event === "task_started" && last.data.task_id) {
              setCurrentTask({
                id: last.data.task_id,
                title: last.data.title ?? last.data.task_id,
                modelId: last.data.model_id ?? "",
              });
            } else if (last?.event === "task_completed") {
              setCurrentTask(undefined);
            }
          }
          if (!detail) return;
          if (detail.task_results.length > 0) {
            setPhaseIndex((prev) => (prev < 2 ? 2 : prev));
            setTaskRowsByKey((previous) => {
              const next = { ...previous };
              for (const row of detail.task_results) {
                next[taskKey(row.model_id, row.task_id)] = row;
              }
              return next;
            });
            setTaskCards((previous) => {
              const next = [...previous];
              detail.task_results.forEach((row, index) => {
                const key = taskKey(row.model_id, row.task_id);
                if (!seenTasks.current.has(key)) {
                  seenTasks.current.add(key);
                  next.push(taskCardFromRow(row, index));
                }
              });
              return next;
            });
          }
          if (detail.status !== "running") {
            setCurrentTask(undefined);
            setCurrentModel(undefined);
            setPhaseIndex(4);
            setTerminal(true);
            setCancelling(false);
            setConnection("idle");
            refreshRuns();
          }
        })
        .catch(() => {
          // Wait for the next poll interval.
        });
    }, 3000);
    return () => {
      clearInterval(ticker);
      clearInterval(poller);
    };
  }, [watchId, terminal, refreshRuns]);

  const completedCount = taskCards.length;
  const passedCount = useMemo(
    () => taskCards.filter((card) => card.passed).length,
    [taskCards],
  );
  const averageScore = useMemo(() => {
    if (taskCards.length === 0) return undefined;
    const sum = taskCards.reduce((total, card) => total + card.score, 0);
    return sum / taskCards.length;
  }, [taskCards]);
  const progress = totalTasks > 0 ? Math.min(100, (completedCount / totalTasks) * 100) : 0;

  const activeRun = useMemo(
    () => runs.find((run) => run.id === watchId),
    [runs, watchId],
  );
  const isCancellable = !terminal && activeRun?.status === "running";

  const handleCancel = async () => {
    if (!watchId) return;
    setError(undefined);
    setCancelling(true);
    try {
      const result = await cancelRun(watchId);
      setCancelMessage(result.message);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Cancellation request failed.");
      setCancelling(false);
    }
  };

  const chooseRun = (value: string) => {
    onRunIdChange(value || undefined);
  };

  const handleInspectTask = async (card: TaskCardData) => {
    const key = taskKey(card.modelId, card.taskId);
    const cached = taskRowsByKey[key];
    if (cached) {
      setInspectedTask(cached);
      return;
    }
    if (!watchId) return;
    setInspectingKey(key);
    try {
      const detail = await getRunDetail(watchId);
      const map: Record<string, TaskResultRow> = {};
      for (const row of detail.task_results) {
        map[taskKey(row.model_id, row.task_id)] = row;
      }
      setTaskRowsByKey((previous) => ({ ...previous, ...map }));
      if (map[key]) {
        setInspectedTask(map[key]);
      } else {
        setError(`Task result for ${card.taskId} is not stored yet.`);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load task details.");
    } finally {
      setInspectingKey(undefined);
    }
  };

  return (
    <div className="flex flex-col gap-4">
      <Card>
        <CardHeader
          title="Sequential Execution Monitor"
          subtitle="One model at a time: release memory, load, run the fixed tasks, then release again."
          action={
            <div className="flex flex-wrap items-center gap-2">
              <StatusDot
                tone={connection === "lost" ? "bad" : terminal ? "neutral" : connection === "live" ? "good" : "neutral"}
              />
              <span className="font-mono text-[11px] text-muted">
                {connection === "live"
                  ? "STREAMING"
                  : connection === "lost"
                    ? "RECONNECTING"
                    : terminal
                      ? "FINISHED"
                      : "IDLE"}
              </span>
              {watchId && terminal ? (
                <>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => {
                      void getRunAiReviewText(watchId)
                        .then(async (text) => {
                          await navigator.clipboard.writeText(text);
                          setCopiedAiReview(true);
                          setTimeout(() => setCopiedAiReview(false), 2500);
                        })
                        .catch((err) => {
                          setError(err instanceof Error ? err.message : "Failed to copy AI review.");
                        });
                    }}
                  >
                    {copiedAiReview ? "Copied AI Prompt" : "Copy AI Prompt"}
                  </Button>
                  <a
                    href={getRunAiReviewUrl(watchId)}
                    download
                    className={`inline-flex items-center justify-center rounded-md border border-accent/40 bg-accent/10 px-2.5 py-1 text-xs font-medium text-accent transition-colors hover:bg-accent/20 ${focusRing}`}
                  >
                    AI Review (.md)
                  </a>
                </>
              ) : null}
              <Button
                variant="danger"
                size="sm"
                onClick={() => void handleCancel()}
                busy={cancelling}
                disabled={!isCancellable}
              >
                {cancelling ? "Cancelling…" : "Cancel Run"}
              </Button>
            </div>
          }
        />
        <div className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-2.5">
          <label htmlFor="watch-run" className="text-[11px] font-semibold text-muted uppercase">
            Watch run
          </label>
          <select
            id="watch-run"
            value={watchId ?? ""}
            onChange={(event) => chooseRun(event.target.value)}
            className={`max-w-full rounded-md border border-line bg-canvas px-2.5 py-1.5 font-mono text-[11px] text-ink ${focusRing}`}
          >
            <option value="">Select a run…</option>
            {[...runs].sort((left, right) => {
              if (left.status === "running" && right.status !== "running") return -1;
              if (right.status === "running" && left.status !== "running") return 1;
              return right.created_at.localeCompare(left.created_at);
            }).map((run) => (
              <option key={run.id} value={run.id}>
                {run.session_name || run.id.slice(0, 8)} · {run.status} · {timestamp(run.created_at)}
              </option>
            ))}
          </select>
          {activeRun ? (
            <>
              {activeRun.session_name ? (
                <Pill tone="neutral">{activeRun.session_name}</Pill>
              ) : null}
              <Pill tone={activeRun.status === "running" ? "warn" : activeRun.status === "completed" ? "good" : "neutral"}>
                {activeRun.status === "running" ? <Spinner /> : null}
                {activeRun.status}
              </Pill>
              <Pill tone={activeRun.execution_provider === "unsloth" ? "warn" : "neutral"}>
                runtime: {activeRun.execution_provider ?? "native"}
              </Pill>
              <span className="font-mono text-[11px] text-muted">
                mode: {activeRun.mode} · models: {activeRun.selected_models.length}
              </span>
            </>
          ) : null}
        </div>

        {watchId ? (
          <div className="grid grid-cols-2 gap-4 border-b border-line bg-elevated/25 px-4 py-2.5 sm:grid-cols-4">
            <Metric
              label="Active timer"
              value={terminal ? "Done" : `${Math.floor(elapsedSec / 60)}m ${String(elapsedSec % 60).padStart(2, "0")}s`}
              tone={terminal ? "good" : "neutral"}
            />
            <Metric
              label="Tasks completed"
              value={`${completedCount} / ${totalTasks || "–"}`}
            />
            <Metric
              label="Passed"
              value={`${passedCount} / ${completedCount || 0}`}
              tone={passedCount > 0 ? "good" : "neutral"}
            />
            <Metric
              label="Average score"
              value={averageScore !== undefined ? num(averageScore, 1) : "–"}
              unit={averageScore !== undefined ? "/ 100" : undefined}
              tone={averageScore !== undefined && averageScore >= 60 ? "good" : "neutral"}
            />
          </div>
        ) : null}

        {error ? (
          <div className="px-4 pt-3">
            <ErrorNote message={error} />
          </div>
        ) : null}
        {cancelMessage ? (
          <p role="status" className="px-4 pt-3 text-xs text-warning">
            {cancelMessage}
          </p>
        ) : null}
        {connection === "lost" ? (
          <p role="status" className="px-4 pt-3 text-xs text-warning">
            The event stream dropped. Check the backend connection; it will reconnect automatically.
          </p>
        ) : null}

        {!watchId ? (
          <EmptyState
            title="No run selected"
            message="Start a benchmark from Benchmark & Models, or choose a historical run above to replay its event stream."
          />
        ) : (
          <div className="grid grid-cols-1 gap-px bg-line lg:grid-cols-3">
            <div className="bg-surface px-4 py-3">
              <h3 className="text-[10px] font-semibold tracking-wider text-muted uppercase">
                Model in memory
              </h3>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {currentModel ? (
                  <>
                    <Pill tone="warn">
                      <StatusDot tone="warn" />
                      {currentModel.name}
                    </Pill>
                    <span className="font-mono text-[10px] text-muted">
                      {currentModel.provider ?? "provider"}
                    </span>
                  </>
                ) : (
                  <span className="text-xs text-muted">
                    No model resident · memory clean
                  </span>
                )}
              </div>
              <div className="mt-4">
                <h3 className="text-[10px] font-semibold tracking-wider text-muted uppercase">
                  Lifecycle phase
                </h3>
                <ol className="mt-2 space-y-1.5">
                  {LIFECYCLE_PHASES.map((phase, index) => {
                    const state =
                      phaseIndex > index || phaseIndex === 4
                        ? "done"
                        : phaseIndex === index
                          ? "active"
                          : "pending";
                    return (
                      <li
                        key={phase}
                        className={`flex items-center gap-2 rounded-md px-2 py-1 text-xs transition-colors ${
                          state === "active" ? "border border-accent/30 bg-accent/10" : ""
                        }`}
                      >
                        <span
                          className={`flex size-5 shrink-0 items-center justify-center rounded-full border font-mono text-[10px] ${
                            state === "active"
                              ? "border-accent bg-accent/15 text-accent"
                              : state === "done"
                                ? "border-positive/50 bg-positive/10 text-positive"
                                : "border-line text-muted"
                          }`}
                        >
                          {state === "done" ? "✓" : state === "active" && !terminal ? <Spinner /> : index + 1}
                        </span>
                        <span className={state === "pending" ? "text-muted" : "font-medium text-ink"}>
                          {phase}
                        </span>
                      </li>
                    );
                  })}
                </ol>
              </div>
            </div>

            <div className="bg-surface px-4 py-3">
              <h3 className="text-[10px] font-semibold tracking-wider text-muted uppercase">
                Progress
              </h3>
              <div className="mt-2 font-mono text-2xl font-semibold tabular-nums text-ink">
                {completedCount}
                <span className="text-sm font-normal text-muted">
                  {" "}
                  / {totalTasks || "–"} tasks
                </span>
              </div>
              <p role="status" className="sr-only">
                {totalTasks > 0
                  ? terminal
                    ? `Run ${activeRun?.status ?? "finished"}. ${completedCount} of ${totalTasks} tasks completed.`
                    : `${completedCount} of ${totalTasks} tasks completed.`
                  : "Awaiting run configuration."}
              </p>
              <Meter
                value={progress}
                label="Run task progress"
                tone={terminal ? "good" : "accent"}
                className="mt-3 h-2"
              />
              <p className="mt-2 font-mono text-[11px] text-muted tabular-nums">
                {totalTasks > 0 ? percent(progress) : "Awaiting run configuration"}
              </p>
              {!terminal ? (
                <div
                  role="status"
                  aria-live="polite"
                  className="mt-3 flex items-start gap-2.5 rounded-md border border-accent/30 bg-accent/10 px-3 py-2 text-xs"
                >
                  <Spinner />
                  <div className="min-w-0">
                    <p className="font-medium text-ink">
                      {currentTask
                        ? `Running task: ${currentTask.title}`
                        : phaseIndex === 1
                          ? `Loading ${currentModel?.name ?? "model"} into memory…`
                          : phaseIndex === 3
                            ? `Releasing ${currentModel?.name ?? "model"} from memory…`
                            : "Preparing sequential execution…"}
                    </p>
                    {currentModel ? (
                      <p className="mt-0.5 truncate font-mono text-[10px] text-muted">
                        {currentModel.provider ?? "provider"} · {currentModel.name}
                      </p>
                    ) : null}
                  </div>
                </div>
              ) : null}
              <div className="mt-4 border-t border-line pt-3 text-[11px] leading-relaxed text-muted">
                Strict sequential execution means no two models share memory. A load request
                first unloads every resident model and verifies the lock is clean.
              </div>
            </div>

            <div className="bg-surface px-4 py-3">
              <h3 className="text-[10px] font-semibold tracking-wider text-muted uppercase">
                Live event feed
              </h3>
              <div
                ref={feedRef}
                className="mt-2 h-64 overflow-y-auto rounded-md border border-line bg-canvas p-2 font-mono text-[10px] leading-relaxed"
                aria-live="polite"
              >
                {events.length === 0 ? (
                  <p className="inline-flex items-center gap-2 text-muted">
                    {!terminal ? <Spinner /> : null}
                    Waiting for events…
                  </p>
                ) : (
                  events.map((event, index) => (
                    <div key={`${event.timestamp}-${index}`} className="flex gap-2 border-b border-line/60 py-1 last:border-0">
                      <span className="shrink-0 text-muted">{timeOf(event.timestamp)}</span>
                      <span
                        className={`shrink-0 ${
                          TERMINAL_EVENTS.has(event.event)
                            ? "text-positive"
                            : event.event === "model_error" || event.event === "run_failed"
                              ? "text-negative"
                              : "text-accent"
                        }`}
                      >
                        {event.event}
                      </span>
                      <span className="min-w-0 text-ink/80">{eventDetail(event)}</span>
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>
        )}
      </Card>

      {taskCards.length > 0 ? (
        <Card>
          <CardHeader
            title="Streaming Task Completions"
            subtitle="Results appear as soon as each fixed task finishes; the report is built from the same rows."
          />
          <ul className="grid grid-cols-1 gap-px bg-line sm:grid-cols-2 xl:grid-cols-3">
            {taskCards.map((card) => (
              <li key={card.key} className="bg-surface px-4 py-3">
                <div className="flex items-start justify-between gap-2">
                  <p className="min-w-0 text-xs font-semibold text-ink">
                    {taskTitles[card.taskId] ?? card.taskId}
                  </p>
                  <Pill tone={card.passed ? "good" : card.error ? "bad" : "warn"}>
                    {card.error ? "error" : card.passed ? "passed" : "below threshold"}
                  </Pill>
                </div>
                <p className="mt-1 truncate font-mono text-[10px] text-muted" title={card.modelId}>
                  {card.modelId}
                </p>
                <div className="mt-2 flex items-center gap-3">
                  <span className="font-mono text-lg font-semibold tabular-nums text-ink">
                    {num(card.score, 1)}
                    <span className="text-xs font-normal text-muted"> / {num(card.maxScore, 0)}</span>
                  </span>
                  {card.maxScore > 0 ? (
                    <Meter
                      value={(card.score / card.maxScore) * 100}
                      label={`${taskTitles[card.taskId] ?? card.taskId} score for ${card.modelId}`}
                      tone={card.passed ? "good" : "warn"}
                      className="max-w-24"
                    />
                  ) : null}
                </div>
                {card.error ? (
                  <p className="mt-2 text-[10px] leading-relaxed text-negative">{card.error}</p>
                ) : null}
                <div className="mt-3 flex justify-end">
                  <Button
                    size="sm"
                    onClick={() => void handleInspectTask(card)}
                    disabled={inspectingKey === taskKey(card.modelId, card.taskId)}
                  >
                    {inspectingKey === taskKey(card.modelId, card.taskId)
                      ? "Loading..."
                      : "Inspect prompt & answer"}
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        </Card>
      ) : null}
      <TaskDetailDrawer row={inspectedTask} onClose={() => setInspectedTask(undefined)} />
    </div>
  );
}
