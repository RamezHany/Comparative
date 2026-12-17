"use client";

import { useEffect, useRef, useState } from "react";
import {
  getRunAiReviewText,
  getRunAiReviewUrl,
  getRunCsvUrl,
  getRunDetail,
  listRuns,
} from "../lib/api";
import { num, percent, shortId, timestamp } from "../lib/format";
import type {
  BenchmarkRunDetail,
  BenchmarkRunSummary,
  TaskResultRow,
} from "../lib/types";
import { categoryLabel } from "../lib/constants";
import {
  Button,
  Card,
  CardHeader,
  EmptyState,
  ErrorNote,
  Pill,
  focusRing,
} from "./ui";
import TaskDetailDrawer from "./TaskDetailDrawer";

interface HistoryTabProps {
  onViewReport: (runId: string) => void;
  onRunChanged: () => void;
  refreshToken: number;
}

function runStats(run: BenchmarkRunSummary) {
  const summary = run.summary;
  const total = summary?.tasks_total ?? 0;
  const passed = summary?.tasks_passed ?? 0;
  return {
    models: run.selected_models.length,
    average: summary?.average_score,
    passRate: total > 0 ? (passed / total) * 100 : undefined,
  };
}

export default function HistoryTab({
  onViewReport,
  onRunChanged,
  refreshToken,
}: HistoryTabProps) {
  const [runs, setRuns] = useState<BenchmarkRunSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string | undefined>();
  const [detail, setDetail] = useState<BenchmarkRunDetail | undefined>();
  const [task, setTask] = useState<TaskResultRow | undefined>();
  const [error, setError] = useState<string | undefined>();
  const [loading, setLoading] = useState(false);
  const [copiedId, setCopiedId] = useState<string | undefined>();
  const selectionRequest = useRef(0);

  const handleCopyAiReview = async (runId: string) => {
    try {
      const text = await getRunAiReviewText(runId);
      await navigator.clipboard.writeText(text);
      setCopiedId(runId);
      setTimeout(() => setCopiedId((prev) => (prev === runId ? undefined : prev)), 2500);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to copy AI review prompt.");
    }
  };

  useEffect(() => {
    let cancelled = false;
    void listRuns()
      .then((result) => {
        if (cancelled) return;
        setRuns(result);
        setError(undefined);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setRuns([]);
          setError(err instanceof Error ? err.message : "Unable to list runs.");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [refreshToken]);

  const selectRun = (runId: string) => {
    const requestId = ++selectionRequest.current;
    setSelectedId(runId);
    setDetail(undefined);
    setTask(undefined);
    setLoading(true);
    setError(undefined);
    void getRunDetail(runId)
      .then((result) => {
        if (requestId !== selectionRequest.current) return;
        setDetail(result);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (requestId !== selectionRequest.current) return;
        setError(err instanceof Error ? err.message : "Unable to load run detail.");
        setLoading(false);
      });
  };

  return (
    <div className="flex flex-col gap-4">
      <Card>
        <CardHeader
          title="Run History"
          subtitle="Every run is stored with the exact model selection, suite selection, task results, and report snapshot."
          action={
            <Button
              size="sm"
              onClick={() => {
                void listRuns()
                  .then((result) => {
                    setRuns(result);
                    setError(undefined);
                  })
                  .catch((err: unknown) => {
                    setError(err instanceof Error ? err.message : "Unable to list runs.");
                  });
                onRunChanged();
              }}
            >
              Refresh list
            </Button>
          }
        />
        {error ? (
          <div className="px-4 pt-3">
            <ErrorNote message={error} />
          </div>
        ) : null}
        {runs.length === 0 ? (
          <EmptyState
            title="No runs recorded"
            message="Start a benchmark from Benchmark & Models. Completed runs and their task traces will appear here."
          />
        ) : (
          <>
          <p className="mb-2 text-[11px] text-muted md:hidden">
            Swipe sideways to see all run columns.
          </p>
          <div
            className="max-w-full overflow-x-auto"
            role="region"
            aria-label="Run history, horizontally scrollable"
            tabIndex={0}
          >
            <table className="w-full min-w-[900px] border-collapse text-xs">
              <caption className="sr-only">Recorded benchmark runs with scores, status, and export actions.</caption>
              <thead>
                <tr className="bg-elevated/60 text-left">
                  <th scope="col" className="px-4 py-2 font-semibold text-muted uppercase">Session &amp; Time</th>
                  <th scope="col" className="px-3 py-2 font-semibold text-muted uppercase">Run ID</th>
                  <th scope="col" className="px-3 py-2 font-semibold text-muted uppercase">Mode</th>
                  <th scope="col" className="px-3 py-2 font-semibold text-muted uppercase">Status</th>
                  <th scope="col" className="px-3 py-2 font-semibold text-muted uppercase">Models</th>
                  <th scope="col" className="px-3 py-2 font-semibold text-muted uppercase">Avg score</th>
                  <th scope="col" className="px-3 py-2 font-semibold text-muted uppercase">Pass rate</th>
                  <th scope="col" className="px-3 py-2 font-semibold text-muted uppercase">Export</th>
                  <th scope="col" className="px-3 py-2 font-semibold text-muted uppercase">Actions</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((run) => {
                  const stats = runStats(run);
                  const active = run.id === selectedId;
                  return (
                    <tr
                      key={run.id}
                      className={`border-t border-line transition-colors ${active ? "bg-accent/5" : "hover:bg-elevated/30"}`}
                    >
                      <td className="px-4 py-2 text-ink">
                        <div className="font-medium text-ink">
                          {run.session_name || `Benchmark · ${shortId(run.id)}`}
                        </div>
                        <div className="font-mono text-[10px] tabular-nums text-muted">
                          {timestamp(run.created_at)}
                        </div>
                      </td>
                      <td className="px-3 py-2 font-mono text-ink/80" title={run.id}>{shortId(run.id)}</td>
                      <td className="px-3 py-2">
                        <div className="flex flex-wrap items-center gap-1">
                          <Pill tone="neutral">{run.mode}</Pill>
                          {run.execution_provider === "unsloth" ? (
                            <Pill tone="warn">unsloth</Pill>
                          ) : null}
                        </div>
                      </td>
                      <td className="px-3 py-2">
                        <Pill tone={run.status === "completed" ? "good" : run.status === "failed" ? "bad" : "warn"}>
                          {run.status}
                        </Pill>
                      </td>
                      <td className="px-3 py-2 font-mono tabular-nums text-ink">{stats.models}</td>
                      <td className="px-3 py-2 font-mono tabular-nums text-ink">{num(stats.average, 2)}</td>
                      <td className="px-3 py-2 font-mono tabular-nums text-ink">{percent(stats.passRate)}</td>
                      <td className="px-3 py-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <a
                            href={getRunCsvUrl(run.id)}
                            download
                            className={`text-accent underline decoration-accent/40 underline-offset-2 hover:decoration-accent ${focusRing}`}
                          >
                            CSV
                          </a>
                          <a
                            href={getRunAiReviewUrl(run.id)}
                            download
                            className={`text-warning underline decoration-warning/40 underline-offset-2 hover:decoration-warning ${focusRing}`}
                            title="Download Frontier LLM Audit & Workload Fit Prompt (.md)"
                          >
                            AI Review
                          </a>
                        </div>
                      </td>
                      <td className="px-3 py-2">
                        <div className="flex flex-wrap gap-1.5">
                          <Button size="sm" onClick={() => selectRun(run.id)}>
                            Inspect tasks
                          </Button>
                          <Button size="sm" variant="ghost" onClick={() => onViewReport(run.id)}>
                            View Report
                          </Button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          </>
        )}
      </Card>

      {selectedId ? (
        <Card>
          <CardHeader
            title={detail?.session_name ? `Task Results · ${detail.session_name}` : "Task Results"}
            subtitle={detail ? `${detail.task_results.length} recorded task results · click a row for the full trace` : "Loading task results…"}
            action={
              detail ? (
                <div className="flex flex-wrap items-center gap-2">
                  <Pill tone="neutral">{detail.status}</Pill>
                  <span className="font-mono text-[10px] text-muted">{detail.id}</span>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => void handleCopyAiReview(detail.id)}
                  >
                    {copiedId === detail.id ? "Copied AI Prompt" : "Copy AI Prompt"}
                  </Button>
                  <a
                    href={getRunAiReviewUrl(detail.id)}
                    download
                    className={`inline-flex items-center justify-center rounded-md border border-accent/40 bg-accent/10 px-2.5 py-1 text-xs font-medium text-accent transition-colors hover:bg-accent/20 ${focusRing}`}
                  >
                    AI Review (.md)
                  </a>
                  <Button size="sm" onClick={() => onViewReport(detail.id)}>View Report</Button>
                </div>
              ) : null
            }
          />
          {loading ? (
            <p className="px-4 py-6 text-xs text-muted">Loading run detail…</p>
          ) : detail && detail.task_results.length ? (
            <>
            <p className="mb-2 text-[11px] text-muted md:hidden">
              Swipe sideways to see all task columns.
            </p>
            <div
              className="max-w-full overflow-x-auto"
              role="region"
              aria-label="Selected run task results, horizontally scrollable"
              tabIndex={0}
            >
              <table className="w-full min-w-[1000px] border-collapse text-xs">
                <caption className="sr-only">Task results for the selected benchmark run. Activate a row to inspect its full trace.</caption>
                <thead>
                  <tr className="bg-elevated/60 text-left">
                    <th scope="col" className="px-4 py-2 font-semibold text-muted uppercase">Model</th>
                    <th scope="col" className="px-3 py-2 font-semibold text-muted uppercase">Task</th>
                    <th scope="col" className="px-3 py-2 font-semibold text-muted uppercase">Category</th>
                    <th scope="col" className="px-3 py-2 font-semibold text-muted uppercase">Status</th>
                    <th scope="col" className="px-3 py-2 font-semibold text-muted uppercase">Score</th>
                    <th scope="col" className="px-3 py-2 font-semibold text-muted uppercase">Tok/s</th>
                    <th scope="col" className="px-3 py-2 font-semibold text-muted uppercase">TTFT</th>
                    <th scope="col" className="px-3 py-2 font-semibold text-muted uppercase">Peak VRAM</th>
                    <th scope="col" className="px-3 py-2 font-semibold text-muted uppercase">Detail</th>
                  </tr>
                </thead>
                <tbody>
                  {detail.task_results.map((result, index) => (
                    <tr key={`${result.model_id}-${result.task_id}-${index}`} className="border-t border-line hover:bg-elevated/30">
                      <td className="max-w-48 truncate px-4 py-2 font-mono text-ink/80" title={result.model_id}>
                        {result.model_id}
                      </td>
                      <td className="max-w-52 truncate px-3 py-2 text-ink" title={result.task_title ?? result.task_id}>
                        {result.task_title ?? result.task_id}
                      </td>
                      <td className="px-3 py-2 text-muted">{categoryLabel(result.category ?? "uncategorized")}</td>
                      <td className="px-3 py-2">
                        <Pill tone={result.passed ? "good" : "bad"}>
                          {result.error ? "error" : result.passed ? "passed" : "below threshold"}
                        </Pill>
                      </td>
                      <td className="px-3 py-2 font-mono tabular-nums text-ink">
                        {num(result.score, 1)} / {num(result.max_score, 0)}
                      </td>
                      <td className="px-3 py-2 font-mono tabular-nums text-ink">{num(result.tokens_per_sec, 1)}</td>
                      <td className="px-3 py-2 font-mono tabular-nums text-ink">{num(result.ttft_ms, 0)} ms</td>
                      <td className="px-3 py-2 font-mono tabular-nums text-ink">{num(result.peak_vram_mb, 0)} MB</td>
                      <td className="px-3 py-2">
                        <Button size="sm" onClick={() => setTask(result)}>Inspect</Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            </>
          ) : !error ? (
            <EmptyState
              title="No task results in this run"
              message="The run may still be in progress, or it ended before any task completed."
            />
          ) : null}
        </Card>
      ) : null}

      <TaskDetailDrawer row={task} onClose={() => setTask(undefined)} />
    </div>
  );
}
